# Roadmap

Ordered by "what breaks the product versus what merely annoys". The one-day
column is what can be finished and verified in a single working session; each
item is written so it has a **check** at the end, because an improvement
without a check is a hope.

This file was written after finding three production bugs by running the
product rather than reading it (see *Found by doing this* at the bottom). The
ordering reflects that: the items at the top are the ones that have already
bitten once.

---

## One day

### 1. Make the CSP/export mismatch impossible to miss — 2 h

**The problem.** `backend/csp_hashes.json` is a derived artefact: Next.js writes
a fresh build-id into every build, so the inline-script hashes change on every
`npm run build`. `scripts/build_ui.py` regenerates the file and `--check`
verifies it. But the two commands an operator actually runs —
`python -m silos_mesh` and `uvicorn silos_mesh.serve:app` — mount whatever
export is on disk and never compare it against the hashes they load. The
result, measured: **every route renders "Checking your session…" forever**, the
console shows `Executing inline script violates … script-src`, and nothing in
the server log says why.

**Do.** In `silos_mesh/launcher.py::_mount_static`, after resolving the static
dir, hash the inline scripts of the export (reuse `tools/csp_hashes.py::
scan`) and compare against `backend/app.py::_CSP_SCRIPT_HASHES`. On mismatch:
log one `ERROR` naming the command to run (`python scripts/build_ui.py`) and
include the count of unmatched hashes. Do **not** fail closed — an API-only
start is legitimate — but never start silently with a UI that cannot hydrate.

**Check.** `python -m pytest tests/unit/test_csp_export_match.py -q` — a test
that copies a doctored HTML file into a temp export and asserts the warning is
emitted, and asserts silence on the real one.

### 2. Pin the timestamp unit in a test — 45 min

**The problem.** The API sends epoch **seconds** (Python `time.time()`); JS
`new Date()` takes **milliseconds**. Every clock in the UI rendered 1970. It
was fixed by routing all formatting through `frontend/lib/time.ts::toDate`,
but nothing stops the next endpoint from sending milliseconds.

**Do.** Add `frontend/scripts/verify-time.mjs` (same shape as the existing
`verify-auth.mjs`) covering: seconds, milliseconds, ISO string, `null`, and a
value that is *just* below the 1e12 boundary. Add a Python test that asserts
`/api/overview`, `/api/jobs` and `/api/audit` return `ts`/`started_at`/
`finished_at`/`last_run_at` in a sane epoch range (1e9–1e10), so a switch to
milliseconds fails loudly.

**Check.** Both scripts exit 0; deliberately changing one endpoint to
`time.time() * 1000` makes the Python test fail.

### 3. Pin the `/api/audit` response shape — 45 min

**The problem.** The endpoint returns `{items, total, offset, limit, …}` and
`frontend/lib/api.ts` typed it as a bare array, so two callers did
`entries.filter(…)` on an object. The Audit page died with
`TypeError: g.filter is not a function` and rendered blank; the topbar's audit
drawer failed silently behind a toast.

**Do.** Add a serialisation test that asserts the response has exactly the keys
`AuditPage` declares (and vice versa), so a field added on one side and not the
other is a test failure rather than a blank screen.

**Check.** `python -m pytest tests/integration/test_audit_response_shape.py -q`.

### 4. Screenshot smoke test — 1 h

**The problem.** All three bugs above were invisible to 1353 passing tests. Each
one needed a real browser.

**Do.** Promote the ad-hoc harness used to produce the screenshots into
`tools/_smoke_ui.py` (or `.mjs`): start the app, register two fixture silos, run
a weave, then load every route and fail if any of these is true — a console
`error`, an uncaught `pageerror`, a body text shorter than N characters, or the
string `1970`. It needs no assertions about layout, only about *not being
broken*, which is exactly the class that escaped.

**Check.** It exits non-zero on the pre-fix code when run against a build
without the audit-page fix.

### 5. `translation_tables/` from the CLI — 1 h

**The problem.** The folder is created and left empty when the export runs from
the CLI, because the CLI never passes a `fetch_values` provider. It works when
a caller supplies one (verified: 19 CSVs). A folder that exists and is empty
looks like a bug even when it is "not configured".

**Do.** Either wire a default provider from the registered silos (the value
sets are already profiled and cached), or make the CLI write a
`translation_tables/README.txt` that names the flag which would populate it.
The second is smaller and does not risk a behaviour change in the export path.

**Check.** A CLI export either produces CSVs or a file that explains why not —
never an empty directory.

### 6. Decide what to do about `diskcache` — 1 h

**The problem.** `pip-audit` reports `PYSEC-2026-2447` against `diskcache
5.6.3`. It arrives as a **hard transitive dependency of `llama-cpp-python`**
(`Requires-Dist: diskcache>=5.6.1`), SILOS never imports it, and the advisory
has **no fixed version**, so there is nothing to upgrade to. The security
workflow ignores that one ID, and the reason is recorded in the workflow.

**Do.** Establish whether the vulnerable code path is reachable when the
vendored engine loads a local `.gguf` (it is a cache layer for remote model
downloads, which the air-gap forbids). Then either (a) drop
`llama-cpp-python` from `[llm]` and load `libllama` through the vendored
`ctypes` binding alone, or (b) write the conclusion into `SECURITY.md` so the
gap is documented rather than only ignored in CI.

**Check.** `SECURITY.md` either no longer lists the gap, or lists it with the
reachability argument.

### 7. Pin Hugging Face revisions in the training path — 1 h

**The problem.** Bandit's B615 fires 6 times on `slm/train/qlora.py`,
`slm/train/merge.py` and `fixtures/download_model.py`: a base model or dataset
is fetched without pinning a commit, so a re-tagged `main` changes what is
fetched. Skipped in `.bandit` with the reason written down, not fixed.

**Do.** Add a `revision` field to the training config, defaulting to the commit
SHA of each artefact, and pass it to `from_pretrained` / `load_dataset`. Needs
the SHAs; a wrong value breaks the download, so it must be verified on a host
with the weights.

**Check.** Bandit runs with B615 removed from `.bandit` skips and stays green.

---

## Next

* **Stale docs.** `docs/USER_GUIDE.md` still says "Sprint 1", `docs/RUNBOOK.md`
  pins `0.8.37`, and `docs/ANTI_SLOP.md` rule 6 refers to an opt-in that no
  longer exists. All three are the kind of thing a reader notices and a
  maintainer stops seeing.
* **`out/` is a scratch magnet.** Every verification run drops a directory
  there. It is gitignored, so it cannot leak, but nothing prunes it either.
* **Test count asserted by `tests/unit/test_readme_truth.py`.** That test keeps
  the README honest, and it also means the README must be edited in lockstep
  with the suite. Worth keeping; worth knowing.

## Later

* **Signed releases.** `tools/sign_release.py` exists; nothing enforces that a
  tag is signed or that the artefact matches a published digest.
* **Branch protection + required checks.** A repository setting, not a file:
  require `lint`, `unit`, `integration`, `security` and `engine` before merge
  to `main`, and require signed commits. This is the one VCS capability that
  cannot be expressed in a commit.
* **Multi-platform packaging.** The `engine` CI job proves the baked engine on
  ubuntu, macOS and Windows. Producing *signed wheels* per platform is a
  release-pipeline job that does not exist yet.

---

## Found by doing this

Three bugs, all user-visible, none caught by 1353 passing tests. Recorded
because they are what the ordering above is based on:

| Bug | Symptom | Where |
| --- | --- | --- |
| Stale CSP hashes | Every page stuck on "Checking your session…" — the app looked completely broken | `backend/csp_hashes.json` vs the built export |
| `/api/audit` shape drift | Audit page blank, `TypeError: g.filter is not a function`; audit drawer failed silently | `frontend/lib/api.ts:getAuditLog` |
| Seconds treated as milliseconds | Every date in the UI read **21/01/1970** | `new Date(ts)` in `app/audit`, `app/page`, `app/observability`, `components/topbar` |

The common thread: **the frontend was developed against fixtures and the
backend changed underneath it.** Fixture-shaped data passes type checks and
renders; only the real server exposes the disagreement. That is the argument
for item 4.
