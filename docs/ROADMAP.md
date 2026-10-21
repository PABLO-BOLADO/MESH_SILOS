# Roadmap

Ordered by "what breaks the product" versus "what merely annoys", and every item
names the **check** that will tell you it is done. An improvement without a
check is a hope.

This file was written after finding four defects by *running* the product rather
than reading it. The ordering reflects that, and the four are recorded at the
bottom because they are the reason for the ordering.

---

## Done — 0.8.61

### ✅ 1. Make every number on screen name the set it counts

**The defect.** Six separate places printed a figure that described a different
set than a reader would assume, and none of them threw, failed a type, or looked
wrong in a screenshot:

| Screen | It said | It meant |
| --- | --- | --- |
| Evidence map | "Every match decision the orchestrator produced", badge `100 edges` | the endpoint's default page of 100, of 335 |
| Review queue | `Queue size 300` | the first 100 rows, minus two verdicts |
| Review queue | "pending" | pending *within the loaded page* |
| Audit log | "N entries", first page | the **oldest** N of a mirror that evicts from the front |
| Topbar drawer | "The last 15 orchestrator decisions" | 15 entries from the *middle* of the retained window |
| Overview | "Matches 46 of 670 pairs" | every run summed; the Crosswalk next to it lists 335 |

**Done.** `/api/pairs` returns `total`, `matched` and server-side `facets`, and
filters by `silo` and by a **set** of verdicts server-side. `/api/audit` gained
`order=oldest|newest` and refuses anything else with `MESH_E011`. The Overview
separates the latest run (`promotion_counts`) from the lifetime figure
(`promotion_counts_cumulative`, with `runs_counted` to explain the gap). Every
screen that caps or pages says so, in the badge, the subtitle or a banner.

**Check.** `out/_shots/verify-pages.cjs` — drives the real app in a real browser
and asserts what each screen *says* against what the API returns: 24 assertions,
including a second weave to prove the Overview does not inflate. Plus
`tests/integration/test_backend_e2e.py` (set total == sum of members; Overview
counts == Crosswalk total; a re-run does not double the headline) and
`tests/integration/test_zz_audit_and_time_contract.py` (the two orders partition
one set; an unknown order is refused).

### ✅ 2. Stop the two divergences that had drifted apart

**The defect.** `distribution_worker` and `temporal_worker` each carried a
private Jensen-Shannon implementation, and both were wrong: identical
distributions with different row counts scored **33.2193** and **-0.3322**
instead of 0, and *disjoint* distributions scored **0.0** — indistinguishable
from equal ones. The negative half reached `score = 1 - (jsd + ljsd)/2`, giving
an `Evidence.score` of **1.439**, outside the contract the type documents. 28
spurious pairs on the synthetic bank (363 → 335). The same shape existed one
layer up, where three pages each declared their own verdict badge tone.

**Done.** `mesh_silos/matching/divergence.py` is the single implementation; the
workers re-export it. `frontend/lib/evidence.ts` owns the verdict vocabulary —
tone, gloss, display order, and the promotion rules themselves.

**Check.** `tests/unit/test_jensen_shannon.py` (55 tests, parametrized over all
three entry points: range, symmetry, the 0/1 anchors, monotonicity, empty sides,
explicit-zero keys, hash-seed determinism) and
`frontend/scripts/verify-evidence.mjs` (52 assertions, including that the tones
and glosses are complete and distinct). Both run in CI.

### ✅ 3. Show the evidence, not the score

**The defect.** Both pair tables led with `best_score` in a column headed
"Score". Measured on the synthetic bank, `NO` pairs reach **1.340** and `MATCH`
pairs sit as low as **1.000** — the number does not separate the classes, and
printing it under that heading invites exactly the wrong conclusion.

**Done.** The column is "Why": the decisive evidence as chips with a one-clause
gloss, the verbatim worker rationale, and — on the Crosswalk — an expandable
dossier with every evidence record's worker id, score and scalars.

**Check.** `frontend/scripts/verify-evidence.mjs` asserts the verdict rules
reproduce `CandidatePair.promotion` case by case (21 cases), that sentences are
readable, and that a pair whose evidence contradicts the API's verdict is
*reported* rather than smoothed over.

---

## Done — 0.8.60

### ✅ 1. Make the CSP/export mismatch impossible to miss

**The defect.** `mesh_silos/backend/csp_hashes.json` is derived: Next.js writes a fresh
build-id into every export, so the inline-script hashes change on every
`npm run build`. Nothing compared the policy a running server had *loaded*
against the export it was *serving*. Measured: **12 of 14** hashes matched
nothing in the build being served. `script-src` then blocks Next's hydration
bootstrap, React never hydrates, and **every route renders "Checking your
session…" forever** — with `/healthz` answering 200 and nothing in any log.

**Done.** `mesh_silos/launcher.py::_csp_coverage_warning` hashes the export it
is about to mount and compares it against the loaded policy. On drift it prints
an `ERROR` naming the count and the exact command that fixes it, from both
entry points (`launcher.main` and `mesh_silos.serve`). It does **not** refuse to
start: an API-only deployment is legitimate.

Along the way the hashing itself moved to `mesh_silos/security/csp.py`, because
the runtime needed the same answer as the build tool and two copies of a
security control that can silently disagree is the failure being fixed.
`tools/csp_hashes.py` is now a thin CLI over it.

**Check.** `pytest tests/unit/test_csp_export_match.py` — 12 tests, both
directions: it must warn on a doctored export *and* stay silent on the real one,
so it cannot become noise an operator learns to scroll past. Verified live: a
`npm run build` produced the drift and the guard reported `12 of 14`.

### ✅ 2. Pin the timestamp unit

**The defect.** The API sends epoch **seconds** (Python `time.time()`); JS
`Date` takes **milliseconds**. `new Date(1792058029.68)` is 21 January 1970,
which is what every clock in the interface rendered. No type checker can see
it: both are `number`, and both are legal inputs to `Date`.

**Done.** `frontend/lib/time.ts` is the one place that decides the unit, by
magnitude rather than by trusting the caller, and every call site
(`app/audit`, `app/page`, `app/observability`, `components/topbar`) goes
through it.

**Check.** Two, at the two layers that can see it.
`frontend/scripts/verify-time.mjs` — 23 assertions on the real shipped module,
including the historical value, the 1e12 boundary in both directions, ISO
strings, absent values, and durations. And
`tests/integration/test_audit_and_time_contract.py` asserts `/api/overview`,
`/api/jobs` and `/api/audit` keep emitting seconds, so a future change to
milliseconds fails loudly.

### ✅ 3. Pin the `/api/audit` response shape

**The defect.** The endpoint returns `{items, total, offset, limit, …}` and
`frontend/lib/api.ts` typed it as a bare `AuditEntry[]`, so two callers did
`entries.filter(…)` on an object. The Audit page died with
`TypeError: g.filter is not a function` and rendered blank; the topbar's audit
drawer failed silently behind a toast.

**Done.** `getAuditLog()` returns an `AuditPage`, and both callers read
`.items`.

**Check.** `tests/integration/test_audit_and_time_contract.py` asserts the key
set **in both directions** — a field added on one side and not the other fails
here rather than in a browser console.

### ✅ 4. A real browser loads the real UI

**The defect.** All three defects above were invisible to 1393 passing tests.
Each needed a browser.

**Done.** `tools/_smoke_ui.py`. It starts a real `uvicorn mesh_silos.serve:app`
with a throwaway data root, registers a fixture silo, and renders every route in
headless Chrome via `--dump-dom`, which prints the DOM **after** JavaScript has
run — that is what makes it dependency-free.

The signal is a *silence*, not a string: `SessionGuard` is a client component,
so the prerendered HTML of `/` already contains the splash. What the splash
means is "JavaScript did not run". A hydrated guard with no token redirects to
the sign-in page instead, and `/login/` must contain a password field — which
the prerendered HTML does not have, so it cannot pass vacuously.

It skips with a loud message, and exit 0, when no browser is present: an
air-gapped CI must not need a network download to build.

**Check.** Verified in both directions, which is the only way to trust it:
with the policy deliberately corrupted the DOMs fell from ~31 000 to ~12 000
characters and the tool exited **1**; restored, it exited **0**.

### ✅ 5. Run the frontend harnesses that already existed

**The defect.** `frontend/scripts/verify-auth.mjs` was committed, documented
nowhere, and run by nothing. It was **failing on `main`**: a later change made
`startWeave` reject on a 401 so the mutation cannot report a success that did
not happen, and the harness still called it unguarded. An unawaited rejection
killed the process. Nobody noticed for however many releases, because nothing
executed it.

**Done.** The harness catches and asserts the rejection — the throw is half of
the documented contract, so it is now tested rather than tolerated. Both
harnesses are wired into `tools/ci.py frontend`, so the frontend CI job runs
them from now on.

**Check.** `python tools/ci.py frontend` → `PASS frontend (exit 0)`, running
lint, typecheck, build, `verify-auth.mjs` (41 checks) and `verify-time.mjs`
(23 checks).

### ✅ 6. Documentation that describes the current build

**The defect.** `docs/USER_GUIDE.md` was titled *"Sprint 1"* and quoted numbers
from **0.8.37** — sixteen releases stale, and it is the first document a user
reads. `docs/RUNBOOK.md` pinned `0.8.37` in its "current state" examples.
`docs/ANTI_SLOP.md` rules 6 and 8 still said *"(Sprint 2.)"* for a payroll
exclusion that shipped and an SBOM path that exists. And **five documents were
linked from nowhere at all**, so nothing pointed a reader at them and nothing
noticed when they rotted.

**Done.** `USER_GUIDE.md` rewritten against 0.8.59 — the five things you
actually do, the real CLI surface verified against `--help`, the artefact table,
and a "what it does not do" section. `RUNBOOK.md` examples updated (historical
mentions left alone, because they are history). `ANTI_SLOP.md` rules 6 and 8
corrected, and two rules added: *every `file:line` citation must resolve to the
symbol it names*, and *a user-visible defect found by running the product gets a
check at the layer that can see it*. The README gained a **Documentation**
index covering every file, and the orphaning is called out in it.

**Check.** Every document in `docs/` is linked from the README's index;
`tests/unit/test_readme_truth.py` keeps the README's numbers honest.

---

## Next

* **~~`out/` is a scratch magnet.~~** Closed in BACK-B3: `mesh_silos verify` now
  reports how many earlier run directories sit beside the new one and which is
  the oldest, and prunes only with `--keep-last N`. Deleting by default in a
  product whose output is evidence was the decision to avoid, so the default
  reports and removes nothing.
* **Branch protection + required checks.** A repository setting, not a file:
  require `lint`, `unit`, `integration`, `security` and `engine` before merge to
  `main`, and require signed commits. This is the one VCS capability that cannot
  be expressed in a commit — it has to be configured on the host.
* **~~`translation_tables/` from the CLI.~~** Closed in BACK-B3, by the second of
  the two options and for a measured reason: wiring a default provider from the
  profiled value sets costs 1.5 % of a weave but would ship NIFs, e-mails and
  IBANs, because the writer groups every MATCH pair with no type filter (19
  concepts on the bundled bank, all identifiers), and `export` could not join in
  without serialising those values into `weave.json`. The directory now carries a
  `README.txt` saying what would populate it, and `GET /api/artifacts` reports it
  as a missing group rather than counting the explanation as a table.
* **Two of the three frontend pages still have no contract test.** ~~`/map` is
  done~~ (`tests/integration/test_graph_contract.py` pins the `/api/graph` payload
  in both directions, plus the invariant that every edge endpoint resolves to a
  node — `deriveDbLinks` skips one silently otherwise). ~~`/review` and `/intake`
  remain.~~ **Closed in BACK-B4**: `tests/integration/test_review_and_intake_contract.py`
  (20 tests) pins both write paths, and pinning them found the intake receipt
  describing a file that was not on disk (fixed).
* **`verify-auth.mjs` covers no component.** It exercises shipped TypeScript, but
  not React: effect wiring in `SessionGuard`, `SignOutButton` and the login form
  is unverified. `_smoke_ui.py` now covers the hydration half of that gap, and
  `tools/_browser_journeys.py` covers sign-in and the map's keyboard path
  end-to-end — but neither loads `SessionGuard` as a component. Owner: FRONT.
  Closes in `frontend/scripts/verify-auth.mjs`.
* **~~`/api/pairs` has no contract test.~~** **Closed in RELEASE-2** —
  `tests/integration/test_pairs_contract.py` (17 tests). It pins the six
  `PagedPairs` keys, the `CandidatePair` item shape, `total`-after-filter against
  `matched`-before-pagination, the rule that `facets` do not narrow by
  `promotion` or `silo`, the `limit` cap, and the empty envelope a project that
  has never been woven returns. The deferral reason ("the front band is editing
  that consumer") expired when the front band closed (`4f3b161`), which is the
  whole of what changed — the remedy the audit had already named was written as
  named.
* **`/results` sits at 97.8 % of its byte ceiling.** 313.0 KB gzipped against 320
  KB, measured by `tools/_measure_ui_budget.py --json`; `/map` is at 319.8 against
  500. Nothing needs fixing today, and that is the point: the next dependency
  added to the shared layout fails the build instead of costing every screen.
  Owner: FRONT. Closes in `frontend/app/results/page.tsx`.
* **66 exception handlers are classified but unjudged.** `tools/_audit_silent_failures.py`
  walks 216 by AST and flags 77 as `silent`/`empty-return`; 11 have been read by
  hand and three were genuinely wrong (fixed). The tool makes each of the
  remaining 66 cheap to argue; none has been argued. Owner: BACK. Closes in
  `docs/BACKEND_AUDIT.md` §A2, which is the file the verdicts go into.
* **`mesh_silos/backend/app.py` is 3 384 lines.** The split is `OPEN, P3` with the
  remedy named in §A9: move the audit plumbing into `mesh_silos/backend/audit.py`
  and the CSP loader into `mesh_silos/security/csp.py`. It is deliberately not done
  in the same commits as defect fixes. Owner: BACK. Closes in `mesh_silos/backend/`.
* **Dependencies carry lower bounds only.** A breaking major release would install
  unprompted. The right trade for an air-gapped appliance, recorded rather than
  left implicit. Owner: BACK. Closes in `pyproject.toml` §A10-3.
* **The UI budget's confinement check now passes vacuously.** `_measure_ui_budget.py`
  asserts that the cytoscape chunk is referenced only by `/map`, and since
  `80ae6e9` loads the engine on demand the chunk is referenced by **no route's
  initial HTML** — so the check reports `carried by (none) ok` and proves nothing.
  The per-route byte numbers are unaffected, and the assertion it was written for
  cannot fire. Owner: BACK. Closes in `tools/_measure_ui_budget.py`, by asserting
  that the chunk *exists* in the export and is reachable from `/map`'s dynamic
  imports rather than from its script tags.

## Later

* **Pinned Hugging Face revisions** in the `[train]` helpers. Bandit B615 fires
  six times in `slm/train/qlora.py`, `slm/train/merge.py` and
  `fixtures/download_model.py`: a base model or dataset is fetched without
  pinning a commit, so a re-tagged `main` changes what is fetched. Skipped in
  `.bandit` with the reason recorded, not fixed. Needs the SHAs, and a wrong
  value breaks the download, so it has to be verified on a host with the weights.
* **`diskcache` (PYSEC-2026-2447).** A hard transitive dependency of
  `llama-cpp-python`, never imported by MESH_SILOS, with **no fixed version** to move
  to. Either establish that the vulnerable path is unreachable when the vendored
  engine loads a local `.gguf` and write that conclusion into `SECURITY.md`, or
  drop `llama-cpp-python` from `[llm]` and load `libllama` through the vendored
  `ctypes` binding alone.
* **Signed releases.** `tools/sign_release.py` exists; nothing enforces that a
  tag is signed or that a published artefact matches a published digest.
* **Multi-platform packaging.** The `engine` CI job proves the baked engine on
  ubuntu, macOS and Windows. Producing *signed wheels* per platform is a
  release-pipeline job that does not exist yet.

---

## Found by doing this

Four defects, all user-visible, all invisible to the suite as it stood. The
ordering above is based on them.

| Defect | Symptom | Where it lived |
| --- | --- | --- |
| Stale CSP hashes | Every page stuck on "Checking your session…" — the app looked completely dead | `mesh_silos/backend/csp_hashes.json` vs the built export |
| `/api/audit` shape drift | Audit page blank, `TypeError: g.filter is not a function`; audit drawer failed silently | `frontend/lib/api.ts::getAuditLog` |
| Seconds treated as milliseconds | Every date in the UI read **21/01/1970** | `new Date(ts)` in four files |
| An unrun harness that was already broken | `node scripts/verify-auth.mjs` exited 1 on `main`, unnoticed | `frontend/scripts/`, wired to nothing |

The common thread: **the interface was developed against fixtures and the
backend changed underneath it.** Fixture-shaped data passes a type check and
renders correctly; only the real server exposes the disagreement. That is the
argument for items 4 and 5, and for the last anti-slop rule.
