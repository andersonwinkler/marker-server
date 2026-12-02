#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''
Conversion subprocess: loads Marker models once and runs jobs until killed.

The parent JobManager can terminate this process on stall/cancel, then spawn a
fresh worker so the FIFO queue is not blocked by a hung Marker call.
'''

import os
import sys
import time
import traceback
import tempfile


def _test_worker_main(cmd_queue, event_queue, config_path: str, server_dir: str, engine: str):
    '''Importable dummy worker for stall/cancel tests (no Marker).'''
    import json
    import subprocess
    import sys
    from pathlib import Path

    try:
        delay = float(os.environ.get('MARKER_TEST_WORKER_READY_DELAY') or 0)
    except ValueError:
        delay = 0.0
    if delay > 0:
        time.sleep(delay)
    event_queue.put(('ready', None, {'engine': engine}))
    while True:
        msg = cmd_queue.get()
        if msg is None or msg[0] == 'shutdown':
            break
        if msg[0] != 'run':
            continue
        _, job_id, filepath, options = msg
        mode = (options or {}).get('_test_mode', 'ok')
        stage = 'chunk'
        if (options or {}).get('_test_helper'):
            # Detached helper + Surya-like sentinel (cmdline matches llama-server).
            helper = subprocess.Popen(
                [
                    sys.executable, '-c',
                    'import time; time.sleep(300)  # llama-server surrogate'],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            cache = Path(
                os.environ.get('MARKER_SURYA_CACHE_DIR')
                or os.path.expanduser('~/.cache/datalab/surya'))
            cache.mkdir(parents=True, exist_ok=True)
            (cache / 'vllm_server.json').write_text(json.dumps({
                'port': 9,
                'pid': helper.pid,
                'backend': 'vllm',
                'cleanup_id': str(helper.pid),
                'cleanup_kind': 'process'}))
            stage = f'chunk+helper:{helper.pid}'
        event_queue.put((
            'progress', job_id,
            {'done': 0, 'total': 3, 'stage': stage}))
        if mode == 'hang':
            time.sleep(60)
            event_queue.put(('done', job_id, {'ok': True}))
            continue
        time.sleep(0.05)
        event_queue.put((
            'progress', job_id,
            {'done': 3, 'total': 3, 'stage': 'done'}))
        event_queue.put((
            'done', job_id,
            {'ok': True, 'n': (options or {}).get('n')}))


def _run_tesseract_job(job_id, filepath, options, event_queue, config):
    '''Run a single tesseract OCR job.'''
    import tesseract as tess

    profile = options.get('profile') or 'clean'

    if profile not in ('clean', 'paginated'):
        event_queue.put((
            'error', job_id,
            f"tesseract engine supports profiles clean|paginated (got {profile})"))
        return

    # Get tesseract config
    langs_raw = options.get('langs')
    if langs_raw is None:
        langs = config.get('tesseract', {}).get('default_langs', 'eng')
    else:
        langs = langs_raw
    if isinstance(langs, str):
        langs = langs.split('+')

    oem = options.get('oem', 1)
    psm = options.get('psm', 3)
    dpi = options.get('dpi', config.get('tesseract', {}).get('default_dpi', 300))
    timeout = options.get('timeout_seconds', config.get('tesseract', {}).get('timeout_seconds', 600))

    # Get binary paths
    tesseract_binary = config.get('tesseract', {}).get('binary', '/usr/bin/tesseract')
    pdftoppm_binary = config.get('tesseract', {}).get('pdftoppm_binary', '/usr/bin/pdftoppm')
    tessdata_dir = config.get('tesseract', {}).get('tessdata_dir')

    # Get langs as list
    if not isinstance(langs, list):
        langs = langs.split('+')
    if not langs:
        langs = config.get('tesseract', {}).get('default_langs', 'eng').split('+')

    # Run OCR
    base_dir = None
    try:
        base_dir = tempfile.mkdtemp(prefix=tess.SCRATCH_PREFIX)
        def progress_cb(update):
            event_queue.put(('progress', job_id, dict(update or {})))

        result = tess.run_ocr(
            filepath=filepath,
            tesseract_binary=tesseract_binary,
            pdftoppm_binary=pdftoppm_binary,
            langs=langs,
            oem=oem,
            psm=psm,
            dpi=dpi,
            timeout_seconds=timeout,
            scratch_dir=base_dir,
            tessdata_dir=tessdata_dir,
            progress_cb=progress_cb,
        )

        # Combine pages
        pages = result['pages']
        if profile == 'paginated':
            text = '\n\n---\n\n'.join(pages)
        else:
            text = '\n\n'.join(pages)

        response = {
            'success': True,
            'profile': profile,
            'format': 'markdown',
            'output': text,
            'markdown': text,
            'html': None,
            'blocks': None,
            'images': {},
            'metadata': None,
            'document': {
                'filename': options.get('filename'),
                'page_count': result['n_pages']
            },
            'tesseract_version': result['tesseract_version']
        }

        event_queue.put(('done', job_id, response))
    except Exception as exc:
        event_queue.put((
            'error', job_id,
            str(exc)))
    finally:
        if base_dir:
            import shutil
            try:
                shutil.rmtree(base_dir, ignore_errors=True)
            except Exception:
                pass


def worker_main(cmd_queue, event_queue, config_path: str, server_dir: str, engine='marker'):
    '''
    Entry point for the spawn'ed conversion process.

    Protocol (cmd_queue ← parent):
      ('run', job_id, filepath, options)
      ('shutdown',)

    Protocol (event_queue → parent):
      ('ready', None, None)
      ('progress', job_id, update_dict)
      ('done', job_id, result_dict)
      ('error', job_id, error_str)
    '''
    if os.environ.get('MARKER_TEST_WORKER') == '1':
        return _test_worker_main(
            cmd_queue, event_queue, config_path, server_dir, engine)

    if engine == 'marker':
        # Existing Marker worker behavior.
        if server_dir and server_dir not in sys.path:
            sys.path.insert(0, server_dir)
        if config_path:
            os.environ['MARKER_SERVER_CONFIG'] = config_path

        from config import apply_runtime_env
        apply_runtime_env()

        from marker.models import create_model_dict, shutdown_models
        from pipeline import convert_document

        models = create_model_dict()
        event_queue.put(('ready', None, None))
        try:
            while True:
                msg = cmd_queue.get()
                if msg is None:
                    break
                cmd = msg[0]
                if cmd == 'shutdown':
                    break
                if cmd != 'run':
                    continue
                _, job_id, filepath, options = msg

                def progress_cb(update, _jid=job_id):
                    event_queue.put(('progress', _jid, dict(update or {})))

                try:
                    result = convert_document(
                        filepath, options, models, progress_cb=progress_cb)
                    event_queue.put(('done', job_id, result))
                except Exception as exc:
                    event_queue.put((
                        'error', job_id,
                        f'{exc}\n{traceback.format_exc()}'))
        finally:
            try:
                shutdown_models(models)
            except Exception:
                pass
    elif engine == 'tesseract':
        if server_dir and server_dir not in sys.path:
            sys.path.insert(0, server_dir)
        if config_path:
            os.environ['MARKER_SERVER_CONFIG'] = config_path

        # Own session so a stall or cancel can signal the whole group
        # (this process plus pdftoppm and tesseract). Hide GPUs; do not
        # cap CPU threads — Tesseract's OpenMP parallelism is the fast path.
        try:
            os.setsid()
        except OSError:
            pass
        os.environ['CUDA_VISIBLE_DEVICES'] = ''

        import tesseract as tess
        tess.sweep_scratch()

        from config import load_config

        config = load_config()

        event_queue.put(('ready', None, None))

        while True:
            msg = cmd_queue.get()
            if msg is None:
                break
            cmd = msg[0]
            if cmd == 'shutdown':
                break
            if cmd != 'run':
                continue
            _, job_id, filepath, options = msg

            _run_tesseract_job(job_id, filepath, options, event_queue, config)
    else:
        raise ValueError(f'unknown engine: {engine}')
