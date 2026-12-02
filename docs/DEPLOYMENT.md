# marker-server deployment

Operational companion to the README: packaged install layout, systemd, reverse
proxy, security, routine checks, troubleshooting, upgrades, and uninstall. If
this file and the README disagree, the README wins; if either and the code
disagree, the code wins.

## Packaged layout

`scripts/install.sh` installs into `/opt/marker-server/<VERSION>/` and points
`/opt/marker-server/current` at that prefix. Vanilla Marker stays separate:

```text
/opt/marker/<marker-pdf-ver>/     # vanilla Marker (separate package)
/opt/marker/current               # optional symlink
/opt/marker-server/<VERSION>/
  bin/run-server.sh
  server/                         # FastAPI app + static UI
  uploads/                        # writable by service user
  docs/
  apache/
  config.json                     # root:marker mode 640
  VERSION
/opt/marker-server/current → …
/var/lib/marker-server/           # service home / state
```

Override prefix with `INSTALL_PREFIX` (must sit under `/opt/marker-server/`
for uninstall safety). State dir: `MARKER_STATE_DIR` (default
`/var/lib/marker-server`).

## What install does

Run as any user; it re-executes under `sudo`.

- Creates system user `marker` (override `MARKER_USER`) with home
  `/var/lib/marker-server`; generates `auth.api_key` on first install (or use
  `MARKER_SERVER_API_KEY`) — also fills an empty key on upgrade.
- Adds `video` / `render` when those groups exist; adds `docker` only for vLLM
  (default when `surya.inference_backend` is unset/`vllm`, or
  `MARKER_DOCKER=1`). Use `MARKER_DOCKER=0` with `llamacpp` to skip docker.
- Installs code **root-owned**; only `uploads/` is writable by the service
  user; `config.json` is `root:marker` mode `640`.
- Grants the service user read access to `marker.home` via ACL + default ACL
  on directories; keeps only Marker `cache/` + `hf/` mode `700` owned by the
  service user.
- Installs thin HTTP deps into **Marker’s venv** when that venv exists, and
  always into a small tooling venv under the prefix. The systemd unit runs
  `User=marker` and `bin/run-server.sh`. That script uses Marker’s Python
  when the Marker engine is on, and the tooling venv when it is off.
- Rewrites the unit template’s `/opt/marker-server/<version>` paths to this
  prefix. The file in the repo still shows a placeholder version; the
  installed unit does not.
- Optional seed env: `MARKER_OPENAI_*`, `LLAMA_CPP_BINARY`.
- Writes `/etc/systemd/system/marker-server.service` and
  `systemctl daemon-reload`; enabling/starting stays manual.
- Removes legacy `marker-server-api` / `marker-server-ui` units if present.

```bash
sudoedit /opt/marker-server/current/config.json
sudo systemctl enable --now marker-server.service
journalctl -u marker-server -f
sudo systemctl restart marker-server.service   # after config edits
```

UI + API: `http://127.0.0.1:8001` · OpenAPI: `/api/docs`.

Read the API key:

```bash
sudo python3 -c "import json;print(json.load(open('/opt/marker-server/current/config.json'))['auth']['api_key'])"
```

## Tesseract fast path (optional)

- Install from the distro: `apt install tesseract-ocr poppler-utils`
  (plus any `tesseract-ocr-<code>` language packs). `poppler-utils` supplies
  both `pdftoppm` and `pdfinfo` (page count; expected beside `pdftoppm`).
  Override locations in
  `tesseract.binary` / `tesseract.pdftoppm_binary` / `tesseract.tessdata_dir`.
- Enable with `engines.tesseract: true` in `config.json` and restart.
  Tesseract is CPU-only: no GPU, Docker, or Surya involvement.
- **Tesseract-only install** (`engines.marker: false`): `bin/run-server.sh`
  detects the disabled Marker engine and runs on the install’s tooling venv
  (`/opt/marker-server/<version>/venv`) instead of Marker’s interpreter — no
  `marker.home` needed anywhere.
- Verify with the API key when one is set:
  `GET /api/v1/tesseract/langs` returns `{langs, max_langs}` (`osd` and
  `equ` omitted). Submit with `-F 'engine=tesseract'`.

## systemd

Unit: [`../systemd/marker-server.service`](../systemd/marker-server.service).
Notable settings: `User=marker`, `MARKER_SERVER_CONFIG=<prefix>/config.json`,
`HOME` / `XDG_CACHE_HOME` under the state dir, `UMask=0027`,
`NoNewPrivileges=true`, `PrivateTmp=false`, `Restart=on-failure`,
`TimeoutStartSec=300`.

UI and API share **one** port (`runtime.port`). There is no separate UI
service.

The job table is in-process: a restart drops queued/running jobs (clients
resubmit).

## Reverse proxy

The UI at `/` uses relative asset paths and same-origin `/api/v1/…` calls, so
a prefix mount works without backend changes. TLS terminates at the proxy;
keep the backend on `127.0.0.1`.

Apache httpd example:
[`../apache/marker-proxy.conf.example`](../apache/marker-proxy.conf.example)
(`/marker/` → `:8001`, long `ProxyTimeout`, `LimitRequestBody` matching
`max_upload_bytes`). HTTP timeouts cover **upload and result transfer only**
— conversion is async; the progress stall watchdog owns hung jobs.

## Security

- systemd runs as **`marker`** (not root). Code under `/opt/marker-server/<ver>/`
  is root-owned; the service only writes `uploads/` and Marker `cache/`/`hf/`.
- **Docker ≈ root:** a default install (vLLM path) still adds `marker` to the
  `docker` group and prints a warning. Choose deliberately: keep vLLM, or set
  `surya.inference_backend=llamacpp` / `MARKER_DOCKER=0` to skip docker.
- **API key:** clients send `Authorization: Bearer <key>` only. Empty key
  disables API auth. Default bind is `127.0.0.1`. Off localhost, terminate
  **HTTPS** in front.
- LLM credentials and `auth.api_key` live only in server `config.json`. Never
  commit that file; clients cannot supply the LLM endpoint or key.
- Uploaded filenames are sanitized (basename only). Path convert is disabled
  by default (`allowed_input_dirs: []`).
- Uploads are capped by `max_upload_bytes` (and `LimitRequestBody` in the
  Apache example).
- Unit hardening: `UMask=0027`, `NoNewPrivileges=true`.

## Routine checks

```bash
BASE=http://127.0.0.1:8001
KEY=$(sudo python3 -c "import json;print(json.load(open('/opt/marker-server/current/config.json'))['auth']['api_key'])")
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/"              # 200 UI
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/api/docs"       # 200
curl -s -o /dev/null -w '%{http_code}\n' "$BASE/api/v1/version" # 401 when key set
curl -s -H "Authorization: Bearer $KEY" "$BASE/api/v1/version" | python3 -m json.tool
curl -s http://127.0.0.1:8001/api/openapi.json | python3 -c \
  'import json,sys; print(sorted(json.load(sys.stdin)["paths"]))'
journalctl -u marker-server -f
```

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `Marker python not found` / `marker_home_error` | Marker engine is on and `marker.home` is wrong or the venv is missing. A Tesseract-only config sets `engines.marker` false and does not need it |
| `engine not enabled` / langs `404` | That engine is off in `engines`. Langs `503` means `tesseract --list-langs` failed |
| Tesseract submit `400` | Bad `langs`, `oem`, `psm`, `dpi`, or `profile`; `page_range` set; or a file that is not a PDF or png/jpeg/tiff/bmp/gif/webp |
| unit active but nothing on the port | still starting, or `runtime.host`/`port` not what you curled — `ss` / journal |
| everything answers `401` | key empty vs header missing/malformed (`Bearer`, not `Basic`/`Token`) |
| `POST /api/v1/jobs/path` → `403` | `runtime.allowed_input_dirs` is `[]` by default — use upload, or allowlist / `null` |
| convert hangs then `failed` stall | no progress for `progress_stall_seconds`; check GPU/Surya/OCR in journal |
| vLLM / docker errors | service user needs docker **or** switch to `llamacpp` + `MARKER_DOCKER=0` |
| UI loads but API 404 under a reverse-proxy prefix | proxy must forward the whole prefix to `:8001/`; UI uses relative `./api/v1` |
| looking for `:8002` or `/marker-api/` | obsolete split UI/API layout — one port, paths under `/api/` |
| `413` on upload | raise `runtime.max_upload_bytes` and proxy `LimitRequestBody` |

## Upgrades

Install a newer checkout with the same `MARKER_HOME`. Existing `config.json`
is preserved (API key filled only if missing/empty). Point
`/opt/marker-server/current` at the new version and restart the unit. Expect
in-flight jobs to be lost (clients resubmit). See also
[`../AGENTS.md`](../AGENTS.md) for an end-to-end verification checklist.

When upgrading the vanilla Marker tree itself, update `marker.home` (and any
Surya GGUF / llama-server paths) and restart; HTTP deps live in Marker’s venv
and may need a re-run of `scripts/install.sh` after a fresh Marker prefix.

## Uninstall

```bash
./scripts/uninstall.sh              # stop services, remove this VERSION under /opt
./scripts/uninstall.sh --all        # remove every /opt/marker-server/* version
./scripts/uninstall.sh --purge      # also drop marker user, state dir, and Marker ACLs
```

Leaves the vanilla Marker install and any web-server proxy drop-in untouched.
`--all` always targets `/opt/marker-server` (not a custom prefix outside that
tree).
