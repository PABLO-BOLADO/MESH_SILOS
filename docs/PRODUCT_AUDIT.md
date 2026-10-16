# Product audit — criteria, measured scores, and the margin left

**Date:** 2026-10-16 · **Revision:** `3a9d5e6`, after Phases 0–5 of
`docs/IMPROVEMENT_PLAN.md` · **Method:** every number below was produced on this
machine by the command named beside it, in this session. Where something could
not be verified, this document says so instead of scoring it.

**Result: 74 / 100.** Where 100 is "ready to ship to a paying customer and to
show a room without hedging". §4 says what each missing point is, ranked by
leverage.

**One defect this audit found in its own numbers.** Trying to make the coverage
figure below reproducible exposed that `.coveragerc` had been **inert**: every path
in its `omit` list was prefixed `silos/`, the package name from before v0.8.62
renamed it, so no exclusion ever applied — while its `fail_under = 85` had been
written for the configuration it intended, which measures 84.5 %. Fixed by removing
the exclusions and the duplicate threshold entirely rather than by repairing the
prefix; §1 and criterion 1 carry the detail. It is recorded here because a
document whose job is to state a number truthfully is the best instrument for
finding out that the tool producing it was not.

---

## 1. What was actually verified today

Run, not read. All of these passed on `3a9d5e6`:

| Gate | Command | Result |
| --- | --- | --- |
| Lint | `ruff check .` | clean |
| Test suite | `pytest tests -q` | **1786 passed, 21 skipped, 2 xfailed, 469 subtests** (1809 collected) |
| Coverage | `tools/ci.py coverage` | **82 %** (9 816 statements, 1 722 missed), floor 81 enforced · `.coveragerc` exclusions were inert until today; see §1 |
| Secrets | `tools/_scan_secrets.py` | clean, 451 tracked files |
| SAST | `uvx bandit -c .bandit -r mesh_silos -q -ll` | exit 0 |
| Stubs | `tools/_audit_stubs.py` | 0 failures, 19 reviewable interfaces |
| Weave budget (rows) | `_measure_weave_budget.py --rows 10000` | within budget |
| Weave budget (tables) | `_measure_weave_budget.py --tables 300` | within budget |
| SQL statements | `_measure_weave_budget.py --statements 300` | **1.50 / column** (ceiling 1.8) |
| API bytes | `_measure_api_budget.py --tables 300` | 10 routes, all within budget |
| UI bytes | `_measure_ui_budget.py` | 14 routes, all within budget |
| Frontend | `tools/ci.py frontend` | lint + tsc + build + 3 JS harnesses pass |
| CSP | `tools/_verify_csp.py` | 15 hashes, every inline script unblocked, policy strict |
| Served UI | `tools/_smoke_ui.py` | every route renders, hydrates, no 1970 clock |
| Staged UI | `scripts/build_ui.py --check` | 118 files, 2.7 MB, covered by the CSP |
| End to end | `mesh_silos verify --out-dir out/_audit` | **23 MATCH pairs, 10 artefacts + sha256** |
| Authorisation | `test_role_matrix.py`, `test_token_revocation.py` | pass; the new route is in the matrix |

**Scale of the tree:** `mesh_silos/` 115 files / 26 914 LOC · `tests/` 148 files /
28 614 LOC · `tools/` 51 files / 7 281 LOC · frontend (`app`+`components`+`lib`)
52 files / 10 079 LOC · **31 HTTP routes**.

**Verified by measurement, not by assertion** — the four that changed this
session:

| | before | after |
| --- | --- | --- |
| SQL statements per column (weave) | 4.25 | **1.13** |
| Wall time, 300 tables/silo | 0.902 s | **0.622 s** |
| `/api/silos` response, 600 tables | 211.6 KB | **0.4 KB** |
| `/api/overview` response, 600 tables | 212.8 KB | **1.6 KB** |
| `/api/compliance`, warm | 132.6 ms | **cached**, sub-ms on repeat |
| `app.py` | 3 296 lines | **2 925 lines** |
| Coverage exclusions actually applied | **0 of 8** | 0 configured; the number now means the tree it says |

## 2. What could **not** be verified here

This is the honest half, and it is why the score is not in the nineties.

- **The Docker image was never built.** Docker is not installed on this machine
  (user decision), so `Dockerfile` and `docker-compose.yml` are *edited, not
  executed*. There is a gate proving nothing *requires* a container runtime, but
  the container path itself is unproven.
- **The PyInstaller spec was never run.** `mesh_silos.spec` exists and is
  unverified in this environment.
- **An isolated wheel install was not exercised.** `tools/_verify_wheel_install.py`
  exists; it was not run today.
- **No real warehouse, and no real cloud warehouse.** Every scale figure comes
  from a synthetic fixture (SQLite files). `connectors/cloud.py` is implemented
  and has never been pointed at Snowflake/BigQuery/Databricks.
- **The training path is untested.** `slm/train/` is **483 statements** at 0 %
  (`qlora` 72, `merge` 128, `hf2gguf` 113, `cli` 57) and needs `torch` at call
  time. This audit does not claim it works. It is *untested*, not *untestable*:
  all four import cleanly here, which is exactly why `.coveragerc` no longer
  excludes them. Counting them is what makes the figure 82 % instead of 84.5 %.
- **No external review.** No third-party security audit, no penetration test, no
  accessibility audit, no browser-based end-to-end suite (the JS harnesses run
  under `node`, not a browser).
- **No dependency-vulnerability scan.** Nothing in the gate list is `pip-audit`
  or `npm audit` against advisories.

## 3. Scores by criterion

Weighted, out of 100. Each one is argued from the evidence above, and §4 says
what the missing points cost.

| # | Criterion | Score | Basis, and why not full marks |
| --- | --- | --- | --- |
| 1 | **Correctness & evidence discipline** | **17 / 20** | ~30 statement-level `path:line`/`path::symbol` citations asserted by test; a gate that fails on a stub; a DPO-visible claim register that cannot state an unimplemented control. Not 20 because anchors still rot — three were re-anchored *today* — the RUNBOOK's line citations are stale by hundreds of lines and **nothing checks them**, `--fail-under=85` sat in a target nobody ran, and `.coveragerc`'s entire `omit` list had been silently inert since the `mesh_silos` rename: **three separate self-checks that were present and doing nothing**. |
| 2 | **Tests & verification** | **11 / 15** | 1 809 tests, 82 % coverage on the whole shipped package with an enforced floor and no exclusions, six gates including three JS harnesses. Not 15 because `slm/train/` is 0 % with no test importing it, `slm/reasoner.py` is 81 %, the floor is 81 rather than 85+, there are no property or soak tests, and no browser-driven UI test. |
| 3 | **Security & compliance** | **11 / 15** | Four-layer read-only enforcement, air-gap guard with a live probe, RBAC matrix asserted cell by cell over every route, Ed25519 signed chain with an anchor, CSP that covers every inline script, secret scan, bandit. Not 15 because **encryption at rest is not implemented** (correctly documented as such), the audit-chain and credential defaults are still CWD-relative (a migration, deliberately deferred), there is no dependency-vulnerability gate, and no external review has happened. |
| 4 | **Performance at scale** | **11 / 15** | The session's centre of gravity, all measured: statements/column 4.25 → 1.13, the API catalogue 1 MB → summaries + a paged route, per-request Ed25519 verification cached, five written budgets with build-failing ceilings. Not 15 because the weave is still ~7 s on 3 000 tables, there is **no incremental weave** (every run re-scans), `OrchestratorConfig.use_cache=True` with `cache_path=None` means the signature cache is **inactive by default**, and §2.2 was declined rather than solved. |
| 5 | **API design** | **7 / 10** | One paging envelope (`items`/`total`/`count`/`offset`/`limit`) across the list routes, a real post-filter `total`, a bounded page cap, a paged catalogue route with server-side search, and a summary shape that cannot silently regress. Not 10 because three small routes remain unpaged, the compliance score is still a heuristic (`0.5 + 0.07 × artefacts`), and there are no consumer contract tests beyond the app's own frontend. |
| 6 | **Frontend & UX** | **6 / 10** | The client no longer downloads a catalogue it does not render; the catalogue is server-paged with a debounced filter; every route renders, hydrates and is covered by a strict CSP; a per-route JS budget now exists with a leak check. Not 10 because **262–303 KB gzipped of JS per route** is heavy and nothing trims it, no list is virtualised (fine now, a ceiling later), the Power BI-grade review workflow is absent, and UI internationalisation is unverified. |
| 7 | **Documentation & honesty** | **8 / 10** | The standout. ARCHITECTURE, PERFORMANCE, RUNBOOK, USER_GUIDE, DESIGN, VERIFICATION_PLAN, and now IMPROVEMENT_PLAN with an implementation log that records what was *declined* and why. Two measured non-decisions are written down with their reopening conditions. Not 10 because the RUNBOOK's citations are stale and unchecked, older audit documents (`UPGRADE_AUDIT.md`, `LOOSE_ENDS.md`) have not been reconciled with today's work, and there is no "read this first" index. |
| 8 | **Operability & deployment** | **3 / 5** | Env-var table, deep healthcheck, metrics, air-gap self-report, a launcher, and a documented single-process state model. Not 5 because the container and packaged-binary paths are unverified, `$MESH_API_SECRET` warns rather than refuses when unset, there is no backup/restore runbook for the auth database or the signed audit chain, and there is no multi-worker story. |

**Weighted total: 74 / 100.**

## 4. What each missing point is, ranked by leverage

Ordered by how much score and risk each one moves, not by how easy it is.

1. **Verify the deployment paths you ship but cannot test here** (≈ +6, and it is
   the biggest single risk in the product). Build the image once on a machine
   with Docker, run the packaged binary once, install the wheel into a clean venv
   and run the suite against it. Three commands that nobody has run.
2. **Make the training path testable, or say it is unsupported** (≈ +3). Either a
   torch-free seam so `qlora.py`/`merge.py`/`hf2gguf.py` can be asserted without
   `torch`, or an explicit "not supported" in the docs and the feature list. 0 %
   with no test importing the module is the one place where the documentation is
   *ahead* of the evidence.
3. **Add a dependency-vulnerability gate** (≈ +2). `pip-audit` and `npm audit`
   against advisories, with a pinned, reviewable exception list. Cheap, and it is
   the standard gate this project does not have.
4. **Turn on the signature cache by default, or delete the setting** (≈ +2).
   `use_cache=True` with `cache_path=None` means the advertised caching never
   happens; a second weave re-profiles everything. Either default the path or
   document the setting as inert — leaving it is the shape of a feature that
   looks implemented and is not.
5. **Incremental weave** (≈ +2). Today every run re-scans every column. For a
   warehouse on a nightly schedule this is the difference between "usable" and
   "expensive", and it is the largest remaining performance item.
6. **Check the documentation's citations, or stop using line numbers in docs**
   (≈ +2). The RUNBOOK cites `app.py:475-481` for a symbol near line 1 600. A gate
   that resolves `path:line` in `docs/` — the mechanism now exists for the claim
   register — would have caught it, and it is the same class of defect the
   project repeatedly finds in its own verification harnesses.
7. **Encryption at rest** (≈ +2, and it is the only *compliance* gap). Explicitly
   listed as `NOT_IMPLEMENTED` in the register, which is the honest state, but a
   customer in a regulated sector asks for it before anything else.
8. **Browser-driven end-to-end tests** (≈ +1). The JS harnesses are real but they
   run under `node`; nothing clicks a button in a real browser, so the riskiest
   layer (hydration, focus, the review form) is covered only structurally.
9. **The review workflow that needs your decision** (≈ +2). Blocked on semantics,
   not on work — see §2.9 item 4 of the plan. It is the one item on this list
   that this audit could not even start.

## 5. The honest summary

This is **not** a prototype and it is **not** green paint. The things that would
embarrass someone showing it are gone: a 1 MB dashboard response is now 1.6 KB, a
per-column query storm is 73 % gone, a compliance score no longer depends on the
directory the service was started from, and a worker no longer builds 2.9 × 10⁸
tuples before the coordinator can bound it.

Its distinguishing asset is unusual and worth naming plainly: **it measures
itself, and it publishes what it got wrong.** Two hypotheses in the improvement
plan were retired by their own measurements this session — a concurrency refactor
that would have gained nothing, and a bundle-splitting item for a bundle that was
already split. A project that does that is a project whose numbers can be
trusted; that is worth more than several of the points above.

What keeps it at 74 is not craft, it is **unverified surface**: the container and
packaged paths, the training code, real warehouses, an external review, and a
dependency-advisory gate. Those are all cheap to close and none of them is
interesting — which is exactly why they are the ones still open.

## 6. The pattern worth taking from this, beyond the score

Three things were self-checking in name and idle in fact, and all three were
found the same way — by trying to *use* them while writing this document:

| Was doing nothing | How it looked from outside | How it was found |
| --- | --- | --- |
| `.coveragerc`'s `omit` list (stale `silos/` prefix) | a config that excluded 8 paths, 0 % training coverage explained | the number would not reproduce at the tree the file described |
| `make coverage`'s `fail_under = 85` | a threshold, so a passed gate | wiring coverage into `tools/ci.py` and watching it fail |
| `docker-compose.yml` + `Dockerfile` | a deployment path | nothing could run them here, so they are scored as unverified |

The common shape is not a bug. It is **an artefact that certifies a property it
no longer checks** — and it cannot be detected from the outside, because a gate
that does nothing looks exactly like a gate that passes. The only reliable
detector is the one used here: make the artefact produce a number and then make a
document *state* that number, so a disagreement has somewhere to surface. That is
what the claim register does for compliance, what the citation tests do for the
code anchors, and what this audit did, unintentionally, for coverage.
