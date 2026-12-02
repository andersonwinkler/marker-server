#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''Server-side configuration for marker-server.

Lives under /opt/marker-server/<version>/config.json. Points at a separate
vanilla Marker install via marker.home. Clients never see LLM credentials.
'''

import json
import os
from functools import lru_cache

_SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
_SERVER_ROOT = os.path.dirname(_SERVER_DIR)  # …/marker-server/<version>


class IncompleteConfig(RuntimeError):
    '''Required config is missing (e.g. marker.home). Safe to ignore at import.'''


class ConfigError(ValueError):
    '''Invalid value in config.json.'''


def env_bool(name, default=False):
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ('1', 'true', 'yes', 'on')


def env_int(name, default=None):
    val = os.getenv(name)
    if val is None or str(val).strip() == '':
        return default
    return int(val)


def _candidates():
    return (
        os.getenv('MARKER_SERVER_CONFIG'),
        os.getenv('MARKER_CONFIG_FILE'),
        os.path.join(_SERVER_ROOT, 'config.json'),
        os.path.join(_SERVER_DIR, 'config.json'),
        '/opt/marker-server/current/config.json')


def config_path():
    for path in _candidates():
        if path and os.path.isfile(path) and os.access(path, os.R_OK):
            return path
    return None


@lru_cache(maxsize=1)
def load_config():
    path = config_path()
    if not path:
        return {}
    with open(path, encoding='utf-8') as fp:
        data = json.load(fp)
    if not isinstance(data, dict):
        raise ValueError(f'Config root must be an object: {path}')

    # Apply engine validation (D5: no subprocess, D6: backward compatible)
    # Only validate if 'engines' key exists (not legacy 0.2.x config)
    if 'engines' in data:
        _validate_engines(data)

    return data


def engine_enabled(config, name):
    '''Check if engine is enabled by name.

    D5: Engine availability comes from CONFIG only. Never autodetect or shell-probe.
    Legacy 0.2.x configs (no engines key) have marker=true, tesseract=false by default.
    '''
    engines = _section_in(config, 'engines', {})

    # D6: Legacy configs (no engines key) have marker=true, tesseract=false
    if not engines:
        return name == 'marker'

    enabled = engines.get(name, False)
    if not isinstance(enabled, bool):
        raise ConfigError(
            f'engine "{name}" value must be a boolean (got {type(enabled).__name__})')
    return enabled


def tesseract_defaults():
    '''Return tesseract settings with defaults applied.

    D6: Defaults exactly as specified. Applies when config partially sets tesseract.
    '''
    defaults = {
        'binary': '/usr/bin/tesseract',
        'pdftoppm_binary': '/usr/bin/pdftoppm',
        'tessdata_dir': None,
        'default_langs': 'eng',
        'max_langs': 5,
        'default_dpi': 300,
        'max_dpi': 600,
        'timeout_seconds': 600
    }
    return defaults


def _apply_tesseract_defaults(config):
    '''Merge tesseract defaults into config dict.

    D6: Fills missing fields with defaults. No filesystem checks (D5).
    '''
    tesseract = config.get('tesseract') or {}
    if isinstance(tesseract, dict):
        merged = tesseract_defaults()
        for key, value in tesseract.items():
            merged[key] = value
        return merged
    return tesseract_defaults()


def _validate_engines(config):
    '''Validate engine configuration and apply gating rules.

    Raises:
        ConfigError: On validation failures (gating rules 1-4).
    '''
    engines = config.get('engines', {})
    if not isinstance(engines, dict):
        raise ConfigError(
            'engines section must be an object, not '
            f'{type(engines).__name__}')

    # Gating rule 4: engine values must be booleans
    for name, value in engines.items():
        if not isinstance(value, bool):
            raise ConfigError(
                f'engine "{name}" value must be a boolean (got {type(value).__name__})')

    # Gating rule 4: unknown engine names are typos, fail loud
    # Check this early before processing enabled engines
    valid_engines = {'marker', 'tesseract'}
    for name in engines:
        if name not in valid_engines:
            raise ConfigError(f'unknown engine name: {name}')

    # Gating rule 1: enabled engines = keys mapped true
    enabled_engines = [name for name, value in engines.items()
                       if isinstance(value, bool) and value]

    if not enabled_engines:
        # Gating rule 1: If empty => error naming both engine names
        # Note: We only raise if engines key is present (not legacy)
        # but the gating rule says "If empty => error naming both engine names"
        raise ConfigError(
            f'no engine enabled (engines: {list(engines.keys())})')

    # Gating rule 2: marker.enabled true + marker.home missing/empty
    if 'marker' in enabled_engines:
        marker = _section_in(config, 'marker') or {}
        if not marker.get('home'):
            raise IncompleteConfig(
                'marker.home is required when marker engine is enabled')

    # Gating rule 3: tesseract.enabled true => validate binary paths
    if 'tesseract' in enabled_engines:
        tesseract = _apply_tesseract_defaults(config)
        binary = tesseract.get('binary')
        pdftoppm_binary = tesseract.get('pdftoppm_binary')
        tessdata_dir = tesseract.get('tessdata_dir')

        if not binary or not isinstance(binary, str) or not binary.startswith('/'):
            raise ConfigError(
                'tesseract.binary must be a non-empty absolute path')

        if not pdftoppm_binary or not isinstance(pdftoppm_binary, str) or not pdftoppm_binary.startswith('/'):
            raise ConfigError(
                'tesseract.pdftoppm_binary must be a non-empty absolute path')

        if tessdata_dir is not None:
            if not isinstance(tessdata_dir, str):
                raise ConfigError(
                    'tesseract.tessdata_dir must be null or a string (absolute path)')
            if not tessdata_dir.startswith('/'):
                raise ConfigError(
                    'tesseract.tessdata_dir must be null or an absolute path')

    # Validate DPI settings
    tesseract = _apply_tesseract_defaults(config)
    default_dpi = tesseract.get('default_dpi')
    max_dpi = tesseract.get('max_dpi')
    if default_dpi is not None and max_dpi is not None:
        if not isinstance(default_dpi, int) or not isinstance(max_dpi, int):
            raise ConfigError(
                'tesseract.default_dpi and tesseract.max_dpi must be integers')
        if max_dpi < default_dpi:
            raise ConfigError(
                f'tesseract.max_dpi ({max_dpi}) must be >= tesseract.default_dpi ({default_dpi})')


def _section_in(config, name, default=None):
    '''Get a named config section with optional default (does NOT call load_config).

    Used by validation code to avoid recursion.
    '''
    section = config.get(name)
    return section if isinstance(section, dict) else default or {}


def _section(name):
    '''Get a named config section (calls load_config internally).

    Legacy helper for existing public accessors.
    '''
    return _section_in(load_config(), name)


def marker_home():
    '''Absolute path to the vanilla Marker install (…/opt/marker/<ver>).'''
    home = _section('marker').get('home') or os.getenv('MARKER_HOME')
    if not home:
        raise IncompleteConfig(
            'marker.home is not set in config.json '
            '(expected a vanilla Marker prefix such as /opt/marker/2.2.0)')
    return os.path.abspath(home)


def marker_python():
    '''Interpreter that has marker-pdf installed.'''
    explicit = _section('marker').get('python')
    if explicit:
        return explicit
    env = os.getenv('MARKER_PYTHON')
    if env:
        return env
    return os.path.join(marker_home(), 'venv', 'bin', 'python')


def runtime_settings():
    rt = _section('runtime')
    home = None
    try:
        home = marker_home()
    except IncompleteConfig:
        home = None
    upload = rt.get('upload_dir') or os.getenv('MARKER_UPLOAD_DIR')
    if not upload:
        upload = (
            os.path.join(_SERVER_ROOT, 'uploads')
            if os.path.isdir(_SERVER_ROOT) else './uploads')
    max_upload = rt.get('max_upload_bytes')
    if max_upload is None:
        max_upload = env_int('MARKER_MAX_UPLOAD_BYTES', 512 * 1024 * 1024)
    job_ttl = rt.get('job_ttl_seconds')
    if job_ttl is None:
        job_ttl = env_int('MARKER_JOB_TTL_SECONDS', 3600)
    stall = rt.get('progress_stall_seconds')
    if stall is None:
        stall = env_int('MARKER_PROGRESS_STALL_SECONDS', 7200)
    worker_ready = rt.get('worker_ready_seconds')
    if worker_ready is None:
        worker_ready = env_int('MARKER_WORKER_READY_SECONDS', 1800)
    # null → any readable path; [] → POST /api/v1/jobs/path disabled; else allowlist.
    allowed = rt.get('allowed_input_dirs', [])
    if allowed is None:
        allowed_dirs = None
    elif isinstance(allowed, (list, tuple)):
        allowed_dirs = [os.path.abspath(str(p)) for p in allowed if p]
    else:
        allowed_dirs = []
    return {
        'cuda_visible_devices': rt.get(
            'cuda_visible_devices',
            os.getenv('CUDA_VISIBLE_DEVICES', '0')),
        'torch_device': rt.get('torch_device', os.getenv('TORCH_DEVICE', 'cuda')),
        'host': rt.get('host', '127.0.0.1'),
        'port': int(rt.get('port', 8001)),
        'upload_dir': upload,
        'max_upload_bytes': int(max_upload),
        'job_ttl_seconds': int(job_ttl),
        'progress_stall_seconds': int(stall),
        'worker_ready_seconds': int(worker_ready),
        'allowed_input_dirs': allowed_dirs,
        'marker_home': home}


def surya_env_from_config():
    '''
    Environment variables Marker/Surya expect, derived from config + marker.home.

    On NVIDIA GPUs Surya defaults to spawning vLLM (Docker) when
    inference_backend is left unset. llama.cpp / LLAMA_CPP_BINARY is optional
    (CPU/Metal or an explicit llamacpp backend). GGUF paths are only set when
    the weights exist under marker.home.
    '''
    home = marker_home()
    surya = _section('surya')
    rt = runtime_settings()
    gguf_dir = os.path.join(home, 'surya-ocr-2')
    gguf_model = surya.get('gguf_model') or os.path.join(
        gguf_dir, 'surya-2.gguf')
    gguf_mmproj = surya.get('gguf_mmproj') or os.path.join(
        gguf_dir, 'surya-2-mmproj.gguf')
    # Surya's vLLM docker spawn uses VLLM_GPUS (default "0" = host GPU 0),
    # which ignores CUDA_VISIBLE_DEVICES remapping. Always pass the same
    # device id/UUID as runtime.cuda_visible_devices (or surya.vllm_gpus).
    cuda_dev = str(rt['cuda_visible_devices'])
    vllm_gpus = surya.get('vllm_gpus')
    if vllm_gpus is None or str(vllm_gpus).strip() == '':
        vllm_gpus = cuda_dev
    env = {
        'CUDA_VISIBLE_DEVICES': cuda_dev,
        'TORCH_DEVICE': str(rt['torch_device']),
        'VLLM_GPUS': str(vllm_gpus).strip(),
        'MODEL_CACHE_DIR': os.path.join(home, 'cache'),
        'HF_HOME': os.path.join(home, 'hf'),
        'SURYA_INFERENCE_PARALLEL': str(
            int(surya.get('inference_parallel', 2))),
        'SURYA_INFERENCE_KEEP_ALIVE': (
            '1' if surya.get('inference_keep_alive', True) else '0'),
        'SURYA_GUIDED_LAYOUT': (
            '1' if surya.get('guided_layout', False) else '0'),
        'MARKER_UPLOAD_DIR': str(rt['upload_dir'])}
    vllm_gpu_type = surya.get('vllm_gpu_type')
    if vllm_gpu_type:
        env['VLLM_GPU_TYPE'] = str(vllm_gpu_type)
    vllm_mem = surya.get('vllm_gpu_memory_utilization')
    if vllm_mem is not None:
        env['VLLM_GPU_MEMORY_UTILIZATION'] = str(vllm_mem)
    backend = surya.get('inference_backend')
    if backend:
        env['SURYA_INFERENCE_BACKEND'] = str(backend)
    if os.path.isfile(gguf_model):
        env['SURYA_GGUF_LOCAL_MODEL_PATH'] = gguf_model
    if os.path.isfile(gguf_mmproj):
        env['SURYA_GGUF_LOCAL_MMPROJ_PATH'] = gguf_mmproj
    llama_bin = surya.get('llama_cpp_binary') or os.getenv('LLAMA_CPP_BINARY')
    if llama_bin:
        env['LLAMA_CPP_BINARY'] = str(llama_bin)
    extra = surya.get('llama_cpp_extra_args')
    if extra:
        env['LLAMA_CPP_EXTRA_ARGS'] = str(extra)
    ctx_size = surya.get('inference_ctx_size')
    if ctx_size is not None:
        try:
            env['SURYA_INFERENCE_CTX_SIZE'] = str(int(ctx_size))
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                'surya.inference_ctx_size must be an integer '
                f'(got {ctx_size!r})') from exc
    return env


def apply_runtime_env():
    '''Set process env from config so Marker/Surya see the right paths.'''
    try:
        for key, value in surya_env_from_config().items():
            os.environ[key] = value
    except IncompleteConfig:
        # Config incomplete (e.g. docs import); leave existing env alone.
        pass
    rt = runtime_settings()
    os.environ['MARKER_UPLOAD_DIR'] = str(rt['upload_dir'])
    if rt.get('cuda_visible_devices'):
        os.environ['CUDA_VISIBLE_DEVICES'] = str(rt['cuda_visible_devices'])
    if rt.get('torch_device'):
        os.environ['TORCH_DEVICE'] = str(rt['torch_device'])


def llm_defaults_from_env():
    '''Vision LLM settings from config.json ["llm"] (server-only).'''
    llm = _section('llm')
    use_llm = llm.get('use_llm')
    if use_llm is None:
        use_llm = env_bool('MARKER_USE_LLM', False)

    defaults = {
        'use_llm': bool(use_llm),
        'llm_service': (
            llm.get('llm_service')
            or os.getenv(
                'MARKER_LLM_SERVICE',
                'marker.services.openai.OpenAIService')),
        'openai_base_url': (
            llm.get('openai_base_url')
            or os.getenv('MARKER_OPENAI_BASE_URL', 'http://127.0.0.1:8083/v1')),
        'openai_model': (
            llm.get('openai_model')
            or os.getenv('MARKER_OPENAI_MODEL', 'Qwen3VL-8B-Instruct')),
        'openai_api_key': (
            llm.get('openai_api_key')
            or os.getenv('MARKER_OPENAI_API_KEY', '')),
        'openai_image_format': (
            llm.get('openai_image_format')
            or os.getenv('MARKER_OPENAI_IMAGE_FORMAT', 'png'))}

    timeout_s = llm.get('timeout')
    if timeout_s is None:
        timeout_s = env_int('MARKER_LLM_TIMEOUT', None)
    if timeout_s is not None:
        defaults['timeout'] = int(timeout_s)
    return defaults


def chunking_defaults_from_env():
    ch = _section('chunking')

    def _bool(key, env_name, default):
        if key in ch and ch[key] is not None:
            return bool(ch[key])
        return env_bool(env_name, default)

    def _int(key, env_name, default):
        if key in ch and ch[key] is not None:
            return int(ch[key])
        val = env_int(env_name, None)
        return default if val is None else val

    def _str(key, env_name, default):
        if key in ch and ch[key] is not None:
            return str(ch[key])
        return os.getenv(env_name, default)

    return {
        'chunking': _str('chunking', 'MARKER_CHUNKING', 'auto'),
        'chunk_threshold': _int('chunk_threshold', 'MARKER_CHUNK_THRESHOLD', 80),
        'chunk_pages': _int('chunk_pages', 'MARKER_CHUNK_PAGES', 50),
        'chunk_overlap': _int('chunk_overlap', 'MARKER_CHUNK_OVERLAP', 2),
        'table_aware_cuts': _bool(
            'table_aware_cuts', 'MARKER_TABLE_AWARE_CUTS', True),
        'table_prescan': _bool('table_prescan', 'MARKER_TABLE_PRESCAN', True),
        'table_repair': _bool('table_repair', 'MARKER_TABLE_REPAIR', True),
        'table_llm_fallback': _bool(
            'table_llm_fallback', 'MARKER_TABLE_LLM_FALLBACK', True),
        'seam_polish': _bool('seam_polish', 'MARKER_SEAM_POLISH', True),
        'seam_chars': _int('seam_chars', 'MARKER_SEAM_CHARS', 600)}


def api_key():
    '''Bearer token required by the HTTP API when non-empty.

    MARKER_SERVER_API_KEY overrides auth.api_key when set.
    Empty / missing disables API authentication (not recommended).
    '''
    env = os.getenv('MARKER_SERVER_API_KEY')
    if env is not None and str(env).strip() != '':
        return str(env).strip()
    key = _section('auth').get('api_key')
    return str(key).strip() if key else ''


def upload_dir():
    return runtime_settings()['upload_dir']


# Tesseract accessors for later units
def tesseract_binary(config):
    return _apply_tesseract_defaults(config).get('binary')


def tesseract_pdftoppm_binary(config):
    return _apply_tesseract_defaults(config).get('pdftoppm_binary')


def tesseract_tessdata_dir(config):
    return _apply_tesseract_defaults(config).get('tessdata_dir')


def tesseract_default_langs(config):
    return _apply_tesseract_defaults(config).get('default_langs')


def tesseract_max_langs(config):
    return _apply_tesseract_defaults(config).get('max_langs')


def tesseract_default_dpi(config):
    return _apply_tesseract_defaults(config).get('default_dpi')


def tesseract_max_dpi(config):
    return _apply_tesseract_defaults(config).get('max_dpi')


def tesseract_timeout_seconds(config):
    return _apply_tesseract_defaults(config).get('timeout_seconds')
