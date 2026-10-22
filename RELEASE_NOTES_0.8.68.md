# MESH_SILOS 0.8.68 — the product stopped being able to lie about what it could not read

Released: 2026-10-21 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

**The product stopped being able to lie about what it could not read, and the
chain of custody stopped verifying what it had not read.**

That is one sentence and it is the version's whole thesis. Everything between
`v0.8.67` and this tag is either an instance of it — a catalogue that now says
which tables it failed to open, an artefact API that says which groups were never
produced, a compliance score that publishes the seven inputs it summed — or the
groundwork that made the claim checkable: gates that resolve their own citations
and count their own numbers, a browser driver that signs in and presses Enter, and
an audit of the backend with a reproduction for every sentence in it.

This release notes file is deliberately not a changelog. `CHANGELOG.md` lists what
changed, version by version; this file argues why `0.8.68` is the version to read
first, and names what it does **not** close.

**Where this version lives.** The tag `v0.8.68` points at the last commit of this
release, and `git describe --tags --exact-match` answers `v0.8.68` in that tree.
Announcing the version is:

```
git push origin main          # no-op if main is already current
git push origin v0.8.68       # the version announcement
```

Both are safe to run in that order at any time: the first is idempotent, and the
second cannot leave `main` behind a tag that points past it. **Whether it has
happened is a measurement, not a sentence** — `git ls-remote --tags origin | grep
v0.8.68` returns a ref once announced and nothing until then, and while it returns
nothing, `git describe` in a clone answers `v0.8.67-<n>-g<sha>`, which does not
name this version. This paragraph deliberately does not tell you which case you
are in.

---

## The three defects this version closes

Each one had a reproduction before it had a fix, and each fix left the test that
fails without it.

### 1. A chain destroyed to one byte reported `verified=True` (A5-1)

`SignedAuditLog.verify()` read the entries it could parse, walked them, and
answered `(True, n)`. With zero entries the walk is **vacuously** true — so a file
that was no longer a chain at all answered `(True, 0)`: blank, whitespace, a single
byte, an HTML error page. A *valid* chain with one unparseable line appended
answered `(True, 6)` and dropped the line in silence.

**Why this is the worst defect in the report.** An attacker with write access did
not need to forge anything. Emptying the file removed every signed decision from
the record and the custody control the DPIA publishes as an ENS integrity measure
reported success. That is the same class as the anchor defect v0.8.36 fixed — this
one is its complement, and cheaper.

```
python -m pytest tests/unit/test_signed_audit_chain.py::TestChainThatCannotBeReadIsNotVerified -q
```

Before: `5 failed, 11 passed`. After: all pass. The fix is one keyword —
`_iter_entries(strict=True)` for the verifier — plus a guard for the non-empty
file that yields no entry, and the deliberate survivors are as important as the
change: **an empty (zero-byte) file still verifies as `(True, 0)`**, because a
brand-new log has nothing recorded and that is not a lie, and nothing on disk
distinguishes "new" from "emptied". The readers that want the records they *can*
read keep the tolerant default.

**Demonstrated, not asserted.** Both halves of the fix were reverted together on
2026-10-21 and the suite was re-run: `5 failed, 11 passed in 0.37s`, with the four
`SUBFAILED` labels (`one-byte`, `one-newline`, `whitespace`, `not-a-chain`) and
`test_an_unparseable_tail_is_not_silently_dropped` failing exactly as recorded
above. The file was then restored and `git diff --stat` on it is empty, which is
the proof the revert was surgical rather than a rewrite.

Right next door, `A5-2` records the opposite verdict: cutting a valid chain down
to its first *n* entries still verifies, and that is **correct** — detection is of
modification, and a shorter prefix carries no evidence of it. It is pinned by a
test so nobody later "fixes" it into a false alarm.

### 2. `/api/compliance` published a score whose inputs it discarded (A8-4)

`_compliance_payload` computed **seven** booleans, summed them into
`0.5 + 0.07 × n`, and published the sum as four readiness scores. Two of the seven
were also published by name. The other four — DPIA, DPA, Annex IV, ENS readiness —
were counted and then thrown away.

Measured: a healthy project scored `rgpd_score 0.85`; delete `out/` and it scored
`0.57` **with a byte-identical key set**. A reader could not tell "your posture is
57 %" from "I could not read your artefacts and scored you as if none existed".

```
python -m pytest tests/integration/test_compliance_controls.py -q
```

Five tests, red before the fix. The payload now carries `controls` (the seven named
booleans), `controls_present`, `controls_total` and `out_dir_present`, and the test
asserts the published score is exactly `0.5 + 0.07 × controls_present` — so the
number can no longer describe a derivation it does not perform. It deletes one
document to prove exactly that control flips.

**The formula was not touched.** `0.5 + 0.07 × n` is a heuristic and a compliance
decision, not this band's; what changed is that it can now be audited by arithmetic
instead of taken on trust.

*Not demonstrated by revert here*, and the reason is stated rather than glossed:
the five tests in `tests/integration/test_compliance_controls.py` were red before
the change, that red is recorded in `docs/CLOSURE_BACK.md` §A8-4, and reverting it
today would mean deleting four fields from a live payload rather than flipping one
keyword — a revert large enough that "did I restore it exactly" stops being
checkable with `git diff --stat`. The one revert in this file is the one that can
be proven surgically.

### 3. The `[ocr]` extra pinned a Pillow with eight decoder CVEs (A10-1)

The `deps` gate was red: `pillow 12.3.0`, **eight** advisories with a fix in
13.0.0, reached by `[ocr]`'s `Pillow>=10.0`.

This is not a transitive package nothing calls. `mesh_silos/extractors/ocr.py`
imports `PIL.Image`, and the route that reaches it is `POST /api/intake/document`
— **which decodes images a user uploads**. A decoder CVE there is on the reachable
attack surface of a tool whose selling point is that it processes hostile
enterprise data safely. The gate offers an escape hatch (an allowlist entry with a
reason it cannot reach you); taking it here would have been a false statement about
reachability.

```
python tools/ci.py deps
```

Before: `[deps] FAIL: pillow 12.3.0 is affected by CVE-2026-112395/112397/…`.
After: `PASS: every finding is either absent or explicitly accepted with a reason`.
The bound is now `Pillow>=13.0.0`, with the CVE list written beside it in
`pyproject.toml`.

*Not demonstrated by revert*, and the difference from the two above is structural:
this defect is not a code path, it is a **version bound**, and the gate measures
the *installed* set. Reverting the bound would not make `ci.py deps` red on this
machine — it would make it red on a machine that then resolved 12.3.0, which is
the thing an air-gapped appliance cannot do a fresh resolve on. What is checkable
here is that the gate reads the declaration and reports the installed version,
which is what `tests/unit/test_dependency_audit_gate.py` seeds and asserts.

---

## What this version does not close

All of it is in `docs/BACKEND_AUDIT.md`, §[What I did not look at](docs/BACKEND_AUDIT.md#what-i-did-not-look-at--the-surfaces-table),
with the size of each gap. The short version, with the owner and the reason:

| Open | Owner | Why it is still open |
| --- | --- | --- |
| **`/api/pairs` has no contract test** | BACK | It is the read route that moved most this session and its consumer was being edited throughout. A contract test rewritten whenever it fails is not a contract. The remedy is named: a module beside the other three, with the key list taken from `frontend/lib/api.ts`'s `PagedPairs`. |
| **`verify()` raises for a missing file and for a directory** (A5-4) | BACK | Every in-tree caller wraps it, so no shipped path answers 500. Changing it to return `(False, 0)` would erase a distinction `backup.py` and `cli.py` both rely on. The honest fix is a second entry point, not a changed contract. |
| **CSRF skips a disallowed `Origin`** (A4-3) | BACK | P2: the credential is a bearer token a cross-origin page cannot read, which the same test measures. Declared, measured, not fixed — flipping middleware semantics in a release commit is how a P2 becomes a P1. |
| **`app.py` is 3 384 lines** (A9) | BACK | The split is a large move, and doing it in the same commits as three defect fixes is how a fixed defect comes back. The named remedy is to move the audit plumbing into `backend/audit.py` and the CSP loader into `security/csp.py`. |
| **66 exception handlers unjudged** (A2) | BACK | 216 classified by AST, 11 read by hand. The tool makes each argument cheap; none of the remaining 66 has been argued yet. |
| **The three live database servers** | BACK | Not reachable from this machine. `ci.py live` exits 3 = **SKIP**, which this project does not treat as a pass. `docs/LOOSE_ENDS.md` carries the per-engine reason and the command that would close it. |
| **Upper bounds on dependencies** (A10-3) | BACK | Lower bounds only is the right trade for an air-gapped install, and it belongs in the record rather than in nobody's head. |
| **`frontend/**`** | FRONT | Out of this band's frontier. Read only where it consumes a backend payload or breaks a backend gate. |

---

## How to verify this release yourself

Four commands. Each prints what it should; none of them needs a network, and none
of them edits the tree.

```
python -m pytest tests -q
```

Expect **0 failed**, and a final line naming the collected count with the
skip/xfail tallies beside it. The collected figure is **not repeated here**: it is
pinned in `README.md` and asserted against `pytest tests --collect-only -q` by
`tests/unit/test_readme_truth.py`, so a drifting number fails a test rather than
this paragraph — which is the only arrangement that survives a release that adds
tests to itself, as this one did.

```
python tools/ci.py all
```

Expect every step named and every step PASS: `lint`, `unit`, `integration`,
`budget`, `deps`, `dockerfile`, `docs`, `coverage` — eight steps, and `docs` is the
one this file used to leave out. Three notes that matter:

- **It takes about eight minutes**, most of it in `integration` and `coverage`
  (which re-runs the whole suite under the tracer). Know that before you start it.
- **Exit 3 means SKIP, not PASS.** A step that could not run says so instead of
  pretending, and a SKIP is not a green tick.
- **`budget` is a wall-clock step**, and a red one under load is not a regression.
  Measured on one tree in one hour: 763.1, 703.2, 197.4 and 196.2 ms per 1k rows
  against a 400 ms ceiling, with an empty `git status` throughout. The account is
  `docs/BACKEND_AUDIT.md` §A7-3 and §A7-4; the short version is that if `budget` is
  the only red step, re-run it on a quiet machine before believing it.

**What the release's own evidence actually is, stated so you can weigh it.** The
band did **not** run `ci.py all` as a single command on the final tree. Every step
it comprises was run **individually** — and each passed — because the wall-clock
`budget` step inside an eight-minute suite is the reliable way to write a green
report about a red one. So treat the command above as something for *you* to run
in one go, not as a transcript you will find reproduced in the acta. The per-step
literals are in `docs/CLOSURE_BACK.md`'s gate lists.

```
python scripts/build_ui.py --check
```

Expect `OK` over the export the wheel ships: the CSP hashes in the manifest match
the HTML that was built, and no inline script is blocked. `--check` does not
rebuild; it compares.

```
python tools/_browser_journeys.py
```

Expect **5 journeys, 0 console errors**: sign-in, the map's keyboard path, the
intake YAML editor, a review decision, and `/artifacts`. It starts
`uvicorn mesh_silos.serve:app` — the program, not `npm run dev` — and drives the
staged export over CDP with `websockets`, because an air-gapped appliance cannot
download a browser.

---

## What the version number means here

`0.8.68` carries no API guarantee that `0.8.67` did not, and it breaks one shape on
purpose: `/api/artifacts` is an envelope (`items`, `produced_groups`,
`missing_groups`) rather than a bare list, because a list cannot say what is
missing. The consumer in `frontend/` was updated against the same contract in the
same session, and `tests/integration/test_artifact_consumer_contract.py` pins both
directions.

Everything else is additive: `unreadable` / `unreadable_count`, `engine` on graph
nodes and bridges, `controls` on the compliance payload, `POST /api/pairs/direction`
and the `1:1` / `1:X` / `X:1` / `X:X` direction column.
