# marker-server

Jobs API and browser UI for [Marker](https://github.com/datalab-to/marker) /
Surya, with an optional fast path via [Tesseract](https://github.com/tesseract-ocr/tesseract).

This package does **not** vendor `marker-pdf`, Torch, Surya weights, or
Tesseract. You install vanilla Marker somewhere else and point `config.json`
→ `marker.home` at that tree (Marker engine), and/or enable the Tesseract
engine against a distro-installed `tesseract` binary. Either engine can be
served alone; each has its own job queue, so a long Marker job never delays
a Tesseract job.

Version: see [`VERSION`](VERSION) (independent of the `marker-pdf` version).
Live OpenAPI: `http://<host>:8001/api/docs`.

## Why this exists

Marker ships a small demo server (`marker_server` → `marker.scripts.server`).
It converts one PDF per HTTP request and returns when finished.

**marker-server** is a separate stack meant for real use:

| | Stock `marker_server` | This project |
|--|----------------------|--------------|
| Request model | Blocking convert | Job queue → poll → result |
| Progress | None | `{done, total}` |
| Long PDFs | One shot | Sequential overlapping page blocks |
| Delivery | Single `output` blob | Profiles: clean / RAG / dual / … |
| Vision LLM | Ad hoc / env | Server `config.json` only (clients never see URL/key) |
| UI | `/docs` only | Drop-zone UI with progress bar |
| Install | Inside Marker’s venv | `/opt/marker-server/<ver>/` next to Marker |

Marker jobs still go through `PdfConverter`, one at a time on a single
GPU-friendly worker. Tesseract is a second queue and can run while a Marker
job is in progress. Jobs on the same engine never overlap.

## Documentation

| Document | Contents |
|---|---|
| [`docs/API.md`](docs/API.md) | HTTP API: endpoints, job lifecycle, request fields, result schema |
| [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) | Every `config.json` key and default |
| [`docs/PIPELINE.md`](docs/PIPELINE.md) | Chunking, profiles, progress, stall/cancel |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Packaged service, systemd, proxy, security, uninstall |

## Layout

```text
marker-server/
  VERSION
  config.example.json
  README.md                 ← this file
  AGENTS.md                 ← runbook for AI agents installing this project
  docs/                     ← API, configuration, pipeline, deployment
  bin/run-server.sh         ← starts API + UI; Marker’s Python when that engine is on, otherwise the tooling venv
  server/                   ← FastAPI app (no Marker weights)
  server/static/            ← browser UI assets
  scripts/install.sh        → /opt/marker-server/<VERSION>/
  scripts/uninstall.sh      ← stop services; remove prefix (optional --all/--purge)
  systemd/marker-server.service
  apache/marker-proxy.conf.example
```

Typical prefixes:

```text
/opt/marker/<marker-pdf-ver>/     # vanilla Marker (separate package)
/opt/marker-server/<this-ver>/    # this project
/opt/marker/current
/opt/marker-server/current
```

## Requirements

| Requirement | Why |
|---|---|
| Vanilla **Marker** installed and importable (e.g. `/opt/marker/2.2.0/venv/bin/python` with `marker-pdf`) | Marker engine; set via `marker.home` / `MARKER_HOME`. Not needed for tesseract-only installs (`engines.marker=false`) |
| **Tesseract** + **poppler-utils** (optional, e.g. `apt install tesseract-ocr poppler-utils`) | Fast OCR engine; enable with `engines.tesseract=true`. CPU-only; language packs (`tesseract-ocr-<code>`) appear in the picker after a server restart (the installed list is cached per process) |
| **NVIDIA GPU + driver** (recommended) | GPU OCR |
| **Docker** + NVIDIA Container Toolkit | Only if Surya stays on the default **vLLM** path. Not needed for `surya.inference_backend=llamacpp` |
| OpenAI-compatible vision endpoint (optional) | Marker `use_llm` (tables/equations / seam polish); default off |

## Install (packaged, `/opt`)

```bash
# 1) Vanilla Marker (example; use your own installer or pip + GGUFs)
#    Result: /opt/marker/2.2.0/venv/bin/python works with `import marker`

# 2) This server
export MARKER_HOME=/opt/marker/2.2.0
# Optional: MARKER_SERVER_API_KEY=…  MARKER_DOCKER=0  LLAMA_CPP_BINARY=…
./scripts/install.sh

# 3) Edit secrets / GPU / LLM
sudoedit /opt/marker-server/current/config.json   # mode 640

# 4) Enable
sudo systemctl enable --now marker-server.service
```

`install.sh` (run as any user; it re-executes under `sudo`):

- Creates system user `marker` (override `MARKER_USER`) with home
  `/var/lib/marker-server`; generates `auth.api_key` on first install (or use
  `MARKER_SERVER_API_KEY`)
- Adds `video` / `render` for GPU nodes; adds `docker` only for vLLM (or
  `MARKER_DOCKER=1`) — docker membership is effectively root
- Installs code as **root-owned**; only `uploads/` is writable by `marker`;
  `config.json` is `root:marker` mode `640`
- Grants `marker` read access to `marker.home` via ACL + default ACL; keeps
  only `cache/` + `hf/` mode `700` owned by `marker`
- Installs thin HTTP deps into **Marker’s venv**; systemd unit uses
  `User=marker`

UI + API: `http://127.0.0.1:8001` · OpenAPI: `/api/docs`

Details: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Uninstall

```bash
./scripts/uninstall.sh              # stop services, remove this VERSION under /opt
./scripts/uninstall.sh --all        # remove every /opt/marker-server/* version
./scripts/uninstall.sh --purge      # also drop marker user, state dir, and Marker ACLs
```

Leaves the vanilla Marker install and any web-server proxy drop-in untouched.

## Configuration

File: `/opt/marker-server/<ver>/config.json` (see `config.example.json`).

Resolution order: `MARKER_SERVER_CONFIG` → `MARKER_CONFIG_FILE` →
`<prefix>/config.json` → `<prefix>/server/config.json` →
`/opt/marker-server/current/config.json`.

Must-set / commonly edited:

| Key | Meaning |
|-----|---------|
| `engines.marker` / `engines.tesseract` | Either or both. Absent `engines` = Marker only. Both false is rejected |
| `marker.home` | Absolute vanilla Marker prefix (required when the Marker engine is on) |
| `tesseract.*` | Optional fast path. Defaults: `/usr/bin/tesseract`, `/usr/bin/pdftoppm` |
| `auth.api_key` | Bearer token for API routes when non-empty |
| `runtime.cuda_visible_devices` | One GPU index or UUID |
| `runtime.host` / `runtime.port` | Bind (default `127.0.0.1:8001`) |
| `surya.inference_backend` | Marker only. `null` → Surya auto (vLLM on NVIDIA); or `llamacpp` / `vllm` |
| `llm.*` | Optional vision refinement (server-only) |

Full key reference: [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md). Restart
after editing.

## API

Full reference: [`docs/API.md`](docs/API.md).

```text
GET  /api/v1/version
POST /api/v1/jobs            → upload → { job_id, status, progress }
POST /api/v1/jobs/path       → server-local path (allowlist; default disabled)
GET  /api/v1/jobs/{id}
GET  /api/v1/jobs/{id}/result
DELETE /api/v1/jobs/{id}
```

When `auth.api_key` is set: `Authorization: Bearer <key>`. Each engine has
its own FIFO queue (one job at a time on that engine; Marker and Tesseract
can run together). Progress is numeric `done` / `total` only.

## UI

Bundled browser UI at `/` (assets under `server/static/`). Same origin,
polls `/api/v1/…`, shows `done/total`. Does not expose LLM endpoint fields.
Prompts for the API key when auth is enabled.

Engine dropdown: **Tesseract** (fast) or **Marker** (high quality; default).
Tesseract shows a searchable multi-select language picker (from the
installed languages, up to `tesseract.max_langs`) and an OCR-engine-mode
choice (Legacy, Neural nets / LSTM, or Legacy + LSTM; the values sent are
still `0`, `1`, and `2`). Marker shows the full option set. Upload, progress, and download
flow are identical for both engines. Engines shown follow the server
`engines` config.

## Behavior notes

- **Chunking** (long PDFs): overlapping page windows, sequential Marker
  passes, later window owns overlap; optional table repair and LLM seam
  polish. Disabled for HTML delivery (no HTML stitcher).
- **Profiles:** `clean`, `paginated`, `rag`, `layout`, `html`, `dual`.
- **Stall watchdog:** no progress for `progress_stall_seconds` fails the job.
  A Marker stall also stops Surya’s OCR server. A Tesseract stall signals
  that worker’s process group, so `pdftoppm` and `tesseract` stop with the job.

Details: [`docs/PIPELINE.md`](docs/PIPELINE.md).

## Relation to vanilla Marker

Marker under `marker.home` remains usable on its own:

```bash
"$MARKER_HOME/venv/bin/marker_single" file.pdf --output_dir /tmp/out
```

Stopping marker-server does not remove Marker. Avoid running a heavy CLI
convert and an API job on the same GPU at once. Stock `marker_server` in the
Marker venv is **not** this project.

## Development

```bash
cp config.example.json config.json
# set marker.home, auth.api_key, runtime.cuda_visible_devices, llm.* as needed
./bin/run-server.sh
```

`bin/run-server.sh` probes `config.json`. With the Marker engine on, it
exports the Surya/Marker env and execs Marker’s Python. With Marker off, it
execs the tooling venv (or `python3.12` / `python3`) on `server/app.py`.

Example job (multipart; full API: [`docs/API.md`](docs/API.md)):

```bash
KEY=$(python3 -c "import json;print(json.load(open('config.json'))['auth']['api_key'])")
curl -sS -H "Authorization: Bearer $KEY" \
  -F 'file=@doc.pdf' -F 'profile=clean' -F 'use_llm=false' \
  http://127.0.0.1:8001/api/v1/jobs
# {"job_id":"…","status":"queued","progress":{"done":0,"total":0},…}
```

## Reverse proxy

Optional Apache example:
[`apache/marker-proxy.conf.example`](apache/marker-proxy.conf.example)
(`/marker/` → `:8001`, long timeouts). See
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Security

- Runs as **`marker`** (not root); code root-owned; writable `uploads/` +
  Marker `cache/`/`hf/`.
- Default vLLM path adds `marker` to the `docker` group (≈ root). Prefer
  `llamacpp` + `MARKER_DOCKER=0` when you want a harder privilege drop.
- API key in `config.json` (`640`); bind defaults to loopback; use HTTPS off
  localhost.
- Path convert disabled by default; uploads capped by `max_upload_bytes`.

More: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Current limitations

- One job at a time per engine; no multi-GPU job parallelism. Marker and
  Tesseract can run at the same time.
- HTML delivery is always a single Marker pass (no chunk stitcher).
- `dual` may run Marker twice per window; progress `total` reflects passes or
  planned chunks depending on mode.
- Job state is in-process: a restart drops in-flight jobs (clients resubmit).
- No TLS, accounts, rate limiting, or webhooks — put a reverse proxy in front
  and poll.

## License

MIT — see [`LICENSE`](LICENSE).

This project does **not** redistribute Marker or Surya; those have their own
licenses. Operators supply `marker.home` and secrets in the installed
`config.json` (not in this repository).
