#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pure-subprocess OCR engine using tesseract and pdftoppm binaries.

This module provides a minimal tesseract interface with:
- list_languages(tesseract_binary, tessdata_dir=None)
- tesseract_version(tesseract_binary)
- psm_value(psm) -> int (0..13)
- _build_tesseract_command(...) -> list[str]
- run_ocr(filepath, ...) -> dict
"""

import os
import shutil
import subprocess
import tempfile
from subprocess import PIPE
from typing import Callable, List, Optional, Union


class TesseractError(Exception):
    """Base error for tesseract operations."""


class TesseractTimeoutError(TesseractError):
    """Raised when OCR execution times out."""
    pass


# PSM values mapping
_PSM_SYMBOLIC = {
    'osd_only': 0,
    'auto_osd': 1,
    'auto_only': 2,
    'auto': 3,
    'single_column': 4,
    'single_block_vert_text': 5,
    'single_block': 6,
    'single_line': 7,
    'single_word': 8,
    'circle_word': 9,
    'single_char': 10,
    'sparse_text': 11,
    'sparse_text_osd': 12,
    'raw_line': 13,
}


# Traineddata files that are not OCR languages. Offering them in the picker
# makes a job fail (osd needs PSM 0; equ is equation detection).
_NON_TEXT_LANGS = {'osd', 'equ'}

# tempfile prefix for rasterized pages. sweep_scratch() removes leftovers
# after a worker is killed mid-job.
SCRATCH_PREFIX = 'marker-server-tess-'


def _langs_after_header(text: str) -> List[str]:
    '''Language codes that follow a `--list-langs` header line.'''
    langs = []
    saw_header = False
    for raw in (text or '').splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.lower().startswith('list of available languages'):
            saw_header = True
            continue
        if saw_header:
            langs.append(line)
    return langs


def list_languages(tesseract_binary: str, tessdata_dir: Optional[str] = None) -> List[str]:
    """List available tesseract languages.

    Args:
        tesseract_binary: Path to tesseract executable.
        tessdata_dir: Optional tessdata directory path.

    Returns:
        List of language codes (e.g., ['eng', 'deu']). `osd` and `equ`
        are omitted; they are not text-recognition languages.
    """
    cmd = [tesseract_binary, '--list-langs']
    if tessdata_dir:
        cmd.extend(['--tessdata-dir', tessdata_dir])

    proc = subprocess.run(cmd, stdout=PIPE, stderr=PIPE, text=True, check=True)
    langs = _langs_after_header(proc.stdout)
    if not langs:
        langs = _langs_after_header(proc.stderr)
    return [lang for lang in langs if lang not in _NON_TEXT_LANGS]


def tesseract_version(tesseract_binary: str) -> str:
    """Get tesseract version.

    Args:
        tesseract_binary: Path to tesseract executable.

    Returns:
        Version string in X.Y.Z format (e.g., '5.5.0').
    """
    proc = subprocess.run(
        [tesseract_binary, '--version'], stdout=PIPE, stderr=PIPE, text=True, check=True)
    text = (proc.stdout or '').strip() or (proc.stderr or '').strip()
    if not text:
        raise TesseractError('tesseract --version produced no output')
    # First line: e.g., 'tesseract 5.5.0'
    first_line = text.splitlines()[0]
    parts = first_line.split()
    if len(parts) < 2:
        raise TesseractError(f'Invalid version output: {first_line}')
    return parts[1]


def psm_value(psm: Union[str, int]) -> int:
    """Convert PSM value to integer.

    Args:
        psm: Either int (0..13) or symbolic name.

    Returns:
        Numeric PSM value.

    Raises:
        TesseractError: If psm is out of range or unknown.
    """
    if isinstance(psm, bool):
        raise TesseractError(f'PSM must be an int or symbolic name, not bool: {psm}')
    if isinstance(psm, int):
        if 0 <= psm <= 13:
            return psm
        raise TesseractError(f'PSM value out of range: {psm}')

    # Symbolic mapping
    if psm in _PSM_SYMBOLIC:
        return _PSM_SYMBOLIC[psm]

    raise TesseractError(f'Unknown PSM value: {psm}')


def _build_tesseract_command(
    tesseract_binary: str,
    image_path: str,
    langs: List[str],
    oem: int,
    psm: Union[str, int],
    tessdata_dir: Optional[str] = None,
) -> List[str]:
    """Build tesseract command line.

    Args:
        tesseract_binary: Path to tesseract executable.
        image_path: Path to input image file.
        langs: List of language codes.
        oem: OCR Engine Mode (0..2).
        psm: Page Segmentation Mode.
        tessdata_dir: Optional tessdata directory.

    Returns:
        Command as list of argv strings.
    """
    # Validate inputs
    if not langs:
        raise TesseractError('langs must be non-empty')

    if isinstance(oem, bool) or oem not in (0, 1, 2):
        raise TesseractError(f'oem must be 0, 1, or 2 (got {oem})')

    int_psm = psm_value(psm)

    # Build command
    cmd = [tesseract_binary, image_path, 'stdout']

    # Add tessdata-dir if provided
    if tessdata_dir:
        cmd.insert(1, '--tessdata-dir')
        cmd.insert(2, tessdata_dir)

    # Add language(s)
    cmd.extend(['-l', '+'.join(langs)])

    # Add OEM
    cmd.extend(['--oem', str(oem)])

    # Add PSM
    cmd.extend(['--psm', str(int_psm)])

    return cmd


def sweep_scratch() -> None:
    '''Delete scratch dirs left behind when a worker is killed mid-job.'''
    root = tempfile.gettempdir()
    try:
        names = os.listdir(root)
    except OSError:
        return
    for name in names:
        if not name.startswith(SCRATCH_PREFIX):
            continue
        path = os.path.join(root, name)
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)


def _pdfinfo_binary(pdftoppm_binary: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(pdftoppm_binary)), 'pdfinfo')


def _pdf_page_count(pdfinfo_binary: str, filepath: str) -> int:
    if not os.path.isfile(pdfinfo_binary):
        raise TesseractError(
            f'pdfinfo not found next to pdftoppm ({pdfinfo_binary})')
    proc = subprocess.run(
        [pdfinfo_binary, filepath], stdout=PIPE, stderr=PIPE, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or '').strip()
        raise TesseractError(f'pdfinfo failed: {detail}')
    for line in (proc.stdout or '').splitlines():
        if line.startswith('Pages:'):
            try:
                count = int(line.split(':', 1)[1].strip())
            except ValueError as exc:
                raise TesseractError(
                    f'pdfinfo page count unreadable: {line}') from exc
            if count < 1:
                raise TesseractError(f'pdfinfo reported no pages ({count})')
            return count
    raise TesseractError('pdfinfo did not report a page count')


def _rasterize_page(
    pdftoppm_binary: str,
    filepath: str,
    page: int,
    dpi: int,
    scratch_dir: str,
    timeout_seconds: int) -> str:
    '''Rasterize one PDF page. The PNG stays in the worker process group.'''
    prefix = f'page-{page}-'
    output_base = os.path.join(scratch_dir, f'page-{page}')
    try:
        subprocess.run(
            [pdftoppm_binary, '-f', str(page), '-l', str(page),
             '-r', str(dpi), '-png', filepath, output_base],
            check=True, capture_output=True, timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        raise TesseractTimeoutError(
            f'pdftoppm timed out on page {page} after {timeout_seconds}s') from exc
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or b'').decode('utf-8', 'replace').strip()
        raise TesseractError(f'pdftoppm failed on page {page}: {err}') from exc
    matches = sorted(
        os.path.join(scratch_dir, name)
        for name in os.listdir(scratch_dir)
        if name.startswith(prefix) and name.endswith('.png'))
    if not matches:
        raise TesseractError(f'pdftoppm produced no image for page {page}')
    return matches[0]


def _kill_and_wait(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _ocr_image(
    image_path: str,
    tesseract_binary: str,
    langs: List[str],
    oem: int,
    psm: int,
    tessdata_dir: Optional[str],
    timeout_seconds: int,
    label: str) -> str:
    '''OCR one image. The child stays in the worker process group so a
    stall or cancel of that worker reaps it.'''
    if not os.path.isfile(image_path):
        raise TesseractError(f'Image file not found: {image_path}')
    cmd = _build_tesseract_command(
        tesseract_binary, image_path, langs, oem, psm, tessdata_dir)
    proc = subprocess.Popen(cmd, stdout=PIPE, stderr=PIPE, text=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _kill_and_wait(proc)
        raise TesseractTimeoutError(
            f'Timeout on {label} after {timeout_seconds}s')
    if proc.returncode != 0:
        raise TesseractError(f'Tesseract failed: {stderr}')
    return (stdout or '').strip()


def run_ocr(
    filepath: str,
    *,
    tesseract_binary: str,
    pdftoppm_binary: str,
    langs: List[str],
    oem: int,
    psm: Union[str, int],
    dpi: int,
    timeout_seconds: int,
    scratch_dir: str,
    tessdata_dir: Optional[str] = None,
    progress_cb: Optional[Callable] = None,
) -> dict:
    """Run OCR on an image or PDF.

    Args:
        filepath: Path to input file.
        tesseract_binary: Path to tesseract executable.
        pdftoppm_binary: Path to pdftoppm executable.
        langs: List of language codes (must be non-empty).
        oem: OCR Engine Mode (0..2).
        psm: Page Segmentation Mode.
        dpi: Dots per inch for PDF rasterization.
        timeout_seconds: Timeout per page.
        scratch_dir: Temporary directory for rasterized images.
        tessdata_dir: Optional tessdata directory.
        progress_cb: Optional callback receiving progress dicts.

    Returns:
        Dict with keys:
            - text: Combined text from all pages
            - pages: List of per-page text
            - n_pages: Number of pages processed
            - tesseract_version: Version string
    """
    # Validate inputs
    if not langs:
        raise TesseractError('langs must be non-empty')

    if isinstance(oem, bool) or oem not in (0, 1, 2):
        raise TesseractError(f'oem must be 0, 1, or 2 (got {oem})')

    int_psm = psm_value(psm)

    if dpi <= 0:
        raise TesseractError(f'dpi must be positive (got {dpi})')

    _, ext = os.path.splitext(filepath)
    ext = ext.lower()
    image_extensions = {'.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp', '.gif', '.webp'}

    pages_text = []
    if ext == '.pdf':
        # One page at a time so each pdftoppm/tesseract call shares
        # timeout_seconds and progress moves on long documents.
        pages = _pdf_page_count(_pdfinfo_binary(pdftoppm_binary), filepath)
        if progress_cb:
            progress_cb({'done': 0, 'total': pages, 'stage': 'rasterize'})
        for page in range(1, pages + 1):
            image_path = _rasterize_page(
                pdftoppm_binary, filepath, page, dpi, scratch_dir, timeout_seconds)
            try:
                pages_text.append(_ocr_image(
                    image_path, tesseract_binary, langs, oem, int_psm,
                    tessdata_dir, timeout_seconds, f'page {page}'))
            finally:
                try:
                    os.remove(image_path)
                except OSError:
                    pass
            if progress_cb:
                progress_cb({'done': page, 'total': pages, 'stage': 'ocr'})
    elif not ext or ext in image_extensions:
        pages = 1
        if progress_cb:
            progress_cb({'done': 0, 'total': 1, 'stage': 'ocr'})
        pages_text.append(_ocr_image(
            filepath, tesseract_binary, langs, oem, int_psm,
            tessdata_dir, timeout_seconds, 'image'))
        if progress_cb:
            progress_cb({'done': 1, 'total': 1, 'stage': 'ocr'})
    else:
        raise TesseractError(f'unsupported input extension: {ext}')

    if progress_cb:
        progress_cb({'done': pages, 'total': pages, 'stage': 'done'})

    return {
        'text': '\n\n---\n\n'.join(pages_text),
        'pages': pages_text,
        'n_pages': pages,
        'tesseract_version': tesseract_version(tesseract_binary),
    }
