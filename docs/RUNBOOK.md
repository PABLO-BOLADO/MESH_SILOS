# MESH_SILOS production runbook

Scope: how to install, start, observe, diagnose, back up and harden a MESH_SILOS
deployment. Every command and every output block below was executed against
this repository before being written down. Where something is *not*
verified, it is labelled **[unverified]** rather than asserted.

- Version of the tree this was written against: `pyproject.toml` and
  `mesh_silos.__version__` **agree** — both read `0.8.60` when re-measured. The
  number moves with every release bump; the *agreement* is the durable fact,
  and this document used to be wrong about it (it claimed `0.6.0` vs `0.1.0`).
  Read the live value rather than trusting this line:
  `python -c "import mesh_silos; print(mesh_silos.__version__)"`.
  For the live value, run
  `python -c "import mesh_silos; print(mesh_silos.__version__)"` and diff it against
  `pyproject.toml` yourself.
- Verified on: Windows 11, Python 3.14.6 (system). Python 3.11 was used for
  the CI figures in §8.
- CI gate: [`tools/ci.py`](../tools/ci.py) — run `python tools/ci.py all`.

---

## 1. Prerequisites

### 1.1 Python

`pyproject.toml` sets `requires-python = ">=3.11"`, and the classifiers list
3.11 / 3.12 / 3.13. **Python 3.11 is the minimum.** The CI matrix runs
3.11, 3.12 and 3.13.

### 1.2 Install

```powershell
python -m pip install -e .
```

That is the whole runtime dependency story. `[project.dependencies]` declares
**ten** packages, and everything the server imports is among them:

| Package | Imported by | Needed for |
| --- | --- | --- |
| `pyarrow` | `mesh_silos/connectors/parquet_connector.py` | Parquet silos and crosswalk output |
| `PyYAML` | `mesh_silos/outputs/real_artefacts.py` | validation rules, the Knowledge Framework |
| `SQLAlchemy` | `mesh_silos/connectors/sqlalchemy_connector.py` | SQL silos |
| `argon2-cffi` | `mesh_silos/backend/auth.py` | Argon2id password hashing |
| `cryptography` | `mesh_silos/compliance/signed_audit_log.py` | Ed25519 audit-log signatures |
| `openpyxl` | `mesh_silos/connectors/xlsx_connector.py` | Excel silos |
| `fastapi` | `mesh_silos/backend/app.py` | the API |
| `starlette` | `mesh_silos/launcher.py` | imported directly, not via fastapi |
| `pydantic` | `mesh_silos/backend/app.py` | request/response models |
| `uvicorn` | `mesh_silos/launcher.py` | the API server |

`python -m mesh_silos` with no arguments boots the app through
`mesh_silos/launcher.py`, which imports `uvicorn` at module scope. That is why the
server stack is a hard requirement rather than a `server` extra: the default
entry point needs it. **The packaging gap this section used to warn about is
closed** — installing the distribution alone gives you a package that can
serve the API.

That is `pip install "mesh-silos[all]"`, or from the repository,
`pip install "mesh-silos[all] @ git+https://github.com/PABLO-BOLADO/MESH_SILOS"`.
The bare name `pip install silos` **must not be used**: it resolves on
PyPI to an unrelated Selenium wrapper, and this line used to tell an
operator to run exactly that.

One package is deliberately *not* in that list: `httpx`. It is needed only by
`starlette.testclient` (`TestClient`), which the test suite uses and the
shipped package never does, so it lives in the `dev` extra
(`pyproject.toml:113-124`). If you are running the tests and only then,
`pip install -e ".[dev]"`.

### 1.3 Optional: the local LLM

```powershell
python -m pip install llama-cpp-python   # or: pip install ".[llm]"
```

`llama-cpp-python` 0.3.x installs from a `py3-none-<platform>` ctypes wheel:
no compiler, no CMake. It is still strictly optional. To ship the engine (and
optionally the ~1 GB model) **inside** a build instead, run
`python tools/vendor_llm_engine.py [--model <file.gguf>]` — or build the
standalone folder with `--with-slm`.

If it is missing:

- MESH_SILOS still runs; only the semantic (LLM) worker is skipped.
- `python tools/ci.py unit` automatically deselects the 4 unit tests that
  `mock.patch("llama_cpp.Llama")` — `mock.patch` must import the module to
  resolve the target, so without it those tests error with
  `ModuleNotFoundError` instead of skipping.

If it is present, every test runs (928 unit tests green on 3.11.15 here, plus
2 xfailed and 11 skipped for absent cloud drivers).

### 1.4 Node.js (frontend only)

Node 22+ (CI uses 22). Then:

```powershell
cd frontend
npm ci --no-audit --no-fund
```

### 1.5 Not needed

No database server, no message queue, no Redis. The user store is a SQLite
file and the job queue is in-process.

---

## 2. Environment variables

Every variable below was read out of the source (file:line references). If
you are not sure whether a name still exists, grep for it: `MESH_[A-Z_]+`.

### 2.1 Security / authentication

| Variable | Default | Source | What it does | Required in production |
| --- | --- | --- | --- | --- |
| `MESH_API_SECRET` | random per process | `mesh_silos/backend/auth.py:77` | HMAC key for the HS256 tokens. Unset ⇒ a random secret is generated at import, so **every restart invalidates every issued token**. | **Yes.** |
| `MESH_AUTH_DB` | `./.silos/auth.sqlite` | `mesh_silos/backend/auth.py:112` | SQLite file holding usernames + Argon2id hashes. | Set it (outside the source tree). |
| `MESH_BOOTSTRAP_USER` | unset | `mesh_silos/backend/auth.py:311` | Username of the seeded first admin. Only read on first run, and only if a user already exists → returns `None` otherwise. | Recommended. |
| `MESH_BOOTSTRAP_PASSWORD` | unset | `mesh_silos/backend/auth.py:312` | Password of the seeded first admin. | Recommended. |
| `MESH_BOOTSTRAP_PASSWORD_FILE` | `<dir of MESH_AUTH_DB>/bootstrap-credentials.txt` | `mesh_silos/backend/auth.py:323` | Where the *generated* password is written, mode `0600`. Only used when the two variables above are unset. | Optional (default is fine). |
| `MESH_AUTH_RATELIMIT_MAX` | `5` | `mesh_silos/backend/app.py:300` | Max `/api/auth/token` attempts per window per IP. | Set for your policy. |
| `MESH_AUTH_RATELIMIT_WINDOW` | `60` (seconds) | `mesh_silos/backend/app.py:301` | Length of that window. | Set for your policy. |
| `MESH_AUTH_RATELIMIT_DISABLE` | unset (= enabled) | `mesh_silos/backend/app.py:302` | `1` turns the limiter off. **Never in production.** | No. |

### 2.2 Network / air-gap

| Variable | Default | Source | What it does |
| --- | --- | --- | --- |
| `MESH_ALLOW_NETWORK` | unset ⇒ **air-gap enforced** | `mesh_silos/backend/app.py:50`, `mesh_silos/cli.py:469` | Unless this is set, importing the app (or running the CLI) replaces `socket.create_connection` with a function that raises `OSError("silos: outbound sockets are blocked")`. `mesh_silos/backend/app.py` only accepts the literal `1`; the CLI also accepts `true`/`yes`. |

Check your posture with `GET /version` → `outbound_network_blocked: true`.

### 2.3 Data locations

| Variable | Default | Source | What it does |
| --- | --- | --- | --- |
| `MESH_DATA_ROOT` | unset ⇒ `<installation>/data` | `mesh_silos/backend/artefacts.py::_data_roots` | Single root under which local silo files may live. Path traversal outside every configured root is rejected with `MESH_E001`. When unset, the fallback is anchored to the **installation** rather than to the working directory — a trust boundary that moves with the caller's CWD is not one — and a warning is logged once per process. |
| `MESH_DATA_ROOTS` | unset | `mesh_silos/backend/artefacts.py::_explicit_data_roots` | `os.pathsep`-separated (`;` on Windows, `:` on POSIX) list of roots. Added on top of `MESH_DATA_ROOT`. |
| `MESH_OUT_DIR` | `./out/api` for the job queue; `./out` for the healthcheck and the compliance-artefact lookups | `mesh_silos/backend/artefacts.py::_out_dir` | Where job artefacts are written, **and** where `/api/compliance` and `/api/compliance/{doc}` look for the compliance documents. A *relative* value is resolved against the first configured data root, so the API and the CLI agree whichever directory the process was started from; **the two default values still differ** — set it explicitly so you know where artefacts land. |
| `MESH_INTAKE_DIR` | `<data root>/intake` | `mesh_silos/backend/app.py::save_intake` | Where `POST /intake/save` writes YAML drafts. Defaults to `<first data root>/intake`, not to `./data/intake`. |
| `MESH_AUDIT_PRIVATE_KEY_PEM` | unset ⇒ a fresh Ed25519 key per process | `mesh_silos/compliance/signed_audit_log.py:61` | PEM-encoded private key used to sign the audit log. Unset means old signatures cannot be verified after a restart. |

### 2.4 HTTP surface

| Variable | Default | Source | What it does |
| --- | --- | --- | --- |
| `MESH_CORS_ORIGINS` | `http://localhost:3000` | `mesh_silos/backend/app.py:381` | Comma-separated allow-list, also used as the CSRF origin allow-list. |
| `MESH_CSRF_DISABLE` | unset (= enabled) | `mesh_silos/backend/app.py:164` | `1` disables double-submit CSRF. Tests use it; do not. |
| `MESH_REQUEST_MAX_BYTES` | `5242880` (5 MiB) | `mesh_silos/backend/app.py:234,941` | Request body cap. Over it → `MESH_E003`. |
| `MESH_PORT` | `0` (= pick a free port) | `mesh_silos/launcher.py:146` | Port for `python -m mesh_silos.launcher`. |
| `MESH_FRONTEND_OUT` | unset ⇒ auto-detect `<repo>/frontend/out` | `mesh_silos/launcher.py:78` | Explicit static-export directory. If set but unusable the launcher does **not** fall back — the API runs headless. |

### 2.5 LLM (all optional)

| Variable | Default | Source |
| --- | --- | --- |
| `MESH_LLM_MODEL_PATH` | unset ⇒ search `./models/*.gguf`, then `$MESH_DATA_ROOT/models/...` | `mesh_silos/slm/reasoner.py:387-413` |
| `MESH_LLM_MODEL` | `OpenEuroLLM-1B-Instruct` | `mesh_silos/slm/reasoner.py:442` |
| `MESH_LLM_CTX` | `2048` | `mesh_silos/slm/reasoner.py:445` |
| `MESH_LLM_THREADS` | `max(1, cpu_count // 2)` | `mesh_silos/slm/reasoner.py:447` |
| `MESH_LLM_MAX_TOKENS` | `80` | `mesh_silos/slm/reasoner.py:450` |
| `MESH_LLM_TEMPERATURE` | `0.0` | `mesh_silos/slm/reasoner.py:452` |
| `MESH_LLM_CACHE_SIZE` | `256` (in-process LRU) | `mesh_silos/slm/reasoner.py:454` |
| `MESH_LLM_MAX_CALLS` | `256` per run | `mesh_silos/matching/workers/semantic_worker.py:63` |
| `MESH_LLM_DISABLED` | unset | `mesh_silos/slm/reasoner.py:692`, `semantic_worker.py:78` — `1`/`true`/`yes` forces the no-op reasoner |

### 2.6 Connectors

| Variable | Default | Source |
| --- | --- | --- |
| `MESH_CONNECTOR_RETRIES` | `3` | `mesh_silos/connectors/sqlite_connector.py:52` |
| `MESH_CONNECTOR_TIMEOUT` | `60` seconds | `mesh_silos/connectors/sqlite_connector.py:53` |

### 2.7 Frontend

| Variable | Default | Source |
| --- | --- | --- |
| `NEXT_PUBLIC_MESH_API_URL` | `/api` | `frontend/lib/api.ts:14`, `frontend/components/data-source-provider.tsx:47` |

**This one bites.** The API serves `/overview`, `/silos`, … with **no `/api`
prefix**, and the launcher mounts the static UI at `/`. With the default
value the fetch goes to `/api/overview` → 404 → `tryFetch` silently falls
back to the bundled demo fixtures. The UI then looks plausible but is not
showing your data. See [Known limits](#7-hardening--known-limits).

---

## 3. First start

### 3.1 Backend only

```powershell
$env:MESH_API_SECRET = 'a-long-random-value'   # REQUIRED for anything real
$env:MESH_AUTH_DB   = 'C:\silos-data\auth.sqlite'
$env:MESH_OUT_DIR   = 'C:\silos-data\out'
$env:MESH_DATA_ROOT = 'C:\silos-data\data'
python -m uvicorn mesh_silos.backend.app:app --host 127.0.0.1 --port 8000
```

Verified: `/healthz` answered `ok` on this command.

### 3.2 One-click launcher (API + prebuilt UI, one origin)

```powershell
cd frontend; npm ci --no-audit --no-fund; npm run build; cd ..
python -m mesh_silos.launcher
```

The launcher picks a free port (or `MESH_PORT`), mounts `frontend/out` and
opens the browser. Verified output:

```
[silos] UI mounted from <repo>\frontend\out
[silos] Backend listening on http://127.0.0.1:8743/
[silos] Auth:  POST /auth/token  (set $MESH_BOOTSTRAP_USER + $MESH_BOOTSTRAP_PASSWORD first)
[silos] Press Ctrl+C to stop.
```

and `GET /healthz` → `ok`, `GET /` → `200` with the built HTML.

> **The banner's `POST /auth/token` is stale.** It is printed verbatim by
> `mesh_silos/launcher.py:292`, but the route moved to `/api/auth/token` and the
> old path 404s (verified). Treat that one line of the banner as wrong until
> the launcher is fixed; everything else in the block was observed.

Without a built frontend it degrades to API-only and says so:

```
[silos] No built frontend found. API only on :<port>.
      To see the UI, run `cd frontend && npm run dev` in another shell
```

### 3.3 First token — where the credential actually lands

On first run, if `MESH_BOOTSTRAP_USER` / `MESH_BOOTSTRAP_PASSWORD` are
unset and no user exists, MESH_SILOS generates a random password and **writes it
to a `0600` file on POSIX**. It is never printed to stdout/stderr. On
Windows the mode bits are *not* enforced; what is in force is an
owner-only NTFS ACL, verified by reading the DACL back as SDDL, and the
log says so. Real message on this machine (measured, tail verbatim):

```
[auth] bootstrap admin created: user='admin'; credentials written to
<dir>/bootstrap-credentials.txt (owner-only NTFS ACL, verified by reading the DACL back: [...],
inheritance removed. POSIX mode bits are NOT enforced on Windows - this file still reports
0666 and that number is not a protection). Delete this file after first login.
```

File contents:

```
username=admin
password=<32-character token_urlsafe(24)>
```

If the file cannot be written you get a loud failure instead
(`... the credentials could NOT be persisted to <path>: ...`), because a
silently lost admin password is worse than a failed start.

Then:

```powershell
$body = @{ username = 'admin'; password = '<from the file>' } | ConvertTo-Json
$tok  = (Invoke-RestMethod -Uri http://127.0.0.1:8000/api/auth/token -Method Post `
           -Body $body -ContentType 'application/json').access_token
$tok.Length   # 304 for an 11-character username on this machine
```

```bash
curl -s -XPOST localhost:8000/api/auth/token \
  -H 'content-type: application/json' \
  -d '{"username":"admin","password":"<from the file>"}'
```

**The route is `/api/auth/token`.** The bare `/auth/token` path returns `404`
(verified) — it is one of the routes that moved under the `/api` prefix.
Watch out for the launcher banner, which still prints the old path
(`mesh_silos/launcher.py:292`); the banner is wrong, the route is not.

The token length is not a constant — it carries the username, so `admin` is
shorter than the 304 measured for an 11-character user. Treat it as "a few
hundred characters", not a number to assert.

`POST /api/auth/token` is rate limited to 5/minute per IP; exceeding it
returns `429` with `MESH_E004`. After logging in, **delete the credentials
file**.

Programmatic clients (no `Origin` header) skip CSRF. Browser clients must
send the `mesh_silos_csrf` cookie value in the `X-CSRF-Token` header on every
`POST`/`PUT`/`DELETE` whose `Origin` is in `MESH_CORS_ORIGINS`
(`mesh_silos/backend/app.py:145-206`).

### 3.4 Frontend in development

```powershell
cd frontend
$env:NEXT_PUBLIC_MESH_API_URL = 'http://127.0.0.1:8000'
npm run dev
```

**[unverified]** — `npm run dev` was not started in this environment; the
variable's behaviour is read from `frontend/lib/api.ts:14`.

### 3.5 CLI smoke test (no server)

```powershell
python -m mesh_silos --help
python -m mesh_silos check-air-gap
python -m mesh_silos verify --out-dir out\probe
```

Verified `check-air-gap` output (note: the CLI guard blocks the call and the
command asserts it did):

```
[air-gap] network call refused as expected: URLError
[air-gap] OK — MESH_SILOS refused the network call.
```

Verified `verify` output on this machine. Note that the reasoner is off by
default now, so the run is decided by the deterministic workers alone and does
not depend on whether a GGUF happens to be on disk (the `DISABLED` banner is
coloured red in a real terminal):

```
[semantic_worker] semantic reasoner is DISABLED — no SEMANTIC evidence will be emitted and every promotion is decided by the deterministic workers alone.
                  To enable it: `mesh_silos weave --with-llm` (or set MESH_LLM_ENABLED=1).
                  Emergency kill-switch: MESH_LLM_DISABLED=1.
[verify] promotion counts: {'NO': 335, 'MATCH': 23, 'CANDIDATE_LIKELY': 5}
[verify] SLM arbitration: OFF (0 SEMANTIC evidence record(s)).
[verify] OK - 23 MATCH pair(s), 10 artefact(s) + sha256 written.
```

Those counts are the bundled synthetic fixture, so they are the numbers to
expect: **363 candidate pairs, 517 evidence records**, 23 of them promoted to
`MATCH`. They are stable across runs. `verify` exits 0.

Artefacts written to the out-dir (the 10 plus the chain-of-custody file):
`weave.json`, `id_crosswalk.csv`, `id_crosswalk.parquet`, `golden_records.csv`,
`fk_candidates.csv`, `temporal_windows.csv`, `validation_rules.yaml`,
`map.html`, `executive_summary.html`, `compliance_readiness.html`,
`artefacts.sha256`, plus `audit.jsonl`, `compliance/` (DPA, DPIA, annex_iv,
ens_readiness) and `fixtures/`.

Two of those are deliberately **not** byte-reproducible between runs:
`audit.jsonl` carries a timestamp and an ephemeral Ed25519 key, and the
`compliance/` documents embed their generation timestamp. The other 11
top-level artefacts are byte-for-byte identical across two runs — see
[README.md](../README.md) § Known limitations.

---

## 4. Health checks

All three were executed against a live `uvicorn` on `127.0.0.1:8731`.

### 4.1 `GET /healthz` — liveness, no auth

Plain text. Verbatim:

```
ok
```

It always returns the literal string `ok` (`mesh_silos/backend/app.py:608`). It proves
the process is serving; it proves nothing about dependencies.

### 4.2 `GET /version` — build + posture, no auth

```json
{"version":"0.8.60","outbound_network_blocked":true}
```

Two fields, deliberately. This used to publish `python` (an exact patch
version, and therefore a CVE-targeting hint) and `platform` for free; both
were dropped as finding F7 (`mesh_silos/backend/app.py:1370-1389`). If you were
inventorying a fleet from this endpoint, read the interpreter version from
`pip`/`python -V` on the host instead.

`outbound_network_blocked: false` means the air-gap guard is **not** in force
— i.e. `MESH_ALLOW_NETWORK` was set. It reports what the guard *is*, not what
the variable was set to.

### 4.3 `GET /healthz/deep` — dependency health, **auth required**

Without a token it answers `401` (verified). With one, captured here — the
token is a real one from `POST /api/auth/token`, and paths are elided:

```json
{
  "status": "ok",
  "version": "0.8.60",
  "checks": {
    "connectors": {
      "ok": true,
      "schemes": ["bigquery","csv","databricks","excel","file+csv","file+json",
                  "file+parquet","json","jsonl","ndjson","parquet","pq",
                  "snowflake","sqlite","sqlalchemy","sqlalchemy+mssql",
                  "sqlalchemy+mysql","sqlalchemy+oracle",
                  "sqlalchemy+postgresql","tsv","xlsx","xlsx+file"],
      "unavailable": {}
    },
    "llm": {
      "ok": true,
      "available": false,
      "reason": "llama_cpp_not_installed",
      "hint": "install with 'pip install llama-cpp-python' (needs CMake + a C compiler). MESH_SILOS still runs without it; only the semantic worker is skipped.",
      "model_present": true
    },
    "air_gap": {
      "ok": true,
      "enforced": true,
      "guard_installed": true,
      "escape_hatch": null,
      "MESH_ALLOW_NETWORK": false
    },
    "out_dir": { "ok": true, "path": "...\\out", "writable": true },
    "auth": {
      "ok": true,
      "db": "...\\auth.sqlite",
      "db_exists": true,
      "secret_pinned": false,
      "note": "MESH_API_SECRET is unset: a random per-process secret is generated, so every restart invalidates all issued tokens. Set it for any deployment that must survive a restart."
    }
  }
}
```

How to read it (`mesh_silos/backend/observability.py:205-297`):

- `status` is `degraded` only when the **connector registry is empty** or
  **the out-dir is not writable**. An absent LLM is *not* degraded.
- `llm.available=false` with `model_present=true` means the GGUF is on disk
  and the Python binding is missing. `model_present=false` means the file is
  missing too.
- `auth.note` is the warning you most want in an alert: it is non-null when
  `MESH_API_SECRET` is unset, i.e. tokens die on every restart.
- Every probe degrades to data; the endpoint never 500s.

### 4.4 `GET /metrics` — Prometheus text, **no auth**

Verbatim (abridged in the middle; the shape is the point):

```
# HELP mesh_silos_http_requests_total Number of HTTP requests handled by the MESH_SILOS backend.
# TYPE mesh_silos_http_requests_total counter
mesh_silos_http_requests_total_total{method="GET",path="/healthz",status="200"} 1
mesh_silos_http_requests_total_total{method="GET",path="/version",status="200"} 1
mesh_silos_http_requests_total_total{method="GET",path="/healthz/deep",status="401"} 1
mesh_silos_http_requests_total_total{method="POST",path="/api/auth/token",status="200"} 1
mesh_silos_http_requests_total_total{method="GET",path="/healthz/deep",status="200"} 1
# HELP mesh_silos_http_request_duration_seconds Latency of HTTP requests handled by the MESH_SILOS backend.
# TYPE mesh_silos_http_request_duration_seconds histogram
mesh_silos_http_request_duration_seconds_bucket{method="GET",path="/healthz",le="0.005"} 0
...
mesh_silos_http_request_duration_seconds_bucket{method="GET",path="/healthz",le="inf"} 1
mesh_silos_http_request_duration_seconds_sum{method="GET",path="/healthz"} 0.029969
mesh_silos_http_request_duration_seconds_count{method="GET",path="/healthz"} 1
# HELP mesh_silos_reasoner_calls_total Number of LLM reasoner invocations and their outcome.
# TYPE mesh_silos_reasoner_calls_total counter
# HELP mesh_silos_connector_open_total Connector-open outcomes.
# TYPE mesh_silos_connector_open_total counter
```

Counters with no observations are **not** emitted as series (the last two
headers have no samples) — alert on absence-with-age, not on zero.

Note the exported name is `mesh_silos_http_requests_total_total`: the metric is
named `..._total` and the renderer appends `_total` again. Prometheus will
reject that name as invalid if you point a real scraper at it. This is a
bug in `mesh_silos/backend/observability.py`, recorded here rather than fixed.

Metrics are **in-process counters** (`mesh_silos/backend/observability.py:1-16`): they
reset on restart and are not shared between workers.

### 4.5 Suggested monitoring

| Alert | Source |
| --- | --- |
| process alive | `GET /healthz` != `200` |
| degraded | `GET /healthz/deep` → `status != "ok"` |
| secret not pinned | `/healthz/deep` → `checks.auth.note != null` |
| artefacts unwritable | `/healthz/deep` → `checks.out_dir.writable == false` |
| air-gap off | `/version` → `outbound_network_blocked == false` |

---

## 5. Diagnosis

| Symptom | Likely cause | Action |
| --- | --- | --- |
| `ModuleNotFoundError: No module named 'fastapi'` | the package was installed without its declared dependencies (e.g. `--no-deps`, or a partial wheel) | `pip install -e .` — `fastapi` is a declared runtime dependency (§1.2), so this should not happen on a clean install |
| `ModuleNotFoundError: No module named 'llama_cpp'` | optional LLM binding absent | Expected. Either `pip install llama-cpp-python` or ignore: the semantic worker is skipped. See §5.1. |
| `OSError: silos: outbound sockets are blocked` | air-gap guard is working as designed | Do nothing. If you genuinely need egress (cloud connectors), set `MESH_ALLOW_NETWORK=1` and accept the loss of the air-gap property. |
| `429` on `/api/auth/token` | 5 attempts/min/IP exceeded | Wait 60 s, or raise `MESH_AUTH_RATELIMIT_MAX`. |
| `401` on `/healthz/deep` | no/invalid bearer token | Re-issue the token. If tokens stop working after every restart, `MESH_API_SECRET` is unset. |
| `403 {"error":{"code":"MESH_E008"...}}` | CSRF token missing/invalid | Browser client: send the `mesh_silos_csrf` cookie value in `X-CSRF-Token`. See §3.3. |
| `401 {"error":{"code":"MESH_E004"...}}` | missing/invalid `Authorization` header | `Authorization: Bearer <token>`, not the raw token. |
| `400 MESH_E001` "Path outside the configured data root(s)" | silo path escapes `MESH_DATA_ROOT(S)` | Add the real root to `MESH_DATA_ROOTS` (`;`-separated on Windows). |
| `400 MESH_E001` "Scheme ... not allowed" | connector URI scheme not in the allow-list | `csv tsv json parquet sqlite file+csv xlsx excel postgres postgresql mysql mssql oracle snowflake bigquery databricks` (`mesh_silos/backend/app.py:443-447`). |
| `SQLAlchemy is required for the SQL connector...` in `/healthz/deep` | `SQLAlchemy` import failed | Usually a genuine install problem despite being a declared dep. `pip install "SQLAlchemy>=2.0"`. |
| `Model load failed` / no semantic worker | LLM unusable | See §5.1. |
| The UI renders data but it is **not yours** | `NEXT_PUBLIC_MESH_API_URL` unset → `/api/...` 404 → silent fallback to demo fixtures | Set the variable and rebuild (`frontend/lib/api.ts:16-24`). |
| Launcher says "No built frontend found" | `frontend/out` absent | `cd frontend && npm run build` (needs `output: "export"`, already set in `next.config.ts`). |
| `python -m mesh_silos.launcher` prints "API only on :<port>" despite a build | `MESH_FRONTEND_OUT` is set but the path has no `index.html` | Fix the variable or unset it (`mesh_silos/launcher.py:78-85`). |
| `413` / `MESH_E003` on intake | body over `MESH_REQUEST_MAX_BYTES` (5 MiB) | Raise it, or split the file. |
| `404` on `/{artefact}` | artefacts not generated yet, or wrong `MESH_OUT_DIR` | `GET /artifacts` lists what exists. |
| Tests fail with `NameError: app` in `tests/unit/test_launcher.py` | ordering-dependent test, only when another module reloads `mesh_silos.backend.app` and you also export `MESH_ALLOW_NETWORK` in the shell | Unset `MESH_ALLOW_NETWORK` for the unit run, or run the file on its own. Verified on 3.11.15: 928 passed / 11 skipped / 2 xfailed with it unset. |

### 5.1 "The LLM does not load"

`GET /healthz/deep` → `checks.llm`, or from Python:

```python
from mesh_silos.slm.reasoner import SemanticReasoner
r = SemanticReasoner()
print(r.diagnostics())          # machine-readable
print(r.diagnostics_report())   # one line for humans
```

Real output on this machine (`llama_cpp` absent, GGUF present):

```
LLM unavailable: llama_cpp_not_installed | install with 'pip install llama-cpp-python' (needs CMake + a C compiler). MESH_SILOS still runs without it; only the semantic worker is skipped.
```

```python
{'ready': False,
 'reason': 'llama_cpp_not_installed',
 'hint': "install with 'pip install llama-cpp-python' (needs CMake + a C compiler). MESH_SILOS still runs without it; only the semantic worker is skipped.",
 'model_path': './models/EuroLLM-1.7B-Instruct.Q4_K_M.gguf',
 'model_present': True}
```

The five `reason` values and their fixes (`mesh_silos/slm/reasoner.py:73-104`):

| `reason` | Meaning | Fix |
| --- | --- | --- |
| `llama_cpp_not_installed` | the binding is not importable | `pip install llama-cpp-python` |
| `llama_cpp_no_wheel` | no prebuilt wheel for this Python/OS | use a supported Python, or build from source with CMake + a C toolchain |
| `build_toolchain_missing` | the build failed on missing CMake/compiler | install CMake and a C compiler |
| `model_file_missing` | the GGUF is not where the search expects it | place the GGUF at `model_path`, or set `MESH_LLM_MODEL_PATH` (see `tools/download_model.py`) |
| `model_load_failed` | anything else | read `model_path` and the backend log |

`mesh_silos model info` gives the short form (verified):

```
model_path = ./models/EuroLLM-1.7B-Instruct.Q4_K_M.gguf
exists     = True
health     = False
```

It does **not** print the reason — use `diagnostics_report()` for that.

---

## 6. Backups and recovery

### 6.1 What is state

| Path | Default | What lives there | Backup? |
| --- | --- | --- | --- |
| `MESH_AUTH_DB` | `./.silos/auth.sqlite` | users, Argon2id hashes, roles | **Yes — this is the only irreplaceable state.** |
| `MESH_OUT_DIR` | `./out/api` | weave results, crosswalks, compliance docs, `*.sha256` | **Yes if the artefacts matter.** Regenerable, but expensive. |
| `MESH_INTAKE_DIR` | `./data/intake` | operator-written YAML drafts | Yes if operators use `/intake/save`. |
| `mesh_silos.json` | `./mesh_silos.json` | registered silos for the CLI | Yes (small). |
| `<MESH_AUTH_DB dir>/bootstrap-credentials.txt` | — | the generated first password | **No.** Delete after first login. |
| `MESH_DATA_ROOT` | `./data` | **the customer's source data** | Not MESH_SILOS's job. |

Everything else is derived: `weave.json`, crosswalks and the map are
recomputable from the silos.

### 6.2 Backup

SQLite is a single file; use SQLite's own backup so you never copy a torn
page. With the server **stopped** a plain copy is fine; with it running:

```powershell
$env:MESH_AUTH_DB = 'C:\silos-data\auth.sqlite'
python -c "import sqlite3,os; src=sqlite3.connect(os.environ['MESH_AUTH_DB']); dst=sqlite3.connect(r'C:\backup\auth.sqlite'); src.backup(dst); dst.close(); src.close()"
Copy-Item -Recurse C:\silos-data\out C:\backup\out-<date>
```

Verify before you trust it:

```powershell
python -c "import sqlite3; c=sqlite3.connect(r'C:\backup\auth.sqlite'); print(c.execute('PRAGMA integrity_check').fetchone()); print(c.execute('SELECT username,role FROM users').fetchall())"
```

### 6.3 Restore

1. Stop the service.
2. Put `auth.sqlite` back at `MESH_AUTH_DB`.
3. Restore `MESH_OUT_DIR`.
4. **Restore `MESH_API_SECRET` exactly.** Tokens are signed with it; a
   different value does not invalidate the users, it just makes every
   previously issued token invalid (users log in again). Nothing is lost —
   but if you changed it, say so in the handover.
5. Start, then confirm `/healthz/deep` reports `checks.auth.db_exists: true`
   and `secret_pinned: true`.

Losing `auth.sqlite` is not catastrophic: delete it, restart, and bootstrap
again with a fresh `admin` + a new password file.

---

## 7. Hardening / known limits

### 7.1 What is already enforced

- Air-gap by default: outbound sockets are blocked at import unless
  `MESH_ALLOW_NETWORK=1`.
- Argon2id password hashing (`time_cost=3`, `memory_cost=64 MiB`,
  `parallelism=4` — `mesh_silos/backend/auth.py:91-93`).
- HS256 tokens with `iat`/`nbf`/`exp`/`aud`/`iss`/`jti`.
- Security headers on every response: CSP, HSTS, `nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy`, COOP, CORP (`mesh_silos/backend/app.py:86-135`).
- URI scheme allow-list + path-traversal containment via
  `Path.resolve()`/`relative_to` (`mesh_silos/backend/app.py:451-553`).
- 5 MiB request cap; rate-limited login; CSRF double-submit for browsers.
- SHA-256 chain-of-custody over emitted artefacts (`*.sha256`), optional
  Ed25519 signing of the audit log.

### 7.2 Known limits — read before you promise this to anyone

1. **Single process only.** The job queue, the auth rate limiter, the
   metrics registry and the reasoner cache are all in-process
   (`mesh_silos/backend/jobs.py`, `mesh_silos/backend/app.py:300`, `mesh_silos/backend/observability.py`,
   `mesh_silos/slm/reasoner.py`). Run exactly **one** uvicorn worker. The
   in-memory rate limiter and the counters do not survive `--workers N`.
2. **Not multi-tenant.** One `users` table, one project, one `mesh_silos.json`.
   There is no row-level scoping; every authenticated user sees the same
   project. `mesh_silos/backend/auth.py:105-107` says to swap the store for your IdP.
   Roles are only `steward` vs read.
3. **The air-gap guard is a monkey-patch, not a sandbox.** It patches
   `socket.create_connection`, `socket.socket.connect`, `connect_ex`,
   `getaddrinfo` and (since the UDP gap was closed) `sendto`/`sendmsg`
   in-process; all of those now raise `AirGapViolation` on a non-loopback
   destination. What it is *not* is a sandbox: it does not stop a child
   process, a C extension or a vendored library with its own networking, and
   `UNGUARDED_ENTRY_POINTS` (`mesh_silos/security/air_gap.py:120`) names the name
   resolvers deliberately left open — `gethostbyname`, `gethostbyname_ex`,
   `gethostbyaddr`, `getnameinfo`. It is a strong smell-test, not a security
   boundary — run the box on an isolated network if that matters.
4. **Secrets in the environment.** `MESH_API_SECRET` and
   `MESH_BOOTSTRAP_PASSWORD` are plain env vars; they land in
   `/proc/<pid>/environ`, `docker inspect`, and CI logs if you are careless.
   `MESH_AUDIT_PRIVATE_KEY_PEM` is PEM-in-an-env-var — the same problem.
5. **`MESH_AUDIT_PRIVATE_KEY_PEM` unset ⇒ the audit-log key is regenerated
   on every restart** (`signed_audit_log.py:61-66`), so previously signed
   entries cannot be verified after a restart. Pin it.
6. **The frontend cannot reach the API in the default launcher setup.**
   The UI calls `/api/...` by default, the API serves `/...`, and the
   launcher mounts the UI at `/`. Verified under the launcher:
   `GET /api/overview` → `404`, `GET /overview` → `401` (i.e. the backend
   route exists, the `/api` prefix does not). Because `tryFetch` swallows
   the failure, **the UI silently shows demo fixtures**. Until there is a
   rewrite/proxy, build with
   `NEXT_PUBLIC_MESH_API_URL=http://127.0.0.1:<port>` or run
   `npm run dev` pointed at the backend. The UI does display an
   "unverified" badge when it falls back, but it is easy to miss.
7. ~~**`ruff format --check` on a OneDrive-synced checkout.**~~ — **no longer
   part of the gate.** `ruff format` was withdrawn in 0.8.37: it was red on 66
   files, formatting them buried a security fix in ~1400 unrelated lines, and
   it moves lines, which invalidated 29 `file:line` citations. The gate is the
   linter only. Line-ending churn under OneDrive sync can still show up in
   `git diff --stat`; it just does not fail CI any more.
8. **The exported Prometheus counter name is malformed**
   (`mesh_silos_http_requests_total_total`), so a real Prometheus scrape will
   reject it. `/metrics` is fine for eyeballing and for a text-file
   collector; it is not drop-in compatible today.
9. ~~**`pyproject.toml` version ≠ `mesh_silos.__version__`.**~~ — **closed.**
   Both are bumped in the same commit and were re-measured in agreement
   (`0.8.37`). `/version` and `/healthz/deep` now report that same value, so
   they are usable for fleet inventory. Read the live number rather than this
   document: `python -c "import mesh_silos; print(mesh_silos.__version__)"`.
10. **The optional `llama-cpp-python` may need a compiler.** The five
    "undeclared" runtime dependencies this item used to warn about are all
    declared now (§1.2), so installing the distribution serves the API
    unaided — `pip install "mesh-silos[all]"`, never the bare `mesh_silos`,
    which is a different package on PyPI.
    Air-gapped installs should still pre-build wheels (`pip wheel -w vendor .`)
    — the repo already ships a `vendor/` directory for this purpose.
11. **`MESH_DATA_ROOTS` uses `os.pathsep`** — `;` on Windows, `:` on POSIX.
    A Windows path containing `:` (`C:\data`) is fine as a *value* but the
    separator is the platform's.

---

## 8. CI gate

```powershell
python tools/ci.py lint          # ruff check (linter only; no ruff format)
python tools/ci.py unit          # pytest tests/unit
python tools/ci.py integration   # pytest tests/integration
python tools/ci.py frontend      # npm run lint + tsc --noEmit + npm run build
python tools/ci.py all           # lint + unit + integration
python tools/ci.py all --keep-going
```

This script **is** the gate. There is no hosted CI to run it for you, so a
green run here is the whole of the check. It exits non-zero on the first failing
step; there is no `|| true` and no `continue-on-error`.

Verified on this machine:

- `python tools/ci.py unit integration` → `PASS unit (exit 0)`,
  `PASS integration (exit 0)`.
- `.venv\Scripts\python.exe -m pytest tests/unit -q` (Python 3.11.15, with
  `llama_cpp` 0.3.35 installed) → `928 passed, 11 skipped, 2 xfailed`.
  The skips are absent optional drivers (snowflake, databricks, bigquery,
  `psycopg`) plus one Windows-only env-casing test — not LLM tests.
- `.venv\Scripts\python.exe -m pytest tests/integration -q` → `389 passed,
  4 skipped`.
- The `make test` equivalent (`python scripts/run_tests.py -v`) →
  `1317 passed, 15 skipped, 2 xfailed`.
- `npx tsc --noEmit` → exit 0. `npm run build` → exit 0, 13 static routes
  prerendered.
- `npm run lint` → **exit 1**, 13 problems (5 errors, 8 warnings).
  The gate reports this as a failure; that is the gate working.
