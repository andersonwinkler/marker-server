# AGENTS.md — getting a working marker-server

Instructions for autonomous agents: install this project and leave it in a
**working, verified** state. Human docs: [`README.md`](README.md) and
[`docs/`](docs). Do not improvise around unknowns — the failure modes below
are the ones that actually bite.

## 0. Ground rules

- This repo does **not** vendor Marker, Torch, Surya weights, or Tesseract.
  The server serves **Marker, Tesseract, or both**. Each enabled engine has
  its own queue and worker, so a long Marker job does not block Tesseract.
- **Marker** (`engines.marker`, default on): vanilla Marker must already
  exist. The process runs under **Marker’s** Python
  (`marker.home/venv/bin/python`). `marker.home` is required in `config.json`.
- **Tesseract** (`engines.tesseract`, default off): a distro `tesseract`
  plus poppler `pdftoppm` and `pdfinfo` (same directory as `pdftoppm`).
  CPU-only; no Marker, GPU, or Surya. **Tesseract-only**
  (`engines.marker=false`) runs on the install’s tooling venv
  (`/opt/marker-server/<VERSION>/venv` or the checkout’s `venv`) and does
  not need `marker.home`.
- A missing `engines` key is the legacy default: Marker on, Tesseract off.
  Both `false` is rejected when the config loads. Do not flip either flag
  on an existing config unless the user asked.
- Never commit or echo `config.json` (it holds `auth.api_key` and optional LLM
  secrets; it is not for the repo). To read the key back, use `python3 -c` on
  the file, and don’t paste it into logs or reports.
- Edit installed config in place; don’t regenerate it from the example and
  wipe operator settings (GPU id, Surya backend, LLM URL/key).
- UI and API share **one** port (`runtime.port`, default `8001`). There is no
  separate UI service. Paths are `/` (UI) and `/api/…` (API).
- Verify against the live server before claiming success. “The unit is
  active” is not “a working installation” — a working installation completes
  a convert job end-to-end (§6).

## 1. Prerequisites

The server can run with Marker, Tesseract, or both. Check whichever engines
this install will actually serve. Stop and ask if a required one is missing.
Do not enable Tesseract, or turn Marker off, unless the user asked.

Marker (default; also any config with `engines.marker` true or no `engines`
key):

```bash
python3 --version                      # for install tooling (≥ 3.9; 3.12 preferred)
# Locate a vanilla Marker prefix (venv must import marker):
ls /opt/marker/current/venv/bin/python 2>/dev/null || \
  ls /opt/marker/*/venv/bin/python 2>/dev/null || \
  find /opt -path '*/venv/bin/python' 2>/dev/null | head
```

Confirm Marker works with **that** interpreter:

```bash
MARKER_PY=/path/to/marker/venv/bin/python   # from the search above
"$MARKER_PY" -c "import marker; print('marker ok')"
```

Tesseract (only when it will be enabled):

```bash
command -v tesseract pdftoppm pdfinfo
tesseract --version
# pdfinfo must sit beside pdftoppm (the server derives it from pdftoppm_binary)
```

Optional, and only for the Marker engine (ask before assuming):

- NVIDIA GPU + driver for GPU OCR (recommended).
- Docker + NVIDIA Container Toolkit only if Surya will use the default **vLLM**
  path (`surya.inference_backend` unset/`vllm`). Prefer
  `surya.inference_backend=llamacpp` + a CUDA `llama-server` binary when the
  user wants to avoid adding the service user to the `docker` group.
- An OpenAI-compatible vision endpoint for `llm.use_llm` (tables/equations /
  seam polish). Default is off — do not invent URLs or keys.

If Marker will be served and no Marker install exists, stop and ask where it
should live (or whether to install vanilla Marker first). Do not claim success
with a placeholder `marker.home`. If the user wants Tesseract only, Marker is
not required — set `engines.marker` false and `engines.tesseract` true.

## 2. Packaged install (system service)

Default path when the user wants a system service. From the repo checkout:

```bash
export MARKER_HOME=/path/to/vanilla/marker   # required when the Marker engine stays on
# optional:
#   MARKER_SERVER_API_KEY=…     # else install generates one when missing/empty
#   MARKER_USER=marker
#   MARKER_DOCKER=0             # skip docker group; pair with llamacpp backend
#   LLAMA_CPP_BINARY=/path/to/llama-server
#   MARKER_OPENAI_BASE_URL=… MARKER_OPENAI_MODEL=… MARKER_OPENAI_API_KEY=…
./scripts/install.sh
```

`install.sh` re-executes under `sudo`. It installs to
`/opt/marker-server/<VERSION>/`, symlinks `/opt/marker-server/current`, writes
`config.json` (`root:marker` mode `640`), installs thin HTTP deps into
**Marker’s** venv when that venv exists (and always into a small tooling
venv under the prefix), and drops `marker-server.service`. The unit template
still contains a placeholder `/opt/marker-server/<old-version>` path; install
rewrites it to the new prefix. Enabling stays manual. A fresh config is
seeded from `config.example.json` (Marker on, Tesseract off) and
`marker.home` is set from `MARKER_HOME`. An upgrade copies the previous
`current/config.json` instead of reseeding. Details:
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

Tesseract-only: Marker’s venv may be absent (install warns and continues).
Before starting, set `engines.marker` false and `engines.tesseract` true.
`bin/run-server.sh` then uses the tooling venv and does not require
`marker.home`.

Rollback: `./scripts/uninstall.sh` (`--all`, `--purge`). Leaves Marker under
`marker.home` untouched. On upgrade, install also removes legacy
`marker-server-api` / `marker-server-ui` units from older split installs.

## 3. Dev checkout (no systemd)

Only when the user wants a repo-local process instead of `/opt`:

```bash
cp config.example.json config.json
# Marker on (the example default): set marker.home (absolute).
# Tesseract: set engines.tesseract true (and engines.marker false for
# Tesseract-only — marker.home is then not required).
# auth.api_key, runtime.*, llm.* as needed
./bin/run-server.sh
```

Same §5–§6 checks against `runtime.host`:`runtime.port`. Do not install the
systemd unit unless asked.

## 4. Config / secrets

Packaged: edit in place, then enable:

```bash
sudoedit /opt/marker-server/current/config.json
sudo systemctl enable --now marker-server.service
journalctl -u marker-server -n 50 --no-pager
```

Important keys (see `config.example.json` / [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)):

| Key | Notes |
|-----|--------|
| `engines.marker` / `engines.tesseract` | Either or both. Missing `engines` = Marker on, Tesseract off. Both false is rejected |
| `marker.home` | Absolute vanilla Marker prefix. Required in the file when the Marker engine is on. Not used for Tesseract-only |
| `tesseract.binary` / `tesseract.pdftoppm_binary` | Absolute paths. Defaults `/usr/bin/tesseract` and `/usr/bin/pdftoppm`. `pdfinfo` is the sibling of `pdftoppm` |
| `auth.api_key` | Non-empty → Bearer required on `/api/v1/…` |
| `runtime.host` / `runtime.port` | Default `127.0.0.1:8001` (UI + API) |
| `runtime.cuda_visible_devices` | Marker/Surya only. Prefer a stable GPU UUID when device order can change |
| `surya.inference_backend` | Marker only. `null` → Surya auto (vLLM on NVIDIA); or `vllm` / `llamacpp` |
| `llm.*` | Marker only; server-side. Clients never send endpoint/key |

Read the API key (do not print it in reports):

```bash
CONFIG=/opt/marker-server/current/config.json   # or ./config.json in a checkout
KEY=$(sudo python3 -c "import json;print(json.load(open('$CONFIG'))['auth']['api_key'])")
# use $KEY in curl -H "Authorization: Bearer $KEY" — never echo $KEY
```

For a checkout without sudo, drop `sudo` and point at local `config.json`.
Empty key ⇒ API is unauthenticated (not recommended). Install fills an empty
key on first install and on upgrade when missing/empty (or when
`MARKER_SERVER_API_KEY` is set).

## 5. Start & verify boot

Against the default bind (adjust host/port from config if changed):

```bash
BASE=http://127.0.0.1:8001
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/"                 # 200 — UI
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/style.css"         # 200
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/app.js"            # 200
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/api/docs"          # 200
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/api/v1/version"    # 401 when key set
curl -s -o /dev/null -w '%{http_code}\n' \
  -H "Authorization: Bearer $KEY" "$BASE/api/v1/version"          # 200
curl -s -H "Authorization: Bearer $KEY" "$BASE/api/v1/version" \
  | python3 -c 'import sys,json; d=json.load(sys.stdin); e=d.get("engines") or {}; assert e.get("marker") or e.get("tesseract"); assert (not e.get("marker")) or d.get("marker_home"); print("version ok", e)'
curl -s -o /dev/null -w '%{http_code}\n' \
  -H "Authorization: Bearer $KEY" "$BASE/api/v1/jobs/nonexistent0000"  # 404
```

UI must be the drop-zone page (not the old short API index). The engine
menu lists only what `engines` in `/api/v1/version` marks true. Auth probe:
unauthenticated `/api/v1/version` → `401` when a key is configured. When
Tesseract is on, `GET /api/v1/tesseract/langs` is `200` with `langs` and
`max_langs` (`404` when that engine is off, `503` when the probe fails).

## 6. End-to-end proof (required before claiming success)

Prove **each enabled engine** with one job. Do not turn an engine on just
to have a second proof. Marker’s first convert can take a long time while
models load — wait; do not treat silence as failure until
`progress_stall_seconds`. A Tesseract job does not load those models.

Create a tiny PDF once:

```bash
BASE=http://127.0.0.1:8001
python3 - <<'PY'
# Minimal valid PDF (one blank page) — no external tools required.
from pathlib import Path
Path('/tmp/marker-agent-smoke.pdf').write_bytes(
    b'%PDF-1.1\n'
    b'1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n'
    b'2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n'
    b'3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>endobj\n'
    b'xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n'
    b'0000000058 00000 n \n0000000115 00000 n \n'
    b'trailer<< /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF\n')
PY

JOB=$(curl -sS -F 'file=@/tmp/marker-agent-smoke.pdf' -F 'profile=clean' \
  -F 'use_llm=false' -F 'chunking=off' \
  -H "Authorization: Bearer $KEY" "$BASE/api/v1/jobs")
ID=$(printf '%s' "$JOB" | python3 -c 'import sys,json; print(json.load(sys.stdin)["job_id"])')

# poll until done|failed|cancelled
while true; do
  ST=$(curl -sS -H "Authorization: Bearer $KEY" "$BASE/api/v1/jobs/$ID")
  echo "$ST"
  STATUS=$(printf '%s' "$ST" | python3 -c 'import sys,json; print(json.load(sys.stdin)["status"])')
  case "$STATUS" in done|failed|cancelled) break ;; esac
  sleep 2
done

curl -sS -H "Authorization: Bearer $KEY" "$BASE/api/v1/jobs/$ID/result" -o /tmp/marker-agent-result.json
python3 -c 'import json; d=json.load(open("/tmp/marker-agent-result.json")); assert d.get("success") is not False; print("result keys", sorted(d)[:12])'
```

Run that block only when Marker is enabled. `engine` omitted selects Marker
when it is on. Success = `status:"done"` and a result with markdown/output
(or blocks for RAG profiles).

**Tesseract** proof, when that engine is enabled (same PDF; this one is
fast):

```bash
JOB=$(curl -sS -F 'file=@/tmp/marker-agent-smoke.pdf' -F 'engine=tesseract' \
  -F 'profile=clean' \
  -H "Authorization: Bearer $KEY" "$BASE/api/v1/jobs")
```

Poll the same way. Success = `status:"done"` and a result whose `markdown`
/ `output` are present, with `tesseract_version` set and `html` / `blocks`
null. On `failed`, read `error` / journal and match against
[`docs/API.md`](docs/API.md) — never conclude from a single early poll.

API-surface-only variant (no GPU / Marker models not loadable, e.g. CI):
say so explicitly and verify only §5 for Marker — do not describe that as a
working Marker conversion. If Tesseract is enabled, the Tesseract job above
is still the conversion proof; it does not need a GPU.

## 7. Failure modes you will actually hit

| Symptom | Cause / fix |
|---|---|
| `Marker python not found` / `marker_home_error` | Marker engine is on and `marker.home` is wrong or the venv is missing — fix the path; re-check §1. Expected on a Tesseract-only config only if `engines.marker` is still true |
| config rejected at startup, both engines false | set `engines.marker` and/or `engines.tesseract` true. A missing `engines` key is Marker-only, which is valid |
| `engine not enabled` (`400`) or langs `404` | that engine is off. `503` on `/api/v1/tesseract/langs` means the binary probe failed |
| Tesseract job `400` at submit | bad `langs` / `oem` / `psm` / `dpi` / `profile`, a `page_range`, or a file type other than PDF or png/jpeg/tiff/bmp/gif/webp. Not a failed job |
| unit active but nothing on the port | still starting, or `runtime.host`/`port` not what you curled — `ss` / journal |
| everything answers `401` | key empty vs header missing/malformed (`Bearer`, not `Basic`/`Token`); UI key ≠ `auth.api_key` |
| `POST /api/v1/jobs/path` → `403` | `runtime.allowed_input_dirs` is `[]` by default — use upload, or allowlist dirs / set `null` |
| convert hangs then `failed` stall | no progress for `progress_stall_seconds`. Marker: check GPU/Surya in the journal (the stall also stops Surya’s OCR server). Tesseract: the stall signals the worker process group, so `pdftoppm` / `tesseract` should die with the job. Raise stall only if progress is truly sparse |
| vLLM / docker errors | service user needs docker **or** switch to `llamacpp` + `LLAMA_CPP_BINARY` / `MARKER_DOCKER=0` |
| UI loads but API calls 404 under a reverse-proxy prefix | proxy must forward the whole prefix to `:8001/`; UI uses relative `./api/v1` (see `apache/marker-proxy.conf.example`) |
| looking for `:8002` or `/marker-api/` | obsolete split UI/API layout — one port, paths under `/api/` |
| `auth.ui_password` in old config | ignored; UI uses `auth.api_key` only |

## 8. Optional reverse proxy

If the user wants Apache/nginx in front, use
[`apache/marker-proxy.conf.example`](apache/marker-proxy.conf.example) as the
template: one location (e.g. `/marker/`) → `http://127.0.0.1:8001/`, long
timeouts, `LimitRequestBody` aligned with `runtime.max_upload_bytes`. Do not
add a second upstream for a UI port. After reload, re-check UI and
`/…/api/v1/version` through the public prefix. See
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## 9. Report

Your final answer must state, with command outputs as evidence: which
engines are enabled; when Marker is on, Marker home and that `import marker`
works on its venv Python; when Tesseract is on, that `tesseract` /
`pdftoppm` / `pdfinfo` were found; install prefix / unit state (or dev
`run-server.sh`); §5 probe results (UI/docs/401/200/404, and langs when
Tesseract is on); one job id and final status per enabled engine, plus that
a result payload was fetched; anything you could **not** verify (GPU, LLM,
Surya backend — not applicable to a Tesseract-only run); and anything
changed outside the repo (systemd units, users, `/opt`, reverse-proxy
configs, intranet links). Never include the raw API key or LLM secrets in
the report.
