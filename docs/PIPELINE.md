# marker-server pipeline & job behaviour

How a conversion job flows through the server, what it stores, and how the
worker behaves under failure. Endpoint shapes: [`API.md`](API.md); the knobs
mentioned here: [`CONFIGURATION.md`](CONFIGURATION.md).

If this file and the README disagree, the README wins; if either and the code
disagree, the code wins.

## Pipeline semantics

```text
enqueue job (upload under upload_dir, or server-local filepath)
  → FIFO scheduler picks one job
  → conversion worker loads Marker / Surya (once; ready wait)
  → probe page count
  → if chunking allowed: plan windows → Marker per window → repair/polish → stitch
  → else: one or more Marker passes for the requested deliveries
  → result held in memory until TTL or DELETE
```

- Jobs are **FIFO** and run **one at a time** (one GPU-friendly conversion
  worker subprocess).
- Statuses: `queued` → `running` → `done` | `failed` | `cancelled`.
- Progress is numeric `{done, total}` (ints). An optional sibling `stage`
  field is telemetry only.

## Job storage & naming

Most job state (including the result payload) is **in memory** only. On disk:

```text
runtime.upload_dir/          # default <prefix>/uploads
  <32-hex>_<sanitized_basename>   # multipart uploads only
```

- Upload basenames are sanitized; the worker deletes the upload after the job
  finishes/cancels/expires when the path sits under `upload_dir`.
- `POST /api/v1/jobs/path` uses the client `filepath` as-is and **never**
  deletes it.
- No result files are written by the API; clients fetch JSON from
  `GET /api/v1/jobs/{id}/result`.
- Finished jobs expire after `runtime.job_ttl_seconds` (default 3600; code
  floors to at least 60). `DELETE /api/v1/jobs/{id}` releases early.

## Delivery profiles & chunking

Client `profile` (default `clean`) maps to Marker output options
(`server/profiles.py`): `clean`, `paginated`, `rag`, `layout`, `html`,
`dual`. Explicit client flags win over profile defaults. Full matrix:
[`API.md`](API.md).

Chunking runs only when **all** of these hold:

1. PDF page count is known
2. `chunking` is `on`, or `auto` with pages ≥ `chunk_threshold`
3. No client `page_range`
4. No HTML delivery (`include_html` / `html` profile) — there is **no HTML
   stitcher**; HTML always forces a single pass

When chunking is enabled the server:

1. Plans overlapping windows (`chunk_pages`, `chunk_overlap`)
2. Optionally shifts cuts out of table runs (`table_aware_cuts` +
   `table_prescan`)
3. Runs Marker **one window after another** (never parallel chunks)
4. Keeps exclusive ownership of pages (overlap owned by the **later** window)
5. Optionally repairs tables across joins and LLM-polishes prose seams
6. Stitches markdown and/or merges RAG blocks by owned pages

Prefer `clean` / `rag` / `dual` for long PDFs so chunk progress is visible.

## Progress semantics

| Mode | `progress.total` |
|------|------------------|
| Chunked | Number of planned windows. With `dual`, each window may still run Marker twice internally. |
| Single-pass | Number of Marker passes needed for the requested deliveries (e.g. `dual` often `total=2`). |

Single-pass jobs update progress mainly at start/end of each pass, so the
stall watchdog is effectively a **per-pass** limit unless you raise
`progress_stall_seconds`.

Observed `stage` values include `running`, `probe`, `plan`, `chunk`,
`table_repair`, `seam_polish`, `stitch`, `convert`, `done`, `failed`,
`cancelled` — treat as optional telemetry.

## Workers & failure

- One conversion worker process; model load at startup waits up to
  `runtime.worker_ready_seconds` (default 1800). Jobs submitted during load
  stay queued.
- A **progress stall** (`runtime.progress_stall_seconds`, default 7200; `0`
  disables) fails the job, kills the conversion subprocess, and stops Surya’s
  OCR server so the next job does not reuse a hung inference backend (models
  reload on the next job).
- Cancel of a `running` job also terminates the subprocess.
- The job table is in-process: a restart drops queued/running jobs (clients
  resubmit).
