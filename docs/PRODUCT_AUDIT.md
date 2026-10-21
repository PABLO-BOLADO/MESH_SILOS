# Product audit — criteria, measured scores, and the margin left

**Date:** 2026-10-16 · **Revision:** v0.8.67 (Phases 0–5 of
`docs/IMPROVEMENT_PLAN.md`, then "the five things this machine could not test").
**Method:** every number below was produced on this machine by the command named
beside it, in this session. Where something could not be verified, this document
says so instead of scoring it.

**Result: 85 / 100**, up from **74** in the previous revision. Where 100 is
"ready to ship to a paying customer and to show a room without hedging". §3 says
what each remaining point is, ranked by leverage.

The fifteen points that are *not* here are mostly not engineering. They are the
things a repository cannot verify about itself: a container image on a machine
with a daemon, a GPU, a real warehouse, a browser, and a third party. §2 states
each one; §5 says which of them can be closed from here and which cannot.

---

## Revisión posterior

**Date:** 2026-10-21 · **Tree reviewed:** `0.8.68`, from `HEAD` `5824229` (the
previous tag is `v0.8.67` = `d163da6`). **Method:** each point below is contrasted
against `docs/CLOSURE_BACK.md` `## STATUS` (goals 2–7) and against what the tree
measures today; the §1 battery was **not** re-run wholesale for this revision.

**The 85/100 is the `0.8.67` score; it has not been re-scored.** A new number
without the original's full method — eight weighted criteria, each with its margin
argued — would be an invented figure, which is the defect this document denounces
in §3. What follows is an **inventory of what changed**, not a new score.

### The inventory, derived rather than estimated

This document does not enumerate fifteen points: **§2 lists seven** bullets and
**§4 ranks nine** by leverage, five of which overlap, which is **eleven distinct
topics**. Its "fifteen" is the same defect §3 charges the compliance score with: a
number that cannot be decomposed. It is left on the record as written, and the
table below is built on the two lists that do exist.

| # | The point, as this document states it | State in `0.8.68` | Evidence |
| --- | --- | --- | --- |
| 1 | The Docker image was never built (§2, §4.1) | **OPEN** | No daemon on this machine. `ci.py dockerfile` checks the file against the tree, not that it builds. K8 corrected the `Dockerfile`'s false claim; it did not build it. |
| 2 | No real or cloud warehouse (§2, B-02) | **OPEN** | K7 left the three servers `[MISSING]` with a named remedy in `docs/LOOSE_ENDS.md`; `ci.py live` exits 3 = SKIP. |
| 3 | The two GPU training stages (§2, §4.2) | **OPEN** | No `torch`, no CUDA here. `docs/FINE_TUNE.md` keeps its verified/unverified table. |
| 4 | External security review (§2, §4.3) | **OPEN** | Not executable from inside. `docs/BACKEND_AUDIT.md` §A4 measures **8 of 8** controls one by one, which is the most the tree can claim about itself. |
| 5 | No browser-driven end-to-end suite (§2, §4.4) | **CLOSED** | K4: `tools/_browser_journeys.py`, 5 journeys (sign-in, map keyboard path, intake YAML, review decision, `/artifacts`), 0 console errors. Commit `2d5ccfe`; fifth journey in `7376678`. |
| 6 | No backup or restore path (§2, §4.7) | **CLOSED** | K3: `mesh_silos backup` / `restore`, with the at-rest key that never travels and an append-only chain `--overwrite` cannot truncate. Commit `0789231`. |
| 7 | Single process; `state.py` in memory (§2) | **OPEN** | No multi-worker story. The registry hydration (`04d9298`) makes a restart keep the project, which is not the same claim. |
| 8 | Trim the per-route JavaScript (§4.5) | **PARTIAL** | `80ae6e9` loads the graph engine on demand: `/map` 466.4 → **319.8 KB** gzipped. The ordinary routes still sit at 267–288 KB, and nothing is virtualised. Measured today with `_measure_ui_budget.py --json`. |
| 9 | A documentation citation gate (§4.6) | **CLOSED** | K2: `tools/_verify_doc_citations.py`, wired into `ci.py docs`. It found ~13 dead anchors in the RUNBOOK and one false claim in `ARCHITECTURE.md`. Commits `e6b9ea3` (citations) and `7376678` (numbers). |
| 10 | Incremental candidate generation (§4.8) | **DECLINED on measurement** | K5: candidate generation is **0.2 %** of a warm weave, so the optimisation bought nothing. Commit `402cfd1`. This is a decision with a number, not outstanding debt. |
| 11 | The review workflow that needs a decision (§4.9) | **OPEN** | Blocked on semantics, not on work. It has no engineering owner until someone decides what approving a pair means. |

Of the eleven: **three closed** (5, 6, 9), **one partial** (8), **one declined with
a measurement** (10) and **six open** with an owner and a reason. The score does
not move for this, and should not: §4 priced the citation gate at +2, backup and
restore at +2 and browser tests at +2 — six of its nine leverage points are no
longer work.

### Where this document and `BACKEND_AUDIT.md` disagree

Two audits in one tree that disagree about the same fact are the defect, not the
wealth. Two found:

1. **The test count.** §1 of this document says *"1929 passed, 21 skipped, 2
   xfailed, 481 subtests (1951 collected)"*. `docs/BACKEND_AUDIT.md` §A1-2 measures
   **2348 collected** today, and `README.md` pins the same number. It is not a
   contradiction of method: this document described `0.8.67` and the suite grew
   afterwards. But §1 presents itself as *"Run, not read. All of these passed on
   this revision"*, so a reader takes 1 951 as the current size. The current
   number is the one `README.md` pins; the one here is historical and stays
   historical.
2. **"Nothing checks docs"** (§3, criterion 1, and §4.6). It was true on
   2026-10-16 and stopped being true with K2. The sentence stays and this note
   sits beside it, because a scored document is not edited backwards: it is dated.


## 1. What was verified, by running it

Run, not read. All of these passed on this revision:

| Gate | Command | Result |
| --- | --- | --- |
| Lint | `ruff check .` | clean |
| Test suite | `pytest tests -q` | **1929 passed, 21 skipped, 2 xfailed, 481 subtests** (1951 collected) |
| Coverage | `tools/ci.py coverage` | **84 %** (9 897 statements, 1 624 missed), floor **83** enforced |
| Secrets | `tools/_scan_secrets.py` | clean |
| SAST | `uvx bandit -c .bandit -r mesh_silos -q -ll` | exit 0 |
| **Dependency advisories** | `tools/_audit_deps.py` | **PASS** — 2 findings in 1 package, 1 accepted with a reason and an expiry, 1 declared skip |
| Stubs | `tools/_audit_stubs.py` | 0 failures, 19 reviewable interfaces |
| **Container files vs tree** | `tools/_verify_dockerfile.py` | **PASS** — 34 instructions, 18 COPY, every source exists |
| Weave budget (rows) | `_measure_weave_budget.py --rows 10000` | within budget |
| Weave budget (tables) | `_measure_weave_budget.py --tables 300` | within budget |
| SQL statements | `_measure_weave_budget.py --statements 300` | **1.50 / column** (ceiling 1.8) |
| API bytes | `_measure_api_budget.py --tables 300` | 10 routes, within budget |
| UI bytes | `_measure_ui_budget.py` | 14 routes, within budget |
| **Incremental weave** | `tools/_measure_incremental.py --rows 20000` | **PASS** — 5.783 s → 0.133 s, 0 columns re-read, payloads encrypted |
| Frontend | `tools/ci.py frontend` | lint + tsc + build + 3 JS harnesses |
| CSP | `tools/_verify_csp.py` | 15 hashes, every inline script unblocked |
| Served UI | `tools/_smoke_ui.py` | every route renders and hydrates |
| End to end | `mesh_silos verify` | **23 MATCH pairs, 10 artefacts + sha256** |
| **The packaged program** | `tools/_verify_packaged.py` | **PASS** — both executables build, start, serve API + UI, write a log, refuse the network, open an application window |
| Authorisation | `test_role_matrix.py`, `test_token_revocation.py` | pass |

**Scale of the tree:** `mesh_silos/` 118 files / 27 500 LOC · `tests/` 152 files /
30 100 LOC · `tools/` 56 files / 8 400 LOC · frontend 52 files / 10 079 LOC ·
**31 HTTP routes**.

### Measured, before → after

| | before | after |
| --- | --- | --- |
| SQL statements per column (weave) | 4.25 | **1.13** |
| Wall time, 300 tables/silo | 0.902 s | **0.622 s** |
| `/api/silos` response, 600 tables | 211.6 KB | **0.4 KB** |
| `/api/overview` response, 600 tables | 212.8 KB | **1.6 KB** |
| `/api/compliance`, warm | 132.6 ms | **cached**, sub-ms on repeat |
| Second weave, 35 columns × 20 000 rows | 5.783 s | **0.133 s** (43×) |
| Second weave, 4 800 columns | 0.809 s | **0.575 s** |
| Populating the profile cache, 4 800 profiles | 21.265 s | **1.370 s** |
| `app.py` | 3 296 lines | **2 925 lines** |
| Tests collected | 1 800 | **1 951** |
| Coverage | 82 % | **84 %**, floor 81 → **83** |
| Coverage exclusions that actually applied | **0 of 8** | 0 configured; the number means the tree it says |
| `slm/train/` coverage | **0 %** | dataset 100 %, qlora 55 %, hf2gguf 25 %, merge 17 %, cli covered |

### The packaged program, which had never been run

`docs/PRODUCT_AUDIT.md` previously named this "the single largest risk in the
product": `mesh_silos.spec` and `Dockerfile` were *edited but never executed*.
Building the binary for the first time found **four defects**, none of them
visible by reading:

| # | Defect | How it was found | Consequence if shipped |
| --- | --- | --- | --- |
| 1 | `REPO = Path(SPECPATH).parent` pointed one level **above** the repository | PyInstaller failed on `LICENSE` | The `if frontend_out.exists()` guard skipped the UI **in silence**: a binary serving an API with no interface, and no model |
| 2 | `COPY backend/ ./backend/` outlived the v0.8.65 move of that package | static check, now `tools/_verify_dockerfile.py` | Every container build failed at that instruction |
| 3 | `mesh_silos/__main__.py` used **relative** imports | running `dist/mesh_silos.exe` | `ImportError: attempted relative import with no known parent package` — the binary built, started and died before opening a port |
| 4 | `console=True`, and once turned off `--version` printed **nothing** | running the CLI on the console-less build | A terminal window next to an "application", or a tool that silently says nothing |

Each one now has a gate that fails on it: a static Dockerfile checker that
rejects the historical `COPY backend/`, an integration test that executes the
entry point **as a script** (which is what a bundler does), and
`tools/_verify_packaged.py`, which builds both executables and drives them over
HTTP. The windowed build opens a Chromium **application window** — no address
bar, no tabs — which is the difference between a program and a website.

## 2. What could **not** be verified, and why

This is the honest half, and it is the whole of the remaining fifteen points.

- **The Docker image was never built.** Docker is not installed on this machine
  (a deliberate user decision), so `Dockerfile` and `docker-compose.yml` are now
  *checked against the tree* by a gate — every COPY source, every stage
  reference, the ordering rule, the CMD — but the image itself has still never
  been produced. The static gate exists precisely because it is the part that can
  be decided without a daemon, and it catches the defect that actually shipped.
- **No real warehouse and no cloud warehouse.** Every scale figure comes from a
  synthetic fixture. `connectors/cloud.py` is implemented at 86 % and has never
  been pointed at Snowflake/BigQuery/Databricks.
- **The two GPU training stages were never run.** `train_qlora` and `merge_lora`
  need `torch` and a CUDA device. Their config, chat template, tensor mapping,
  argument wiring and failure paths are now tested; the training loop and the
  merge are **not**, and `docs/FINE_TUNE.md` says so in a table at the top.
- **No external review.** No third-party security audit, no penetration test, no
  accessibility audit.
- **No browser-driven end-to-end suite.** The JS harnesses run under `node`;
  nothing clicks a button in a real browser, so hydration and focus are covered
  structurally rather than behaviourally.
- **No backup or restore path.** RGPD Art. 32(1)(c)/(d) — availability — is not
  implemented, and that has not changed.
- **Single process.** `state.py` is in-process; there is no multi-worker story.

## 3. Scores by criterion

| # | Criterion | Score | Basis, and why not full marks |
| --- | --- | --- | --- |
| 1 | **Correctness & evidence discipline** | **18 / 20** | ~30 statement-level `path::symbol` citations asserted against real *definitions*; a claim register that cannot state an unimplemented control; a gate that fails on a stub; and **six defects found by executing artefacts instead of reading them**. Not 20 because anchors still rot — one citation had been pointing at a blank line, and the wide scanner only follows citations that carry a path — the RUNBOOK's line citations are stale by hundreds of lines and **nothing checks docs**, and `test_backend.py` had a fixture that only passed because an endpoint read the CWD. |
| 2 | **Tests & verification** | **13 / 15** | 1 951 tests, **84 %** coverage on the whole package with an enforced floor and **no exclusions**, eight gates including three JS harnesses, **and the packaged artefact is now built, started and driven over HTTP**. `slm/train/` went from 0 % to 100/55/25/17 % — every line a CPU can reach. Not 15 because the two GPU stages remain unexecuted, there are no property or soak tests, and no browser-driven UI test. |
| 3 | **Security & compliance** | **13 / 15** | **Encryption at rest, AES-256-GCM**, for the one store that holds verbatim column values — the profile cache — with the key generated on first use and restricted by a measured DACL/chmod; a **dependency-advisory gate** with a reviewed allowlist that expires by itself; four-layer read-only enforcement; RBAC asserted cell by cell over every route; Ed25519 signed chain with an anchor; CSP covering every inline script; air-gap guard with a live probe. Not 15 because no external review has happened, the audit-chain path defaults are still CWD-relative, `$MESH_API_SECRET` warns rather than refuses, and **silo payloads themselves are the storage layer's job** — which is a scoping decision, stated in the register rather than glossed. |
| 4 | **Performance at scale** | **13 / 15** | Statements/column 4.25 → 1.13; the 1 MB dashboard is 1.6 KB; per-request Ed25519 verification cached; **the incremental weave — measured at 43× and now on by default**; six written budgets with build-failing ceilings. Not 15 because a 3 000-table weave is still ~7 s, only *profiles* are cached and not candidate generation, and the cache's first run costs 1.7× a full pass (it writes 4 800 encrypted rows). |
| 5 | **API design** | **8 / 10** | One paging envelope across the list routes with a real post-filter `total`; a bounded page cap; a paged catalogue with server-side search; a summary shape that cannot silently regress; and `/healthz/deep` now reports the **actual** encryption state rather than the intended one. Not 10 because three small routes remain unpaged, the compliance score is a heuristic, and there are no consumer contract tests beyond the app's own frontend. |
| 6 | **Frontend & UX** | **7 / 10** | **It is a program, not a page**: the launcher opens a Chromium application window (no chrome, no tabs) and falls back to a browser tab only if no Chromium is present; the catalogue is server-paged with a debounced filter; every route renders, hydrates and is covered by a strict CSP; a per-route JS budget exists with a leak check. Not 10 because **262–303 KB gzipped of JS per route** is heavy and nothing trims it, no list is virtualised, the review workflow is absent, and UI internationalisation is unverified. |
| 7 | **Documentation & honesty** | **9 / 10** | ARCHITECTURE, PERFORMANCE, RUNBOOK, USER_GUIDE, DESIGN, VERIFICATION_PLAN, IMPROVEMENT_PLAN with an implementation log that records what was **declined and why**, and now **FINE_TUNE.md carries a table splitting verified from unverified stage by stage**. Blocked claims are enumerated. Not 10 because the RUNBOOK's citations are stale and unchecked, older audits (`UPGRADE_AUDIT.md`, `LOOSE_ENDS.md`) are unreconciled, and there is no "read this first" index. |
| 8 | **Operability & deployment** | **4 / 5** | Two executables that have been **built and run**: `mesh_silos.exe` (windowed, output to `%LOCALAPPDATA%\MESH_SILOS\logs`) and `mesh_silos-cli.exe` (console, for scripts); env-var table; deep healthcheck that reports the encryption state; metrics; air-gap self-report; a documentation set. Not 5 because **the container image is still unbuilt** — no daemon exists here — there is no backup/restore runbook for the auth database or the signed chain, and there is no multi-worker story. |

**Weighted total: 85 / 100.**

## 4. What each remaining point is, ranked by leverage

1. **Build the container image once, on a machine with a daemon** (≈ +3, and the
   last unverified deployment path). Everything checkable without Docker is now
   checked; the build itself is one command.
2. **Run the two GPU training stages once** (≈ +3). Not a code change: a host with
   `[train]` and a CUDA device. Until then `docs/FINE_TUNE.md` describes them as a
   recipe, which is the honest state.
3. **An external security review** (≈ +3). Cannot be done from inside; the
   artefacts a reviewer needs (threat model, DPIA, claim register, audit chain
   format) all exist.
4. **Browser-driven end-to-end tests** (≈ +2). The riskiest layer —
   hydration, focus, the review form — is currently covered only structurally.
5. **Trim the per-route JavaScript** (≈ +2). 262–303 KB gzipped is measured and
   gated but not reduced; route-level code splitting for cytoscape is already
   correct, so what is left is React 19 plus the app's own components.
6. **A documentation citation gate** (≈ +2). The mechanism exists for the claim
   register; extending it to `docs/` would retire the RUNBOOK's stale anchors and
   stop the next one.
7. **Backup and restore** (≈ +2). RGPD Art. 32(1)(c)/(d), explicitly absent.
8. **Incremental candidate generation** (≈ +1). Profiles are cached; the
   O(columns²) candidate sweep is not.
9. **The review workflow that needs your decision** (≈ +2). Blocked on semantics,
   not on work — the only item on this list no amount of engineering can start.

## 5. The honest summary

**85, not 100, and the fifteen points that are missing are not craft.** The
previous revision of this document said the same thing about the previous
twenty-six, and then the top five of them turned out to be closable in one
session — because they were never hard, only never done.

What changed is the character of the evidence. Before, every claim about the
product rested on reading its code. Now four separate artefacts have been
**executed and driven**: the binary, the profile cache (against a timer), the
dependency tree (against an advisory database) and the container files (against
the tree they build from). Executing them found **six defects**, and every one
had been sitting in plain sight:

- a Dockerfile that could not build,
- a spec that looked one directory up, silently dropping the UI,
- an entry point that could never run inside a bundler,
- a docstring and a comment that both described a skip the code did not perform,
- a coverage config whose exclusions had not applied for months,
- and a skip-reason parser that turned one sentence into seventy-four packages
  while the gate still printed PASS.

They share one shape: **an artefact that certifies a property it no longer
checks.** A gate that does nothing looks exactly like a gate that passes, and no
amount of reading finds it — the only reliable detector is the one used here,
which is to make the artefact produce a number and make a document state that
number, so a disagreement has somewhere to surface.

That is why this document gives 85 rather than 100: the missing fifteen are the
parts where no such loop exists yet. A container image that has never been built,
a GPU stage that has never run, a reviewer who is not in this repository, a
dependency whose advisory database is not on this machine. Those are not
deficiencies of the code; they are facts about what one machine can establish
about itself, and reporting them as anything other than open would be the exact
failure this project exists to avoid.
