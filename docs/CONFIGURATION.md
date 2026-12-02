# marker-server configuration

Everything is driven by a single JSON document — `config.json` — under the
install prefix (or a checkout). Clients never see LLM credentials or Surya
backend paths; those live only here. Behaviour these knobs produce:
[`PIPELINE.md`](PIPELINE.md). Packaged paths and systemd:
[`DEPLOYMENT.md`](DEPLOYMENT.md).

If this file and the README disagree, the README wins; if either and the code
disagree, the code wins.

## Config resolution

Path resolution order (`server/config.py`):

1. `MARKER_SERVER_CONFIG`
2. `MARKER_CONFIG_FILE`
3. `<prefix>/config.json` (directory that contains `server/`)
4. `<prefix>/server/config.json`
5. `/opt/marker-server/current/config.json`

`config.example.json` is the authoritative template. Restart the service after
edits. Packaged installs keep `config.json` as `root:marker` mode `640`.

A first install seeds `config.json` from the template, sets `marker.home`
from `MARKER_HOME`, fills `auth.api_key` (generated, or
`MARKER_SERVER_API_KEY`), and can seed LLM / `LLAMA_CPP_BINARY` from env.
An upgrade copies the previous `current/config.json` instead, and fills
`auth.api_key` only when it is missing or empty.

`MARKER_SERVER_API_KEY` overrides `auth.api_key` when set to a non-empty
value. Empty / missing `auth.api_key` disables API authentication (not
recommended).

## Top level

| Key | Meaning |
|-----|---------|
| `engines` | Which conversion engines this install serves (back-compat: absent = `marker` only) |
| `marker` | Vanilla Marker prefix + optional Python override |
| `tesseract` | Fast-path OCR engine (distro Tesseract) |
| `auth` | Bearer API key |
| `runtime` | Bind, GPU, uploads, TTL, stall, path allowlist |
| `surya` | OCR inference backend (vLLM / llamacpp) |
| `llm` | Server-only vision LLM defaults |
| `chunking` | Long-PDF page-window defaults |

## `engines`

| Key | Default | Meaning |
|-----|---------|---------|
| `marker` | `true` | Serve the Marker/Surya engine. Requires `marker.home` when enabled. |
| `tesseract` | `false` | Serve the Tesseract fast path. Enabling it never requires Marker; a tesseract-only install is fully supported. |

Config load performs **no binary probing** — enabling an engine only declares
intent; paths are validated for shape (absolute), not existence. If the
`engines` key is absent entirely, the legacy 0.2.x default applies
(`marker: true`, `tesseract: false`). Both `false` is rejected at load: there
would be nothing to serve.

## `marker`

| Key | Meaning |
|-----|---------|
| `home` | Absolute vanilla Marker prefix. Required in this file when `engines.marker` is true. `MARKER_HOME` is only a fallback for the runtime lookup when the file omits `home`; it does not satisfy that check. Ignored when the Marker engine is off. |
| `python` | Optional interpreter override; default `home/venv/bin/python` (or `MARKER_PYTHON`) |

## `tesseract`

All keys optional; defaults shown. Mirrors `marker`: admin opts in, and may
point at a non-distro install.

| Key | Default | Meaning |
|-----|---------|---------|
| `binary` | `/usr/bin/tesseract` | Absolute path to the Tesseract executable |
| `pdftoppm_binary` | `/usr/bin/pdftoppm` | Absolute path used to rasterize PDFs (poppler-utils). Page count uses `pdfinfo` in the same directory |
| `tessdata_dir` | `null` | `null` omits `--tessdata-dir` and the binary uses its compiled default. An absolute path overrides that |
| `default_langs` | `"eng"` | Used when a request omits `langs` (`'+'`-separated) |
| `max_langs` | `5` | Upper bound on languages per request (also enforced in the UI picker) |
| `default_dpi` | `300` | PDF rasterization DPI when a request omits `dpi` |
| `max_dpi` | `600` | Upper bound on request `dpi` (floor 72) |
| `timeout_seconds` | `600` | Per-page limit for both `pdftoppm` and Tesseract. Cancel and stall also kill that worker’s process group, so a running rasterize or OCR stops with the job |

The engine itself is stdlib-only (`server/tesseract.py`) — it runs on CPU,
needs no GPU, and never touches Marker/Surya. Tesseract jobs run in their
own queue, in parallel with Marker jobs.

## `auth`

| Key | Meaning |
|-----|---------|
| `api_key` | When non-empty, API routes (except `/`, UI assets, `/api/docs`, `/api/redoc`, `/api/openapi.json`) require `Authorization: Bearer <api_key>`. Install generates a key on first install **and** on upgrade if missing/empty. The browser UI asks for this key (session by default; optional “Remember on this computer” uses `localStorage`). |

`auth.ui_password` from earlier builds is ignored and unused.

## `runtime`

| Key | Default | Meaning |
|-----|---------|---------|
| `cuda_visible_devices` | `"0"` | One GPU index or UUID for Marker **and** Surya’s vLLM docker (`VLLM_GPUS`). Prefer a UUID (`nvidia-smi -L`) so the card stays fixed when device order changes. Use a single device — comma-separated lists are not reliable with Surya’s docker `--gpus` flag. |
| `torch_device` | `"cuda"` | Usually `cuda` |
| `host` / `port` | `127.0.0.1` / `8001` | Bind address (UI and API share this port) |
| `upload_dir` | `<prefix>/uploads` | Temp uploads |
| `max_upload_bytes` | `536870912` | Reject larger uploads; also enforce at the reverse proxy |
| `job_ttl_seconds` | `3600` | Drop finished jobs (including results) after this many seconds; `DELETE` releases early. Effective floor in code: **60** seconds. |
| `progress_stall_seconds` | `7200` | Fail a job if no progress update arrives for this long, then kill that engine’s worker and continue its queue. A Marker stall also **stops Surya’s OCR server**. A Tesseract stall signals the worker process group (`pdftoppm` and `tesseract` die with the job) and does not touch Surya. A long job is fine if progress keeps moving. `0` disables. Single-pass Marker jobs only update at start/end of each pass, so this is effectively a per-pass limit — raise it for huge one-shot HTML converts. Tesseract updates once per page. |
| `worker_ready_seconds` | `1800` | How long to wait for the worker to report ready. Marker spends this loading models; jobs submitted during load stay queued. The Tesseract worker reports ready immediately. |
| `allowed_input_dirs` | `[]` | Allowlist for `POST /api/v1/jobs/path`. `[]` disables path convert; `null` allows any path the service user can read. |

## `surya`

| Key | Meaning |
|-----|---------|
| `inference_backend` | `null`/omit = Surya auto (vLLM on NVIDIA). Or `vllm` / `llamacpp` (prefer `llamacpp` on Turing / older cards that reject bf16). |
| `llama_cpp_binary` | Path to CUDA `llama-server` when using `llamacpp` (e.g. `/opt/llama.cpp/current/bin/llama-server`). Also `LLAMA_CPP_BINARY`. |
| `gguf_model` / `gguf_mmproj` | Optional; default under `marker.home/surya-ocr-2/` if files exist. |
| `inference_parallel` | Concurrent OCR slots (keep low on small GPUs); default `2`. |
| `inference_ctx_size` | Optional integer total KV ctx for llama-server (default Surya scales with parallel). |
| `inference_keep_alive` | Keep spawned OCR server between jobs (default `true`). |
| `guided_layout` | Surya guided layout flag (default `false`). |
| `llama_cpp_extra_args` | Extra args for llama-server when used. |
| `vllm_gpus` | Override for Surya’s docker `--gpus device=…` (defaults to `runtime.cuda_visible_devices`). Surya’s own default is `"0"`, which ignores CUDA remapping — set a UUID when the OCR GPU is not host index 0. |
| `vllm_gpu_type` | Optional; Surya batch sizing hint. Known values: `t4`, `l4`, `a10`, `3090`, `4090`, `5090`, `l40s`, `a100`, `a100-40`, `a100-80`, `h100`, `h200`, `b200`, `b300`. |
| `vllm_gpu_memory_utilization` | Optional float for vLLM (e.g. `0.7` on smaller cards). |

## `llm` (server-only; never accept these from clients)

| Key | Default / notes |
|-----|-----------------|
| `use_llm` | `false` — default for hybrid vision refinement |
| `openai_base_url` | OpenAI-compatible `/v1` base |
| `openai_model` | Model id |
| `openai_api_key` | Bearer token |
| `openai_image_format` | `"png"` — image encoding sent to the vision endpoint |
| `timeout` | Per-call timeout (seconds); example `300` |
| `llm_service` | Marker service class path (default `marker.services.openai.OpenAIService`) |

Clients may still send per-request `use_llm` / `llm_scope`. They cannot set the
endpoint or key.

## `chunking`

| Key | Default | Meaning |
|-----|---------|---------|
| `chunking` | `auto` | `auto` / `on` / `off` |
| `chunk_threshold` | `80` | In `auto`, chunk when page count ≥ this |
| `chunk_pages` | `50` | Target pages per Marker window |
| `chunk_overlap` | `2` | Overlap; **later chunk owns** overlap pages |
| `table_aware_cuts` | `true` | Shift cuts out of table runs |
| `table_prescan` | `true` | PDF text prescan to locate tables for cut shifting |
| `table_repair` | `true` | Post-join table fixes |
| `table_llm_fallback` | `true` | LLM fallback during table repair when enabled |
| `seam_polish` | `true` | LLM-polish prose seams (needs LLM) |
| `seam_chars` | `600` | Characters of context around each seam for polish |

See [`PIPELINE.md`](PIPELINE.md) for when chunking actually runs. Delivery
profiles (`clean`, `paginated`, `rag`, `layout`, `html`, `dual`) are request
fields, not config keys — see [`API.md`](API.md).

## `config.example.json`

The authoritative template is
[`../config.example.json`](../config.example.json) (same keys and defaults as
the tables above). Copy it to `config.json` (or rely on the packaged install)
and set `marker.home` + a non-empty `auth.api_key` before exposing the API.

## Tuning knobs

| Knob | Default | Raise when | Lower when |
|------|---------|------------|------------|
| `runtime.progress_stall_seconds` | `7200` | Huge single-pass / HTML converts with sparse progress | Want stuck jobs failed sooner |
| `runtime.worker_ready_seconds` | `1800` | Cold starts that load large models slowly | Fail faster if the worker never becomes ready |
| `runtime.job_ttl_seconds` | `3600` | Clients need longer to fetch results | Memory pressure / privacy |
| `runtime.max_upload_bytes` | `512 MiB` | Large PDFs (also raise proxy `LimitRequestBody`) | Untrusted clients |
| `chunking.chunk_threshold` | `80` | Prefer single-pass on medium PDFs | Want earlier chunking / visible progress |
| `chunking.chunk_pages` | `50` | Fewer Marker windows on long books | Smaller GPUs / tighter progress steps |
| `surya.inference_parallel` | `2` | Larger GPUs with headroom | Small GPUs / VRAM pressure |
| `llm.timeout` | `300` | Slow vision endpoint | Fail LLM calls faster |
