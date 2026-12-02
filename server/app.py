#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''
Marker API: upload → job → poll progress → fetch result.

LLM endpoint / key / model come only from server environment.
Clients may toggle use_llm / llm_scope but never supply the endpoint.
Conversions are queued and run one at a time.
'''

import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Optional, Union

import click
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

from api_auth import apply_openapi_security, enforce_api_key
from config import (
    apply_runtime_env, chunking_defaults_from_env, config_path,
    engine_enabled, llm_defaults_from_env, load_config, marker_home,
    marker_python, runtime_settings, tesseract_binary, tesseract_max_dpi,
    tesseract_max_langs, tesseract_tessdata_dir, upload_dir)
from http_limits import max_upload_bytes, reject_oversized_content_length
import jobs

# Apply CUDA / Surya / cache paths from config before Marker imports models.
apply_runtime_env()

app_data = {}
UPLOAD_DIRECTORY = upload_dir()
os.makedirs(UPLOAD_DIRECTORY, exist_ok=True)


def _form_bool(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _safe_upload_basename(name):
    '''Basename only; strip path segments and odd characters.'''
    base = os.path.basename(name or '') or 'upload.bin'
    base = re.sub(r'[^A-Za-z0-9._-]+', '_', base).strip('._') or 'upload.bin'
    return base[:180]


def _path_allowed(filepath: str) -> bool:
    '''
    Enforce runtime.allowed_input_dirs for POST /api/v1/jobs/path.
    None → any path; [] → disabled; else must sit under an allowlisted dir.
    '''
    allowed = runtime_settings().get('allowed_input_dirs')
    if allowed is None:
        return True
    if not allowed:
        return False
    try:
        real = os.path.realpath(filepath)
    except OSError:
        return False
    for root in allowed:
        try:
            base = os.path.realpath(root)
        except OSError:
            continue
        if real == base or real.startswith(base + os.sep):
            return True
    return False


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Marker models load in the conversion subprocess (started by JobManager).
    # JobManagers are created per engine lazily on first submit (U3a registry).
    rt = runtime_settings()
    jobs.configure(
        upload_dir=UPLOAD_DIRECTORY,
        job_ttl_seconds=int(rt.get('job_ttl_seconds') or 3600),
        progress_stall_seconds=int(rt.get('progress_stall_seconds') or 7200),
        worker_ready_timeout=float(
            rt.get('worker_ready_seconds') or 1800))
    yield
    jobs.shutdown()


app = FastAPI(
    title='Marker API',
    description=(
        'PDF/document conversion with job progress and page chunking. '
        'When auth.api_key is set, send Authorization: Bearer <key>.'),
    lifespan=lifespan,
    # Custom /api/docs and /api/redoc below use relative openapi.json
    # (proxy-friendly under a /marker/ prefix).
    docs_url=None,
    redoc_url=None,
    openapi_url='/api/openapi.json')


@app.middleware('http')
async def limit_upload_content_length(request: Request, call_next):
    if request.method == 'POST' and request.url.path.rstrip('/') == '/api/v1/jobs':
        try:
            reject_oversized_content_length(request)
        except HTTPException as exc:
            return JSONResponse(
                status_code=exc.status_code, content={'detail': exc.detail})
    return await call_next(request)


# Registered last so it runs first (reject unauthenticated before body work).
@app.middleware('http')
async def require_api_key(request: Request, call_next):
    return await enforce_api_key(request, call_next)


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi
    ver_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'VERSION')
    try:
        with open(ver_path, encoding='utf-8') as fp:
            version = fp.read().strip() or '0.3.0'
    except OSError:
        version = '0.3.0'
    schema = get_openapi(
        title=app.title,
        version=version,
        description=app.description,
        routes=app.routes)
    app.openapi_schema = apply_openapi_security(schema)
    return app.openapi_schema


app.openapi = custom_openapi


# style-src keeps 'unsafe-inline' so HTML-profile previews (iframe srcdoc)
# can render Marker output that uses inline styles.
_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "frame-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'")

# Static Web UI: explicit per-asset routes (mirrors transcribe-server).
# Deliberately NOT a catch-all StaticFiles mount at '/': a catch-all matches
# every path and can shadow /api routes. The page uses relative asset and
# API paths (./style.css, ./api/v1/...), so a reverse-proxy prefix works.
STATIC_DIR = Path(__file__).parent / 'static'


def _static(name: str, media_type: str):
    return FileResponse(
        STATIC_DIR / name, media_type=media_type,
        headers={'Content-Security-Policy': _CSP})


@app.get('/', include_in_schema=False)
@app.get('/index.html', include_in_schema=False)
async def index_page():
    return _static('index.html', 'text/html')


@app.get('/style.css', include_in_schema=False)
async def style_css():
    return _static('style.css', 'text/css')


@app.get('/app.js', include_in_schema=False)
async def app_js():
    return _static('app.js', 'text/javascript')


@app.get('/api/docs', include_in_schema=False)
async def swagger_ui():
    '''Swagger UI with a relative OpenAPI URL (works under /marker/).'''
    return get_swagger_ui_html(
        openapi_url='openapi.json',
        title=app.title + ' - Docs')


@app.get('/api/redoc', include_in_schema=False)
async def redoc_ui():
    return get_redoc_html(
        openapi_url='openapi.json',
        title=app.title + ' - ReDoc')


@app.get('/api/v1/version')
async def version():
    '''Packages + marker.home + enabled engines. Never returns LLM URL/key.'''
    defaults = llm_defaults_from_env()
    chunk = chunking_defaults_from_env()
    rt = runtime_settings()
    try:
        home = marker_home()
        py = marker_python()
    except RuntimeError as exc:
        home, py = None, None
        home_error = str(exc)
    else:
        home_error = None
    # D15: marker may not be installed at all (tesseract-only deployments);
    # the version endpoint must still answer, reporting None versions.
    try:
        from convert import pkg_version
        marker_version = pkg_version('marker-pdf')
        surya_version = pkg_version('surya-ocr')
    except Exception:
        marker_version = None
        surya_version = None
    cfg = load_config()
    return {
        'marker_server_config': config_path(),
        'engines': {
            'marker': engine_enabled(cfg, 'marker'),
            'tesseract': engine_enabled(cfg, 'tesseract')},
        'marker_home': home,
        'marker_python': py,
        'marker_home_error': home_error,
        'marker_version': marker_version,
        'surya_version': surya_version,
        'cuda_visible_devices': rt.get('cuda_visible_devices'),
        'llm_enabled': bool(defaults.get('use_llm')),
        'llm_model': defaults.get('openai_model') if defaults.get('use_llm') else None,
        'progress_stall_seconds': rt.get('progress_stall_seconds'),
        'worker_ready_seconds': rt.get('worker_ready_seconds'),
        'job_ttl_seconds': rt.get('job_ttl_seconds'),
        'chunking': chunk}


@app.get('/api/v1/tesseract/langs')
async def tesseract_langs():
    '''Installed Tesseract languages for the configured binary/tessdata.

    404 when the tesseract engine is disabled (DA-14); 503 when the binary
    probe fails (broken install), so the UI can hide the language picker.
    '''
    cfg = load_config()
    if not engine_enabled(cfg, 'tesseract'):
        raise HTTPException(status_code=404, detail='tesseract engine is not enabled')
    try:
        langs = sorted(_installed_tesseract_langs(cfg))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f'tesseract language probe failed: {exc}')
    return {
        'langs': langs,
        'max_langs': int(tesseract_max_langs(cfg) or 5)}


class CommonParams(BaseModel):
    filepath: Annotated[
        Optional[str], Field(description='Local path on the server.')] = None
    profile: Annotated[
        Optional[str],
        Field(
            description="Delivery profile: clean|paginated|rag|layout|html|dual")] = (
        'clean')
    page_range: Annotated[Optional[str], Field(description='Page range')] = None
    force_ocr: Annotated[bool, Field(description='Force OCR')] = False
    paginate_output: Annotated[
        Optional[bool], Field(description='Paginate markdown')] = None
    output_format: Annotated[
        Optional[str],
        Field(description='Override format; usually set via profile')] = None
    mode: Annotated[Optional[str], Field(description='balanced|fast')] = None
    use_llm: Annotated[
        Optional[bool],
        Field(description='Use server-configured vision LLM')] = None
    extract_images: Annotated[Optional[bool], Field(default=None)] = None
    ocr_inline_math: Annotated[Optional[bool], Field(default=None)] = None
    disable_ocr: Annotated[Optional[bool], Field(default=None)] = None
    highres_image_dpi: Annotated[Optional[int], Field(default=None)] = None
    lowres_image_dpi: Annotated[Optional[int], Field(default=None)] = None
    llm_scope: Annotated[
        Optional[str],
        Field(description='full|tables_equations|none')] = None
    chunking: Annotated[
        Optional[str], Field(description='auto|on|off')] = None
    chunk_threshold: Annotated[Optional[int], Field(default=None)] = None
    chunk_pages: Annotated[Optional[int], Field(default=None)] = None
    chunk_overlap: Annotated[Optional[int], Field(default=None)] = None
    table_aware_cuts: Annotated[Optional[bool], Field(default=None)] = None
    table_prescan: Annotated[Optional[bool], Field(default=None)] = None
    table_repair: Annotated[Optional[bool], Field(default=None)] = None
    table_llm_fallback: Annotated[Optional[bool], Field(default=None)] = None
    seam_polish: Annotated[Optional[bool], Field(default=None)] = None
    seam_chars: Annotated[Optional[int], Field(default=None)] = None
    include_markdown: Annotated[Optional[bool], Field(default=None)] = None
    include_html: Annotated[Optional[bool], Field(default=None)] = None
    include_blocks: Annotated[Optional[bool], Field(default=None)] = None
    block_text_format: Annotated[
        Optional[str], Field(description='html|plain')] = None
    image_delivery: Annotated[
        Optional[str], Field(description='inline_base64|refs_only|none')] = None
    filter_block_types: Annotated[Optional[str], Field(default=None)] = None
    filename: Annotated[Optional[str], Field(default=None)] = None
    engine: Annotated[
        Optional[str],
        Field(description='Conversion engine: marker|tesseract '
              '(default: marker when enabled, else tesseract)')] = None
    langs: Annotated[
        Optional[str],
        Field(description='Tesseract languages, e.g. "eng+deu" '
              '(cap and availability enforced server-side)')] = None
    oem: Annotated[
        Optional[int],
        Field(description='Tesseract OCR engine mode: 0 legacy | 1 LSTM | '
              '2 legacy+LSTM')] = None
    psm: Annotated[
        Optional[Union[int, str]],
        Field(description='Tesseract page segmentation mode: 0-13 or '
              'symbolic name (auto is 3, single_block is 6)')] = None
    dpi: Annotated[
        Optional[int],
        Field(description='Tesseract rasterization DPI (72..max_dpi)')] = None


# File types the Tesseract path can ingest (via pdftoppm for PDFs).
_TESSERACT_EXTS = {
    '.pdf', '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp', '.gif', '.webp'}

# Cached `tesseract --list-langs` results, keyed by (binary, tessdata_dir).
_tess_langs_cache: dict = {}


def _installed_tesseract_langs(cfg) -> set:
    import tesseract as tess_mod
    key = (tesseract_binary(cfg), tesseract_tessdata_dir(cfg))
    if key not in _tess_langs_cache:
        _tess_langs_cache[key] = set(
            tess_mod.list_languages(key[0], key[1]))
    return _tess_langs_cache[key]


def _resolve_engine(engine: Optional[str]) -> str:
    '''Validate the engine parameter and resolve the default (D5/D6).'''
    if engine in (None, ''):
        cfg = load_config()
        if engine_enabled(cfg, 'marker'):
            return 'marker'
        if engine_enabled(cfg, 'tesseract'):
            return 'tesseract'
        raise HTTPException(
            status_code=503,
            detail='no engine enabled (marker and tesseract both disabled)')
    if engine not in ('marker', 'tesseract'):
        raise HTTPException(
            status_code=400, detail=f'unknown engine: {engine!r}')
    if not engine_enabled(load_config(), engine):
        raise HTTPException(
            status_code=400, detail=f'engine not enabled: {engine}')
    return engine


def _tesseract_options(params: CommonParams) -> dict:
    '''Validate Tesseract-only parameters at enqueue time (DA-14: user
    input errors answer 400 at submit, never as a failed job). Returns the
    normalized worker options subset; raises HTTPException on bad input.
    '''
    import tesseract as tess_mod
    cfg = load_config()
    profile = params.profile or 'clean'
    if profile not in ('clean', 'paginated'):
        raise HTTPException(
            status_code=400,
            detail='tesseract engine supports profiles clean|paginated')
    if params.page_range:
        raise HTTPException(
            status_code=400,
            detail='tesseract engine does not support page_range')
    name = params.filename or params.filepath or ''
    ext = os.path.splitext(name)[1].lower()
    if ext not in _TESSERACT_EXTS:
        raise HTTPException(
            status_code=400,
            detail=(
                'tesseract engine supports '
                f'{", ".join(sorted(_TESSERACT_EXTS))} (got {ext or name})'))
    out: dict = {'profile': profile}
    if params.langs:
        langs = [p.strip() for p in params.langs.replace('+', ',').split(',')]
        langs = [p for p in langs if p]
        if not langs:
            raise HTTPException(status_code=400, detail='langs is empty')
        max_langs = int(tesseract_max_langs(cfg) or 5)
        if len(langs) > max_langs:
            raise HTTPException(
                status_code=400,
                detail=f'tesseract engine allows at most {max_langs} languages')
        try:
            installed = _installed_tesseract_langs(cfg)
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=f'tesseract language probe failed: {exc}')
        unknown = [l for l in langs if l not in installed]
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f'languages not installed: {", ".join(unknown)}')
        out['langs'] = langs
    if params.oem is not None:
        if isinstance(params.oem, bool) or params.oem not in (0, 1, 2):
            raise HTTPException(
                status_code=400,
                detail='tesseract oem must be 0, 1 or 2 '
                       f'(got {params.oem!r})')
        out['oem'] = params.oem
    if params.psm not in (None, ''):
        candidate = int(params.psm) if str(params.psm).isdigit() else params.psm
        try:
            out['psm'] = tess_mod.psm_value(candidate)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f'invalid psm: {exc}')
    if params.dpi is not None:
        max_dpi = int(tesseract_max_dpi(cfg) or 600)
        if (isinstance(params.dpi, bool) or not isinstance(params.dpi, int)
                or params.dpi < 72 or params.dpi > max_dpi):
            raise HTTPException(
                status_code=400,
                detail=f'tesseract dpi must be an int in 72..{max_dpi} '
                       f'(got {params.dpi!r})')
        out['dpi'] = params.dpi
    return out


def _options_from_params(params: CommonParams) -> dict:
    options = params.model_dump()
    options.pop('filepath', None)
    # Engine routing is not a worker option; tesseract-only params are
    # merged by the endpoint (marker jobs silently ignore them, DA-14).
    for key in ('engine', 'langs', 'oem', 'psm', 'dpi'):
        options.pop(key, None)
    chunk_defaults = chunking_defaults_from_env()
    for key, default in chunk_defaults.items():
        if options.get(key) is None:
            options[key] = default
    return {k: v for k, v in options.items() if v is not None}


def _submit(filepath: str, options: dict, engine: str,
            delete_filepath: bool = False) -> dict:
    job = jobs.submit(
        filepath, options, delete_filepath=delete_filepath, engine=engine)
    return jobs.status_dict(job)


@app.post('/api/v1/jobs/path')
async def convert_pdf(params: CommonParams):
    '''
    Convert a server-local file. The path is never deleted after the job.
    Prefer POST /api/v1/jobs (multipart upload) for untrusted clients.

    Paths must sit under runtime.allowed_input_dirs (empty list disables this
    endpoint; null allows any path readable by the service user).
    '''
    if not params.filepath:
        raise HTTPException(status_code=400, detail='filepath is required')
    if not _path_allowed(params.filepath):
        raise HTTPException(
            status_code=403,
            detail=(
                'filepath not under runtime.allowed_input_dirs '
                '(empty allowlist disables POST /api/v1/jobs/path; '
                'use POST /api/v1/jobs)'))
    if not os.path.isfile(params.filepath):
        raise HTTPException(status_code=400, detail='filepath not found')
    engine = _resolve_engine(params.engine)
    options = _options_from_params(params)
    options['filename'] = options.get('filename') or os.path.basename(
        params.filepath)
    if engine == 'tesseract':
        options.update(_tesseract_options(params))
    return _submit(params.filepath, options, engine, delete_filepath=False)


@app.post('/api/v1/jobs')
async def convert_pdf_upload(
    request: Request,
    profile: Optional[str] = Form(default='clean'),
    page_range: Optional[str] = Form(default=None),
    mode: Optional[str] = Form(default=None),
    force_ocr: Optional[bool] = Form(default=False),
    paginate_output: Optional[str] = Form(default=None),
    output_format: Optional[str] = Form(default=None),
    use_llm: Optional[str] = Form(default=None),
    extract_images: Optional[str] = Form(default=None),
    ocr_inline_math: Optional[str] = Form(default=None),
    disable_ocr: Optional[str] = Form(default=None),
    highres_image_dpi: Optional[int] = Form(default=None),
    lowres_image_dpi: Optional[int] = Form(default=None),
    llm_scope: Optional[str] = Form(default=None),
    chunking: Optional[str] = Form(default=None),
    chunk_threshold: Optional[int] = Form(default=None),
    chunk_pages: Optional[int] = Form(default=None),
    chunk_overlap: Optional[int] = Form(default=None),
    table_aware_cuts: Optional[str] = Form(default=None),
    table_prescan: Optional[str] = Form(default=None),
    table_repair: Optional[str] = Form(default=None),
    table_llm_fallback: Optional[str] = Form(default=None),
    seam_polish: Optional[str] = Form(default=None),
    seam_chars: Optional[int] = Form(default=None),
    include_markdown: Optional[str] = Form(default=None),
    include_html: Optional[str] = Form(default=None),
    include_blocks: Optional[str] = Form(default=None),
    block_text_format: Optional[str] = Form(default=None),
    image_delivery: Optional[str] = Form(default=None),
    filter_block_types: Optional[str] = Form(default=None),
    engine: Optional[str] = Form(default=None),
    langs: Optional[str] = Form(default=None),
    oem: Optional[int] = Form(default=None),
    psm: Optional[str] = Form(default=None),
    dpi: Optional[int] = Form(default=None),
    file: UploadFile = File(..., description='PDF or document to convert')):
    original_name = _safe_upload_basename(file.filename)
    # Resolve engine and validate parameters BEFORE touching disk so bad
    # requests answer 400 without leaving uploads behind (DA-14).
    params = CommonParams(
        filepath=None,
        profile=profile,
        page_range=page_range,
        mode=mode,
        force_ocr=force_ocr,
        paginate_output=_form_bool(paginate_output),
        output_format=output_format,
        use_llm=_form_bool(use_llm),
        extract_images=_form_bool(extract_images),
        ocr_inline_math=_form_bool(ocr_inline_math),
        disable_ocr=_form_bool(disable_ocr),
        highres_image_dpi=highres_image_dpi,
        lowres_image_dpi=lowres_image_dpi,
        llm_scope=llm_scope,
        chunking=chunking,
        chunk_threshold=chunk_threshold,
        chunk_pages=chunk_pages,
        chunk_overlap=chunk_overlap,
        table_aware_cuts=_form_bool(table_aware_cuts),
        table_prescan=_form_bool(table_prescan),
        table_repair=_form_bool(table_repair),
        table_llm_fallback=_form_bool(table_llm_fallback),
        seam_polish=_form_bool(seam_polish),
        seam_chars=seam_chars,
        include_markdown=_form_bool(include_markdown),
        include_html=_form_bool(include_html),
        include_blocks=_form_bool(include_blocks),
        block_text_format=block_text_format,
        image_delivery=image_delivery,
        filter_block_types=filter_block_types,
        filename=original_name,
        engine=engine,
        langs=langs,
        oem=oem,
        psm=psm,
        dpi=dpi)
    engine_name = _resolve_engine(params.engine)
    tess_options = _tesseract_options(params) if engine_name == 'tesseract' else None

    upload_path = os.path.join(
        UPLOAD_DIRECTORY, f'{uuid.uuid4().hex}_{original_name}')
    max_bytes = max_upload_bytes()
    written = 0
    try:
        with open(upload_path, 'wb') as upload_file:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if max_bytes > 0 and written > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f'Upload exceeds max_upload_bytes ({max_bytes})')
                upload_file.write(chunk)
    except Exception:
        try:
            if os.path.isfile(upload_path):
                os.remove(upload_path)
        except OSError:
            pass
        raise

    params.filepath = upload_path
    options = _options_from_params(params)
    if tess_options is not None:
        options.update(tess_options)
    return _submit(upload_path, options, engine_name, delete_filepath=True)


@app.get('/api/v1/jobs/{job_id}')
async def job_status(job_id: str):
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail='Unknown job_id')
    return jobs.status_dict(job)


@app.get('/api/v1/jobs/{job_id}/result')
async def job_result(job_id: str):
    '''
    Return the conversion payload. Results stay until job TTL or DELETE.
    Safe to retry after a dropped connection.
    '''
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail='Unknown job_id')
    if job.status == 'failed':
        return JSONResponse(
            status_code=500,
            content={
                'success': False,
                'error': job.error,
                'job_id': job_id,
                **jobs.status_dict(job)})
    if job.status == 'cancelled':
        raise HTTPException(status_code=409, detail='Job was cancelled')
    if job.status != 'done':
        raise HTTPException(
            status_code=409,
            detail={
                'message': 'Job not finished',
                **jobs.status_dict(job)})
    if job.result is None:
        raise HTTPException(
            status_code=410,
            detail={
                'message': 'Result expired',
                **jobs.status_dict(job)})
    payload = dict(job.result)
    payload['job_id'] = job_id
    return payload


@app.delete('/api/v1/jobs/{job_id}')
async def job_cancel(job_id: str):
    '''
    Cancel a queued/running job, or release a finished job (free memory early).
    '''
    job = jobs.release(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail='Unknown job_id')
    return jobs.status_dict(job)


@click.command()
@click.option('--port', type=int, default=8001)
@click.option('--host', type=str, default='127.0.0.1')
def server_cli(port: int, host: str):
    import uvicorn
    uvicorn.run(app, host=host, port=port)


if __name__ == '__main__':
    server_cli()
