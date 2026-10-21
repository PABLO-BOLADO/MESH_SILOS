# Changelog

All notable changes to MESH_SILOS are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and the project adheres to
[Semantic Versioning](https://semver.org/).

**Provenance.** Entries for 0.2.0–0.5.0 are derived from the corresponding
`RELEASE_NOTES_*.md` files —
[0.2.0](RELEASE_NOTES_0.2.0.md), [0.3.0](RELEASE_NOTES_0.3.0.md),
[0.4.0](RELEASE_NOTES_0.4.0.md), [0.5.0](RELEASE_NOTES_0.5.0.md) — and
[0.1.0](RELEASE_NOTES_0.1.0.md) for the first entry. 0.6.x and 0.7.x were cut
under time pressure: 0.6.1
through 0.6.5 and 0.7.1 shipped **without tags and without release notes**, so
those entries are reconstructed from their commit subjects, which are the only
surviving record of what changed. Where a patch had no release note, its entry
is as short as the evidence allows — it is not padded.

**Link note.** 0.6.1-0.6.5 and 0.7.1 are listed below but have no corresponding
`v0.x.y` tag. Those patches were cut under time pressure and the tag was
skipped; the release notes were skipped with it. It means the git history, not
this file, is the only record of what those five patches did.

0.8.0 through 0.8.8 are likewise untagged, and each entry carries a **No tag.**
line rather than a link. They are reconstructed from the commit subjects and
bodies of `beddb56`, `8cc35f0`, `4ffba09`, `159c2e8`, `e3f1ef9`, `cab6f5e`,
`ffd2f73`, `25b043c` and `be76c4a`. The version metadata was finally aligned
to the tree in 0.8.8: `pyproject.toml` and `mesh_silos.__version__` had both been
left reading `0.7.7` while the code sat eight releases later, so the
installed package understated what it contained.

**0.8.5 through 0.8.67 were written, but as `###` sections under a single
`[Unreleased]` heading** — so the last top-level entry a reader met was 0.8.4 and
63 versions looked undocumented. This release promoted each one to its own
`##` heading. Where the heading carried no date, the date is derived from
evidence and not assigned: the `v0.8.N` tag's commit date where a tag exists,
otherwise the earliest commit whose subject names that version. Four versions
(0.8.23, 0.8.24, 0.8.25, 0.8.27) had a release commit and no entry at all; each
now has a short entry reconstructed from that commit's body, and says so. 0.8.49
has a commit (`686f9ca`) whose content is already recorded under 0.8.48, and its
entry says that rather than telling the same story twice.

---

## [0.8.68] - 2026-10-21

The release where the product stopped being able to lie about what it could not
read, and the chain of custody stopped verifying what it had not read. Between
`v0.8.67` and this tag the tree gained a backend that reads the project it is
pointed at, a catalogue that admits what it failed to open, an artefact API that
names what is missing, two documentation gates that resolve their own claims, a
browser journey for the page nobody had driven, and an audit of the backend that
found three defects nothing had exercised.

Release notes: [RELEASE_NOTES_0.8.68.md](RELEASE_NOTES_0.8.68.md).

### Fixed — a chain that could not be read reported `verified=True`

`SignedAuditLog.verify()` walked the entries it could parse and answered
`(True, n)`; zero entries is vacuously true. A chain destroyed to **one byte**, a
blank file, a whitespace file or an HTML error page all answered `(True, 0)`, and
a valid chain with an unparseable tail answered `(True, 6)` while dropping the
block: every signed decision gone from the record *and* the custody control the
DPIA publishes reporting success. Fixed in `98c31a2`. `_iter_entries` grew
`strict=True` for the verifier only; the readers that want the records they can
read keep the tolerant default. An empty file still answers `(True, 0)` — nothing
on disk distinguishes "new" from "emptied". The audit records `5 failed, 11
passed` before the change; see `docs/BACKEND_AUDIT.md` §A5-1.

### Fixed — `/api/compliance` published a score whose inputs it discarded

`_compliance_payload` computed seven booleans, summed them into
`0.5 + 0.07 × n`, and published the sum as four readiness scores — while four of
the seven (DPIA, DPA, Annex IV, ENS readiness) were counted and then thrown away.
A healthy project scored 0.85 and one with no `out/` scored 0.57 **with a
byte-identical key set**. The payload now carries `controls`, `controls_present`,
`controls_total` and `out_dir_present`, so the number can be audited by
arithmetic instead of taken on trust. Fixed in `96feed4`, five tests red before.
§A8-4. The formula itself was not touched.

### Fixed — the `[ocr]` extra pinned a Pillow with eight decoder CVEs

`Pillow>=10.0` resolved to 12.3.0, affected by eight advisories with a fix in
13.0.0, and it is not a transitive package nothing calls:
`mesh_silos/extractors/ocr.py` imports `PIL.Image`, reached by
`POST /api/intake/document`, which decodes images a user uploads. Bound raised to
`>=13.0.0` in `98c31a2`; `ci.py deps` is green. §A10-1.

### Added — the server reads the project it was pointed at

`ProjectState` was populated only by `POST /api/silos` and never read
`mesh_silos.json`, so restarting the server forgot the registry it had been given,
and `/api/graph` came from a weave served in-process rather than from
`out/weave.json`. Importing `app.py` now hydrates from the project root, with a
run served in-process always winning over the file on disk (`04d9298`). Measured:
`/api/silos` 0 → 2, `/api/graph` 0 nodes / 0 edges → 2 nodes / 3 edges.
`/api/graph` also carries `engine` per node and per bridge and `summary.engines`,
derived from the URI scheme rather than from a second list.

### Added — a catalogue that admits what it could not read, and native DuckDB

Three `except Exception: continue` blocks in `SQLAlchemyConnector.assets()`
dropped tables without a trace, so on a real Postgres a table whose `get_columns`
failed vanished from the map and the run read as clean: `12 tables` could not be
distinguished from *"there are 13 and I read 12"*. `unreadable` and
`unreadable_count` are now carried on the connector, the silo, `/api/silos`,
`/api/silos/{name}/assets` and the database projection, and an empty catalogue is
never ambiguous: either `unreadable` says what failed or `enumerated > 0` proves
the database answered "no tables" (`27fb9d0`). The same goal replaced the
`sqlalchemy+duckdb` emulation with a native DuckDB connector, so `duckdb-engine`
is gone from the extra and from the dependency audit.

### Changed — `/api/artifacts` reports the groups a project did not produce

The route listed files, and a list cannot say what is missing. It is now an
envelope — `items`, `produced_groups`, `missing_groups` — and it serves the
produced *directories* (`translation_tables/`, `compliance/`) rather than only
top-level files (`f7aba0f`, `0b3a813`). This is a shape change, declared as such:
the front band's consumer was updated against the same contract, and
`tests/integration/test_artifact_consumer_contract.py` pins both directions.

### Added — documentation gates, and the backend audit they guard

`tools/_verify_doc_citations.py` (`e6b9ea3`) resolves every `file:line` and
`file::symbol` citation in a living document and fails on one that does not; it
found ~13 dead anchors in the RUNBOOK and one claim in `ARCHITECTURE.md` that had
been false since v0.7.3. `tools/_verify_doc_numbers.py` (`7376678`) checks a
quantity against an executable source and *lists* what it cannot attribute
instead of failing it. This release adds a third,
`tools/_verify_doc_index.py`, which fails on a document nobody links or a link to
a file that does not exist.

`docs/BACKEND_AUDIT.md` is the audit those gates now guard: ten surfaces, a
reproduction per claim, a table of what was **not** looked at, and the three
defects above.

### Added — backup and restore that survive the appliance's own rules

`mesh_silos backup` and `mesh_silos restore` (`0789231`): the at-rest key never
travels (a fingerprint does, and a restore under the wrong key is refused with
`key_mismatch`), and `--overwrite` cannot truncate an append-only chain of
custody.

### Added — five browser journeys, and the one that found a consumer defect

`tools/_browser_journeys.py` drives the exported UI over CDP: sign-in, the map's
keyboard path, the intake YAML editor, a review decision, and `/artifacts`, each
asserting **0 console errors** (`2d5ccfe`). The `/artifacts` journey was red on a
real front-owned consumer defect and is green after it was fixed (`7376678`). The
driver is `websockets` speaking CDP to the cached Chromium: `playwright` would add
106.7 MB and cannot reuse a browser this machine has without a download, which an
air-gapped appliance cannot make.

### Added — internationalisation, backend and front

`mesh_silos/i18n/{en,es}/messages.json` with `t()` and `tp()`, and a gate that
fails when a key used in code is missing from either catalogue (`ab3e118`). The
front's own catalogues landed separately (`f8a8757`), so no visible string is
English-only by construction.

### Measured — the ceilings, the engines, and the cost of a warm weave

- The four budget axes: three PASS; the rows axis measured 712.6–783.8 ms against
  a 400 ms ceiling on a machine running Edge at 824 s CPU, and it was **reported
  red rather than claimed green** (§A7-3). Re-measured on a quiet machine the same
  tool on the same tree reads **196.2 and 197.4 ms** (§A7-4) — the code path was
  never the problem, and the old verdict described the moment of measurement.
- Incremental candidate generation was **declined on its own measurement**:
  candidate generation is 0.2 % of a warm weave, so the optimisation would have
  bought nothing (`402cfd1`).
- `/map` fell from 466.4 KB to 319.8 KB gzipped once the graph engine was loaded
  on demand (`80ae6e9`); `/results` sits at 313.0 KB against a 320 KB ceiling.
- The `[duckdb]` extra produced a fourth engine with **zero code change**
  (§K7.1a), and the three live servers remain `[MISSING]` on this machine with a
  named remedy in `docs/LOOSE_ENDS.md`.

### Also in this release

- `POST /api/pairs/direction`, and the `1:1` / `1:X` / `X:1` / `X:X` direction
  column in the crosswalk artefacts.
- Per-route health: `GET /api/health/routes` reports `{ok, checked, unhealthy,
  routes}` instead of one probe standing for the whole surface (`28d9466`).
- The front's map: silo clusters, direct and via-bridge edges, three levels, a
  table beside the canvas, `/model`, and the accessibility pass that names every
  filter field and fixes the contrast failures.
- Six CSRF/fail-closed/auth controls measured one by one, `8 of 8` on the
  security surface (§A4), and CSRF skipping a disallowed `Origin` recorded as
  **P2, DECLARED** rather than quietly fixed.

**Tagged `v0.8.68`.** Release notes:
[RELEASE_NOTES_0.8.68.md](RELEASE_NOTES_0.8.68.md).

---

## [0.8.67] - 2026-10-16 — the artefacts that had never been run

The previous audit named five things "this machine cannot test" and scored the
product 74/100. That was the wrong reading of the problem: **four of the five
were not untestable, they were untested**, and executing them found **six
defects**. Every one had been sitting in plain sight, because an artefact that
certifies a property it no longer checks is indistinguishable from one that
works — and no amount of reading finds it.

#### Fixed — the packaged program could not have run at all

- `mesh_silos.spec` computed `REPO = Path(SPECPATH).parent`, one directory
  **above** the repository. `frontend_out` therefore did not exist, the
  `if frontend_out.exists()` guard skipped the UI **in silence**, the GGUF glob
  matched nothing, and `datas` then failed outright on `LICENSE`. A binary built
  from that spec would have served an API with no interface attached.
- `mesh_silos/__main__.py` used **relative** imports. PyInstaller executes the
  entry script as `__main__` with no parent package, so the binary died with
  `ImportError: attempted relative import with no known parent package` before it
  opened a port. Every test imported `mesh_silos` as a package — the one thing a
  bundler does not do. `tests/integration/test_entry_point_runs_as_a_script.py`
  now runs the file the way a bundler does.
- `console=True` put a terminal window next to what is meant to be an
  application; with it off, `--version` printed **nothing**. There are now two
  executables from one specification: `mesh_silos.exe` (windowed, output teed to
  `%LOCALAPPDATA%\MESH_SILOS\logs`) and `mesh_silos-cli.exe` (console).
- `COPY backend/ ./backend/` in the `Dockerfile` outlived the v0.8.65 move of
  that package into `mesh_silos/backend/`, so every container build failed at
  that instruction since then.

#### Added — an application window, not a browser tab

`$MESH_WINDOW=app` (default) opens the UI in a Chromium **application window** —
no address bar, no tabs, no browser menu — falling back to a system browser tab
only when no Chromium-family browser is present. `browser` and `off` are the
other two values. `tools/_verify_packaged.py` builds both executables, starts
them, drives `/healthz`, `/version` and `/` over HTTP, runs the CLI, checks the
log, confirms the air gap and asserts the window was opened.

#### Added — encryption at rest, and the defect that was hiding behind it

`mesh_silos/security/at_rest.py` (AES-256-GCM, subkeys derived per purpose with
HKDF-SHA256). The profile cache stored `sample_values` — verbatim emails, NIFs,
IBANs — in cleartext from the day it was written, and the docstring said so.
Documenting a leak is not closing it. The key comes from `$MESH_AT_REST_KEY`,
`$MESH_AT_REST_KEY_FILE`, or a generated `$MESH_KEYS_DIR/at-rest.key` restricted
by a measured DACL (Windows) or mode 0600 (POSIX); `/healthz/deep` reports which
state is in force. **Scoped on purpose:** silo payloads are read in place and
remain the storage layer's job; the register says exactly that instead of
claiming "encryption at rest: yes".

#### Changed — the incremental weave is on by default, and it was measured

The cache was filed as "slower than not caching", which turned out to be true for
a reason nobody had looked at: `_profile_meta` recomputed each source file's
fingerprint **twice per column**, so a 300-table silo hashed the same 300 files
4 800 times. One `FileFingerprints` memo per run (one hash per file, serialised
per path — the first version raced under a 4-thread pool) plus WAL with
`synchronous=NORMAL`, because `store()` was fsyncing 4 800 times and populating
the cache cost **21.3 s against a 0.8 s profiling pass**. That single number is
why the cache read as pointless.

Measured now, on the shipped fixtures: 35 columns × 20 000 rows **5.783 s →
0.133 s**; 4 800 columns 0.809 s → 0.575 s; populating the cache 21.3 s →
1.37 s. `--no-cache` opts out, and every run reports reused/profiled/hashed
counts, because a cache nobody can observe is how this one stayed off.

#### Added — a dependency-advisory gate, which found two more problems at once

`tools/_audit_deps.py` runs `pip-audit` with a reviewed allowlist that **expires**
after 180 days, wired into `make verify` and `tools/ci.py all`. Its own
first version iterated a **string**, reporting 74 skipped packages that were 74
characters of one sentence — while printing PASS. Then it found
`silos-mesh 0.8.58`, the pre-rename distribution name, actually **installed**;
and when the advisory service was unreachable it failed the whole CI, which would
make `make verify` require the network in an air-gapped product. Exit code 3 now
means SKIP, reported as SKIP and never as PASS.

#### Fixed — the training path was at 0 %, and did not have to be

Every heavy import in `slm/train/` is inside a function body, so the config
containers, chat template, HF→GGUF tensor mapping, argument wiring and the
missing-GPU failure paths are all reachable on a CPU, and `train dataset` now
runs end to end through the CLI. `_map_tensor_name` contradicted **both of its own
comments**: `rotary_emb.inv_freq` sat in the mapping table marked "optional,
ignored" while the docstring said it returns `None`; the table won, so the tensor
was written. `NOT_WRITTEN` now agrees with both comments.
`docs/FINE_TUNE.md` opens with a table splitting verified from unverified, stage
by stage, and a test fails if that statement disappears.

#### Fixed — two more inert artefacts

- `.coveragerc`'s `omit` list had never applied: every path was prefixed with the
  pre-v0.8.62 package name.
- The same file's report options (`show_missing`, `skip_empty`,
  `exclude_lines`) sat under `[run]`, where coverage ignores them — with a
  warning printed on *every run* that nobody read.

Coverage: 82 % → **84 %** on 9 897 statements with no exclusions, and the floor
moves 81 → **83**, which is the ratchet doing what it exists for. Tests:
1 800 → 1 951. `docs/PRODUCT_AUDIT.md`: **74 → 85 / 100**.

---

## [0.8.66] - 2026-10-16

**Release notes:** [RELEASE_NOTES_0.8.66.md](RELEASE_NOTES_0.8.66.md).

A deep audit of the whole program, prompted by two questions: does it really work
without Docker, and are all the technical debts closed with no stubs left? The
Docker answer is yes and is now enforced by a test. The stub answer was *nearly*:
one real unimplemented path and one broken export were still there.

#### Fixed — `export` wrote ten artefacts where `verify` wrote sixteen

`cmd_export`'s docstring claimed both paths rendered "the same set from the same
source". They did not, and had not since v0.7.1. `export` — the command the
README tells an operator to run on their own data — omitted the compliance
bundle: **DPIA, DPA, EU AI Act Annex IV, ENS readiness**, plus the checksum
manifest.

That gap mattered more than a missing file usually does, because `verify` is the
one command that ignores the operator's silos: it builds the bundled synthetic
bank and weaves that. So the only way to obtain a DPIA was to run it against a
fixture, and no command produced one about the data the operator had actually
registered. For a product whose headline output is a DPIA, that is the
difference between a demo and the thing.

Closed by giving the set one definition (`mesh_silos/outputs/artefact_set.py`)
that both commands call, and by adding
`tests/integration/test_artefact_set_parity.py`, which runs both commands as
subprocesses and compares what lands on disk. The test is the fix; the two calls
are only the instance. What legitimately differs is declared as data
(`VERIFY_ONLY`) and the test asserts the difference equals the declaration.

#### Fixed — the DPIA reported withheld pairs as structural zeros

The generators count `EXCLUDED` and `REDUCED` promotions in the list they are
handed, and both commands handed them the *promoted* subset — from which those
two are excluded by definition. A DPIA therefore printed `EXCLUDED=0` and
"0 pair(s) excluded this run" while a payroll column had been detected and
withheld. In the register whose premise is that every number it prints is
measured.

Both callers now pass the full pair list. Checked rather than assumed before
changing it: the generators read only promotion counts and `ref.silo` names off
the pairs, and no `.column` access appears anywhere in `generators.py`, so the
P0 Art. 9 rule is not weakened — a REDUCED pair's column *header* is the
sensitive signal and no header is emitted.

#### Fixed — the compliance documents were not attributable to anyone

The DPA shipped `Controller: __TODO__: controller name` and the DPIA shipped
`Project: default`, with no flag for either. `Project: default` is the same
defect wearing a friendlier face: a reader cannot distinguish "a project called
default" from "no name was supplied".

Both are unmistakable markers now, reasoned in
`mesh_silos/compliance/identity.py`, and settable with `--controller` /
`--processor` / `--project-name` on `export` and `verify`. A DPA that invents a
Controller forges the document whose function is to record who the parties are.

#### Fixed — a manifest that could not have covered what it is for

The first draft of the above hashed the compliance documents into
`artefacts.sha256`; the manifest then differed on every run, which is
self-defeating for a chain of custody whose only job is to prove the set is
unchanged.

The rule — the audit log and the compliance bundle embed a generation timestamp
and are therefore never hashed — existed only inside
`tests/unit/test_reproducibility.py`. It is now `NOT_HASHED` /
`NOT_IN_MANIFEST` in the product code, because a rule only a test knows is a
rule the next person writing code instead of tests will break. Manifest entries
are also written relative to the output directory, so a nested artefact such as
`compliance/DPIA.md` resolves instead of colliding on a bare filename.

#### Added — a gate for the project's own "no stubs" rule

`CONTRIBUTING.md` has said "ningún stub; todo funcional" for several versions
and nothing checked it. `tools/_audit_stubs.py` now walks the AST and classifies
by **reachability**, because the rule cannot be enforced by grep: the correct way
to write a template-method hook is `raise NotImplementedError`, and the correct
body for a `Protocol` method is `...`. A checker that flags those is one people
disable, which is how a real stub survives beside a loud false positive.

It reports dead ends (empty body, nothing overrides it), phantom `__all__`
exports, empty non-package modules, and fill-me-in constants, with a reasoned
allowlist for the deliberate placeholders — the same shape as the skips in
`.bandit`. `tests/unit/test_no_stubs.py` runs it and also pins the
classification itself, so a legitimate `Protocol` must pass and an unoverridden
`raise NotImplementedError` must fail.

Its first run found one real defect (below) and one latent one: `protocol`
detection could miss a transitively-declared base, and the tool crashed on its
own output on a cp1252 console — a checker that cannot print its findings is a
checker nobody runs.

The same sweep found **four phantom exports**: `mesh_silos/backend/__init__.py`
listed `app`, `auth`, `state` and `jobs` in `__all__` while importing only
`errors`, so `from mesh_silos.backend import *` raised `AttributeError` on all
four. Plain `from mesh_silos.backend import app` still worked, because the import
system falls back to loading a submodule, which is why nothing caught it. They
are resolved on first access now (PEP 562), so `__all__` is accurate without
importing the FastAPI app on `import mesh_silos.backend`.

#### Added — the Docker-independence claim is now a test

The documentation says it twice ("No database server, no Docker, no cloud
account"; "**Docker is not required** — by the product or by any check here") and
nothing pinned it. `tests/unit/test_no_container_runtime_required.py` walks the
AST for any executed call whose literal argv names a container runtime, asserts
shipped code never gates on one being present, and asserts no test is skipped
because a daemon is absent.

`Dockerfile` and `docker-compose.yml` still ship, and that is not in tension with
any of this: they are one optional way to deploy the server, and
`tools/_verify_real_db_engines.py` carries a `docker run` recipe in its docstring
because a real Postgres and a real MySQL are how that check is run. A recipe a
human follows is fine; a subprocess call is not.

#### Verified, not changed

Re-checked against the tree rather than trusted from the document: §8.1, §8.2,
§8.5, §8.7, §8.11, §8.12, §8.13, §8.14 (all closed or notes), §8.10 (the
reasoner's speed is inherent to the model; the stub half closed in v0.8.65).
§8.15 is new: it records this release's artefact-set finding, which the section
did not list, because the audit was of the program and not of the section.

#### Changed — citations re-anchored

The audit moved lines in `mesh_silos/cli.py` and `mesh_silos/core.py`, so eight
`file:line` citations moved with them. Two were also *wrong*, not merely stale:
`artefact_manifest` pointed at `total` and `present` inside `cmd_uninstall`,
variables that name nothing about a manifest, while
`tools/_gen_citation_table.py` held an override keyed on a line the claim no
longer cited — so the override never applied and read as a hand-checked anchor.
It is removed; the anchors now name `required = [` and
`write_checksum_manifest(...)`, whose tokens the auto-picker chooses correctly.

Also corrected: a claim that "the exporters only ever receive the promoted
subset ... so `REDUCED` pairs never reach an artefact" is no longer literally
true once the compliance documents receive the full list, and now says what
happens instead — no header is emitted, only counts.

---

## [0.8.65] - 2026-10-16

**Release notes:** [RELEASE_NOTES_0.8.65.md](RELEASE_NOTES_0.8.65.md).

The remaining items of `docs/ARCHITECTURE.md` §8, plus a pass over that section
itself. The premise was that §8 was written incrementally and cannot be trusted
as a work list, so every claim in it was checked against the tree first. Three
were wrong, and correcting them changed the work.

#### Fixed — `EMBEDDING` was a declared evidence type nothing could emit

`EvidenceType.EMBEDDING` sat in `MEDIUM_EVIDENCE` while
`EmbeddingWorker._embed_backend()` returned a hard-coded `False` — and the
worker's `enabled=` flag was `AND`ed with that `False`, so nothing could flip it
either. The type was unreachable by construction, and the only code that could
have emitted it was a SHA-256 value-set fingerprint presented as semantic
similarity, measured in 0.8.36 at 23 of 24 records at cosine exactly `1.000`,
22 of them on pairs holding literally identical sampled values. That is
`ValueOverlapWorker` computed worse, which is why the worker was suppressed.
What 0.8.36 never fixed was the declaration. `LATERAL_2HOP` was deleted in
0.7.5 for exactly this defect.

It is not decorative: `CandidatePair.medium_count` counts evidence records
whose type is in `MEDIUM_EVIDENCE`, and `medium_count >= 2` is what yields
`CANDIDATE_LIKELY`; the same set also gates whether an LLM verdict may promote a
pair alone. Note it counts **records, not distinct types** — a worker
re-reporting another's finding moves pairs across that threshold without adding
independent support, which is what the 23 duplicate records did.

Closed by making the path real rather than deleting it:

- The SHA-256 embedding is **deleted, not gated**, and
  `tests/unit/test_embedding_worker.py::TestTheFakeBackendIsGone` asserts both
  private helpers stay gone — a plausible implementation behind a disabled flag
  is one edit away from being believed again.
- `mesh_silos/embeddings/` is no longer a "sprint 2 / BGE-M3" placeholder. It is
  an `EmbeddingBackend` protocol plus `set_backend()` / `get_backend()`, and the
  worker consumes vectors instead of inventing them.
- With no backend — every shipped configuration — it proposes no candidates and
  costs nothing. It stays out of `DEFAULT_WORKERS`, because with a backend it
  scores *every* pair and that spend is the operator's call. Wire it as
  `DEFAULT_WORKERS + (EmbeddingWorker,)`.
- The reachable half is tested, including that an `EMBEDDING` record really
  moves `promotion` across the threshold. If that test is deleted, the evidence
  type has to go with it.
- No `detect_backend()` was added on purpose: three adapters for
  `sentence_transformers`, `fastembed` and `llama_cpp` cannot be exercised on
  this machine, and shipping three unverified code paths to close an
  unreachable-code report is the same debt in a new place.

#### Fixed — the golden set was circular, and its stated consequence was wrong

`derive_truth_from_evidence` labels a pair a match when `VALUE_OVERLAP` says so,
so the reference moved with the prediction. §8.4 claimed the consequence was
that "F1 is 1.0 by construction and stays 1.0 even if the matching logic is
broken". Measured 2026-10-08, it does not: `public_data` went 148 labelled pairs
→ 147 with F1 → `None`, and the bank fixture 46 → 23 with F1 → `None`. The
reference disappears rather than staying flattering, which is worse, because it
looks like a result rather than the absence of one.

`mesh_silos/fixtures/ground_truth.py` adds a declared truth — groups of columns
that provably hold one shared set of values, plus pairs positively known to
differ — and the synthetic bank's generator declares its own, from the lists it
writes. No matcher is consulted. `tools/golden_set.py::truth_from_ground_truth`
labels from it, and `golden_bench.py --truth auto` uses it whenever one ships,
printing which source it used.

Measured on the same weave: the circular path labelled 46 pairs (23 match /
23 non-match); the declared path labels 118 (22 match / 96 non-match). F1 is 1.0
on both, and only the second is an accuracy figure. The bench also refuses to
print a score when the declaration matched none of the weave's columns, instead
of computing a number over an empty reference; it matched 24 of 24 here.

Design notes: the declaration lives in **code, not as a `golden.json` beside the
silos**, because a `.json` in that directory is itself a silo and every scan
would weave the answer key into the data it measures. Disjointness is declared
as **explicit pairs, not sets of mutually-different columns** — the first draft
used sets and `GroundTruth.__post_init__` refused it, since the Spanish NIF is
written to four columns and a set-based claim would have asserted two of them
differ. And `tests/unit/test_ground_truth.py` builds the fixture and reads it
back, checking every group against the real value sets and every disjoint pair
for a real empty intersection, because a hand-written truth is worth what its
verification is worth.

`build_fixture.py`'s docstring claimed "dni / nif — 4 silos overlap on national
IDs (NIF_ES ↔ NIF_PT)". False: `_dni_es` emits 8 digits plus a letter and
`_nif_pt` emits 9 digits, so those value sets are disjoint by construction. Now
declared a non-match with a test pinning it.

#### Removed — a dead function, and three false comments

- `_score_pair` in `mesh_silos/matching/orchestrator.py` returned on the first
  yielded evidence. `_score_all` / `_score_batch` replaced it in v0.7.5, but the
  old function survived four versions as dead code — defined, never called,
  which is why §8.8 still read as open. Deleted.
- `mesh_silos/profilers/stats.py` justified leaving real values in the signature
  with "the orchestrator never sees the values downstream; the samples are only
  used in the UI". Both halves are false: four workers read `sample_values`
  directly, and `weave.json` is not the UI. Replaced with the true position —
  the values are there by design because pseudonymising them breaks the overlap,
  histogram, month-bucket and Bloom workers *silently*, they are in-process
  only, and no artefact serialises them.
- Three more of the same family: the P0 note in `stats.py` still asked for a
  rename to `sample_values` that had already landed; `profilers/cache.py`
  described the field as "a field name that claims it was redacted", which the
  rename made untrue; `profilers/streaming.py` ("Sample kept for UI display")
  and `slm/inference_log.py` ("the name is aspirational") repeated the same
  error. The cache's cleartext exposure is still real and is now stated without
  the false hedge.

#### Changed — the REST surface moved under `mesh_silos/`

§8.9: `packages` listed `backend`, so installation put a bare `backend` package
into `site-packages` where it collides with any other distribution of that name.
It is now `mesh_silos/backend/`, registered as `mesh_silos.backend` in
`packages` and in `package-data` for `csp_hashes.json`. It needed no rewrite of
its own internals — the modules already used relative imports and `mesh_silos.*`
for the library.

Updated alongside: `launcher.py` and `serve.py` (the uvicorn target is
`mesh_silos.backend.app:app`), `mesh_silos.spec`, `Dockerfile`,
`docker-compose.yml`, `MANIFEST.in`, `.coveragerc`, `Makefile`,
`tools/audit.py`, `tools/build_standalone.py`, `tools/_verify_wheel_install.py`,
`scripts/build_ui.py`, the CSP hash paths, the frontend strings that name the
API, and about twenty test modules.

Two notes from the move. The historical record was **not** rewritten:
`CHANGELOG.md` and the `RELEASE_NOTES_0.*.md` files still say `backend/app.py`,
because that is where the file was at the time, and editing them to make a grep
look tidy would have falsified the log. And `tools/audit.py` had listed the
retired package name `silos` for `__import__`, which always raises — one
permanently-failing entry that made the whole import check look like known
noise. Removed, and `tools/_verify_wheel_install.py` now asserts that **no**
top-level `backend` package is installed, so a stale `packages` entry cannot
silently reinstate the collision.

**Not verified here:** the Docker image build, the PyInstaller standalone build
and the isolated wheel-install path all exercise this rename and none of them
ran — this environment has no Docker daemon. Those edits are mechanical and
reviewed, but they are **edited, not executed**.

#### Fixed — `packages` was missing the warehouse fixture

`mesh_silos.fixtures.warehouse` was built and importable but absent from
`packages`, so a wheel would not have carried it and `mesh_silos verify` on a
wheel install would have failed. Added.

---

## [0.8.64] - 2026-10-15

**Release notes:** [RELEASE_NOTES_0.8.64.md](RELEASE_NOTES_0.8.64.md).

Closing release for `docs/UPGRADE_AUDIT.md`: all ten items (U-01 … U-10) are
done. The theme is the one the audit named in its verdict — the product was a
six-silo demo with a warehouse's ambition, and every fix here is about the gap.

#### Added — the table-level relationship graph

`mesh_silos/matching/relationship_graph.py` collapses the promoted pairs into
**tables**: a node is `silo[.schema].asset`, an edge is an identifier concept,
and a **bridge** is a table reaching two or more silos other than its own. That
bridge is how two systems sharing no column turn out to be joinable, and nothing
in the product could say it before — the grouping existed, but only inside the
file exporters. Exposed at `GET /api/graph` (node and bridge lists complete even
when `max_edges` cuts the edge list) and rendered on the Model screen (*Tables &
bridges*) and the Map screen, which gains a **Columns / Tables** view.

#### Added — declared primary and foreign keys

The SQLAlchemy connector reads `get_pk_constraint` / `get_foreign_keys` per
table, and they travel through `SiloAsset`, the API, `silo add` and the Silos
screen. `has_declared_keys` separates "declared nothing" from "there is nothing
to declare", so a CSV is not reported as an unkeyed table. They are **consumed**:
`weave` writes `declared_keys.csv` + a sidecar, and `export` marks every row of
`fk_candidates.csv` `declared` (the database states it) or `inferred` (the
profiler hypothesises it). A cross-silo pair is never `declared`.

#### Added — the database matrix, and actionable install errors

`_DIALECTS` declares what the SQLAlchemy connector covers, with one
`mesh-silos[…]` extra per dialect (`[postgres]`, `[mysql]`, `[mssql]`,
`[oracle]`, `[trino]`, `[duckdb]`). The two failures an incomplete installation
produces are rewritten into sentences naming the package:

```
NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:trino
ModuleNotFoundError: No module named 'pyodbc'
```

`GET /healthz/deep` reports `sql_dialects` with what is usable *here*.

#### Added — a warehouse-scale fixture and budget

`mesh_silos/fixtures/warehouse/` builds a wide, shallow warehouse (thousands of
tables across two silos, with a linked minority), and
`tools/_measure_weave_budget.py --tables N` measures **and gates** on it. The
scaling claims are measurements now, not projections from the code.

#### Changed — performance at table scale

- **Row counts are deferred above a table threshold.** `POST /api/silos` paid one
  `SELECT COUNT(*)` per table — a full scan each — which is what made a
  warehouse-scale source unusable. Registration is reflection only now, the
  payload marks the deferral, and `count_rows()` fetches one on demand.
- **`DistributionWorker.candidates` no longer applies per-column predicates
  inside an all-pairs loop.** On the 1,200-table fixture it spent 16.6 s of a
  21.6 s weave and made 46 million `CType` lookups on columns already known to be
  ineligible. Per-1k-column cost went from rising (1036 → 1411 ms) to flat
  (348 → 261 ms).
- **`IdentifierWorker` and `LateralWorker` group by CType** instead of proposing
  every pair and discarding inside `evidence`, keeping the exact emission order.
- Composites of `[all]` gain psycopg, PyMySQL and DuckDB.

#### Fixed

- **`sqlalchemy+sqlite:///…` could not be registered through the API at all.**
  `_validate_uri`'s `dsn` branch returned the rewritten *inner* DSN as the
  remainder while the caller re-prefixed the full scheme, so the URI round-tripped
  to a doubled scheme and `POST /api/silos` answered "Could not parse SQLAlchemy
  URL from given URL string". Same for DuckDB and any dialect with a local-file
  database; the CLI was unaffected because it never calls that function.
- **An empty table was reported as "row count unavailable".** The inherited
  expression `int(... .scalar() or -1)` mapped a legitimate `0` to `-1`.
- **`--emit` route exporters no longer disagree with the screen** about what the
  crosswalk says (`route_model` shares one key with the new graph).

#### Documentation

`docs/UPGRADE_AUDIT.md` is closed, with what remains open named where it belongs
(object stores / Elasticsearch / SaaS-REST need a client and a live endpoint, so
they are absent rather than stubbed). `docs/PERFORMANCE.md` carries both measured
axes with their dates; the rows table was stale in the interesting way — 397
pairs from 2026-10-11 against 307 now, which is U-01 and U-03 changing which pairs
the fixture produces, not a regression.

New tests: 111. Suite 1,640 passed / 20 skipped / 2 xfailed.

---

## [0.8.63] - 2026-10-15

#### Added — match direction (cardinality)

A promoted pair is a *relationship*, and the product never said how many rows on
one side a row on the other relates to. That is now a first-class property:

- **Inferred.** `mesh_silos/core.py::cardinality_from_uniqueness` maps each
  column's profiled uniqueness (`DistSignature.n_uniq_estimate >= n`) to one of
  `1:1`, `1:X`, `X:1`, `X:X`, or `?` when the profiler saw no rows. The
  orchestrator attaches it to every pair (`EvidenceGraph.annotate_direction`), so
  it travels in `weave.json`, the API, and `id_crosswalk.csv` / `.parquet`.
- **Overridable.** `POST /api/pairs/direction` sets the direction by hand,
  role-gated to `steward` / `reviewer`, recorded in the signed audit chain, and
  persisted in `pair_directions.json` beside the weave (which is rewritten on
  every run). The API labels each value `inferred` or `manual`.
- **Visible.** A new **Model** screen renders the relationships with their
  cardinality and a selector to change it; the Crosswalk (Results) gains a
  **Direction** column. Both say that a change is auditable before you click.

`CandidatePair` gained a `direction` field and `id_crosswalk` gained a
`direction` column. `tests/unit/test_match_direction.py` pins the mapping, the
`?` state, and the serialisation.

#### Fixed — `mesh_silos/backend/csp_hashes.json` was not reproducible

Next writes a random build id into the inline hydration bootstrap on every
build, so 12 of the 14 CSP hashes changed on each `npm run build`. The committed
manifest could then never correspond to a rebuild: the tree went dirty after
every local build, and on a clean checkout `tools/_verify_csp.py` reported the
policy did not cover 10 of the routes — every page would have stayed on
"Checking your session…". Fixed with a constant `generateBuildId` in
`frontend/next.config.ts`; three consecutive builds now write the same file.

#### Removed — GitHub Actions CI

The hosted workflows (`.github/workflows/ci.yml`, `security.yml`) and
`dependabot.yml` were removed on request. Every gate is now run by hand —
`python tools/ci.py all`, `python tools/ci.py frontend`, `tools/_scan_secrets.py`,
`bandit`, `pip-audit` — and every document that pointed at a workflow was
updated. The consequence is stated plainly in `docs/LOOSE_ENDS.md`: nothing runs
automatically on push.

---

## [0.8.62] - 2026-10-15

**The project was renamed from `SILOS_MESH` to `MESH_SILOS`.** This is the one
place in the tree that names the retired project, and it has to: a reader who
greps the old name and finds nothing at all concludes they are holding a
different repository. `tests/unit/test_no_retired_name.py` enforces that — the
tree must be clean everywhere else, and this entry must exist, so the
exception cannot quietly become a hole.

#### Changed — the rename, and where it reaches

The name was in more places than the repository title, and several of them are
contracts rather than labels. Everything below moved together, because a name
that is renamed in one half of a two-sided agreement is not renamed, it is
broken.

| What | Was | Is |
| --- | --- | --- |
| Repository, project folder | `SILOS_MESH` | `MESH_SILOS` |
| PyPI distribution | `silos-mesh` | `mesh-silos` |
| Import name, package directory | `silos_mesh` | `mesh_silos` |
| Console script | `silos_mesh` | `mesh_silos` |
| Environment variables | `SILOS_*` | `MESH_*` |
| Error codes | `SILOS_E001` | `MESH_E001` |
| Project config file | `silos.json` | `mesh_silos.json` |
| PyInstaller spec | `silos_mesh.spec` | `mesh_silos.spec` |
| Public error type | `SilosError` | `MeshSilosError` |
| Request-id header | `X-Silos-Request-Id` | `X-MeshSilos-Request-Id` |
| Prometheus metric namespace | `silos_*` | `mesh_silos_*` |
| CSRF cookie | `silos_csrf` | `mesh_silos_csrf` |
| Browser token / session keys | `silos_token`, `silos_session` | `mesh_silos_token`, `mesh_silos_session` |
| Default signer key directory | `.silos_keys/` | `.mesh_silos_keys/` |
| Generated dbt/Looker/Cypher model and view names | `silos_<concept>` | `mesh_silos_<concept>` |
| Generated dbt project / profile | `silos_fabric` | `mesh_silos_fabric` |
| Postgres and MySQL demo credentials in the real-engine verifier | user `silos`, db `silos_demo` | user `mesh_silos`, db `mesh_silos_demo` |

**`silo` did not move.** It is the domain noun, not the product: a silo is a
data source that stays where it is, which is the entire point of the tool.
`POST /api/silos`, the `/silos` screen, `SiloSummary`, the `"silos"` key of
`mesh_silos.json` and the `silos_implicados` key of the Knowledge Framework all
name that concept. Renaming them would produce "the mesh never moves" and "6
meshes registered" — sentences that mean nothing. The rename test asserts the
domain noun survived as well, because a rename that erases the product's
subject matter would be a different and worse bug.

**Migrating an existing installation.** The rename is a clean cut: the retired
names are not accepted as aliases anywhere, on the grounds that a control which
honours several spellings has several ways to be disarmed by accident.
Concretely, an operator must:

- reinstall — `uv pip install -e .` (or `pip install mesh-silos`); the old
  distribution and its console script are not upgraded in place, they are left
  behind and must be uninstalled;
- re-export `MESH_*` variables; `SILOS_*` is ignored;
- move the signer key directory by hand if they want the existing audit chain
  to keep verifying. A new directory means a new keypair, and an old chain
  still verifies *internally* but is no longer anchored to the same key;
- re-login in the browser, because the storage keys changed.

#### Fixed — two defects the rename uncovered

Both are the kind this project treats as a defect: a statement that is false,
with nothing able to contradict it.

- **163 documented invocations of a command that does not exist.** The console
  script has been `silos_mesh` since the `silos` → `silos-mesh` rename in
  `05dd183`; there has never been a `silos` script. Yet `silos verify`,
  `silos weave`, `silos export`, `silos --version` and a dozen more appeared
  across the README, the runbook, the Makefile, the PyInstaller spec and the
  module docstrings — 163 of them. Following the documentation did not work,
  and no test looked at the documentation's *commands*. All now say
  `mesh_silos <verb>`, and the rename test pins the class:
  `test_no_documented_command_names_a_script_that_does_not_exist`.
- **The air-gap CLI test was vacuous on Windows.** `tests/integration/test_cli.py`
  set `Silos_ALLOW_NETWORK=1` in every CLI subprocess's environment. On POSIX
  that was inert — a misspelling of the canonical name, so the guard never saw
  it. On Windows environment variables are case-insensitive, so the same line
  resolved to the canonical `SILOS_ALLOW_NETWORK` and **disarmed the guard in
  the very subprocess whose job is to prove it works**, making
  `test_check_air_gap` assert nothing on the platform this project is developed
  on. The line is now removed rather than corrected: those subprocesses must run
  with the guard on, because that is the configuration that ships.

  The same class of bug is now closed properly rather than patched by memory.
  `scripts/run_tests.py` used to pop one specific retired spelling;
  it now cancels **every** `<something>_ALLOW_NETWORK` that is not the canonical
  one, which guards against the next misspelling as well. And the unit test
  that proves a non-canonical spelling is not a second hatch no longer skips on
  Windows: it uses a *prefixed* variant, whose property holds on both platforms,
  instead of a case variant that only differs on POSIX.

#### Added

- **`tests/unit/test_no_retired_name.py`** — the rename as an enforceable claim.
  It is boundary-aware on purpose: the new name *contains* the retired token —
  `MESH_SILOS` ends in `SILOS` — so a naive search matches the new name, and an
  audit that can never report zero cannot tell a finished rename from an
  unfinished one. It also asserts the *positive* side — the distribution, the
  import, the README title, the version metadata — because a rename can fail in
  both directions, and it asserts that the domain noun survived.
- **`docs/PERFORMANCE.md`** now records a measured non-decision: the backend was
  not rewritten in Rust, and the numbers that settle it are in the file.

---

## [0.8.61] - 2026-10-15

An adversarial audit pass, run in a loop, on the two questions "is any of this
wrong?" and "would a stranger be able to read it?". Seven defects, and one of
them had been quietly corrupting the product's central claim. Six of the seven
shared a single signature: **a number on screen that describes a different set
of data than the reader will assume.** None of them threw, none broke a type,
and all of them survived a screenshot review.

#### Fixed

- **The Jensen-Shannon divergence was wrong, in two copies, and nothing
  noticed.** `distribution_worker` and `temporal_worker` each carried a private
  implementation that had drifted from the other, and both computed the
  divergence with a `kl` closure that read the *outer* marginals instead of the
  pair it was given, plus an `if pa > 0 and pb > 0` guard that skipped every term
  when the two vocabularies did not overlap. Measured against known answers:
  two identical distributions with different row counts scored **33.2193** and
  **-0.3322** rather than 0; two *disjoint* distributions scored **0.0**, i.e.
  indistinguishable from two equal ones. The negative half then reached
  `score = 1 - (jsd + ljsd) / 2`, producing an `Evidence.score` of **1.439**
  outside the contract the type documents. On the synthetic bank this invented
  **28 spurious `CANDIDATE_LIKELY`-adjacent pairs** (363 → 335 after the fix).
  Both copies are gone: `mesh_silos/matching/divergence.py` holds one
  `jensen_shannon`, and the workers re-export it. `tests/unit/test_jensen_shannon.py`
  adds 55 tests parametrized over all three entry points — range, symmetry,
  the 0/1 anchors, monotonicity, empty sides, explicit-zero keys, hash-seed
  determinism — and `~15` lines of dead code went with it.
- **`/api/pairs` reported counts that disagreed with itself.** The interface
  computed its own verdict counts from the page it had already fetched, labelled
  them "on this page", and printed them one line from a badge reading the global
  total. The endpoint now returns `total`, `matched` and `facets`
  (`{promotion, silo}`), with the facets computed over the set narrowed **only**
  by `search` — a facet that collapses to zero the moment you select it cannot
  tell you what else is available, which is the only reason to show one. It also
  filters by `silo` server-side, because a browser-side filter over one page
  reports "no results" for a silo whose rows are on another page. It was doing
  exactly that.
- **The evidence map drew the first 100 of 335 pairs and called it the whole
  graph.** `frontend/app/map/page.tsx` called `getPairs()` with no arguments, so
  the endpoint's default `limit=100` applied, under a heading reading "Every
  match decision the orchestrator produced". The edge legend also claimed
  "thickness encodes score": the width is a constant looked up from a fixed
  table per verdict class, and `best_score` is never read by the renderer at
  all. Both are corrected, and the badge now names the silo filter as well as
  the truncation.
- **The review queue was the first 100 rows minus two verdicts.**
  `frontend/app/review/page.tsx` called `getPairs()`, then filtered `EXCLUDED`
  and `REDUCED` out in the browser and labelled the remainder "Queue size" — on
  a run with 335 pairs. It also keyed each recorded decision by **array index**,
  which is only stable while the entire list is rendered at once; and it
  rendered all 335 rows with three buttons each, a 4.7 MB full-page capture and
  roughly a thousand live handlers. The queue now asks the server for exactly
  its set (`promotion=MATCH,CANDIDATE_LIKELY,NO`, which is why the filter takes
  a comma-separated set at all), keys decisions by pair identity, and pages at
  25 rows. The raw score column is gone from both this page and the Crosswalk —
  measured on the synthetic bank, `NO` pairs reach 1.340 and `MATCH` pairs sit at
  1.000, so the number does **not** separate the classes and printing it under a
  heading called "Score" invited the wrong conclusion.
- **The audit screen showed the oldest entries and labelled them the log.**
  The read mirror is bounded and **evicts from the front**, so it retains the
  most recent entries — while `/api/audit` paged from offset 0 in insertion
  order. `frontend/app/audit/page.tsx` called it with no arguments and printed
  the count as "N entries", so an operator who had just signed a decision
  through the review queue could not find it: the entry was on the last page of
  a log the screen never paged past. The endpoint gained `order=oldest|newest`
  (default unchanged, so no caller breaks) and **refuses an unrecognised value**
  with the new `MESH_E011` rather than silently defaulting — silently
  defaulting is how the screen came to show the wrong end of the log. The drawer
  in the topbar had the same defect with a `.slice(-15)` on top, so it showed
  fifteen entries from the *middle* of the retained window under the caption
  "The last 15 orchestrator decisions".
- **The Overview summed every run and the Crosswalk served one.**
  `ProjectState.promotion_counts()` added up all jobs, and each run overwrites
  `candidates_json_path` — the file `/api/pairs` reads. With two runs the
  Overview reported twice the pairs the Crosswalk listed, "Matches 46 of 670
  pairs" against a Crosswalk badge reading 335, and "N pairs the orchestrator
  would not commit on" contradicted the review queue one click away. Both
  figures exist now, each named for its scope: `promotion_counts` is the latest
  run (the crosswalk, so the screens agree), `promotion_counts_cumulative` is
  the lifetime figure, and `runs_counted` says why they differ. The dashboard
  prints the cumulative number in a sentence that explains it counts work done,
  not pairs found.
- **`EvidenceType` had 11 members where the backend had 12.**
  `FRAMEWORK_GUIDED` was emitted by the framework worker and missing from
  `frontend/lib/types.ts`.

#### Added

- **`frontend/lib/evidence.ts`** — one place that says why a pair got its
  verdict. It mirrors `mesh_silos/core.py::CandidatePair.promotion` rule for
  rule, including the deliberate asymmetry that `VALUE_DISJOINT` vetoes a
  shape-only promotion but never downgrades an existing strong match. The
  Crosswalk and the review queue both render the decisive evidence as chips with
  a one-clause gloss and a verbatim worker `rationale`, and the Crosswalk has an
  expandable dossier showing every evidence record's worker id, score and
  scalars. **The verdict vocabulary — badge tone and hover gloss — lives here
  too**, because two pages render verdict badges and a third had its own copy:
  the same word must not be green on one screen and grey on another. This is the
  same class of defect as the duplicated Jensen-Shannon, one layer up.
- **`frontend/scripts/verify-evidence.mjs`** — 52 assertions: enum parity
  against the backend in both directions, classification parity, the verdict
  vocabulary's completeness and distinctness, 21 promotion-rule cases, sentence
  readability, and degenerate input. Wired into `tools/ci.py`.
- **`out/_shots/verify-pages.cjs`** — drives the real app in a real browser and
  asserts what each screen **says**, against what the API returns. It is what
  catches this entire class of defect: a screenshot shows a number, this checks
  the number is the right one. 24 assertions, including a second weave to prove
  the Overview does not inflate.
- **`tests/integration/test_backend_e2e.py`** grew a `woven` fixture — an
  explicitly depended-on, module-scoped weave — so the pair tests no longer
  inherit state from whichever test happened to run first. New tests cover the
  promotion set filter (set total == sum of members), the `limit` clamp, the
  Overview/Crosswalk agreement, and that a re-run does not change the headline
  figures. `tests/unit/test_backend_internals.py` covers the two scopes
  directly.
- The audit screen now discloses the mirror cap and its eviction count, which
  the endpoint had been publishing all along and the interface dropped on the
  floor.

#### Documentation

- `docs/ANTI_SLOP.md` gained the rule this pass was run on: a count, ratio,
  percentage or total rendered in the interface must name the set it counts, and
  a page that pages must say so.
- The `save_intake` citation moved with the code (`mesh_silos/backend/app.py:2495` →
  `:2517`), in both `mesh_silos/compliance/generators.py` and the test that pins
  it. The README and `docs/USER_GUIDE.md` test counts are current (**1478**).

---

## [0.8.60] - 2026-10-15

Four defects found by *running* the product rather than reading it, and the
documentation pass that came out of asking "would a stranger be able to use
this?". All four were invisible to 1393 passing tests.

#### Fixed

- **A stale CSP allow-list made the whole interface dead, silently.**
  `mesh_silos/backend/csp_hashes.json` is derived from a build — Next.js writes a fresh
  build-id into every export — and nothing compared the policy a running server
  had *loaded* against the export it was *serving*. Measured while auditing:
  **12 of 14** hashes matched nothing in the build on disk. `script-src` then
  blocks Next's hydration bootstrap, React never hydrates, and **every route
  stays on "Checking your session…" forever** while `/healthz` answers 200 and
  no log says why. `mesh_silos/launcher.py::_csp_coverage_warning` now hashes
  the export it is about to mount, compares it with the loaded policy, and
  prints an `ERROR` naming the count and the exact fixing command — from both
  entry points (`launcher.main` and `mesh_silos.serve`). It does not refuse to
  start: an API-only deployment is legitimate. The hashing itself moved to
  `mesh_silos/security/csp.py`, because the runtime now needs the same answer
  as the build tool and two copies of a security control that can silently
  disagree is the failure being fixed.
- **An audit response shape drifted and the page crashed.** `/api/audit`
  answers a page (`{items, total, offset, limit, …}`) and `frontend/lib/api.ts`
  typed it as a bare `AuditEntry[]`, so `entries.filter(…)` threw
  `TypeError: g.filter is not a function`: the Audit screen rendered blank and
  the topbar's audit drawer failed behind a toast. Both callers read `.items`
  now, and `tests/integration/test_zz_audit_and_time_contract.py` pins the key
  set in both directions.
- **Every clock in the interface read 21 January 1970.** The API sends epoch
  seconds; JavaScript's `Date` takes milliseconds. `new Date(1792058029.68)` is
  1970-01-21, not October 2026. All formatting goes through
  `frontend/lib/time.ts`, which decides the unit by magnitude rather than
  trusting the caller.
- **`frontend/scripts/verify-auth.mjs` was failing on `main`.** It was written,
  committed and run by nothing. A later change made `startWeave` reject on a
  401 — so a mutation cannot report a success that did not happen — and the
  harness still called it unguarded; the unawaited rejection killed the
  process. It now catches and **asserts** the rejection, because the throw is
  half of the documented contract, and both frontend harnesses run in CI.

#### Added

- **`tools/_smoke_ui.py`** — renders the real interface in a real browser and
  fails if it is not working. Dependency-free by design: `chrome --headless
  --dump-dom` prints the DOM *after* JavaScript has run, so no test runner and
  no `playwright` package are needed. The signal is a *silence* rather than a
  string — the prerendered HTML of `/` already contains the session splash, so
  what the splash means is "JavaScript did not run" — plus a password field on
  `/login/` that only exists once the client component renders. It skips with a
  loud message when no browser is present, because an air-gapped CI must not
  need a download to build. Verified in both directions: against a deliberately
  corrupted policy the DOMs fell from ~31 000 to ~12 000 characters and it
  exited 1; restored, it exited 0.
- **`frontend/scripts/verify-time.mjs`** — 23 assertions on the shipped
  timestamp module, including the historical value, the 1e12 boundary in both
  directions, ISO strings, absent values and durations.
- **`tests/integration/test_zz_audit_and_time_contract.py`** — the two
  contracts above, asserted where they can be true.
- **`tests/unit/test_csp_export_match.py`** — 12 tests on the CSP guard, in
  both directions, so it cannot become noise an operator learns to scroll past.

#### Documentation

- **`docs/USER_GUIDE.md` rewritten.** It was titled *"Sprint 1"* and quoted
  numbers from **0.8.37** — sixteen releases stale, and the first document a
  user reads. It now describes 0.8.59: the five things you actually do, the CLI
  surface verified against `--help`, the artefact table, and a "what it does
  not do" section.
- **The README gained a Documentation index**, and the reason is not
  decoration: **five documents were linked from nowhere**, so nothing pointed a
  reader at them and nothing noticed when they rotted. Every file in `docs/` is
  now reachable from the README.
- **`docs/RUNBOOK.md`** current-state examples updated (historical mentions left
  alone, because they are history). **`docs/ANTI_SLOP.md`** rules 6 and 8
  corrected — they still described shipped features as "Sprint 2" — and two
  rules added: every `file:line` citation must resolve to the symbol it names,
  and a user-visible defect found by running the product gets a check at the
  layer that can see it.
- **`docs/ROADMAP.md` rewritten to record execution**, not intentions: six
  items done with the check that proves each one.

#### Notes for whoever touches the test suite next

`tests/integration/test_zz_audit_and_time_contract.py` is named that way on
purpose. Several siblings use `os.environ.setdefault(...)` and then import
`mesh_silos.backend.app` at module level without reloading, so they depend on being the
first importer — `test_api_decision_custody.py` documents this. This module was
called `test_audit_and_time_contract.py`, sorted ahead of all of them, won the
race, bound the app to its own temporary sandbox, and made
`test_f7_exposure.py` fail 14 tests with a 401. Moving it after every other
importer fixed it; the reload-and-restore in its fixture makes it correct even
if the ordering changes again.

---

## [0.8.59] - 2026-10-15

Three bugs that the test suite could not see, because all three only appear
when the interface talks to a real backend; plus the automated security gates
the repository was missing.

#### Fixed

- **The interface did not hydrate at all when the CSP hashes were stale.**
  `mesh_silos/backend/csp_hashes.json` is derived from a build — Next.js writes a fresh
  build-id into every export — and nothing compared it against the export being
  *served*. When the two drift, `script-src` blocks Next's inline hydration
  bootstrap and **every route renders "Checking your session…" forever**, with
  no error anywhere except the browser console. Re-running
  `python scripts/build_ui.py` regenerates the file; `docs/ROADMAP.md` item 1 is
  the change that makes the drift impossible to miss.
- **The Audit page crashed and rendered blank.** `/api/audit` answers a page
  (`{items, total, offset, limit, …}`) and `frontend/lib/api.ts` typed it as a
  bare `AuditEntry[]`, so `entries.filter(...)` threw
  `TypeError: g.filter is not a function`. `getAuditLog()` now returns the paged
  shape, and both callers — the page and the topbar's audit drawer, which had
  been failing silently behind a toast — read `.items`.
- **Every clock in the interface read 21 January 1970.** The API sends epoch
  *seconds* (Python `time.time()`); JavaScript's `Date` takes *milliseconds*, so
  `new Date(1792058029.68)` is 1970-01-21 and not October 2026. All formatting
  now goes through `frontend/lib/time.ts`, which decides the unit by magnitude
  rather than trusting the caller.

#### Security

- **`tools/_scan_secrets.py`** — an offline secret scanner (stdlib only, about
  a second over the tree) with a reasoned `# allowlist-secret:` opt-out, its own
  test suite, and no network dependency. A hosted scanner would have been the
  one part of this repository that could not run on a disconnected machine,
  which is the whole point of the product.
- **A `bandit` gate** at medium severity and above, configured by `.bandit`,
  with both skipped rules and the reasoning written into the file. Running it
  found a real gap: `mesh_silos/extractors/docx.py` handed a `.docx` body part
  straight to `xml.etree` with no DOCTYPE check, so a "billion laughs" document
  could make the parser exhaust memory. The existing `MAX_XML_BYTES` cap does
  not cover it — the compressed part stays tiny while the expansion happens
  inside the parser. A DOCTYPE is now refused before the parser sees it.
- **A `pip-audit` gate** over the installed dependency set, Dependabot on a
  monthly grouped schedule, and `.pre-commit-config.yaml` whose hooks are all
  local (no cloned hook repositories), so `pre-commit install` works offline.
- `.gitattributes`, pinning the line-ending policy (the index is already LF for
  387 of 395 files) and marking generated files as such.

#### Documentation

- **`docs/ROADMAP.md`** — what to do next, ordered by what breaks the product
  versus what merely annoys, with a check named for every item.

#### Known gaps, stated rather than implied

- **`diskcache 5.6.3` (PYSEC-2026-2447)** is a hard *transitive* dependency of
  `llama-cpp-python` (`Requires-Dist: diskcache>=5.6.1`) that MESH_SILOS never
  imports, and the advisory has **no fixed version** to move to. It affects only
  the `[llm]` extra. The dependency gate ignores that one ID, with the reason
  recorded in the workflow rather than left implicit.
- **The `[train]` helpers fetch from the Hugging Face Hub without pinning a
  revision** (Bandit B615, 6 sites in `slm/train/*` and
  `fixtures/download_model.py`). Development-only, and the shipped runtime
  never calls them — but it is a real supply-chain exposure on the machines
  that do. Skipped in `.bandit` with the reason written down; pinning is
  `docs/ROADMAP.md` item 7.

---

## [0.8.58] - 2026-10-15

**No tag.** The SLM engine becomes something the program can carry inside
itself, on every platform; `[llm]` is slimmed to the engine; and a pass over the
repository's own documentation, which had drifted.

#### Fixed

- **The semantic reasoner could not find the model the repository ships.**
  `_default_model_path()` checked a fixed list of exact filenames that did not
  include the `MESH_`-prefixed one actually shipped
  (`models/MESH_EuroLLM-1.7B-Instruct.Q4_K_M.gguf`, 996 MB), so a checkout that
  plainly had the model reported it as missing — and `mesh_silos weave --with-llm`
  silently fell back to rules-only. The resolver now lists that name first and,
  failing the exact names, takes any `models/*.gguf` (deterministic order) from
  `./models`, the baked engine's `model/`, or `$MESH_DATA_ROOT/models`. Pinned
  by four tests.

  Also recorded, because it is the question the SLM keeps raising: the reasoner
  is a **1.7 B EuroLLM, in-process, CPU-only**. It is a tie-breaker over *two
  columns and 5 sample values each* — it never sees a table or a database, so
  its prompt is ~1–2 k tokens and it does not need (and is not given) a long
  context. The shipped GGUF is trained at **8192** tokens (`n_ctx_train`); the
  runtime default is `MESH_LLM_CTX=2048`; there is **no YaRN** and none is
  wanted — scale to billions of rows comes from reservoir-sampled column
  signatures, not from context length. See `docs/PERFORMANCE.md`.

#### Changed

- **The engine can be baked into the program.** `mesh_silos/slm/engine/` is a
  new seam: `tools/vendor_llm_engine.py` copies the `llama_cpp` runtime into
  the package and the reasoner loads it from *inside* MESH_SILOS instead of from an
  installed dependency. It is genuinely self-contained: the vendored package
  keeps its name (`llama_cpp`) and the loader prepends its directory to
  `sys.path`, because its internal imports are absolute — renaming it only
  *looked* independent while the real package was also installed (measured:
  with the dependency blocked, a renamed copy still ran `import llama_cpp`).
  ~12 MB unpacks, of which ~6 MB is shared libraries; the model is the heavy
  part and is opted in separately. Build the standalone folder with
  `--with-slm [--slm-model <file.gguf>]`.
- **The baked engine is cross-platform.** The vendored tree is the platform's
  shared libraries (`*.dll` / `*.so` / `*.dylib`) and the upstream wheel is
  `py3-none-<platform>`, so one bake per OS/arch. `.github/workflows/ci.yml` now
  builds and verifies it on **ubuntu + macos + windows**
  (`tools/_verify_baked_engine.py`), so the claim is checked, not assumed.
  `docs/ENGINE.md` records the whole mechanism.
- **`[llm]` is the engine only.** It used to drag in `huggingface-hub`,
  `gguf`, `safetensors` and `sentencepiece` — none of which are used to *run*
  the reasoner. They are download/convert/training tooling and now live in the
  new `[llm-tools]` extra and in `[train]`.
- **`[all]` now includes the engine.** The old exclusion ("no wheels, so pip
  compiles from source and needs CMake") was true of earlier releases and is
  **false for `llama-cpp-python` 0.3.x**, which ships `py3-none-<platform>`
  ctypes wheels (verified: the installed 0.3.36 is `Tag: py3-none-win_amd64`,
  no `.pyd`, no compiler). `pip install "mesh-silos[all]"` now yields a working
  local engine; the ~1 GB model is still a separate download.

#### Documentation

- The README repeated one paragraph **four** times and the FAQ **three**; each
  is stated once now.
- The repository was renamed to `MESH_SILOS` but the install/clone URL, the
  CONTRIBUTING install line, `CITATION.cff` and the RUNBOOK still pointed at
  `PABLO-BOLADO/MESH_SILOS`. Corrected; `tools/_verify_publication.py` checks the new name.
- The CLI told users to run `silos …` (its help epilog and four error messages)
  when the console script is `mesh_silos`. Fixed — the product no longer names
  an unrelated PyPI package in its own instructions.
- **`uninstall` is documented** (it existed and was tested but appeared in no
  running doc, and one doc denied it): a README section with `--dry-run`,
  `--yes`, `--include-models`, and the release gate that asserts residue 0.
- **Getting the crosswalk into Power BI (and Tableau / Looker / …) is
  documented**: the CLI flags, the programmatic `run_exporter` path, a table of
  what each exporter emits and what opens it, and the honest note that the CLI
  writes an empty `translation_tables/` (values need a provider).
- The README worker table listed the inert `EmbeddingWorker` beside the eight
  real ones; the row now says it is not in `DEFAULT_WORKERS`.
- `frontend/README.md` was untouched `create-next-app` boilerplate; replaced
  with the real build/staging steps and the server-vs-client-component trap.
- `docs/GOAL_PROMPT_FINAL.md` (a frozen 0.8.38 brief that self-contradicted on
  `uninstall`) is header-flagged as a historical snapshot.
- The stale "needs CMake / no Windows wheel" claim was corrected in `README`,
  `CONTRIBUTING`, `ARCHITECTURE`, `FAQ` and `RUNBOOK`.

---

## [0.8.57] - 2026-10-13

**No tag.** Correctness fixes found by an independent UI/backend audit: five
defects where the product *looked* right and was not. Every one is now pinned
by a test, and none of them was hypothetical — each was reproduced in the tree
before it was changed.

- **The compliance dashboard was a build-time server component.** With
  `output: "export"`, `app/compliance/page.tsx` was evaluated by `next build`,
  so it baked the fixture scores straight into
  `frontend/out/compliance/index.html` (verified: literal `84%`, `92`, `88`,
  `"Ready for auditor walk-through."`) and the browser never re-fetched them. A
  deployment with a live backend still showed the demo numbers, with no
  warning, forever — the exact failure the data-source provenance system exists
  to prevent. It is now a client component reading through `useResource` and
  marking fixture data with `<DataSourceCallout>` like every other screen, with
  a skeleton instead of baked numbers while the read settles. The static
  DPIA / Annex IV tables no longer claim to be "auto-generated from the run".

- **"Chain integrity: Valid" was hardcoded.** `app/audit/page.tsx` drew a green
  `ShieldCheck` and the word "Valid" unconditionally, ignoring the
  `audit_log_chain_intact` and `audit_log_anchored` fields that existed
  precisely to report it. It now reads them and distinguishes the three real
  outcomes: anchored custody, internally-consistent-but-unanchored (tamper-
  *evident*, not custody), and failed verification. The same page rendered
  `undefined…` for a missing signature (`e.prev.slice`, `e.signature?.replace`);
  both are gone.

- **"Run weave" reported success when the backend was down.** `startWeave()`
  fell back to `{ id: "demo-job", status: "queued" }` on any error, and the
  topbar announced "Weave started — Job demo-job is queued". Starting a run is
  a mutation, and a mutation that did not happen must reject; the fallback is
  removed and the toast now reports the real failure.

- **`bootstrap_admin` swallowed every failure.** Setting
  `$MESH_BOOTSTRAP_USER` / `_PASSWORD` with a password below the 12-char floor
  created no admin and returned `None` — the operator was left believing the
  seed had run because they had configured it. Only the "already exists" case
  is a quiet no-op now (idempotency); every other failure propagates. A new
  regression test covers both halves.

- **The audit mirror mixed signed and unsigned entries under one durability
  claim.** `POST /review` and `user.disable` reach the signed Ed25519 chain via
  `record_audit`; `silo.register/remove`, `job.start/end` and `intake.*` were
  written only to the in-memory list. `GET /api/audit` returned that list under
  a single "signed chain" label, so a reader could not tell a custody-grade
  decision from a process-memory log line. Each mirror entry now carries
  `durable` and the `chain_hash` it landed on, the endpoint publishes an honest
  `scope` string, and `/audit` labels every row `signed` or `memory`.

Also: the DPIA claim register cited `mesh_silos/backend/app.py:2386` for `save_intake`;
this change shifted it, so the citation is updated to `:2393` and
`tools/_gen_citation_table.py` regenerated clean (29 line citations anchored).

Verified: full suite **1344 passed / 0 failed / 20 skipped / 2 xfailed** (1366
collected); `ruff check` clean.

---

## [0.8.56] - 2026-10-12

**No tag.** Standalone, KISS: the product runs from one folder with
nothing installed on the machine — no Python, no pip, no Docker, no
network, no external service.

`tools/build_standalone.py` builds `dist/silos-standalone/`: a relocatable
CPython (provisioned by uv) plus the wheel's declared dependencies and
`pypdf`, installed *into* that runtime, with the staged UI and
`Start.bat` / `start.sh` / `VERIFY.bat` launchers. The operator unzips and
double-clicks; nothing installs. Measured: **183 MB** on disk, **77 MB**
resident while serving the UI. `pyarrow` is 84 MB of it — Parquet is a
first-class silo format, so it stays.

"Minimal" is enforced, not asserted. The builder fails if a forbidden
package (`torch`, `snowflake`, `google`, `databricks`, `llama_cpp`,
`bitsandbytes`, `transformers`) is present, probes that every required
import resolves, and strips the package installer (~10 MB) because nothing
at runtime imports `pip`. Its self-test runs *inside the finished folder*:
`--version`, `check-air-gap`, `verify`, and `/` over HTTP.

Also fixed, found while writing it: `SETUP.bat` and `setup.sh` — the
documented bootstrap — installed only `pyarrow pyyaml`. The core needs
fastapi/uvicorn/starlette/pydantic, cryptography, argon2-cffi, SQLAlchemy
and openpyxl too, so following the bootstrap produced an install that
failed at `mesh_silos verify`. Both now `pip install .`, which pulls exactly the
declared dependencies by construction, and prove it with air-gap+verify.

Verified: `python tools/build_standalone.py` -> wheel built, runtime
provisioned, deps installed, minimality probe clean, self-test OK (version,
air-gap, verify, UI over HTTP); `dist/` is gitignored; ruff clean. Version
0.8.55 -> 0.8.56.

---

## [0.8.55] - 2026-10-11

**No tag.** The last item of §7: the weave budget, formalised. A budget
written after seeing the number is a description, not a budget, so the
numbers were measured first and the ceilings were then set with headroom —
and the ceilings live as constants in a tool that exits non-zero when they
are exceeded, which is what turns a number in a document into a gate.

`tools/_measure_weave_budget.py` builds the deterministic fixture, weaves
four silos and reports wall time and peak memory, measured in two separate
passes (`tracemalloc` slows execution 2–3×, so a wall time taken under it
measures the profiler). New `docs/PERFORMANCE.md` records the method, the
table and the ceilings.

Measured at 10k and 100k rows/silo, the two things worth knowing both came
out right: the per-row cost **falls** with scale (the XLSX parse is a
fixed ~5 s, so it dominates the small run and vanishes into the large one),
and the pair count is **essentially constant** — 397 → 401 for ten times
the rows — which is the blocking keeping the match search sub-quadratic.
The small-scale row is the conservative one; the ceilings sit ~3× above it
(400 ms/1k rows, 4,000 KB/1k rows) and are a regression gate, not a
grade for a laptop.

Verified: `python tools/_measure_weave_budget.py --rows 10000` and
`--rows 100000` both PASS; ruff clean; README release-gate list updated.
Version 0.8.54 -> 0.8.55.

---

## [0.8.54] - 2026-10-11

**No tag.** §7's concurrency item: the in-memory rate limiter and the
revocation denylist, raced for real. Both are single-process by design
(documented on each), and both are guarded by a lock — but "there is a
lock" is not evidence, because a lock only helps if it covers the *whole*
read-modify-write.

`tests/unit/test_concurrency_limits.py` starts 32 threads on a `Barrier`
so they reach the guarded region together, then asserts the invariant a
lost update would break: the limiter admits **exactly** its limit (5), a
rejected booking consumes nothing, the FAILURE bucket is spent
independently of the total bucket, a disabled limiter admits everyone, and
distinct keys do not bleed into each other. The denylist half asserts the
*absence* of `RuntimeError: dictionary changed size during iteration`
while threads revoke and prune concurrently.

Crucially, the assertion was shown to have teeth: a deliberately
non-atomic limiter (read, yield, write) admits **32** where the atomic one
admits 5, so the test fails the moment the read-modify-write stops being
atomic. A gate that cannot go red is a gate people stop running.

Verified: pytest tests -> 1337 + 6 passed, 20 skipped, 2 xfailed (1365
collected); ruff clean. Version 0.8.53 -> 0.8.54.

---

## [0.8.53] - 2026-10-11

**No tag.** §6's frontend item, closed by rebuilding the UI from source
rather than trusting the staged export already in the tree.

`npm ci` (Node 24.19.0, npm 11.17.0) and `npm run build` (Next.js 16.3.5,
`output: "export"`) were run **outside OneDrive** — the sync client locks
`node_modules`, so the build happens under `%LOCALAPPDATA%` and only the
resulting export is copied back. The build prerendered all 12 routes to
112 files; `scripts/build_ui.py --stage-only` staged them (2725.4 KB) into
`mesh_silos/frontend/out` and regenerated `mesh_silos/backend/csp_hashes.json`;
`tools/_verify_csp.py` is green on all 10 routes with `unsafe-inline`
absent. The wheel gate passes again against the fresh UI, HTTP block
included.

That gate then flaked once with `failed to locate pyvenv.cfg`: this host's
`%TEMP%` is cleaned aggressively — the same thing had already eaten a
throwaway GPG keyring — and the cleaner removed the gate's venv mid-run.
It now accepts `MESH_VERIFY_WORKDIR` to pin its scratch directory; with a
stable one it is green end to end. The GPG run below was made atomic in
one command for the same reason.

Still residual in §6: the TestPyPI rehearsal (operator credentials), with
the exact commands written in docs/VERIFICATION_PLAN.md.

---

## [0.8.52] - 2026-10-11

**No tag.** The last executable item of §6: the release signature. GnuPG
2.4.9 turned out to be already present — it ships inside Git for Windows,
so no `winget install` was needed.

`tools/sign_release.py` was verified end to end against real artefacts
from `mesh_silos verify`, using a throwaway key in a temporary keyring
(never the operator's): the manifest is written and detached-signed,
`gpg --verify` reports a **Good signature** (exit 0), every hash in the
manifest re-computes to the artefact on disk, and **tampering with the
manifest flips it to a BAD signature** (exit 1) — the chain is
tamper-evident, not merely present. The operator signs with their own
key; this proves the tool and the invariant, not a shipped signature.

Still residual in §6: the TestPyPI rehearsal (operator credentials) and
the frontend rebuild from source.

---

## [0.8.51] - 2026-10-11

**No tag.** Docker is decoupled from the project. The product never
required it — `pip install mesh-silos[all]` is the documented install,
and `pyproject.toml`, `Makefile` and `tools/ci.py` contain no reference to
a container runtime; no test invokes one. But §6 of the verification plan
did: the only thing that booted the ASGI app and asked for `/` was
`docker build`, and the author is uninstalling Docker Desktop, so that
check would have gone dead the moment the engine was gone.

The replacement proves the same property against the artefact that
actually ships. `tools/_verify_wheel_install.py` already built the wheel,
installed it into an isolated venv with no `PYTHONPATH` and no repo on the
path, and compared the wheel's UI payload to the staged export byte for
byte; it now also **starts the installed wheel's ASGI server**
(`uvicorn mesh_silos.serve:app`) and asserts `/healthz` → 200 `ok`,
`/version` → 200 with the declared version and
`outbound_network_blocked: true`, and `/` → 200 with the UI. That is the
container check without a container, on the delivery path the README
documents, and it runs on any machine with Python.

`Dockerfile`, `docker-compose.yml` and `frontend/Dockerfile` remain, with
a header that states plainly they are **optional**; a wheel or an sdist is
the product. `docs/VERIFICATION_PLAN.md` §0 and §6 and the README reflect
the change.

Verified: `python tools/_verify_wheel_install.py` → every check OK,
including the new HTTP block (`/healthz` 200 `ok`, `/version` 200,
`/ serves the UI` 200, on the 1410 KB wheel); README guards
(`tests/unit/test_readme_truth.py`, `tools/_verify_readme.py`) green.
Version 0.8.50 -> 0.8.51.

---

## [0.8.50] - 2026-10-11

**No tag.** Closes §7 of `docs/VERIFICATION_PLAN.md`, the depth half: a
fuzz over the identifier path and a re-check that the deterministic
artefacts are still byte-stable after eight releases of change.

The identifier path is the only place MESH_SILOS interpolates third-party text
into SQL (an identifier cannot be bound as a parameter). Three connectors
carry a copy of the guard, and 0.8.41/0.8.42 changed two of them from
*reject* to *quote*, so "the injection tests pass" rested on a handful of
hand-written examples. `tests/unit/test_identifier_fuzzing.py` composes
500 + 200 names from 23 injection pieces (`"`, `;`, `--`, `DROP`, `\x00`, …)
under a fixed seed and drives them through the real SQLite connector, then
asserts the two properties that actually matter: the decoy table the
payloads name is still there with its row (nothing became code), and a
legitimate awkward name the payload is shaped like — spaces, accents,
quotes, a leading digit — is still *readable*, not refused. Writing it
found the real contract is two-stage (refuse empty/NUL/over-length, quote
everything else), which the test now pins instead of assuming.

Reproducibility re-verified: two `mesh_silos verify` runs under different
`PYTHONHASHSEED` give 11/12 artefacts byte-identical; only `audit.jsonl`
differs, and only in its timestamps and chain signatures, by design.

**Found by the guard that exists for it.** The full suite after 0.8.49
went red on `test_compliance_claims.py::TestCitationAnchors`: 0.8.49's
`_replace_with_retry` added ~28 lines to `mesh_silos/backend/app.py` and pushed
`save_intake` from line 2358 to 2386, so the compliance claim that cites
the line, and the symbol table beside it, both pointed at a docstring
continuation. 0.8.49 was committed from a targeted subset rather than
the full suite — which is exactly the opening this guard closes. Both
the citation and the symbol table now read 2386, and the anchor was
re-audited: the insertion sits at line ~2354, so it is the only
`mesh_silos/backend/app.py` anchor in the project that moved (the rest are all
above it).

**No tag.** The Docker image finally builds *and* serves the product — and
getting there found three real defects, two of them in the container.

**The image was API-only.** `docker build`'s `CMD` was `uvicorn
mesh_silos.backend.app:app`, which mounts no interface; the UI is mounted by
`mesh_silos.launcher`, a desktop entry point. So the wheel shipped 112 UI
files, the build checked them, and `/` returned **404** — the one failure
mode the whole staging step exists to prevent. New `mesh_silos/serve.py`
mounts the staged export and exposes the same app; `CMD` and
`docker-compose.yml` point at it. Verified in the container: `/version` 200
(`outbound_network_blocked: true`), `/healthz` 200, `/` → **200, 11.4 KB of
HTML**.

**The build's own gate could not pass.** `scripts/build_ui.py --check` ran
*before* `pip install`, and it runs `tools/_verify_csp.py`, which imports
`fastapi.testclient` — so it died with `ModuleNotFoundError: fastapi` and
no image had ever been built from this file. The install now runs first.

**A Windows + OneDrive 500.** `os.replace` onto `data/intake/framework.yml`
failed with `WinError 5` when a sync client or antivirus held the file open,
and the endpoint returned 500. That is the target user's machine. The
rename now retries briefly (`_replace_with_retry`) before surfacing the
error. This was the source of the long-standing intermittent
`test_intake_save_is_rate_limited` failure.

Also fixed while building: a test that imported `mesh_silos.serve` in-process
polymerised the shared app and broke three unrelated tests in the container
(now run in a subprocess, as the container does).

---

---

## [0.8.49] - 2026-10-11

**No tag.** `no entry - no surviving record`. One commit names this
version, `686f9ca` (2026-10-11, *"serve the UI in the image; fix the build
gate and a Windows 500"*); the work it describes is the Dockerfile and OCR
pass recorded under 0.8.48. The numbering diverged from the metadata and
nothing newer was written for it, so this entry stops here rather than
inventing a second account of the same change.

## [0.8.48] - 2026-10-11

**No tag.** Local OCR is exercised for real, and that turned up a
Dockerfile whose own gate made the image impossible to build.

**`docker build` had never succeeded from this Dockerfile.** Its
staged-UI + CSP guard (`python scripts/build_ui.py --check`) ran *before*
`pip install`, and that guard runs `tools/_verify_csp.py`, which imports
`fastapi.testclient` to serve the export. Without the app's dependencies
the guard failed with `ModuleNotFoundError: No module named 'fastapi'`,
so the build died at step 15 every time. The install now runs first and
the guard runs after it (and before the test tooling is removed). This is
the same "a check that cannot pass is a check people stop running" shape
the wheel verifier had.

**OCR extracts real text and redacts PII.** OCR was only ever tested in
its *absent* state (it degrades with a clear message). New
`tools/_verify_ocr.py` rasterises a page, runs the real Tesseract engine
via `mesh_silos.extractors.extract`, and asserts the text comes back and
an email drawn into the image is redacted (`<redacted:email:...>`) before
it is returned. Measured green with Tesseract 5.4.0.

---

## [0.8.47] - 2026-10-11

**No tag.** The local LLM is finally exercised for real — before this,
everything about the reasoner was tested except running it.

`llama-cpp-python` installed from its prebuilt CPU wheel, and the reasoner
run against a real 996 MB GGUF: a verdict comes back (MATCH, 0.95) in 3 s,
`reasoner.model` reports the file that was opened, two identical calls at
temperature 0 agree, and **each call appends a signed entry** to
`inference_log.jsonl` carrying the `input_sha256`, the model path, the
confidence and the decision impact (EU AI Act / MASTER §2.8). The
kill-switch `MESH_LLM_DISABLED=1` yields a `DisabledReasoner` that never
infers. End to end, `mesh_silos verify --with-llm` produced **256 SEMANTIC
evidence records and 43 MATCH** against 23 in rules-only mode.

New `tools/_verify_llm_inference.py` makes all of that repeatable, and
reports MISSING (not pass) when the model or the binding is absent.

---

## [0.8.46] - 2026-10-11

**No tag.** The SQL connectors are verified against real Postgres and
MySQL servers, and that found a documented connection form that did not
work.

**`sqlalchemy+<dialect>+<driver>` was documented but not registered.**
The connector docstring advertises `sqlalchemy+mysql+pymysql://` and
`sqlalchemy+postgresql+psycopg://`, and the connector strips only the
`sqlalchemy+` prefix before handing the rest to `create_engine` — so the
form works at the connector. But `registry.open_silo` matched schemes
exactly and only knew `sqlalchemy+<dialect>`, so the documented form
raised `ValueError: No connector registered`. An operator with `pymysql`
installed but not `mysqlclient` therefore could not reach MySQL at all.
`open_silo` now routes any `sqlalchemy+…` scheme to the generic factory.

**Real servers, not mocks.** New `tools/_verify_real_db_engines.py`
drives the connector against `postgres:16` and `mysql:8` containers (the
Chinook schema, 11 tables each): table discovery, column reflection, real
row counts, value reads, and streaming. It then creates a table whose
name has a **space** (`Order Details`) and a name carrying a double quote
with a `; DROP TABLE` payload, reads both through the connector, and
asserts the data returns and the injected statement never ran — the
property the v0.8.41/0.8.42 identifier work claims, now checked on two
real engines. Measured green on both.

Previously only SQLite (stdlib) was exercised against a live database.

---

## [0.8.45] - 2026-10-11

**Tagged `v0.8.45`.** Release notes: [RELEASE_NOTES_0.8.45.md](RELEASE_NOTES_0.8.45.md).
The Python support claimed in the classifiers is now swept
locally, and profiling a large weave found and fixed its real hot spot.

**3.11 / 3.12 / 3.13 / 3.14 all pass.** The classifiers and
`requires-python` claimed four interpreters, and the CI matrix meant to
prove it has never executed here. `tools/_verify_all_pythons.py` builds
one venv per interpreter, installs the way CI installs, and runs the
whole suite: **1329 passed, 21 skipped, 2 xfailed on each**, verified on
this host.

**The profiler was the weave's bottleneck, not the matching.** cProfile
over a 750 000-row weave (250k rows × 3 CSV silos, the massive fixture)
put `builtins.sum` at the top with **680 654 calls, ~6 s cumulative**, all
of it inside `signature_from_values`: three independent passes over every
*character* of every value —
`sum(sum(1 for c in s if c.isdigit()) for s in as_str)` and its alpha and
space twins. Counted once with `Counter.update` (a C-level bulk update)
and summing the tiny distinct-character table afterwards, the ratios are
identical and the passes collapse to one. Measured on the same fixture:
**wall 4.68 s → 2.36 s (≈2×), 29 → 57 pairs/s**, and `builtins.sum` and
`signature_from_values` drop out of the hot list. No assertion changed;
the full suite is green.

---

## [0.8.44] - 2026-10-11

**No tag.** Two verification defects of the same shape — a check that
measured less than it claimed.

**The SBOM understated the dependency closure.** `tools/gen_sbom.sh`
carried its list of runtime dependencies **by hand**, and it had drifted
to **three** (pyarrow, PyYAML, SQLAlchemy) while `[project.dependencies]`
declares **ten** — argon2-cffi, cryptography, openpyxl, fastapi,
starlette, pydantic and uvicorn were absent, though the server stack is a
hard requirement (`python -m mesh_silos` boots FastAPI). An SBOM that
understates the closure is a custody document that is wrong. It is now
`tools/gen_sbom.py`, which reads `[project.dependencies]` and every
`[project.optional-dependencies]` extra directly, so a new dependency
appears in the SBOM automatically and the two cannot disagree. A declared
dependency that is not importable here is emitted with `"present": false`
rather than dropped — the SBOM describes the package, not the machine.
Measured: 10 runtime + 22 optional components, no duplicates. It is
Python, not `.sh`, because this host has no POSIX shell — which is why the
old script could never be run here.

**The claimed Python support was never swept locally.** The classifiers
and `requires-python` claim 3.11 through 3.14, and the CI matrix that is
meant to prove it has never executed on this host. `tools/_verify_all_pythons.py`
closes that gap: one venv per interpreter, installed the way CI installs,
the whole suite run, one summary line each.

---

## [0.8.43] - 2026-10-11

**No tag.** Adds a plugin/extras verification tool and records a measured
fact about the heaviest extra.

**`tools/_verify_extras_matrix.py`.** Every published extra is a promise —
`[all]` claims a working connector matrix, `[pdf]` claims PDF intake — and
nothing verified them. This builds one clean venv per extra, installs the
project with exactly that extra, and probes the module the extra exists
for from a neutral working directory: base, `[pdf]`, `[ocr]`, `[dev]`
are installed and probed; `[llm]`, `[train]`, `[cloud]` and `[all]` are
**documented** with their measured reasons rather than skipped silently.
Result: `EVERY DECLARED EXTRA INSTALLS OR DEGRADES WITH A MESSAGE` —
`ocr` degrades (no Tesseract binary), everything else installs clean.

**`[cloud]` did not install in 30 minutes** — the three warehouse drivers
pull in `google-cloud-*`, `grpcio` and their closure. That is recorded
because it is why `[all]` is the heavy extra, and it is why the matrix
documents `[cloud]`/`[all]` instead of re-installing them on every run;
the drivers are exercised directly by `tests/unit/test_cloud_connectors.py`.

---

## [0.8.42] - 2026-10-11

**No tag.** Completes the v0.8.41 identifier fix for the SQLAlchemy
connector (Postgres / MySQL / MSSQL / Oracle).

v0.8.41 quoted identifiers in the SQLite connector and left the
SQLAlchemy connector's `_is_safe_ident` reject-list in place: a table
whose name was outside `[A-Za-z0-9_]` had its row count skipped and was
refused on `iter_rows`/`values`. It now quotes through the **dialect's
own** preparer — `conn.dialect.identifier_preparer.quote(name)` — which
is strictly better than the ANSI helper because it knows each engine's
rule (Postgres/SQLite double quotes, MySQL backticks, MSSQL brackets).
`_is_safe_ident` is gone; a hostile name is read and counted, and the
injected `; DROP TABLE` stays inert.

The tests now assert the **property** rather than the mechanism: the
hostile table is readable (row count 3, not -1) and the statement the
payload names never ran. One measured curiosity is recorded in the tests
rather than papered over — SQLite does not even raise on the hostile
column, it treats an unknown double-quoted identifier as a string literal
— so the assertion is that `orders` is intact, which is the guarantee
that holds whatever the engine does with the quoting.

`cloud.py::_safe` is the one remaining copy and is **not** changed: its
quoting is per-dialect and cannot be verified without a warehouse, so it
is not done blind. Filed in `docs/LOOSE_ENDS.md`. README test count
1354 -> 1352.

---

## [0.8.41] - 2026-10-11

**No tag.** The SQLite connector now quotes untrusted identifiers
instead of rejecting them, so a real-world table name it used to skip is
read.

**A legitimate table was being dropped silently.** Identifiers that come
from the third-party `.sqlite` file (table and column names) are
untrusted input, and v0.6.1 met that with a reject-list: any name outside
`[A-Za-z0-9_]` was refused. That kept the injection out but also skipped
any table whose name a real schema happens to use — measured against
Northwind, whose `Order Details` has a space. The effect was the one the
old docstring said must not happen: the operator's connected data
disappeared from the weave with only a log line.

The connector now quotes every interpolated identifier through
`mesh_silos/fabric/identifiers.py::quote_identifier` — the canonical
helper the route exporters already used, so there is one definition of a
safe identifier rather than four. A name carrying `"` or a
`; DROP TABLE` payload becomes one inert identifier; only a name no
quoting can express (empty, whitespace-only, NUL, over-length) is still
refused, as `UnsafeIdentifierError` (a `ValueError`, so `assets()` still
skips-and-logs that narrow case). Measured on the exact schema that
exposed it: `northwind.db` registers **13 assets** where it registered
12, with `Order Details` present and readable.

Two modules still carry the reject-and-skip pattern and are NOT changed
here: `sqlalchemy_connector._is_safe_ident` and `cloud._safe`. The
SQLAlchemy fix is its dialect's own `identifier_preparer.quote`; the
cloud fix is per-dialect and **cannot be verified without a warehouse**,
so it is not done blind. Neither is a regression — a silo uses one
connector. Both are filed in `docs/LOOSE_ENDS.md`.

The DPIA citation of `mode=ro` moved from `sqlite_connector.py:41` to
`:42` (the new import), and the README test count to 1354.

---

## [0.8.40] - 2026-10-11

**No tag.** Two verification items closed: the release lifecycle gate now
proves the whole download → install → accept → uninstall path, and the
long-standing `test_outputs.py` flake was reproduced off 3.11 and given a
cause.

**`tools/_verify_wheel_install.py` could not go green.** Its import check
ran `print(silos.__file__)` after the package was renamed to
`mesh_silos`; `silos` was never imported, so the check raised `NameError`
and could only ever be red — a release gate people stop running, which is
as bad as one that cannot go red. It now drives the full lifecycle:
build **wheel and sdist**, install into an isolated venv, resolve the
console script (*after* the install, not before), prove the wheel ships
the UI (112 files resolved from site-packages), refuse the network
(`check-air-gap`), run `verify`, then `uninstall --dry-run` (deletes
nothing) → `uninstall --yes` (residue == 0) → `pip uninstall` (package
and console script gone), and finally install and `verify` the sdist. It
also compares the wheel's UI payload to the staged export **byte for
byte**, not by file count. `uv build` is preferred (it runs from a
`uv`-created venv, which has no `pip`; `UV_LINK_MODE=copy` survives the
OneDrive hardlink refusal), so the CONTRIBUTING note that claimed the tool
fails without `pip` is corrected. Measured green end to end:
`THE INSTALLED PACKAGE WORKS, SHIPS THE UI, AND REMOVES CLEANLY`.

**The `test_outputs.py` flake is not a 3.11 bug.** It reproduced on
**3.14** while a heavy `%TEMP%` workload was in flight, with
`PermissionError [WinError 32]` from the `finally: out.unlink()` — the
first time it has been seen off 3.11, and it confirms the residual's own
best-supported reading (temp-directory contention, not a defect in the
test). The exporter leaks no handle (`pq.write_table` owns the file), so
the fix is confined to the test's *housekeeping*: a retry-on-
`PermissionError` unlink. No assertion changed, so a real handle leak
would still fail. `docs/LOOSE_ENDS.md` carries the measurement.

**A real-data end-to-end run passed, and found one limitation.** Three
real sources — the Chinook (1 MB) and Northwind (24.7 MB) SQLite schemas
and a public CSV — went through `init → silo add ×3 → weave → export
--emit all → map` with the air-gap guard installed: **9320 candidate
pairs, 149 MATCH, 552 promoted** (8768 non-promoted withheld by the
compliance filter — every row of `id_crosswalk.csv` is MATCH or
CANDIDATE_LIKELY), with sql/dbt/cypher and `map.html` written and the
weave taking 4 s. `uninstall --yes` removed the generated `out/`
(10.2 MB) and left the operator's inputs untouched. The run also surfaced
that a table whose name contains a space is refused rather than quoted
(Northwind's `Order Details` is skipped); the safe fix spans three
connectors and a security control, so it is filed in `docs/LOOSE_ENDS.md`
with the repro and the plan.

---

## [0.8.39] - 2026-10-11

**No tag.** Three findings from an audit-and-development pass: one stale
open item, one inconsistent 429 contract, and one silent per-process
secret. None changes a matching decision.

**`docs/LOOSE_ENDS.md` carried a false open item.** The "Determinism:
resolved in v0.7.6" section still claimed `weave.json`'s evidence order
varied with the thread pool — the v0.8.22 defect, fixed since. Measured
by running `mesh_silos verify` twice, under `PYTHONHASHSEED=1` and `=2`, and
hashing every artefact: **11 of 12 are byte-identical, `weave.json`
included.** The twelfth, `audit.jsonl`, differs by design (a wall-clock
`ts` and an ephemeral Ed25519 key). The paragraph now states the
measurement and names the gate that pins it
(`tests/unit/test_reproducibility.py`, `tests/unit/test_hash_seed_independence.py`).
The file says itself that a false open-items file is worse than none —
this was one.

**The two 429 surfaces disagreed on `Retry-After`.** The write-rate-limit
middleware set the RFC-6585 header, but the `/auth/token` limiter raised
a `MeshSilosError` whose body carried `details.retry_after` while the header
did not — on the brute-force surface, where a backoff hint matters most.
`mesh_silos/backend/app.py::_silos_error_handler` now derives the header from that
same detail, so every 429 MESH_SILOS emits under any limiter answers the same
way. Pinned by
`tests/integration/test_rate_limit.py::TestF5SuccessFailureSplit::test_auth_429_carries_the_retry_after_header`.

**An unpinned API secret was silent until it bit.** With
`MESH_API_SECRET` unset, `mesh_silos/backend/auth.py::_secret()` mints a random
secret for the process lifetime, so every token dies on restart and a
second worker rejects the first's. `/healthz/deep` reported it, but only
to an operator who polls that endpoint. The first resolution now logs a
single actionable WARNING (the function is `lru_cache`d, so it fires
once). Pinned by `tests/unit/test_api_secret_warning.py`, which drives a
real interpreter because the once-per-process behaviour is the point.

The DPIA citations that point into `mesh_silos/backend/auth.py` and
`mesh_silos/backend/app.py` moved with the edits (`:91`→`:92`, `:625`→`:639`,
`app.py:2343`→`:2358`), the `MANUAL` anchor in
`tools/_gen_citation_table.py` moved with `ROLE_MATRIX`, and the
committed anchor table in `tests/unit/test_compliance_claims.py` was
regenerated — the citation watchdogs are what caught the shift, which is
the behaviour they exist for. Version metadata (`pyproject.toml`,
`mesh_silos/__init__.py`, `CITATION.cff`, the README's CLI line) moved to
0.8.39 together.

---

## [0.8.38] - 2026-10-08

**No tag.** Two of the three audit findings this round were defects of
*verification* — checks that could not go red — and one was the honesty
of a published field.

**The API published a custody claim it did not have.** The v0.8.36 trust
anchor landed in the CLI report path and was never carried into the API.
`_verify_api_signed_log()` called `verify()` with no argument, and
`verify()` takes the anchor as a parameter rather than reading
`$MESH_AUDIT_PUBLIC_KEY_HEX` itself, so the configured key was never
compared against anything — setting it flipped `audit_log_anchored` to
true while the comparison that implies was not happening. `has_signed`
was that verification, so re-signing the chain with a foreign key left
`audit_log_signed: true`, and the UI draws that field as a green tick
labelled "Audit log signed (Ed25519)". The DPIA had the same over-read:
`audit_log_signed` was published from `chain_intact` while the `evidence`
string beside it printed "NO anchor". Now gated on the anchor in all
three places, with the weaker property kept under its own name.

**The golden-set benchmark's docstring described a fix that is not in the
code.** `derive_truth_from_evidence` promised ground truth read from a
fixture manifest, the pipeline's evidence "never consulted", and an empty
result without one. No manifest branch exists and no `golden.json` ships;
the labels come from `VALUE_OVERLAP`/`VALUE_DISJOINT`. Measured by
suppressing `ValueOverlapWorker`: the F1 does not sit at a flattering
1.0 when the matcher breaks — it **disappears** (public_data 148
labelled pairs to 147, synthetic_bank 46 to 23, lost ground truth 1:1
with suppressed evidence). `docs/FAQ.md` predicted a stable 1.0; the
docstring predicted a manifest; both were wrong, in opposite directions.

**The multi-interpreter sweep could not fail.** `out/_verify_all_pythons.py`
skipped any summary line containing "warning" — which is exactly pytest's
own line — and derived its verdict from that text while discarding the
return code. It reported `??` for all four interpreters and exited 0; a
run with failures would have produced the same `??` and the same 0. The
return code decides now, and `??` counts as a failure. Proof that the old
logic was not a check: on a deliberately failing run it returns `??`,
identical to its answer on a passing one.

Also: the CI lint job was named "ruff (lint + format)" and its step "ruff
check + ruff format --check", describing a formatter `tools/ci.py` has
not run since 0.8.37; the integration job claimed 86 tests against 393
collected. `docs/FINE_TUNE.md` instructed the reader to export
`MESH_LLM_URL` and shell out to a `llama-server` — the variable is read
by nothing and the reasoner imports `llama_cpp` in-process.
`docs/ARCHITECTURE.md` claimed 38 raw email-shaped strings in
`weave.json` (measured: zero) and that `FK_STRUCTURAL` "can never fire"
(it emits 21 records). Test counts across the runbook were 245/86 against
928/389 measured; `pip install ".[reasoner]"` names an extra that does
not exist (it is `.[llm]`); `SECURITY.md` counted four patched socket
entry points against five on Windows; `docs/AUDIT.md` opened with "where
MESH_SILOS stands today" over v0.1 numbers and is now frozen with a banner
saying so.

**The distribution is now `mesh-silos`.** `mesh_silos` is taken on PyPI by an
unrelated Selenium wrapper ("Easy Automation using Selenium", GPLv3), so
publishing under it would ship someone else's package. Verified free
rather than assumed — PyPI's JSON API returns 404 for
`/pypi/mesh-silos/json`. **The import name and the console script stay
`mesh_silos`**: a distribution named `mesh-silos` whose import is `mesh_silos` is
the ordinary shape of this, and renaming the command would break every
documented invocation for nothing.

`tools/_verify_publication.py` is new, and exists because the metadata
above sat unexamined for many releases: `CITATION.cff` pointed at
`example.invalid` and `SECURITY.md` asked reporters to mail
`security@silos.example.invalid`, both visible from the landing page and
both contradicting this project's own premise. It inspects named fields
rather than grepping for placeholders, because `mesh_silos/cli.py` and
`tests/unit/test_air_gap.py` use the reserved `.invalid` TLD on purpose
as the air-gap probe's target — a grep would flag correct code, and a
check that cries wolf is one that gets deleted. It is not in the CI gate:
it fails until the security contact is real, and a permanently-red CI is
worse than an unchecked one.

1343 tests collected. Wheel `mesh_silos-0.8.38`, 1.36 MiB, 223 entries,
112 UI files, 0 leaks; installs clean and runs seven commands exit 0.

---

## [0.8.37] - 2026-10-08

**No tag.** `tools/ci.py lint` also ran `ruff format --check`, red on 66
files because `ruff format` had never been run here. Formatting them was
tried and reverted: it buries a security fix in 1400 unrelated lines,
and `ruff format` moves lines, which invalidated **29** `file:line`
citations at once. The policy is now explicit in the code.

Also in this release: the CI frontend job ran `python tools/ci.py
frontend` from inside `frontend/` and died on `can't open file
'frontend/tools/ci.py'`; the matrix now covers 3.14; `LOOSE_ENDS.md` was
still stamped v0.8.8; and four documented DSNs (`postgresql+psycopg://`,
`mysql+pymysql://`, `mssql+pyodbc://`, `redshift://`) were spelled in
docstrings while not being registered schemes, so a reader copying one
got `ValueError`. `tests/unit/test_documented_schemes_exist.py` now
extracts every scheme from the connector docstrings and probes the
registry.

---

## [0.8.36] - 2026-10-08

**No tag.** `EmbeddingWorker` hashed each string with sha256 into 64
floats and its rationale promised "BGE-M3 ships in 0.2", in a repo at
0.8.35. On a real six-silo weave it produced **24 records, median cosine
1.000000, 2 distinct values, 23 exactly 1.0** — and 22 of the 24 pairs
held *identical sampled value sets*, which is `ValueOverlapWorker`'s job
computed worse. It was also 1.35 s of a 2.18 s profile.

Now inert and out of `DEFAULT_WORKERS`: `verify` 0.574 s → 0.203 s
(2.83x), verdicts identical. `_embed_backend()` is left as the seam for
a real model, and the suite pins the inert behaviour so a relabel cannot
creep back in.

---

## [0.8.35] - 2026-10-08

**No tag.**

Every packaging check so far proved the wheel's *contents* import and
that its dependencies resolve. Nobody had done what a stranger does.

The wheel is now installed into an environment that shares nothing with
the repository — no `.venv`, no scratch venv, no `PYTHONPATH`, and the
source tree confirmed unreachable from it — and the **console script** is
driven through the whole flow:

    mesh_silos --version          -> silos 0.8.29
    mesh_silos fixtures           -> 6 silos built
    mesh_silos inspect <uri>      -> exit 0
    mesh_silos check-air-gap      -> refused the network call
    mesh_silos init / silo add    -> project created, 1 asset
    mesh_silos weave              -> exit 0
    mesh_silos export --emit all  -> sql, dbt, cypher written
    mesh_silos verify             -> OK - 23 MATCH pair(s), 10 artefact(s) + sha256

and the web UI is in the installed package: 112 files, an 11 KB
`index.html`, and `mesh_silos.launcher._resolve_static_dir()` resolving to it.
That is the claim that matters most here — without the staging step a
`pip install` produces an API-only product, and a listing of the wheel
does not tell you that.

The probe needed three corrections before its result meant anything: it
ran from the repo root, so Python imported the *checkout* rather than
the wheel; it looked for the UI one directory above `site-packages`; and
it passed a flag `inspect` does not have. Each would have produced a
confident, wrong answer.

---

## [0.8.34] - 2026-10-08

**No tag.**

`snowflake-connector-python`, `google-cloud-bigquery`,
`databricks-sql-connector` and `psycopg` installed for real. The
DSN-to-kwargs mapping for all three clouds is now a pure function of a
parsed URL, which is what makes it checkable without a warehouse, and 22
tests exercise it against the genuine libraries.

That found a crash the mocked cursors could not:
`snowflake://user@account/db` — a database and no schema, which is what
most operators type — raised `IndexError` at `_open`, before `connect()`
was ever reached.

Still unverified: no warehouse was connected to, so no
`snowflake.connector.connect()`, `bigquery.Client` or
`databricks.sql.connect` was called against a server.

---

## [0.8.33] - 2026-10-08

**No tag.** `uv python install 3.13` → 3.13.14; `pytest tests -q` → 1242
passed, 3 skipped, 2 xfailed, exit 0, reproduced on a second run. Every
runtime dependency resolved a native cp313 wheel. The suite has now run
on 3.11, 3.12, 3.13 and 3.14 — and the classifier list had omitted 3.14,
the version it has run on longest.

---

## [0.8.32] - 2026-10-07

**No tag.** Twenty-two parameters across four dialects take local file
paths (`sslrootcert`, `sslkey`, `wallet_location`, `Certificate`, …) and
the drivers read them. All four dialects forward `url.query` to
`connect()` **without validating**, so a declared list is never
demonstrably exhaustive — which is why the `sqlalchemy:` scheme fails
closed against the union of all four.

---

## [0.8.31] - 2026-10-07

**No tag.** `signed_audit_log.py` appends, so `verify` twice into one
directory gave 28 → 56 entries and the compliance document reported
`audit_entries=56` for a run that produced 28. Truncating would delete
signed decisions, so the code was right and the reporting was not. Both
numbers now ship with a scope and `promoted_this_run` beside them.

---

## [0.8.30] - 2026-10-07

**No tag.** It told them to open `/docs` — removed by the F7 fix because
a browser-hosted docs page fetches the schema without a bearer token —
and to POST a token to `/auth/token`, which never existed with that
spelling. Three tests now extract every path from the launcher's
operator-facing strings and probe each one; the property is **not 404**,
not an exact status.

### Documentation

- Added `CONTRIBUTING.md` and `docs/ARCHITECTURE.md`, the latter including a
  verified list of outstanding technical debt.
- Rewrote the README to describe what the tool actually does, with measured
  numbers instead of aspirations.

> The `cmd_init` README-overwrite entry that used to sit here was stale: that
> bug was fixed in v0.7.3. Its sibling — `mesh_silos init` overwriting `mesh_silos.json`
> and wiping every silo registration — was still open and is fixed in v0.8.9.

---

## [0.8.29] - 2026-10-07

**No tag.**

Two escapes, both proven by execution.

**A remote-looking DSN read outside the root and wrote outside it.**
`sqlalchemy:sqlite:///file:C:/.../victim.db?mode=rwc&uri=true` was
ACCEPTED, then read an SSN and salary from outside the data root and
created a file there. Mechanism, measured: `make_url(...).database` is
`file:C:/x` — SQLAlchemy drops the leading slash as an empty authority,
which is why `file:` survived to reach SQLite as a URI filename. The
check joined that string onto the root while the driver opened the path
it named. The boundary now decides on the driver's actual file and
**rewrites the DSN to the path it checked**, so the two readings cannot
diverge.

**A remote scheme was treated as "there is no local file to govern".**
That reason was wrong: `cloud.py` reads `credentials_path` (bigquery)
and `private_key_path` (snowflake) straight out of the URI. The
parameter list is now declared in `cloud.py`, next to the reads, and
`app.py` reads the declaration instead of assuming.

Before, both cloud vectors were refused by a **missing driver**. After,
by the **boundary** — and the tests name the layer, because "the request
failed" and "the control held" are not the same claim.

---

## [0.8.28] - 2026-10-07

**No tag.**

`?mode=rwc` came back genuinely read-write because
`_force_readonly_sqlite` returned early when the caller supplied a
`mode`, on the reasoning that an explicit mode is the operator's
choice. A supplied `mode` is a downgrade attempt, not a preference.
Every SQLite URL behind this connector is now forced to
`file:...;mode=ro&uri=true`, overriding the caller and logging what it
overrode. Proof is taken through the raw DBAPI handle, where
`before_cursor_execute` never fires, so only SQLite can answer.

Also fixed: a caller-supplied `mode=...&uri=true` could not open the
silo at all, and `:memory:` was exempt from the guard — a writable
handle with a rationalisation.

---

## [0.8.27] - 2026-10-07

**No tag.** A security pass whose brief was "did the previous fixes introduce
anything" earned its keep twice, reconstructed from the commit body:

- **HIGH, exploitable.** `sqlalchemy:sqlite:///file:C:/.../victim.db?mode=rwc&uri=true`
  was accepted by `POST /api/silos`, read rows from outside the data root and
  created a file there: the DSN branch hands the remainder to the driver
  verbatim, and `uri=true` makes SQLite resolve the embedded path.
- **A hole in 0.8.23's own fix.** `rowid` is an alias only when no column of
  that name exists, so `ORDER BY rowid` sorted by the *column* and the two read
  paths diverged again. The clause is now omitted and the divergence logged.
- **`ANALYZE` and `REINDEX` were missing from the read-only classifier.** Both
  write; `ANALYZE` creates `sqlite_stat1`.
- **`CITATION.cff` had read `0.1.0` for the whole 0.8.x line**, and nothing
  caught it because the version check covered only two files. The aligner
  covers it now. The `url` was still `example.invalid` at this point.

---

## [0.8.26] - 2026-10-07

**No tag.**

EUPL-1.2 Article 5 obliges the Licensee to include a copy of the Licence
with every copy of the Work distributed or communicated. This
repository shipped 552 bytes naming EUPL-1.2 and pointing at
joinup.ec.europa.eu — so the governing licence could not be read without
leaving the machine, on a project whose premise is an air-gapped
EU-hosted deployment. That is the licence's own condition, not a
stylistic preference.

The verbatim text of all 15 articles and the Appendix is now in
`LICENSE`, cited to OJ L 128/59 (Commission Implementing Decision (EU)
2017/863) so a reader can verify it is the real text rather than a
paraphrase. The project's own notice and the "not certified without an
external auditor" statement stay at the end, after the licence, which is
where the licence requires them.

Closed from `docs/LOOSE_ENDS.md`, where it had been an open item with
the reasoning "reproducing licence text from memory is worse than
pointing at the source". That reasoning was right; the gap was that
nobody fetched the source.

---

## [0.8.25] - 2026-10-07

**No tag.** The numerical fix that 0.8.24 said belonged in the workers.
`DistributionWorker._jensen_shannon` and `TemporalWorker._jensen_shannon`
accumulated over `set(p) | set(q)`, whose iteration order changes with the
per-process `str.__hash__` seed, and float addition is not associative. The
vocabulary is now `sorted(...)`, so the result is bit-identical rather than
merely close; the output rounding stays as a second line of defence. Measured
across twelve `PYTHONHASHSEED` values in separate processes: two distinct values
before, one after.

---

## [0.8.24] - 2026-10-07

**No tag.** `artefacts.sha256` differed between two runs of the same fixtures
while the pair set was identical (363 pairs). Two causes: pairs were consumed
with `as_completed()` rather than in submission order, and floats carried noise
from the randomised string hash. Floats are now written at 12 decimal places,
labelled as the second line of defence; `promotion` is still computed from the
**unrounded** value, so no decision can move because of the rounding.

---

## [0.8.23] - 2026-10-07

**No tag.** The same table read two ways gave two different row orders:
`iter_rows()` is a table scan, `values()` projects one column and SQLite can
answer that from a covering index. Nothing crashed and nothing warned, so a
caller zipping the two paths got silently misaligned data. `values()` now
appends `ORDER BY rowid` when the table has a rowid; `WITHOUT ROWID` tables are
detected from the DDL and left alone, because they have no rowid to order by.

---

## [0.8.22] - 2026-10-07

**No tag.**

A file that is not a SQLite database surfaced `sqlite3.DatabaseError`
straight through the connector: a driver type naming neither the silo
nor the fact that this is a *source* problem. `ConnectorSourceError` now
names the boundary and which silo and file failed, preserving the driver
exception as `__cause__`. It deliberately does not inherit from
`ReadOnlyError` — a corrupt file is not a refused write, and conflating
them tells an operator their silo is protected when it is broken.

---

## [0.8.21] - 2026-10-07

**No tag.**

`mesh_silos inspect` exited 1 with **no output at all** on a default Windows
console: the line ended `rows≈N`, the console was cp1252, and
`UnicodeEncodeError` killed the command. The user saw a traceback
instead of the answer to "can MESH_SILOS read this file?" — on the command
most likely to be run first on a new data source. The characters are now
ASCII, and `mesh_silos/cli.py` reconfigures stdout/stderr with
`errors="replace"` so a console cannot die on a glyph the CLI chose to
print. All ten subcommands survive a real cp1252 stream.

Two numbers were also wrong in the same way:

- `verify` printed `4 artefact(s)` with a literal 4 while hashing ten;
- `fixtures` returned a manifest listing five files while six were on
  disk — `customers_pt.sqlite` was built and never reported, so a
  consumer reading the manifest silently skipped a silo.

Both are now derived rather than written down.

---

## [0.8.20] - 2026-10-07

**No tag.**

**`mode=ro` was not sufficient.** It covers the main database only: on
that same handle `ATTACH` opens a second database read-write, and
CREATE/INSERT/COMMIT through it wrote a new file on disk — with a
relative path, outside the silo directory. The handle is now a read-only
connection that refuses statements before SQLite parses them.
`set_authorizer` is defence-in-depth, never the load-bearing layer --
but not for the reason this file used to give. It claimed the callback
fires no callback for `ATTACH ':memory:'`. Measured on SQLite 3.53.1 it
does fire, once, for every spelling, and denying it raises "not
authorized"; the earlier claim does not hold on a current SQLite, and may
have held on an older one, which is the real reason not to rely on it.
What actually closes the hole is that the statement classifier refuses
ATTACH *before SQLite parses it*, so the authorizer's version-dependent
behaviour never decides the outcome.

**The PRAGMA allow-list was name-only.** `journal_mode=WAL` and
`user_version=42` rewrote the customer silo's header, sha256 changed. Now
*any PRAGMA that assigns a value is refused whatever its name*; only bare
introspection queries reach the list. Measured first — SQLAlchemy's whole
read pipeline emits exactly one PRAGMA and depends on no dual-form
pragma — so it costs the operator nothing. Sixteen connection settings
left the allow-list outright.

**The write classifier had five bypasses.** Comments stripped, every
`;`-separated statement checked, literals discarded.

**The data-root boundary was bypassable.** `mesh_silos/backend/app.py` decided
"does this scheme carry a path?" from a second, hand-written set of eight
literals; every scheme it omitted was an unchecked local read.
`file+json:`, `jsonl:`, `ndjson:`, `file+parquet:`, `pq:`, `xlsx+file:`
and `sqlalchemy:sqlite:///` all returned 201 with the file's contents,
including payroll SSNs outside the root. The decision now derives from
the connector registry and fails closed, so a connector registered later
inherits the boundary instead of escaping it.

**Connector schemes.** `file+tsv:` was advertised but unregistered;
`.jsonl`, `.ndjson`, `.xlsx`, `.xlsm`, `.sqlite3` and `.db` raised
"Cannot infer connector" on a bare path; `file+…://C:/…` and every
triple-slash form broke on Windows; a UTF-8 BOM was fatal to JSON but
tolerated by CSV.

**Exporters.** The default `--emit sql` documented five of six relations
wrongly and produced SQL that could not run (`no such table:
main.accounts.parquet`). The dbt project shipped a `unique` test that
failed on silos' own fixture — `mesh_silos_branch_id` anchors a view of 8
branches across 60 customers, and uniqueness is a property of the source
data that the generator cannot check at export time. It is now `warn`
throughout; `not_null` stays `error` on a MATCH concept.

1084 passed, 9 skipped, 2 xfailed. ruff clean.

---

## [0.8.19] - 2026-10-07

**No tag.**

A smoke pass generated the federated views, read their own header to
learn which tables to create, created them, and got `OperationalError:
no such table: main.accounts.parquet`.

`_header` iterated silos and called `_relation(silo, silo, sources)`,
assuming each silo's asset name equalled the silo's name, while the FROM
and JOIN clauses used the real `(silo, asset)` pairs. The header is what a
deployment engineer trusts when wiring physical tables.

It now enumerates the pairs the concepts actually read, so it cannot
drift from the statements again. It survived this long because every
other execution test passed a `--source-map`, which is exactly the path
that hides it.

---

## [0.8.18] - 2026-10-07

**No tag.**

`SignatureCache` opened its SQLite connection without
`check_same_thread=False`, so every call from the orchestrator's thread
pool raised `ProgrammingError` — and two `except Exception: pass` blocks
swallowed it. The cache wrote **zero rows and read zero rows** for its
whole life while the DPIA listed it as a verified control.

`_overlap` summed bitcounts over a 131,072-byte sketch in a Python loop:
6.2 s of a 7.5 s traced run. `int.from_bytes` + `bit_count` is the same
arithmetic in C — `weave` 1285.8 → 440.2 ms, `mesh_silos verify` 2.018 →
1.164 s, with the evidence graph bit-identical.

Also: `tests/unit/test_ui_packaging.py` used `Path.glob("**")`, which
yields files only on Python 3.13+. It failed on 3.11 and 3.12.

---

## [0.8.17] - 2026-10-07

**No tag.**

`mesh_silos verify` reported RGPD 100.0% and `mesh_silos export` 60.0% from the
identical `weave.json`, with no explanation on the page. A reader
comparing the two had no way to tell which was right.

The explanation was already in the data and the writer dropped it: the
export path computes a `note` about what this run could and could not
measure, and `readiness.notes` carries the `pii_flags` asymmetry — 0
means "no PII detected" under verify and "not measured" under export.

Three layers on the page now: a `Scope of this run` box, a
`How to read this report` section naming the two commands' differing
inputs, and a `Notes from the scoring run` block. A not-assessed control
shows `NOT ASSESSED — excluded from the score` with its full note, and
its framework row says how many controls were assessed, so "100%" can no
longer be read as "everything was measured".

**A real bug in the rewritten block:** the writer looked up `ens_score`
while readiness publishes `ens_media_score`, so ENS rendered "not
assessed" on *every* run — flattening a genuinely measured control. It
now renders 100.0% under verify and 0.0% under export, and export writes
no `audit.jsonl`, so 0.0% is honest rather than a rendering artefact.

Scores did not move; the `scores` and `controls` dicts diff identically.

---

## [0.8.16] - 2026-10-07

**No tag.**

The gate that returned DO NOT SHIP confirmed all seven P0 findings fixed,
by execution and with its own fixtures rather than by reading the tests
that claimed to cover them. Five things were still wrong.

- **The README overstated the exporter count.** "nine route exporters"
  did not say how you reach them: nine implementations across eight
  modules, of which `mesh_silos export --emit` accepts three (sql, dbt,
  cypher); the other six are registered for programmatic use.
- **Two citations in `readiness.py` named nothing.** `mesh_silos/cli.py:484`
  is a `reduced = sum(...)` accumulator and `:502` a closing
  parenthesis, both cited as proof that the CLI path is metadata-only.
- **`run_tests.py` verified 650 of 945 tests.** unittest's discoverer
  cannot see a module-level `def test_*` or `@pytest.mark.parametrize`,
  and the docstring claimed otherwise — false by 184 functions.
  `Dockerfile` builds with `.[all]`, which excludes pytest, so
  `docker build` gated on the quiet subset while looking thorough.
- **The Art. 9 residual was real and undocumented.** `promoted_pairs()`
  reads `p.promotion` and nothing else, so a pair built outside
  `weave()` promotes and the filter keeps it.
- Promoting a docstring in `cli.py` shifted every citation below it, and
  the symbol table caught all three at once.

---

## [0.8.15] - 2026-10-07

**No tag.**

`python scripts/build_ui.py` — the command a reader follows to get the web
UI into the wheel — raised `PermissionError: [WinError 5]` from
`shutil.rmtree`, because the staged tree sits under OneDrive and Windows
will not unlink a directory anything has open.

The failure was worse than a traceback: it aborted *before* staging, so
the previous copy stayed and the wheel shipped whatever was already there,
silently. `_force_rmtree` now clears the read-only bit, deletes file by
file tolerating the offending directory, retries while the handle is
released, and verifies the tree is really gone.

Verified after the fix: `npm run build` 12 static routes, 112 files
staged, `--check` current, and served from a fake site-packages tree —
`/` 200, a hashed asset 200, `/results` 200, and `/docs` **still 404**,
which is the first proof that mounting the UI does not re-expose the
OpenAPI shells.

---

## [0.8.14] - 2026-10-07

**No tag.**

`test_f7_exposure` asserts `/docs`, `/redoc` and `/docs/oauth2-redirect`
answer 404 — a browser-hosted docs page fetches the schema without a bearer
token, so the shells are removed rather than gated. It passed alone and
failed after `tests/unit` ran first.

Bisected to `tests/unit/test_launcher.py`. `_mount_static` appends a
`StaticFiles(html=True)` catch-all at `/` to the **global** FastAPI app; the
test mounts a tempdir and deletes it without restoring the route table. Every
later test in the process inherited a dead catch-all, and `/docs` stopped
answering 404 and started answering 500 from it.

The 404 was no longer coming from the route being absent. That is the worst
shape a security assertion can take: it reported the control failing when the
ordering had broken the control — and had the stale mount happened to 404, it
would have reported the control holding for the wrong reason.

The launcher test now snapshots `app.router.routes` and `user_middleware` in
`setUp` and restores them in `tearDown`. A new assertion in
`test_f7_exposure` checks the invariant directly rather than through a status
code: no `StaticFiles` catch-all may sit at `""` or `"/"`. That holds whatever
order the suite runs in — pytest collects `tests/integration` before
`tests/unit`, so a plain `pytest tests` never reproduced the ordering that
exposed this.

---

## [0.8.13] - 2026-10-07

**No tag.**

Art. 9 was pair-level: the guard only asked whether a pair's two columns were
the *same* column, so a cross-pair between two different special-category
columns promoted normally. Measured: `diagnostico_principal ↔
diagnostico_secundario` reached MATCH, and payroll columns linked to bank
customer keys at CANDIDATE_LIKELY. Those column names then reached every
artefact.

The guard is now column-level, in the orchestrator rather than `core.py`:
`CandidatePair` carries a `ColumnRef` with no signature, so `pii_for()` cannot
run there, and a `core.py` guard would be a second classifier that disagrees
with the profiler's own verdict. On `synthetic_bank` the rule costs exactly
nothing — 23 MATCH / 5 CANDIDATE_LIKELY unchanged, because that fixture has no
protected column. On `multi_vertical` one Art. 9 MATCH leaves the promoted set
and REDUCED goes 2 → 82. Payroll stays `EXCLUDED` and Art. 9 stays `REDUCED`;
payroll wins when a pair has both. 25 tests, 13 of which fail with the guard
monkeypatched to a no-op.

Citations: the existing check proved a cited line was in range and non-blank,
which is why seven anchors passed while naming the wrong symbol. A committed
`EXPECTED_CITATION_SYMBOLS` table now asserts the cited line still holds the
symbol the claim names, generated by `tools/_gen_citation_table.py` so the tool
and the table cannot drift. The picker refuses docstring and comment lines,
which is how two prose anchors slipped through: `cli.py:538` was a docstring
sentence, now 838; `cli.py:430` is now 598; `cli.py:783` was a bare `try:`, now
865. Line-less citations (`LICENSE`, `pyproject.toml`, `*.yml`) are asserted
through an explicit `UNANCHORED_CITATIONS` tuple, so a new one fails instead of
being skipped.

Honest limits, stated in the test: line ranges anchor on the start line only,
and a token can be present while the claim is still false.

---

## [0.8.12] - 2026-10-07

**No tag.**

`DistSignature.sample_redacted` holds verbatim customer values. That name
is the trap that let 88 raw emails, phones, NIFs and IBANs reach
`weave.json`: a reader trusts the name. The rationale that leaked them was
fixed in 0.8.11, but the name still lied to the next reader — and in a
project whose value is not overstating, a field advertising a protection
it does not perform is the same defect one layer down.

Renamed to `sample_values` across 27 files. `from_dict` still accepts the
old key so an existing profile cache keeps loading.

---

## [0.8.11] - 2026-10-07

**No tag.** Found by an independent release gate that ran the real pipeline and
scanned the emitted files, rather than reading the claims about them.

**Art. 9 pairs in artefacts.** The DPIA stated that "the exporters only ever
receive the promoted subset, so `REDUCED` pairs never reach an artefact". It was
false: `cmd_export` computed a promoted subset and then handed nine writers the
unfiltered pair list anyway. Measured on the synthetic bank, the exported
crosswalk held 363 rows where `verify` produced 28, including a `REDUCED` pair
on an `orientacion_sexual` column. `cmd_export`, `cmd_verify` and `cmd_map` now
route through one `promoted_pairs()` helper, and the seven shared artefacts are
byte-identical between the two commands (sha256-checked) — the invariant
`cmd_export`'s own docstring already promised.

`NO` pairs are dropped too. A crosswalk is the assertion that two columns are the
same key; shipping 2146 rows asserting they are *not* is a deny-list nobody
asked for. `weave.json` still keeps every pair, so nothing is lost.

**Raw rows in prose.** `IdentifierWorker` rendered `sample_redacted[0]` into its
rationale, and the rationale reaches `weave.json` and `map.html`: 88 occurrences
of live email, phone, NIF and IBAN. The field called "redacted" was not. The
rationale now names both columns with their ctype, row count, distinct count,
value-length range and sensitivity class — strictly more discriminating evidence
than the sample value it used to carry. 88 → 0, with promotion unchanged at
23 MATCH / 5 CANDIDATE_LIKELY.

Both regression tests were proven non-vacuous by reintroducing each leak: they
failed with exactly the 12 blocked-column hits and the 88 raw occurrences, then
passed again once restored.

**Still open, and asserted by the tests rather than hidden:** the Art. 9 guard is
self-pair-only, so a *cross*-pair of two Art. 9 columns still promotes normally
and those column names still reach artefacts. That needs a column-level
control, not a promotion filter.

---

## [0.8.10] - 2026-10-07

**No tag.**

`ReadOnlyError` is declared in `mesh_silos/connectors/base.py` and the Protocol says
every connector MUST raise it on a write call — but no connector anywhere in the
tree raises it, and the DPIA repeated that as a present-tense fact.

Read-only does hold. It is enforced somewhere else, and the claim now says where:
SQLite silos open as `file:<path>?mode=ro` so the write fails inside SQLite
itself; SQL-backed silos go through a `before_cursor_execute` hook that raises
`ReadOnlyViolationError`; the file connectors have no write path to guard at all.
`ReadOnlyError` is the *declared* contract, and today each connector is closed by
a stronger mechanism instead.

That is a weaker-sounding sentence than the one it replaces, and it is the true
one. A DPO reading "no connector raises `ReadOnlyError`" learns something they can
verify; reading "the contract raises it" would have sent them looking for code
that does not exist.

---

## [0.8.9] - 2026-10-07

**No tag.**

`cmd_init` wrote `mesh_silos.json` unconditionally before the README guard that
was added in v0.7.3. Running `mesh_silos init` inside an already-configured
project therefore replaced the silo registry with `{"silos": []}`, silently
destroying every registration — the identical defect the README guard
exists to prevent, one line up and still unguarded.

Both files are now left alone and reported when they already exist.

---

## [0.8.8] - 2026-10-07

**No tag.**

`mesh_silos/cli.py` installed its own socket guard *before* the canonical one. It
patched only `socket.create_connection`, raised a bare `OSError` instead of
`AirGapViolation`, and gated itself on a differently-spelled variable that the
canonical guard never read (it read `MESH_ALLOW_NETWORK`). Because
it installed first, `install_air_gap_guard()` was never reached on the
console-script path.

Measured before the fix: `guard_installed()` returned `False`, `probe()`
reported `blocked=False` with three of three vectors escaping, and
`getaddrinfo` performed an actual DNS lookup that returned `Errno 11001`.
Bytes left the machine on a product whose headline promise is that it cannot.
After the fix all four entry points are patched, `probe().blocked` is `True`,
and the attempt raises `AirGapViolation` instead of querying.

The honest remainder is now machine-readable: `UNGUARDED_ENTRY_POINTS` lists
`gethostbyname`, `gethostbyname_ex`, `gethostbyaddr` and `getnameinfo` as
**not** covered, and both branches of `probe().detail` say so. `connect_ex`
is patched but cannot be behaviourally probed, because it signals refusal by
returning an errno; `probe()` reports it as structurally rather than
behaviourally covered.

Also in 0.8.8:

- **README** told every prospect that the nine route exporters do not exist
  and that there is no `FrameworkWorker`. Both shipped in 0.8.0 and 0.8.1.
  The test count read 510 against a real 858; the worker count read eight
  against nine. `docs/LOOSE_ENDS.md` carried the same three falsehoods.
- **The UI did not ship.** `frontend/out/` was gitignored, so `pip install
  silos` produced an API-only product. `scripts/build_ui.py` now stages the
  export into `mesh_silos/frontend/out` as package data; `next build` reports all
  12 routes prerendered static, so no Node is needed at runtime. The degraded
  message names the exact fix for a source checkout versus a wheel install.
- **Citations rotted.** Removing the duplicate guard moved eight `file:line`
  anchors in `mesh_silos/cli.py` and reworking intake moved another. All 30 are
  re-verified against the file, and two tests now fail if one drifts again.

---

## [0.8.7] - 2026-10-07

**No tag.**

The claim register listed `knowledge_framework` under `NOT_IMPLEMENTED` with
the sentence "**nothing reads it**: no worker, profiler or exporter consumes
`framework.yml`". Since v0.8.0 that was false - `FrameworkWorker` reads it,
resolves `entidades_criticas` / `identificadores_esperados` and emits
`FRAMEWORK_GUIDED`, and it is wired into `DEFAULT_WORKERS`. A DPO signing the
DPIA would have been told the opposite of the truth.

It moves to `VERIFIED_CONTROLS` with its citations, and names its precondition
rather than overstating: it emits nothing unless `data/intake/framework.yml`
exists, so a project that never ran intake classifies exactly as before.
Context, not a decision. Five tests assert the claim against the code rather
than the prose, so unwiring the worker now breaks a test.

---

## [0.8.6] - 2026-10-07

**No tag.**

`from gguf import GGUFWriter` sat at module scope in
`mesh_silos/slm/train/hf2gguf.py`, so importing the module raised
`ModuleNotFoundError` on any machine without the `train` extra. Every other
optional dependency in the package loaded lazily. The hint string is ASCII
only: it reaches a Windows console through cp1252, which cannot encode a
right-arrow and would raise instead of printing.

---

## [0.8.5] - 2026-10-07

**No tag.**

`routes_to_looker.py` wrote `yaml.safe_dump` output into `.lkml` files. Looker
does not read YAML - `.lkml` is a brace-delimited DSL with its own lexer, so
the files were valid YAML that no Looker instance would have parsed. The
exporter now emits LookML (`silos.project.lkml`, per-view
`<silo>_<asset>.view.lkml`, per-explore `.explore.lkml`, and
`silos.connection.lkml`). The registry entry in `mesh_silos/fabric/registry.py`
describes the LookML shape.

Two tests in `test_fabric_exporters.py` were asserting the defect: they called
`yaml.safe_load` and passed precisely because the output was *not* LookML.
They now assert brace balance and that each file declares exactly one root
object of the kind its filename promises.

No Looker instance exists in this air-gapped environment, so this is verified
structurally - by parsing the emitted files back - and not by opening them in
the tool.

---

## [0.8.4] - 2026-10-07

### Fixed

- **TMDL measures were declared in the wrong place.** `write_powerbi_tmdl`
  declared every measure at model scope, next to the table blocks, but TMDL
  nests measures inside their owning table. A model that Power BI would have
  parsed carried six orphaned measures. `measures_block()` is now parameterised
  by owner, so the block a measure is written into cannot drift from the table
  its DAX references; the six sit at indent 2 inside table `MeshSilosCrosswalk`,
  and `model.tmdl` is declarations only. `model.bim` is byte-identical before
  and after (sha256 match), so the TMSL half could not have regressed.

  The regression is proven, not asserted: run against the pre-fix output from
  the same real data, the block-tree parser reports all six measures parented
  to `model`. **Not verified in Power BI Desktop — none is available here**, so
  the tests are named "is a direct child of a table", never "opens in Power BI".

**No tag.** `pyproject.toml` still reads `0.7.7`.

---

## [0.8.3] - 2026-10-07

### Fixed

- **OpenMetadata emitted documents the schema would have rejected.**
  `joins[].joinTable` was emitted as a list where the Table entity schema
  declares a string, and the `IngestionPipeline` nested everything under a
  single `config` key with a singular sink. The real shape is top-level
  `sourceConfig` / `sinks[]` / `workflow`. Entity `name` is now the simple
  name with a fully-qualified FQN beside it.
- **SodaCL: a newline in a column name minted an assertion of the attacker's
  choosing.** `yaml.safe_dump` escaped a hostile column name correctly, but the
  *parsed* value still held a newline, which Soda reads as a second check line
  (`col\n  must be greater than 0`). No YAML quoting can fix that.
  `_comment_text` now flattens the line breaks Soda's parser would have split
  on, mirroring the earlier `routes_to_sql` fix.

Both test modules assert on the parsed structure, not on text. Neither claims
Soda or OpenMetadata accepts the output: neither tool is installed here and the
air-gap forbids fetching one.

**No tag.**

---

## [0.8.2] - 2026-10-07

### Added

- **`POST /api/intake/document` accepts a local PDF/DOCX/image** and persists
  only the redacted text. `GET /api/intake/capabilities` tells the operator
  which formats this machine can actually decode, instead of the client
  guessing. Three properties the endpoint is built to hold:
  - Raw bytes are deleted on every path, including the error paths; the only
    artefact that survives is redacted.
  - The client filename cannot choose a path. Storage names are
    `slugify(stem)-<sha256 prefix><suffix>`, so traversal stays unreachable even
    if the validator were removed.
  - Degradation is reported: a missing backend answers 501 with the install
    hint, a corrupt document 422 — never a fake empty success.

### Changed

- The `auth.py` module docstring is regenerated from `ROLE_MATRIX`, and
  `_role_probes.authorizes` now treats 415 as "the gate opened" for the same
  reason it already treated 404 that way.

**No tag.**

---

## [0.8.1] - 2026-10-07

### Added

- **`mesh_silos/fabric/` — nine route exporters** (SQL, dbt, Cypher, Power BI,
  Tableau, Looker, OpenMetadata, Great Expectations, SodaCL) driven by a shared
  crosswalk, behind a lazy registry so one broken exporter cannot take the
  others down.
- **`mesh_silos/extractors/` — PDF (pypdf), DOCX (stdlib zipfile + XML) and an honest
  OCR detector.** All extracted text passes through `redact()` at the boundary.

### Fixed

- **The SQLAlchemy connector's read-only promise is now enforced**, via
  `before_cursor_execute` rather than by convention. `sqlalchemy+<dialect>:`
  URIs resolve.

### Changed

- `mesh_silos/connectors/_scheme.py` holds one shared alias table for
  tsv/jsonl/ndjson/pq, so the four scheme aliases stop drifting.
  `mesh_silos/backend/app.py` derives `_ALLOWED_SCHEMES` from `registered_schemes()`.

**No tag.**

---

## [0.8.0] - 2026-10-07

### Added

- **`FrameworkWorker`.** `data/intake/framework.yml` was written by the intake
  and read by nothing, so the operator's captured business vocabulary changed
  no decision. `mesh_silos/matching/workers/framework_worker.py` now parses the
  framework and emits `FRAMEWORK_GUIDED` — strong evidence. v0.7.5 had removed
  that evidence type precisely because it was declared and unreachable; this
  brings back the code rather than leaving the declaration behind.

  The worker is in `DEFAULT_WORKERS` and is context, not a verdict: it emits
  nothing when the framework file is absent, so a project that never ran intake
  behaves exactly as before. A malformed framework produces no evidence.

**No tag.**

---

## [0.7.2] — 2026-10-07

### Fixed

- **The installed package works, which the checkout never proved.**
  `tools/_verify_wheel_install.py` was added as a release gate: it builds the
  wheel, installs it into an isolated environment *outside* the repository, and
  asserts the console script actually runs. The source tree had been passing
  while the shipped artefact was not trustworthy.
- Computed compliance readiness — the hardcoded self-awarded score is gone, and
  every control is derived from evidence in the artefacts
  (`mesh_silos/compliance/readiness.py`).
- Audit chain integrity is now verifiable (`tools/_verify_audit_chain.py`).
- SQL connector: untrusted identifiers are validated rather than interpolated.

### Added

- The release verifiers were promoted from ad-hoc scripts into `tools/` and made
  robust enough to run in CI order (`tools/ci.py`).

---

## [0.7.1] — 2026-10-07

*No tag. Reconstructed from commit subject: "computed compliance, intact audit
chain, working SQL connector". Superseded by 0.7.2, which hardened all three.*

---

## [0.7.0] — 2026-10-07

### Added

- **The UI can finally show real data.** The frontend was built and wired to the
  backend; see 0.6.3 for why this was still broken three releases earlier.
- Findings F3 and F7 closed: the air-gap was properly closed and the evidence
  records were made honest about what they do and do not prove.
- CSP allow-list regenerated for the 0.7.0 build (`csp_hashes.json`).

---

## [0.6.5] — 2026-10-07

### Fixed

- **The shipped UI was a blank page; four product pages did not exist.**
  Found after 0.6.0 shipped a UI that passed every test — the tests covered the
  API and nothing covered "does the built page load data".

*No tag.*

---

## [0.6.4] — 2026-10-07

### Added

- Rate limiting and token revocation, **verified by mutation**: the middleware
  is written so that removing it turns a specific test red.

*No tag.*

---

## [0.6.3] — 2026-10-07

### Fixed

- **The UI was never talking to the backend.**
- F7: `/version` no longer publishes the exact Python patch version or
  `platform` on a deliberately-public route (`mesh_silos/backend/app.py:1124-1143`).
- `test_version_matches_cli_output` asserted a hardcoded `"0.1"` and therefore
  failed on every release from 0.1.1 onward — the team had learned to ignore a
  red test. It now asserts the version the package actually reports
  (`tests/integration/test_cli.py:39-44`).

*No tag.*

---

## [0.6.2] — 2026-10-07

### Security

- **SQL injection via untrusted table names**, which produced MATCH-level false
  positives. Identifiers are now validated against a strict pattern before use.

*No tag.*

---

## [0.6.1] — 2026-10-07

### Fixed

- **The backend was unusable; six production bugs fixed.**

*No tag.*

---

## [0.6.0] — 2026-10-07

### Added

- **Accuracy over counts: `ValueOverlapWorker` + golden scoring.** The first
  version that looks at actual values rather than column shape, and the reason
  the promotion ladder has a veto (`mesh_silos/core.py:301-311`): two categorical
  columns can share a shape and no values, and shape alone must not promote them.
- Two-layer UI, honest data provenance in the UI, mobile navigation.

### Changed

- **This is the release that made earlier accuracy numbers invalid.** More
  promoted pairs is not the goal; a promoted pair that is wrong is worse than a
  missing one.

---

## [0.5.3] — 2026-09-17

- CSV connector auto-sniffing, plus a 1M-row benchmark.

## [0.5.2] — 2026-09-16

- Public-data fixture and a connector smoke test.

## [0.5.1] — 2026-09-16

- Fixed the LLM tie-breaker; added bench diagnostics.

---

## [0.5.0] — 2026-09-16

### Added

- **Hardening (Mejora 1):** CSRF double-submit token on every state-changing
  endpoint; `RequestSizeLimitMiddleware`; YAML intake schema validation; tighter
  `pair_key` and silo URI validation on `ReviewRequest`.
- **Connector resilience (Mejora 2):** hostile tables are skipped and logged
  rather than aborting the whole profile.
- **Semantic reasoner (Mejora 3):** LRU cache on repeated pair calls; an i18n
  parser accepting Spanish, English and Portuguese; llama.cpp calls serialised
  for thread safety; fixed `SemanticWorker.candidates()` returning the wrong
  thing; `UNCERTAIN` verdicts dropped rather than promoted.
- **Bench harness (Mejora 4), UX (Mejora 5), observability (Mejora 6),** OpenAPI
  tagging (Mejora 7), code-quality pass (Mejora 8).

---

## [0.4.0] — 2026-09-16

### Changed

- **Fully self-contained; no external model server.** Inference moved in-process
  via `llama-cpp-python`, the European GGUF model is downloaded with the
  install, and HF→GGUF conversion plus re-quantisation is implemented in pure
  Python. `RELEASE_NOTES_0.3.0.md` shipped a reasoner that required a separate
  llama.cpp server the operator had to run by hand.

---

## [0.3.0] — 2026-09-16

### Added

- Full UI↔backend wiring.
- 1-million-row benchmark.
- `tools/audit.py`, and a set of bug fixes from a reiterative audit
  (Sprint 0.10 → 0.3.0).
- `EvidenceGraph.from_json_file` for rehydrating a saved graph.

### Removed

- Whatever 0.3.0 deliberately declined to push — see the "What we deliberately
  did NOT push" section of `RELEASE_NOTES_0.3.0.md`.

---

## [0.2.0] — 2026-09-16

### Added

- **Security (Sprint 0.1.1):** real `/auth/token` auth; security-headers
  middleware (CSP, HSTS, `X-Content-Type-Options`); rate limiting on the token
  endpoint; a URI validator with a scheme allowlist and path-traversal block;
  CORS hardening; realistic (derived, not invented) compliance scores.
- **UI/UX (Sprint 0.1.2):** Framer Motion sidebar, page transitions, skeleton
  primitives, KPI cards, staggered overview entrance, dark-mode transitions.
- **Multi-vertical fixture (Sprint 0.2):** 6 silos across banking / insurance /
  health. Deliberately a *hard* crosswalk — no shared key column.
- **Semantic reasoner (Sprint 0.3):** `mesh_silos/slm/reasoner.py` as a local HTTP
  client to llama.cpp; `SemanticWorker`; `DisabledReasoner` fallback; graceful
  degradation; air-gap safe via `urllib`. European base model
  (`OpenEuroLLM-1B-Instruct`) — no DeepSeek, no Qwen.
- **QLoRA training pipeline (Sprint 0.4):** `mesh_silos train dataset|qlora|merge`,
  plus `docs/FINE_TUNE.md`.

---

## [0.1.0] — 2026-09-16

### Added

- Repo structure: `pyproject.toml`, `Makefile`, `README`, `LICENSE`
  (EUPL-1.2), `CHANGELOG`, `SECURITY`, `docs/MASTER_PROMPT.md`.
- `mesh_silos` package with full module layout for Sprint 1-6.
- **Connectors** (read-only):
  - `mesh_silos.connectors.sqlite_connector` — SQLite, `mode=ro`.
  - `mesh_silos.connectors.csv_connector` — CSV (dialect-sniffing).
  - `mesh_silos.connectors.json_connector` — JSON records (list[dict]
    or `{"records": [...]}`), NDJSON fallback.
  - `mesh_silos.connectors.parquet_connector` — Parquet via pyarrow.
- **Profilers**:
  - `mesh_silos.profilers.schema` — content-derived `CType`.
  - `mesh_silos.profilers.stats` — `DistSignature`.
  - `mesh_silos.profilers.pii` — PII / GDPR Art. 9 detection.
- **Matching**:
  - `mesh_silos.matching.workers.IdentifierWorker`.
  - `mesh_silos.matching.orchestrator.weave` — naive parallel
    orchestrator with thread pool.
  - `mesh_silos.matching.evidence_graph.EvidenceGraph`.
- **Outputs**: `mesh_silos.outputs.csv_export`, `parquet_export`, `json_export`.
- **Viz**: `mesh_silos.viz.map_html.write_map_html` — self-contained
  interactive SVG, no JS, no CDN.
- **Compliance**: `mesh_silos.compliance.audit_log.AuditLog` —
  append-only signed (SHA-256 chain) audit log.
- **Security**: `mesh_silos.security.air_gap.probe` and the
  module-level socket guard injected by `mesh_silos.cli`.
- **CLI**: `mesh_silos {init, silo add, inspect, weave, export, map,
  demos, fixtures, check-air-gap, verify}`.
- **Synthetic bank fixture**: 6 silos, deterministic, 60 fictional
  customers across ES + PT, ≥ 6 content-derived MATCH pairs.
- **Tests**: 90 stdlib + integration tests (no pytest required).
- **Verify pipeline** (`mesh_silos verify`): fixtures + weave +
  export + map + SHA-256 chain-of-custody.

### Known limitations

- Single worker (`IdentifierWorker`) — distribution / temporal /
  lateral / structural / framework workers are Sprint 2.
- No SLM runtime (Sprint 3).
- No web UI (Sprint 5).
- Audit log uses SHA-256 chain; Ed25519 signature ships in 0.2.
- Air-gap detection relies on Python's `socket` module; native
  sockets outside the interpreter are not blocked. **Still true today** —
  see `docs/ARCHITECTURE.md` §7.

---

[Unreleased]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.7.2...HEAD
[0.7.2]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.7.0...v0.7.2
[0.7.0]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.5.3...v0.6.0
[0.5.3]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/PABLO-BOLADO/MESH_SILOS/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/PABLO-BOLADO/MESH_SILOS/releases/tag/v0.1.0
