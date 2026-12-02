# marker-server HTTP API

Base URL (default): `http://127.0.0.1:8001` — `runtime.host` / `runtime.port`
(see [`CONFIGURATION.md`](CONFIGURATION.md)).

Interactive OpenAPI: `GET /api/docs` · ReDoc: `GET /api/redoc` · Schema:
`GET /api/openapi.json`.

All conversion work is **asynchronous**: submit a job, poll progress, fetch
the result. Each engine has its own FIFO queue: one Marker job and one
Tesseract job can run at the same time, and jobs on the same engine never
overlap. Vision LLM URL/key/model are
**server-only** (`config.json`); clients never send them. Pipeline semantics:
[`PIPELINE.md`](PIPELINE.md). Deployment: [`DEPLOYMENT.md`](DEPLOYMENT.md).

If this file and the README disagree, the README wins; if either and the code
disagree, the code wins.

## Overview

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/` | Bundled web UI |
| `GET` | `/api/docs`, `/api/redoc`, `/api/openapi.json` | Swagger / ReDoc / schema |
| `GET` | `/api/v1/version` | Versions + `marker.home` (no LLM secrets) |
| `POST` | `/api/v1/jobs` | Upload a file → start job |
| `POST` | `/api/v1/jobs/path` | Convert a **server-local** path → start job |
| `GET` | `/api/v1/jobs/{job_id}` | Job status + progress |
| `GET` | `/api/v1/jobs/{job_id}/result` | Final payload |
| `DELETE` | `/api/v1/jobs/{job_id}` | Cancel or release a job |

Typical client flow:

```text
POST /api/v1/jobs
        ↓
   { job_id, status, progress }
        ↓
GET /api/v1/jobs/{job_id}   (repeat until status is done|failed|cancelled)
        ↓
GET /api/v1/jobs/{job_id}/result
```

## Authentication

When `auth.api_key` is set in `config.json` (or `MARKER_SERVER_API_KEY` is
set), protect every route except `/`, `/index.html`, `/style.css`, `/app.js`,
`/api/docs`, `/api/redoc`, and `/api/openapi.json`:

```http
Authorization: Bearer <auth.api_key>
```

Missing or wrong key → `401` with `WWW-Authenticate: Bearer` and
`{"detail":"Invalid or missing API key"}`. In Swagger UI, use **Authorize**.
Empty / missing key disables API authentication (not recommended).

The browser UI on the same origin (`:8001`) is a thin client for this API: the
page is public, asks for `auth.api_key` when the API requires it, stores it in
`sessionStorage` by default (optional “Remember on this computer” →
`localStorage`), and sends `Authorization: Bearer <key>` on API calls. HTML
result previews use `<iframe sandbox>` so document scripts cannot steal the
key. Off localhost, terminate TLS in front of the port
([`DEPLOYMENT.md`](DEPLOYMENT.md)).

## Error responses

There is **no** single app-wide `{code, message, detail}` envelope. Most
errors use FastAPI’s default shape:

```json
{"detail": "…"}
```

| Situation | HTTP | Body shape |
|-----------|------|------------|
| Missing / wrong Bearer | `401` | `{"detail":"Invalid or missing API key"}` (+ `WWW-Authenticate: Bearer`) |
| Bad request / unknown job / allowlist | `400` / `403` / `404` | `{"detail":"<string>"}` |
| Upload over `max_upload_bytes` or bad `Content-Length` | `413` / `400` | `{"detail":"<string>"}` |
| FastAPI request validation | `422` | `{"detail":[…]}` (standard FastAPI) |
| `/result` while still running | `409` | `{"detail":{"message":"Job not finished", …job fields}}` |
| `/result` after TTL / release | `410` | `{"detail":{"message":"Result expired", …job fields}}` |
| `/result` after cancel | `409` | `{"detail":"Job was cancelled"}` |
| `/result` after conversion failure | `500` | **Not** `detail` — `{ "success": false, "error": "…", "job_id", …status fields }` |

Job failures also set the job object’s `error` string (see
[Job object](#job-object)). Common stall / worker strings include
`No progress for {n}s (runtime.progress_stall_seconds)`,
`Timed out waiting for conversion worker ready (…)`, and
`Unknown profile '…'; expected one of […]`.

## Endpoints

### `GET /api/v1/version`

Returns install provenance. **Never** includes `openai_base_url` or
`openai_api_key`.

#### Response `200`

```json
{
  "marker_server_config": "/opt/marker-server/0.3.0/config.json",
  "engines": { "marker": true, "tesseract": false },
  "marker_home": "/opt/marker/2.2.0",
  "marker_python": "/opt/marker/2.2.0/venv/bin/python",
  "marker_home_error": null,
  "marker_version": "2.2.0",
  "surya_version": "0.23.0",
  "cuda_visible_devices": "0",
  "llm_enabled": false,
  "llm_model": null,
  "progress_stall_seconds": 7200,
  "worker_ready_seconds": 1800,
  "job_ttl_seconds": 3600,
  "chunking": {
    "chunking": "auto",
    "chunk_threshold": 80,
    "chunk_pages": 50,
    "chunk_overlap": 2,
    "table_aware_cuts": true,
    "table_prescan": true,
    "table_repair": true,
    "table_llm_fallback": true,
    "seam_polish": true,
    "seam_chars": 600
  }
}
```

| Field | Type | Notes |
|-------|------|-------|
| `engines` | object | Which engines this install serves (`marker`, `tesseract`); from the `engines` config section |
| `marker_home_error` | string\|null | Set if `marker.home` is missing/invalid |
| `marker_version` | string\|null | `null` on tesseract-only installs (Marker not installed) |
| `llm_enabled` | bool | From server config default |
| `llm_model` | string\|null | Model id only when LLM is enabled |
| `progress_stall_seconds` | int | From `runtime` |
| `worker_ready_seconds` | int | From `runtime` |
| `job_ttl_seconds` | int | From `runtime` (effective floor 60s on the job store) |
| `chunking` | object | Server default chunking knobs |

### `GET /api/v1/tesseract/langs`

Lists the languages installed for the configured Tesseract binary
(`tesseract.binary` / `tesseract.tessdata_dir`). The result is cached per
process: newly installed language packs appear after a server restart.
Intended for the upload UI's
language picker.

#### Response `200`

```json
{ "langs": ["afr", "ara", "eng", "deu"], "max_langs": 5 }
```

`langs` omits `osd` and `equ` (orientation and equation data, not text
languages). `max_langs` is `tesseract.max_langs`; the upload UI uses it as
the picker cap.

#### Errors

| Status | When |
|--------|------|
| `404` | The `tesseract` engine is disabled in config |
| `503` | The language probe failed (broken/absent install) |

### `POST /api/v1/jobs`

Multipart form upload. Starts a job and returns immediately with a
[job object](#job-object).

#### Request

`Content-Type: multipart/form-data`

| Field | Type | Required | Default | Description |
|-------|------|----------|---------|-------------|
| `file` | file | **yes** | — | Document to convert (PDF and other Marker-supported types) |
| `engine` | string | no | `marker` if enabled, else `tesseract` | `marker` \| `tesseract` (see [Engine selection](#engine-selection)) |
| `langs` | string | no | `tesseract.default_langs` | Tesseract only. `'+'`- or comma-separated codes, e.g. `eng+deu`; at most `tesseract.max_langs` and each must be installed (see [`GET /api/v1/tesseract/langs`](#get-apiv1tesseractlangs)) |
| `oem` | int | no | `1` | Tesseract only. OCR engine mode: `0` legacy \| `1` LSTM \| `2` legacy+LSTM |
| `psm` | int\|string | no | `3` | Tesseract only. Page segmentation `0`–`13`, or a name: `osd_only` `auto_osd` `auto_only` `auto` `single_column` `single_block_vert_text` `single_block` `single_line` `single_word` `circle_word` `single_char` `sparse_text` `sparse_text_osd` `raw_line` (those names are `0` through `13` in that order). `auto` is `3`; `single_block` is `6` |
| `dpi` | int | no | `tesseract.default_dpi` | Tesseract only. Rasterization DPI, `72`–`tesseract.max_dpi` |
| `profile` | string | no | `clean` | Delivery profile (see [Profiles](#profiles)). Tesseract only accepts `clean` \| `paginated` |
| `page_range` | string | no | all pages | e.g. `0,5-10,20` (0-based). **Disables auto-chunking** for this request. Not supported with `engine=tesseract` |
| `mode` | string | no | Marker default | `balanced` \| `fast` |
| `force_ocr` | bool | no | `false` | Force OCR on every page |
| `paginate_output` | bool | no | from profile | Page separators in markdown |
| `output_format` | string | no | from profile | Usually leave unset; use `profile` |
| `use_llm` | bool | no | server config | Use server-configured vision LLM |
| `llm_scope` | string | no | — | `full` \| `tables_equations` \| `none` |
| `extract_images` | bool | no | Marker default (`true`) | Extract figure crops; set `false` for text-only output (UI: “Text only”) |
| `ocr_inline_math` | bool | no | — | OCR inline math (useful with `fast`) |
| `disable_ocr` | bool | no | — | Skip OCR entirely |
| `highres_image_dpi` | int | no | — | DPI for OCR / equation crops |
| `lowres_image_dpi` | int | no | — | DPI for layout images |
| `chunking` | string | no | config | `auto` \| `on` \| `off` |
| `chunk_threshold` | int | no | config | Auto-chunk when pages ≥ this |
| `chunk_pages` | int | no | config | Pages per window (e.g. `50`) |
| `chunk_overlap` | int | no | config | Overlap pages (e.g. `2`); later window owns overlap |
| `table_aware_cuts` | bool | no | config | Don’t cut mid-table |
| `table_prescan` | bool | no | config | Pre-scan PDF text for tables |
| `table_repair` | bool | no | config | Re-extract / merge split tables |
| `table_llm_fallback` | bool | no | config | LLM merge if re-Marker still split |
| `seam_polish` | bool | no | config | LLM polish at chunk joins (needs LLM) |
| `seam_chars` | int | no | config | Characters of context each side of join |
| `include_markdown` | bool | no | from profile | Force markdown in result |
| `include_html` | bool | no | from profile | Force HTML in result |
| `include_blocks` | bool | no | from profile | Force `blocks[]` in result |
| `block_text_format` | string | no | `html` | `html` \| `plain` for block `text` |
| `image_delivery` | string | no | `inline_base64` | `inline_base64` \| `refs_only` \| `none` |
| `filter_block_types` | string | no | — | CSV of block types to drop, e.g. `PageHeader,PageFooter` |

Boolean form fields accept `true` / `false` / `1` / `0` / `yes` / `no` / `on`
(case-insensitive).

#### Engine selection

Every install serves one or both engines, per the `engines` config section:

- **`marker`** — full-quality Marker/Surya conversion (all options above).
- **`tesseract`** — fast plain-OCR path using the distro Tesseract binary.
  Only these fields apply: `langs`, `oem`, `psm`, `dpi`, and `profile`
  (`clean` | `paginated`, joined with `\n\n---\n\n` for `paginated`).
  Supported file types: PDF, PNG, JPEG, TIFF, BMP, GIF, WebP. Output is the
  engine's plain text (delivered through the same markdown result fields);
  `blocks[]` and HTML are not produced.

Rules:

- `engine` omitted → `marker` when enabled, else `tesseract`. Both engines
  disabled → `503`. Unknown engine or a disabled engine → `400`.
- Tesseract-only fields are validated **at enqueue**: bad `langs` (over cap
  or not installed), `oem`, `psm`, `dpi`, unsupported `profile`/`page_range`,
  or an unsupported file type answer `400` immediately — never a `failed`
  job.
- `engine=marker` **silently ignores** `langs`/`oem`/`psm`/`dpi` (back
  compatible with existing clients).
- The two engines have separate queues: a long Marker job never delays a
  Tesseract job.

#### Not accepted (ignored / stripped)

| Field | Reason |
|-------|--------|
| `openai_base_url` | Server config only |
| `openai_api_key` | Server config only |
| `openai_model` | Server config only |
| `llm_service` | Server config only |

#### Response `200`

Job object. `status` is typically `queued`.

#### Example

```bash
curl -sS \
  -H "Authorization: Bearer $KEY" \
  -F 'file=@paper.pdf' \
  -F 'profile=clean' \
  -F 'mode=balanced' \
  -F 'use_llm=false' \
  -F 'chunking=auto' \
  http://127.0.0.1:8001/api/v1/jobs
```

RAG example:

```bash
curl -sS \
  -H "Authorization: Bearer $KEY" \
  -F 'file=@book.pdf' \
  -F 'profile=rag' \
  -F 'block_text_format=plain' \
  -F 'filter_block_types=PageHeader,PageFooter' \
  -F 'image_delivery=none' \
  http://127.0.0.1:8001/api/v1/jobs
```

Tesseract quick-run example:

```bash
curl -sS \
  -H "Authorization: Bearer $KEY" \
  -F 'file=@scan.pdf' \
  -F 'engine=tesseract' \
  -F 'langs=eng+deu' \
  -F 'oem=1' \
  -F 'dpi=300' \
  http://127.0.0.1:8001/api/v1/jobs
```

Upload size is enforced via `Content-Length` (when present) and again while
streaming to disk; oversize → `413` with
`Upload exceeds max_upload_bytes (…)`.

### `POST /api/v1/jobs/path`

Same conversion options as upload, but as **JSON**. The file must already
exist on the server. The path is **never** deleted after the job.

#### Request

`Content-Type: application/json`

Body: same option fields as upload plus:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `filepath` | string | **yes** | Absolute path readable by the API process |
| `filename` | string | no | Display/provenance name |

#### Response `200`

Job object.

#### Errors

| HTTP | When |
|------|------|
| `400` | Missing `filepath` or file not found |
| `403` | `filepath` not under `runtime.allowed_input_dirs` (`[]` disables this endpoint; `null` allows any readable path) |

#### Example

```bash
# Requires runtime.allowed_input_dirs to include /data/inbox (default is []).
curl -sS http://127.0.0.1:8001/api/v1/jobs/path \
  -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' \
  -d '{"filepath":"/data/inbox/doc.pdf","profile":"dual","use_llm":true,"llm_scope":"tables_equations"}'
```

### `GET /api/v1/jobs/{job_id}`

#### Response `200`

[Job object](#job-object) with current `status`, `progress`, `stage`.

#### Errors

| HTTP | When |
|------|------|
| `404` | Unknown `job_id` (`{"detail":"Unknown job_id"}`) |

#### Example

```bash
curl -sS -H "Authorization: Bearer $KEY" http://127.0.0.1:8001/api/v1/jobs/$ID
# {"job_id":"…","status":"running","progress":{"done":2,"total":7},…}
```

### `GET /api/v1/jobs/{job_id}/result`

#### Response `200`

[Result payload](#result-payload) plus `job_id`.

#### Errors

| HTTP | Body | When |
|------|------|------|
| `404` | `{ "detail": "Unknown job_id" }` | Bad id |
| `409` | `{ "detail": "Job was cancelled" }` | Cancelled |
| `409` | `{ "detail": { "message": "Job not finished", …job } }` | Still queued/running |
| `410` | `{ "detail": { "message": "Result expired", …job } }` | Job TTL elapsed (or result was released) |
| `500` | `{ "success": false, "error": "…", …job }` | Conversion failed |

Finished jobs (including the result payload) stay in memory until
`runtime.job_ttl_seconds` (default 3600; store floors to ≥ 60) or until
`DELETE /api/v1/jobs/{id}`. `/result` is safe to retry after a dropped
connection.

### `DELETE /api/v1/jobs/{job_id}`

Cancel an active job, or release a finished one early (free memory).

- If `queued`: removed from queue → `cancelled` immediately
- If `running`: that engine’s worker is killed, so cancel unblocks its
  queue. Marker terminates its subprocess (models reload on the next Marker
  job). Tesseract signals the process group, so `pdftoppm` and `tesseract`
  stop too
- If `done` / `failed` / `cancelled`: job (and result) are dropped from memory
  immediately

#### Response `200`

Updated job object (for a purged finished job, this is a final snapshot).

#### Errors

| HTTP | When |
|------|------|
| `404` | Unknown `job_id` |

## Shared schemas

### Job object

Returned by upload, path submit, status, and cancel.

```json
{
  "job_id": "a1b2c3d4…",
  "status": "running",
  "created_at": "2026-11-22T19:00:00+00:00",
  "started_at": "2026-11-22T19:00:01+00:00",
  "finished_at": null,
  "progress": { "done": 2, "total": 7 },
  "stage": "chunk",
  "error": null,
  "engine": "marker"
}
```

#### `status`

| Value | Meaning |
|-------|---------|
| `queued` | Waiting on this engine’s queue |
| `running` | Worker is converting |
| `done` | Result available at `/result` |
| `failed` | See `error`; `/result` returns HTTP 500 JSON |
| `cancelled` | Cancelled before or during run |

#### `progress`

| Field | Type | Meaning |
|-------|------|---------|
| `done` | int | Completed units (Marker chunks or passes, or Tesseract pages finished) |
| `total` | int | Planned units (`0` until planning finishes). Tesseract: page count |

Clients that want a percentage compute `done / total` themselves. There is no
fraction field and no human-readable progress string.

The server uses these updates for **stall detection**: if no progress callback
arrives for `progress_stall_seconds`, the job is failed and that engine’s
worker is killed so its queue continues. A Marker stall also stops Surya’s
OCR server. A Tesseract stall signals the worker process group, so
`pdftoppm` and `tesseract` die with the job and Surya is left alone.
Total job duration can exceed that as long as units keep completing. Details:
[`PIPELINE.md`](PIPELINE.md).

#### `stage` (informational)

Marker examples: `running`, `probe`, `plan`, `chunk`, `table_repair`,
`seam_polish`, `stitch`, `convert`, `done`, `failed`, `cancelled`.
Tesseract examples: `rasterize`, `ocr`, `done`. Treat as optional
telemetry; **`done`/`total` are authoritative for progress.** For Tesseract,
`total` is the page count (`1` for an image).

### Profiles

`profile` sets delivery defaults. Explicit `include_*` / `paginate_output` /
`output_format` override the profile.

| Profile | `markdown` | `html` | `blocks` | Notes |
|---------|------------|--------|----------|-------|
| `clean` | yes | — | — | Single readable markdown |
| `paginated` | yes | — | — | Markdown with page markers |
| `rag` | — | — | yes | Flat chunks with page / bbox (RAG) |
| `layout` | — | — | yes | Layout-oriented block tree flatten |
| `html` | — | yes | — | HTML document (any HTML request forces single-pass; no page-block chunking) |
| `dual` | yes | — | yes | Markdown + blocks (**two** Marker passes today) |

### Result payload

```json
{
  "success": true,
  "job_id": "a1b2c3d4…",
  "profile": "rag",
  "format": "chunks",
  "output": "…",
  "markdown": null,
  "html": null,
  "blocks": [
    {
      "id": "/page/0/Text/3",
      "block_type": "Text",
      "text": "…",
      "html": "<p>…</p>",
      "page": 0,
      "bbox": [0, 0, 1, 1],
      "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]],
      "section_hierarchy": { "1": "…" },
      "images": []
    }
  ],
  "images": { "figure.jpg": "<base64 or empty>" },
  "metadata": {},
  "document": {
    "filename": "book.pdf",
    "page_count": 312
  },
  "chunking": {
    "enabled": true,
    "n_pages": 312,
    "n_chunks": 7,
    "chunk_pages": 50,
    "chunk_overlap": 2,
    "join_pages": [47, 95],
    "table_prescan_pages": 12,
    "table_repairs": [],
    "soft_errors": []
  },
  "marker_version": "2.2.0",
  "surya_version": "0.23.0",
  "llm_model": null
}
```

#### Field rules

| Field | Present when |
|-------|----------------|
| `markdown` | Profile/flags request markdown |
| `html` | Profile/flags request HTML |
| `blocks` | Profile/flags request blocks |
| `output` | Legacy single blob: primary delivery (markdown, html, or JSON string of blocks) |
| `images` | Per `image_delivery` (`none` → `{}`; `refs_only` → keys with empty strings) |
| `chunking` | Marker results. `enabled: false` for single-pass jobs. Absent on Tesseract results |
| `llm_model` | Marker results. Non-null only if this job used the vision LLM |
| `tesseract_version` | Tesseract results |
| `marker_version` / `surya_version` | Marker results |

A Tesseract result is plain text in `markdown` and `output` (`format` is
`markdown`). `html` and `blocks` are null, `images` is `{}`, and `metadata`
is null. `document.page_count` is the number of pages OCR'd. `clean` joins
pages with a blank line; `paginated` joins them with `\n\n---\n\n`. There is
no `chunking` object.

#### Block object

| Field | Type | Notes |
|-------|------|-------|
| `id` | string | Marker block id |
| `block_type` | string | e.g. `Text`, `Table`, `SectionHeader`, `Equation` |
| `text` | string | Per `block_text_format` |
| `html` | string | Block HTML from Marker |
| `page` | int | 0-based page index |
| `bbox` | number[4]\|null | Axis-aligned box |
| `polygon` | number[][]\|null | Quad corners |
| `section_hierarchy` | object\|null | Heading ancestry |
| `images` | string[] | Image ids referenced by the block |

## Full client recipe

```bash
BASE=http://127.0.0.1:8001
KEY=…   # from config.json auth.api_key — do not commit

JOB=$(curl -sS -H "Authorization: Bearer $KEY" \
  -F 'file=@doc.pdf' -F 'profile=clean' "$BASE/api/v1/jobs")
ID=$(printf '%s' "$JOB" | python3 -c 'import sys,json; print(json.load(sys.stdin)["job_id"])')

while true; do
  ST=$(curl -sS -H "Authorization: Bearer $KEY" "$BASE/api/v1/jobs/$ID")
  echo "$ST"
  STATUS=$(printf '%s' "$ST" | python3 -c 'import sys,json; print(json.load(sys.stdin)["status"])')
  case "$STATUS" in done|failed|cancelled) break ;; esac
  sleep 2
done

curl -sS -H "Authorization: Bearer $KEY" "$BASE/api/v1/jobs/$ID/result" -o result.json
```

Python sketch:

```python
import time
import requests

base = 'http://127.0.0.1:8001'
headers = {'Authorization': f'Bearer {key}'}
with open('doc.pdf', 'rb') as fp:
    r = requests.post(
        f'{base}/api/v1/jobs',
        headers=headers,
        files={'file': fp},
        data={'profile': 'rag', 'image_delivery': 'none'})
r.raise_for_status()
job_id = r.json()['job_id']

while True:
    st = requests.get(f'{base}/api/v1/jobs/{job_id}', headers=headers).json()
    done, total = st['progress']['done'], st['progress']['total']
    print(st['status'], f'{done}/{total}')
    if st['status'] in ('done', 'failed', 'cancelled'):
        break
    time.sleep(2)

result = requests.get(f'{base}/api/v1/jobs/{job_id}/result', headers=headers)
result.raise_for_status()
data = result.json()
blocks = data.get('blocks') or []
```

## Notes for integrators

1. **Auth:** send `Authorization: Bearer <auth.api_key>` when a key is
   configured. Keep the service on localhost and/or protect it at the reverse
   proxy as well.
2. **Timeouts:** conversion jobs have **no absolute wall-clock limit**. They
   fail if no progress update arrives for `runtime.progress_stall_seconds`
   (default 7200); that engine’s worker is killed. A Marker stall also stops
   Surya’s detached OCR server (models reload on the next Marker job). A
   Tesseract stall signals the worker process group. HTTP timeouts on
   clients/proxies should cover upload/result transfer and status polls
   only — not total conversion time. Single-pass Marker jobs only emit
   progress at start/end, so the stall timer is effectively a per-pass
   limit. Tesseract emits progress per page. Marker model-load wait is
   `runtime.worker_ready_seconds` (default 1800); jobs submitted during
   load stay queued. The Tesseract worker reports ready immediately.
3. **Concurrency:** submitting many jobs is fine; each engine queues its
   own. One job runs per engine, so Marker and Tesseract can overlap.
   Don’t also run Marker CLI on the same GPU during a heavy Marker job.
4. **Chunking + `page_range`:** a non-empty `page_range` turns off auto
   page-block splitting for that request. Any request that includes HTML
   (`profile=html` or `include_html=true`) always uses a single Marker pass
   (no HTML stitcher). See [`PIPELINE.md`](PIPELINE.md).
5. **Dual / mixed deliveries:** `profile=dual` (or any request that asks for
   both markdown and blocks) currently runs Marker once per output format.
   Expect roughly 2× GPU time until a single-build multi-render path lands.
6. **`POST /api/v1/jobs/path`:** converts a server-local path and **never**
   deletes it. Default `allowed_input_dirs: []` disables path convert (upload
   only). Set dirs or `null` (any readable path) to enable. Only uploads under
   `upload_dir` are removed after the job.
7. **Upload size:** capped by `runtime.max_upload_bytes` (default 512 MiB);
   also set `LimitRequestBody` on the reverse proxy. Non-PDFs / unreadable
   page counts skip chunking and always use a single pass.
8. **Service user:** the systemd unit runs as `marker` (not root).
9. **Secrets:** rotate `auth.api_key` / LLM keys in server `config.json` and
   restart `marker-server` (users re-enter the new key in the UI). Never put
   LLM keys in client requests.
