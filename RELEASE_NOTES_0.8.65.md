# MESH_SILOS 0.8.65 — the declared evidence became real, and the benchmark stopped grading itself

Released: 2026-10-16 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

A debt-closing release. Everything here comes from the "Honest technical debt"
section of `docs/ARCHITECTURE.md` — and the first thing done was to check that
section against the tree, because it was written incrementally and at least one
of its claims had already gone stale. Three were wrong. Correcting them changed
the work.

## The headline: two dead signals and one circular benchmark

### `EMBEDDING` was declared, and nothing could emit it

`EvidenceType.EMBEDDING` was listed in `MEDIUM_EVIDENCE` while the worker behind
it gated on `_embed_backend()` returning a hard-coded `False`. The `enabled=`
flag was `AND`ed with that `False`, so it could not be flipped either. The type
was unreachable by construction, and the only code that could have produced it
was a SHA-256 value-set fingerprint calling itself semantic similarity —
measured in 0.8.36 at 23 of 24 records at cosine exactly `1.000`, 22 of them on
pairs holding literally identical sampled values. That is `ValueOverlapWorker`
computed worse, which is why 0.8.36 suppressed it. What 0.8.36 never fixed was
the declaration. `LATERAL_2HOP` was deleted in 0.7.5 for exactly this.

It was not cosmetic. `medium_count` counts evidence records whose type is in
`MEDIUM_EVIDENCE`, and `medium_count >= 2` is what yields `CANDIDATE_LIKELY`.
Two DISTRIBUTION records reach it; so did a fabricated second medium for a fact
already established.

The fix makes the path real instead of deleting it. `mesh_silos/embeddings/` is
no longer a "sprint 2 / BGE-M3" placeholder but an `EmbeddingBackend` protocol
with `set_backend()`; the worker consumes vectors and contains no scoring path
of its own. No backend — every shipped configuration — means no candidates and
no cost. Both halves are tested, including that an `EMBEDDING` record actually
moves the verdict.

**No runtime auto-detection was added, deliberately.** Adapters for
`sentence_transformers`, `fastembed` and `llama_cpp` cannot be exercised here,
and shipping three unverified code paths to close an unreachable-code report is
the same debt in a new place.

### The golden set measured itself

The bench labelled a pair "truly a match" when `VALUE_OVERLAP` said so, so the
reference moved with the prediction.

§8.4 said the consequence was that F1 stays 1.0 even when the matcher breaks.
Measured, it does not: suppress `ValueOverlapWorker` and `public_data` goes from
148 labelled pairs to 147 with F1 → `None`, and the bank fixture from 46 to 23
with F1 → `None`. The reference disappears rather than staying flattering —
worse, because it looks like a result rather than the absence of one.

The truth now comes from the generator. `mesh_silos/fixtures/ground_truth.py`
declares which columns provably hold which shared values, the synthetic bank's
builder declares its own from the lists it writes, and nothing in the path reads
a matcher.

| | pairs labelled | match | non-match |
| --- | --- | --- | --- |
| circular (derived) | 46 | 23 | 23 |
| declared | **118** | 22 | 96 |

F1 is 1.0 on both. Only the second is an accuracy figure.

Three design choices worth knowing:

- The declaration is **code next to the generator, not a `golden.json` in the
  silo directory**. A `.json` there is itself a silo, so every scan would weave
  the answer key into the data it measures.
- Disjointness is **explicit pairs, not sets of mutually-different columns**.
  The first draft used sets and `GroundTruth.__post_init__` refused it: the
  Spanish NIF is written to four columns, so a set-based claim would have
  asserted that two of them differ from each other.
- The tests **build the fixture and read it back**, checking every group against
  the real value sets and every disjoint pair for a real empty intersection. A
  hand-written truth is worth what its verification is worth.

The bench also refuses to print a score when the declaration matched none of the
weave's columns, rather than computing a number over an empty reference.

## Also fixed

**A dead function that kept a closed section looking open.** `_score_pair`
returned on the first yielded `Evidence`. `_score_all` replaced it in v0.7.5, but
the old function stayed for four versions as dead code — defined, never called.
Deleted.

**Four false comments about where your data goes.** `profilers/stats.py` said
the sampled values were "not redacted here because the orchestrator never sees
the values downstream; the samples are only used in the UI". Both halves are
false — four workers read them directly. Three more of the same family
(`stats.py`'s P0 note asking for a rename that had already landed, `cache.py`'s
"a field name that claims it was redacted", `streaming.py`'s "Sample kept for UI
display", `inference_log.py`'s "the name is aspirational") are corrected too.

## Changed: the REST surface moved under `mesh_silos/`

`packages` listed `backend`, so installation put a bare `backend` package at the
top of `site-packages`, where it collides with any other distribution of that
name. It is now `mesh_silos.backend`. The package needed no internal changes —
it already used relative imports — but about twenty test modules, the launcher,
the server, the PyInstaller spec, the Dockerfile, the compose file, the coverage
config, four tools and the CSP hash paths all had to follow.

Two things deliberately **not** done:

- The historical record was not rewritten. `CHANGELOG.md` and the
  `RELEASE_NOTES_0.*.md` files still say `backend/app.py`, because that is where
  the file was at the time.
- `tools/audit.py` had listed the retired package name `silos` for
  `__import__`, which always raises — one permanently-failing entry that made
  the whole import check read as known noise. Removed.

## What is still open, stated plainly

- **The Docker image, PyInstaller standalone and isolated wheel-install paths
  were not executed.** They all exercise this rename. This environment has no
  Docker daemon. Those string edits are reviewed but **edited, not executed**.
- `derive_truth_from_evidence` is still circular and still the only option for a
  dataset that ships no declaration. Its docstring says so. A deployment with a
  real key relationship can supply one via `load_ground_truth(path)`.
- The cloud connectors remain *implemented, not verified* (§8.11), and the
  signature cache still writes cleartext values when a caller opts in —
  documented without a hedge, because that is what it does.
- No embedding model ships, and none is installed by any extra. Connecting one
  is now one `set_backend()` call, not a redesign.

## Verification

- **Suite:** 1697 collected; 1675 passed, 20 skipped, 2 xfailed, 529 subtests.
- **Gates:** ruff clean, secret scan clean (430 files), bandit clean at medium+,
  CSP strict with 15 hashes and 0 blocked inline scripts, `build_ui.py --check`
  OK (118 staged files), UI smoke OK, frontend gate PASS.
- **Measured, not asserted:** the declared-vs-derived golden comparison above;
  `golden_bench` matched 24 of 24 declared columns; every group and disjoint
  pair re-checked against the built fixture by the test suite.
