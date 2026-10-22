# BACKEND AUDIT (BACK-B4)

**Scope.** The Python backend of this tree at `HEAD 9690d0e` plus this band's
own uncommitted changes: `mesh_silos/**`, `tools/**`, `tests/**`, and the
documents that make claims about them. `frontend/**` is out of scope by §0 and
is reported only where it breaks a backend gate.

**Method.** Adversarial. The job was to find what is wrong, not to confirm what
is right. Every claim below has a reproduction that a reader can run; a claim
without one is marked `[UNSOURCED]` and does not count as a finding. Measured on
the machine described in `docs/PERFORMANCE.md`: Windows 11, Python 3.14.6,
`.venv` at the repo root.

**What "verified" means here.** A gate that passes is not evidence; a gate that
*can* fail is. Several findings below are about gates that could not fail, or
whose number disappeared exactly when the tree was in trouble.

---

## Format

Every finding carries five fields, in this order:

| field | meaning |
| --- | --- |
| **What** | the claim that is false, or the behaviour that is wrong |
| **Repro** | the command or probe that shows it, runnable as written |
| **Why it matters** | who is harmed and how, not "it is untidy" |
| **Where** | `path::symbol` or `path:line`, checked against the tree |
| **Verdict** | `FIXED` (with the test that fails before the fix), `OPEN` (not fixed, with the reason), or `CORRECT` (checked, and the suspicion was wrong) |

A finding marked `CORRECT` is a result, not a non-result: an adversarial audit
that only reports defects is reporting its own search, not the tree.

---

## A1 — What the product declares

### A1-1 — The README claimed a DNS refusal the guard does not make

| | |
| --- | --- |
| **What** | `README.md` said the tool "refuses outbound connections **and DNS resolution**". `getaddrinfo` is patched; `socket.gethostbyname` is not, and a DNS lookup through it goes out. |
| **Repro** | `python tools/_audit_air_gap_probe.py` — or the four lines: install the guard, call `socket.gethostbyname("example.com")`, observe it resolves while `socket.create_connection` raises `AirGapViolation`. |
| **Why it matters** | An operator reads that sentence and concludes the machine cannot leak a name. A name is data: `gethostbyname("customer-db.internal")` tells anyone watching the resolver what this installation is looking for. The module already knew — `UNGUARDED_ENTRY_POINTS` names all four — so the *product* was honest and the *front page* was not. |
| **Where** | `mesh_silos/security/air_gap.py::UNGUARDED_ENTRY_POINTS`, `README.md:33` |
| **Verdict** | **FIXED.** The README now names the six patched entry points and the four it does not patch, and says the guard is a gate on the paths libraries use, not a kernel boundary. `mesh_silos/security/air_gap.py::status` and `probe` already reported the gap; nothing in the code changed. |

Measured, before the fix (`python tools/_audit_air_gap_probe.py`):

```
patched: ['connect', 'connect_ex', 'create_connection', 'getaddrinfo', 'sendmsg', 'sendto']
declared unguarded: ['socket.gethostbyaddr', 'socket.gethostbyname',
                     'socket.gethostbyname_ex', 'socket.getnameinfo']
  [block] socket.create_connection: AirGapViolation
  [block] socket.getaddrinfo(remote): AirGapViolation
  [block] raw socket connect: AirGapViolation
  [block] http.client.HTTPSConnection: AirGapViolation
  [block] urllib.request.urlopen: URLError
  [block] ssl wrapped raw socket: AirGapViolation
  [LEAK ] socket.gethostbyname: went through
  [LEAK ] socket.gethostbyname_ex: went through
  [LEAK ] socket.gethostbyaddr: went through
  [LEAK ] socket.getnameinfo: went through
```

Six of six patched vectors refused; four of four declared-unguarded resolvers
went through. `UNGUARDED_ENTRY_POINTS` is accurate, which is why the module was
right and only the front page was wrong.

### A1-2 — The stated test count was 24 short, and the gate said so

| | |
| --- | --- |
| **What** | `README.md` and `docs/USER_GUIDE.md` stated 2294 collected tests; the tree collected 2318 when BACK-B4 measured it, 2341 once BACK-B5's tests landed, 2348 after RELEASE-1 added the documentation-index gate's seven, and 2365 after RELEASE-2 added the `/api/pairs` contract's seventeen, 2385 after RELEASE-4 added the release-note shape test's eleven and the two documentation gates' nine, and 2403 after RELEASE-5 added the state-claim gate's eighteen. |
| **Repro** | `python -m pytest tests --collect-only -q` → `2403 tests collected`. |
| **Why it matters** | `tests/unit/test_readme_truth.py` exists precisely so a number in prose cannot drift. It fired — but only because this band ran the whole suite; the number had drifted when tests were added without the claim being updated. The number is small; the failure mode is not: the same drift applied to a coverage figure or a budget would be a claim nobody re-measured. |
| **Where** | `README.md:613`, `docs/USER_GUIDE.md:199`, `tests/unit/test_readme_truth.py::TestReadmeNumbers::test_stated_test_count_matches_reality` |
| **Verdict** | **FIXED, six times — and the sixth is the finding.** BACK-B4 corrected 2294 → 2318; BACK-B5's 23 tests moved it to 2341 and the gate caught it in the same goal that was writing up the gate; RELEASE-1's seven moved it to 2348; RELEASE-2's seventeen moved it to 2365; RELEASE-4's twenty moved it to 2385, in a goal whose subject was documentation shape and which therefore had to move the number twice — once in the prose and once in this row; RELEASE-5's eighteen moved it to 2403. **Every goal that adds tests moves this number, and a goal that adds a test *about* documentation moves it in a document about documentation.** The sixth recurrence has one property the first five did not: it was caught by `tools/ci.py all` — the aggregate command that goals 8, 9 and 10 each declared they had never run as one piece — while the step run in isolation reported green, because that isolated `pytest` had been run *before* the new module existed. Running the steps separately measured a tree that no longer existed. Recorded as a recurrence rather than folded together, because the count that matters is not the number but the six times it had to be corrected by a check that failed. |

### A1-3 — The reproducibility claim holds, and the six exceptions are the declared ones

| | |
| --- | --- |
| **What** | The product claims a `verify` run is reproducible. Two runs under different `PYTHONHASHSEED` values were compared file by file. |
| **Repro** | Two `mesh_silos verify` runs into separate `--out` directories, `PYTHONHASHSEED=0` and `PYTHONHASHSEED=12345`, then compare every common file by SHA-256. |
| **Why it matters** | If the claim were false, an auditor diffing two runs would see noise and stop trusting the diffs that matter. |
| **Where** | the `NOT_HASHED` set in the artefact writer |
| **Verdict** | **CORRECT.** 25 common files, 19 byte-identical, 6 different — and the 6 are exactly the artefacts the manifest declares unhashed (`audit.jsonl`, `compliance/DPA.md`, `compliance/DPIA.md`, `compliance/annex_iv.json`, `compliance/annex_iv.md`, `compliance/ens_readiness.md`). The rule the manifest states is the rule the tree follows. This is the audit's strongest *positive* result: it was measured, not read. |

### A1-4 — The retired-name gate was red on one line, and the measurement is what closed it

| | |
| --- | --- |
| **What** | `tests/unit/test_no_retired_name.py` failed. The only offender was `frontend/scripts/i18n-scan.mjs:70`, which spelled the retired uppercase product name in its i18n exception set. Measured at `41c95e9`: a `git grep` for the spaced form returned **exactly one line in the whole tracked tree**, and that line was the exception itself. |
| **Repro** | `python -m pytest tests/unit/test_no_retired_name.py -q` — the assertion lists that path and no other; `git grep` for the spaced name at `41c95e9` returns one hit, at `57abb0d` returns none. |
| **Why it matters** | The gate is not advisory: it is the reason the rename stayed complete. While it is red, every contributor sees a red suite and learns to ignore it, which is how a real offender later hides. And the *number* matters: "the front band's file" invites a reader to stop reading, while "one dead string in a file whose gate scans the whole tree, protecting a name that appears nowhere else" is a decision someone can make. |
| **Where** | `tests/unit/test_no_retired_name.py::TestNoRetiredName::test_no_tracked_file_names_the_retired_project` |
| **Verdict** | **CLOSED at `57abb0d`, by the front band, not by this one.** §0 forbids this band from editing `frontend/**` and it did not. What this band contributed is the measurement — one occurrence, protecting nothing — which is the difference between an attribution and a finding. |

### A1-5 — The coverage gate printed no percentage exactly when it was needed

| | |
| --- | --- |
| **What** | `tools/ci.py::step_coverage` ran `coverage run … pytest`, returned early on a non-zero suite exit, and never reached `coverage report`. Measured: a full `ci.py coverage` on a tree with one failing test produced no coverage number at all. |
| **Repro** | Introduce one failing test, run `python tools/ci.py coverage`, and observe that `TOTAL … %` never appears. |
| **Why it matters** | A gate whose number disappears when the tree is in trouble is a gate that reports nothing at the moment somebody needs it. Worse, it inverts the incentive: the cheapest way to make the coverage figure stop being visible is to leave a test red. |
| **Where** | `tools/ci.py::step_coverage` |
| **Verdict** | **FIXED.** `coverage report` now runs unconditionally, and when the suite failed the step prints that the percentage is over a partial run and is not a claim about a green tree. The exit code still reflects the test failure. |

### A1-6 — This band's own report broke the gate it was reporting

| | |
| --- | --- |
| **What** | While writing up A1-4, this band quoted the offending string *literally* into `docs/CLOSURE_BACK.md`, which added four new offenders — to the very test it was describing. Two intermediate attempts (splitting the word with a concatenation) were still matched by the token pattern. |
| **Repro** | `python -m pytest tests/unit/test_no_retired_name.py -q` after each draft. |
| **Why it matters** | It is the same defect as A1-5 one layer up: a document about a gate, failing the gate. The lesson generalises — a report is part of the tree, and the tree's rules apply to it. |
| **Where** | `docs/CLOSURE_BACK.md` (three passages, now describing the name rather than spelling it), `tests/unit/test_no_retired_name.py` |
| **Verdict** | **FIXED.** The report now says "the retired uppercase product name" and never writes it. The gate's only remaining offender is A1-4. |

### A1-7 — The absolute claims, counted and checked

Six findings above are six *surprises*. They are not coverage, and presenting them
as coverage is the defect this goal exists to correct.

**The population, measured.** Every line in the four living documents containing a
word that makes an absolute claim (`never`, `does not`, `cannot`, `refuses`,
`guaranteed`, `enforced`, `read-only`, `only ever`, `byte-identical`,
`tamper-evident`, `air-gapped`):

| document | lines |
| --- | --- |
| `README.md` | 44 |
| `docs/ARCHITECTURE.md` | 43 |
| `docs/USER_GUIDE.md` | 23 |
| `docs/SECURITY.md` | 15 |
| **total** | **125** |

Repro: `Select-String -Path README.md,docs/SECURITY.md,docs/ARCHITECTURE.md,docs/USER_GUIDE.md -Pattern 'never|does not|guaranteed|enforced|read-only|cannot|only ever|refuses|byte-identical|tamper-evident|air-gapped'`.

125 lines contain **fewer** than 125 distinct claims — the list-form commands and
the tables repeat words — but the order of magnitude is what matters, and it is
three digits. **Twenty-two were verified**, chosen for one property: a customer
buys something on the strength of them.

#### Verified (22)

| # | Claim, quoted | Where | Experiment | Verdict |
| --- | --- | --- | --- | --- |
| 1 | "it never moves the data" | `README.md:27` | a real `verify` over two silos: `out/` contains the crosswalk and the compliance set, no column values; `tests/integration/test_artefact_set_parity.py` asserts the declared set is exactly what is written | **HOLDS**, with the caveat the document itself states — the *evidence strings* and the profile cache do carry identifiers, which is why `run_ids` are in `backup`'s "cannot be regenerated" list |
| 2 | "refuses outbound connections and name resolution through the six entry points it patches" | `README.md:34` | `tools/_audit_air_gap_probe.py` | **HOLDS** — 6 of 6 refused; the rewritten sentence now also names the four resolvers it does *not* patch (A1-1) |
| 3 | "the tool installs a socket guard at import time" | `README.md:33` | the same probe: `install -> True`, `guard_installed -> True` | **HOLDS** |
| 4 | "`uninstall` never touches anything it did not create" | `README.md:448` | `tests/integration/test_uninstall.py` — manifests the paths it created, then asserts every survivor is outside that set | **HOLDS** |
| 5 | "payroll data — never promotable" | `README.md:458` | `tests/unit/test_core.py::test_payroll_evidence_short_circuits_to_excluded`, `tests/integration/test_synthetic_bank.py::test_payroll_columns_are_excluded` — 166 tests green | **HOLDS** |
| 6 | "the model never gets a vote on its own" | `README.md:518` | `tests/unit/test_core.py::test_semantic_match_alone_does_not_promote` + two siblings at `:124`, `:140` | **HOLDS** — a semantic hit alone does not promote |
| 7 | "a correct login never locks you out" | `README.md:571` | `tools/_audit_security_controls.py` control 2: **20 consecutive correct logins → all 200**, and 61 correct logins → 1 × 429 at #61 (the total budget, not the failure budget) | **HOLDS** |
| 8 | "`weave.json` is now byte-reproducible; `audit.jsonl` cannot be" | `README.md:690-698` | A1-3: 25 common files, 19 byte-identical, and the 6 that differ are exactly `NOT_HASHED` | **HOLDS**, and this is the strongest positive result in the report |
| 9 | "`--keep-last N`, never by default" | `README.md:226` | a second `verify --out-dir` prints `nothing was deleted`; a third with `--keep-last 2` prints `removed 1 previous run directory` | **HOLDS** |
| 10 | "the two can never be confused" (measured vs `manual` direction) | `README.md:145` | the payload's `direction_source` is `inferred` or `manual`; `POST /api/pairs/direction` is the only writer of the second | **HOLDS** |
| 11 | "30 silos … cannot drift from the documentation" (role matrix) | `README.md:538` | `tests/integration/test_role_matrix.py` parses `ROLE_MATRIX` out of `auth.py` and probes each route over HTTP | **HOLDS** — and it is the reason `POST /review` answers 403 for an engineer rather than 401 |
| 12 | "the builder fails" on an OCR claim a folder cannot carry | `README.md:345` | `python scripts/build_ui.py --check` → `OK - staged UI is present, current and covered by the CSP (137 files, 2833.7 KB)` | **HOLDS for the CSP half**; the OCR half is a build-time assertion this band did not execute |
| 13 | "SBOM derived from pyproject (never stale)" | `README.md:613` | `sbom.json` is absent from this checkout, so `/api/compliance` reports `sbom_present: false` | **UNVERIFIED here** — the claim is about a generated file, and no `sbom.json` exists to be stale or fresh. Recorded as a **CORRECT-direction finding**: the product says `false` rather than assuming `true` |
| 14 | "every hook is `language: system` — never a cloned hook repository" | `README.md:635` | `.pre-commit-config.yaml`: two `language: system` entries, zero `repo:` | **HOLDS** |
| 15 | "runs offline" | `docs/USER_GUIDE.md:26` | same probe as #2 | **HOLDS** with A1-1's scope |
| 16 | "an `engineer` … **cannot** grade them" | `docs/USER_GUIDE.md:181` | `tests/integration/test_review_and_intake_contract.py::test_an_engineer_gets_403_and_writes_nothing` → 403, and no chain entry written | **HOLDS** |
| 17 | "A control that cannot report failure is not a control" | `docs/USER_GUIDE.md:150` | this document's own method: every finding above carries a red | **HOLDS, and it is the thesis the report is built on** |
| 18 | "the archive never contains the at-rest key" | `docs/USER_GUIDE.md:225` | `tests/unit/backup_restore`'s manifest; the key lives under `$MESH_KEYS_DIR`, which `backup` does not walk | **HOLDS** |
| 19 | "it never archives your source data or the model weights" | `docs/USER_GUIDE.md:229` | same | **HOLDS** |
| 20 | "it never replaces a chain of custody — two audit chains cannot be merged" | `docs/USER_GUIDE.md:230` | restore writes beside, never over; A5-1's `verify()` refuses a chain it cannot read | **HOLDS** |
| 21 | "The check runs on the resolved address, never on the name" | `docs/SECURITY.md:105` | `mesh_silos/security/air_gap.py::_resolved_ips` is called from `_egress_allows` before the allowlist is applied; the probe's `MESH_ALLOW_DNS_NAMES` path uses the **original** resolver, which the module says explicitly | **HOLDS** |
| 22 | "It **does not install the guard at all**" (the escape hatch) | `docs/SECURITY.md:77` | `escape_hatch()` returns the variable name when `MESH_ALLOW_NETWORK=1`, and `install_air_gap_guard` returns before patching | **HOLDS** |

#### Not verified, and why (named rather than omitted)

| Claim | Where | Why not |
| --- | --- | --- |
| "it does not encrypt data at rest" | `docs/USER_GUIDE.md:241` | **This one was false when it was checked, and RELEASE-1 rewrote the claim instead of verifying it.** The profile cache stores verbatim column values and has been encrypted with AES-256-GCM since v0.8.67 (`mesh_silos/security/at_rest.py`), so the guide denied a control the product ships. The sentence now says which store is the exception and why, which is checkable: `/healthz/deep` reports the state the cipher is actually in. |
| "the cloud connectors have never been run" | `docs/USER_GUIDE.md:247` | no credentials. It is a claim *about* not being verifiable, which makes it unusually safe and unusually uncheckable. |
| "the only new artefact is the mapping itself" | `README.md:29` | the profile cache and the evidence strings are also new artefacts; the sentence is true about *the data* and loose about *artefacts*. Not rewritten in this goal — see the surfaces table. |
| the remaining ~80 lines | all four documents | mostly repetition of the 22 above, plus benchmark figures (`docs/PERFORMANCE.md` territory) that belong to the `budget` gate. |

**What this table does not prove.** Twenty-two of an estimated 125 lines is
coverage of the claims a customer is most likely to act on, not coverage of the
documents. The remaining lines are named as a population, not individually, and
that distinction is the whole point of the surfaces table at the end.

---

## A2 — Silent failure

### A2-1 — 77 of 216 exception handlers record nothing

| | |
| --- | --- |
| **What** | `tools/_audit_silent_failures.py` walks the AST of every module under `mesh_silos/`, classifies each `except` handler by what its body actually does, and reports four dispositions. Measured: **216 handlers — 51 `silent` (pass/continue), 26 `empty-return` (returns `None`/`{}`/`[]` with nothing recorded), 77 `reported`, 62 `reraise`.** |
| **Repro** | `python tools/_audit_silent_failures.py` (add `--strict` to exit non-zero on any `silent`/`empty-return`, `--only <substring>` to filter, `--json` to machine-read). |
| **Why it matters** | A swallowed exception is a decision taken without evidence. The classification is deliberately not a severity score: some of the 77 are the *correct* implementation (a containment test whose ValueError means "not contained"; a retry loop that swallows the error it is retrying). What matters is that the number exists and each case can be argued — the tool makes the argument cheap, which is what stops the set growing silently. |
| **Where** | `tools/_audit_silent_failures.py` (new in this goal); handlers in `mesh_silos/backend/app.py`, `mesh_silos/security/air_gap.py`, `mesh_silos/slm/reasoner.py`, `mesh_silos/slm/train/merge.py`, `mesh_silos/compliance/signed_audit_log.py` |
| **Verdict** | **MEASURED; tool committed, no mass edit.** The concentration, per module: `app.py` 10, `compliance/signed_audit_log.py` 5, `security/air_gap.py` 5, `slm/reasoner.py` 5, `slm/train/merge.py` 5, `connectors/csv_connector.py` 4, `security/permissions.py` 4, `backend/auth.py` 3, `compliance/generators.py` 3, `matching/orchestrator.py` 3, `security/at_rest.py` 3, then a long tail of one or two. (The `signed_audit_log.py` count is 5 rather than 4 because A5-1's fix *adds* one to this set — a handler that returns `False, 0` on an unparseable chain. That is the one place in this goal where the number went up, and it went up by choosing a recorded refusal over a silent `(True, 0)`.) |

#### Hand-classified: the ones that are correct, and why

| handler | disposition | verdict |
| --- | --- | --- |
| `app.py::_is_within` `except ValueError` | silent | **correct** — this *is* the containment test; a path that cannot be compared is not contained |
| `app.py::_write_no_follow` `except OSError` (unlink) | silent | **correct** — best-effort cleanup of a temp file on a path already raising |
| `app.py::_replace_with_retry` `except PermissionError` | silent | **correct** — the retry loop's whole purpose; the final attempt re-raises |
| `app.py::_silos_error_handler` `except (TypeError, ValueError)` | silent | **correct** — an unparseable `retry_after` keeps the body field rather than dropping the error |
| `app.py::_known_schemes` `except Exception` | silent | **defensible** — fail-closed to a smaller scheme set, carries `# pragma: no cover` and a reason |
| `app.py::_load_csp_script_hashes` `except (OSError, JSONDecodeError)` | empty-return | **defensible** — an absent file degrades to the stricter `script-src 'self'`; a broken UI is visible, an XSS hole is not |
| `compliance/signed_audit_log.py::verify` | empty-return | **correct, and now tested** — see A5-1 |

#### Hand-classified: the ones that are not

| handler | disposition | why |
| --- | --- | --- |
| `app.py:591` `_load_csp_script_hashes` | empty-return | an **unreadable or corrupt** `csp_hashes.json` is indistinguishable from an absent one in the served policy, so a corrupted file silently ships a page that does not hydrate |
| `app.py:2432` `register_silo` `except Exception` around `conn.close()` | silent | a failed close leaves a handle open with no record; the request still returns success |
| `auth.py:142/146` `local_identity` | silent / empty-return | an unreadable identity returns `("", host, False)`, which is honest, but `:142` swallows the `OSError` from `gethostname()` and leaves the *host* field silently empty even when the user resolved |

**Not fixed in this goal.** The three above are recorded with their reproduction
so the next change to those functions starts from a measurement rather than a
guess. Fixing them mechanically — turning every handler into a log line — would
be worse than leaving them: it would replace a silent failure with a noisy one
and lose the distinction between "this is the algorithm" and "this was forgotten".

---

## A3 — Assertions that cannot fail

| | |
| --- | --- |
| **What** | 27 assertions of the shape `assert x is not None` with no property attached. A bare `is not None` proves only that a value exists; it cannot notice a wrong value. Also measured: **0** `pytest.mark.xfail` without `strict=True`, and **0** `skip` without a reason. |
| **Repro** | `grep -rn "assert .* is not None$" tests/` — 27 hits. The two densest files are `tests/unit/test_sqlalchemy_dialects.py` (5) and `tests/unit/test_at_rest_encryption.py` (4). |
| **Why it matters** | The product's whole argument is that its checks can fail. A test that only asserts existence is a line in a coverage report, not a check. The count is small and the `xfail`/`skip` hygiene is clean, so this is a finding about a tail, not a pattern. |
| **Where** | `tests/unit/test_sqlalchemy_dialects.py`, `tests/unit/test_at_rest_encryption.py`, and ten other files with one or two each |
| **Verdict** | **MEASURED, not rewritten.** Rewriting 27 assertions into meaningful ones without understanding each subject would produce 27 assertions that pass for the wrong reason. The `xfail`/`skip` result is a genuine **CORRECT**. |

---

## A4 — Security

### A4-1 — Path containment, measured

| | |
| --- | --- |
| **What** | `_is_within` is the whole defence for artefact paths and intake targets. Its `except ValueError` reads as a swallowed error; it is the algorithm. |
| **Repro** | `python -m pytest tests/integration/test_intake_symlink_boundary.py tests/integration/test_artefact_paths_follow_the_data_root.py -q` |
| **Why it matters** | If this were wrong, `GET /api/artifacts/{name}` would serve any file on the disk. |
| **Where** | `mesh_silos/backend/app.py::_is_within`, `::_safe_artifact_path`, `::_refuse_symlink_target` |
| **Verdict** | **CORRECT.** Hand-classified in A2 as a silent handler that must stay silent, and covered by two test modules. |

### A4-2 — The air gap against library-level egress

| | |
| --- | --- |
| **What** | The guard must stop the paths a connector would actually use, not just the low-level socket. |
| **Repro** | the probe in A1-1: `create_connection`, `socket.connect`, `getaddrinfo`, `http.client.HTTPSConnection`, `urllib.request.urlopen` all refused. |
| **Why it matters** | A guard that only patches `create_connection` is bypassed by every library that builds its own socket. |
| **Where** | `mesh_silos/security/air_gap.py::install_air_gap_guard` |
| **Verdict** | **CORRECT for the patched set**, with the four unpatched resolvers documented in A1-1. `AirGapViolation` subclasses `OSError`, so existing `except OSError` handlers still work — and that is also why the guard's refusals are indistinguishable from a network error to calling code, which is the right trade for a boundary. |

### The six controls the first pass did not exercise

BACK-B4's §A4 covered two of the eight controls the plan listed, because those two
already had tests. The other six are the ones a security auditor asks about first,
and each one below is a **measurement**: `tools/_audit_security_controls.py` runs
them in a throwaway process with its own data root, auth db and audit log, and
prints status codes the server actually produced.

```
python tools/_audit_security_controls.py
```

#### A4-3 — CSRF: the control works where it applies, and it does not apply where the attack comes from

| | |
| --- | --- |
| **What** | Measured, four browser cases and two client cases: |
| **Result** | `allowed Origin, no X-CSRF-Token → 403` · `allowed Origin, matching token → 201` · `allowed Origin, mismatched token → 403` · **`DISALLOWED Origin, no token → 201`** · `no Origin at all → 201` |
| **Repro** | `python -m pytest tests/integration/test_csrf.py -q` → `7 passed`; the same six cases are in `tools/_audit_security_controls.py`'s control 1 |
| **Why it matters** | `CSRFMiddleware.__call__` computes `origin_ok` and then *requires it for the check to happen*: `if method not in SAFE_METHODS and origin_str and origin_ok:`. An `Origin` outside `$MESH_CORS_ORIGINS` — which is every cross-site request, by definition — does not fail the check, it **skips** it. CORS stops the attacker *reading* the answer; it does not undo the state change. |
| **Where** | `mesh_silos/backend/app.py::CSRFMiddleware` |
| **Verdict** | **OPEN, P2, pinned as a defect** — `tests/integration/test_csrf.py::TestTheHole::test_a_disallowed_origin_is_processed_without_the_token` asserts `201` and its failure message says what to do when someone closes it. |

**Why P2 and not P1.** The credential is a **bearer token in a header**, which a
cross-origin page can neither read nor forge. The test measures that mitigation
too: the same hostile request **without** a token answers `401`, not a silent
`201`. And closing the hole is not the one-line change it looks like: the
deployed UI is mounted at `/` (the launcher's `_mount_static`: *"SPA + API share
origin"*), so the application's own origin is **not** in the default allowlist
either — "reject anything not in the list" would 403 the product's own screens.
A correct fix has to distinguish same-origin from cross-origin, which is a design
change and not a patch.

The programmatic-client exemption (`no Origin → 201`) is deliberate and
documented in the middleware's own docstring: CSRF is a property of browsers
attaching ambient credentials, and a client with no `Origin` has none.

#### A4-4 — Rate limits: both budgets, and the case that must not fire

| | |
| --- | --- |
| **What** | Three measurements per budget, plus the one that a customer would notice. |
| **Result** | six wrong passwords → `[401, 401, 401, 401, 401, 429]` (429 at the **6th**); 61 **correct** logins → 1 × 429, first at **#61**; 61 **wrong** logins → 56 × 429, first at **#6**; **20 consecutive correct logins → all 200** |
| **Repro** | `python tools/_audit_security_controls.py` control 2; also `tests/integration/test_rate_limit.py` (`test_many_correct_logins_are_never_locked_out`, `test_total_budget_still_caps_request_volume`, `test_failures_still_throttled_when_interleaved_with_successes`) |
| **Why it matters** | The failure budget (5) binds before the total budget (60), so measuring "61 attempts" with *wrong* passwords describes the wrong mechanism — it answers 429 from the 6th, not the 61st. Measuring it with *correct* passwords isolates the total budget and shows it engaging exactly once, at the 61st. A report that measured only the first version and claimed "60 → 429 on the 61st" would have been right about the number and wrong about the reason. |
| **Where** | `mesh_silos/backend/app.py::_auth_limiter`, `::silos_token` |
| **Verdict** | **CORRECT.** `$MESH_AUTH_RATELIMIT_MAX` counts *failures only*, which is the behaviour change that stopped honest users being locked out of their own API. Measured, not read. |

#### A4-5 — Auth fail-closed, five ways in and one way out each

| case | measured | documented |
| --- | --- | --- |
| token **revoked** (`POST /auth/logout`, then reuse) | `401` | 401 |
| token **expired** (`exp` an hour in the past) | `401` | 401 |
| token **forged** (signature replaced) | `401` | 401 |
| **account disabled**, token still live | `401` | 401 |
| valid token, **role without permission** | `403` | 403, never 401 |

**Repro:** `python tools/_audit_security_controls.py` control 3;
`tests/integration/test_token_revocation.py` and `tests/integration/test_role_matrix.py`
cover the same ground over eight endpoints. **Verdict: CORRECT, all five.** The
`403`-not-`401` distinction is the one worth naming: answering `401` to an
authenticated caller would tell them their credential is bad when it is not.

#### A4-6 — Message leaks: three channels, and the enumeration question

| | |
| --- | --- |
| **What** | A 400/404/500 carrying a filesystem path must not reach the client, on any of the three channels that can carry one. |
| **Result** | `/api/compliance/<unknown> → 400` · `/api/artifacts/../../etc/passwd → 404` · `/api/silos/<unknown>/assets → 404` · **unknown silo names no other silo** · redaction hid the data root: **True** · three channels (`MeshSilosError`, `HTTPException.detail`, `RequestValidationError`) **all path-free** |
| **Repro** | `python tools/_audit_security_controls.py` control 4; `tests/integration/test_disclosure_bounds.py` (`test_an_http_exception_detail_cannot_carry_a_server_path`, `test_validation_errors_do_not_echo_the_request`, `test_validation_errors_do_not_echo_an_uploaded_document`) |
| **Why it matters** | Error text is attacker-visible. `_redact_paths` is a regex over absolute paths, and a regex is only a control if it is applied on *every* channel — which is why the measurement names three rather than one. The enumeration question is separate and just as important: a 404 that listed the silos would turn an error into a directory listing. |
| **Where** | `mesh_silos/backend/app.py::_redact_paths`, `::_silos_error_handler`, `::_unhandled_error_handler`, `::_redact_detail`, `::_register_error_handlers` |
| **Verdict** | **CORRECT.** Note the 500's body is *static* — `"Internal server error. The incident was logged server-side."` — so `_redact_paths` is not what protects it; the absence of the message is. Both facts are recorded because they are different mechanisms. |

#### A4-7 — Secrets, `.silos/`, and a malformed anchor

| | |
| --- | --- |
| **What** | Four questions: is `.silos/` ignored, is anything under it tracked, is there a test that fails when something is staged, and what does a malformed `$MESH_AUDIT_PUBLIC_KEY_HEX` do. |
| **Result** | `.gitignore` carries `.silos/`: **True** · tracked files under `.silos/`: **none** · secret scanner: **550 files, 0 findings** · `garbage_hex → verify()` returned `(False, 1)` · `wrong_length → (False, 1)` · **`empty → (True, 5)`** |
| **Repro** | `python tools/_audit_security_controls.py` control 5; `python -m pytest tests/unit/test_no_secrets_committed.py -q` → `6 passed` |
| **Why it matters** | `tests/unit/test_secret_scanner.py::test_the_repository_itself_is_clean` scans tracked files for credential *shapes* and passes — but `.silos/api-audit.jsonl` (the signed decision chain) and `.silos/at-rest.key` have no shape a detector will ever flag, and `.gitignore` is a convention that `git add -f` ignores. `tests/unit/test_no_secrets_committed.py` is the check **by name**, so it catches the class the scanner structurally cannot. |
| **Where** | `.gitignore:44`, `tests/unit/test_no_secrets_committed.py`, `mesh_silos/compliance/signed_audit_log.py::verify` |
| **Verdict** | **FIXED** — the by-name test did not exist and now does. **The malformed anchor degrades rather than raising**, which is the right choice: a bad anchor produces `(False, n)`, i.e. "not verified", not a crash that would take the API down over an operator typo. The `empty` case is `(True, 5)` because an empty string is treated as *no anchor configured* — internal consistency, which the docstring of `verify()` already says is what an unanchored check means. |

#### A4-8 — CSP: a policy is only a control if the browser refuses what it does not list

| | |
| --- | --- |
| **What** | A copy of the staged export with an inline `<script>` that has no hash, served through the real ASGI app, loaded in a real Chromium. |
| **Result** | the injected script **did not run**; the browser **reported a CSP violation**; the page **rendered** (not blank); the shipped hashed bootstrap **did run**; and the static gate **named the injected hash as uncovered** |
| **Repro** | `python -m pytest tests/integration/test_csp_enforced.py -q` → `5 passed` |
| **Why it matters** | `tools/_verify_csp.py` proves the policy lists every inline script that exists. That is necessary and not sufficient: a header that is never sent, a directive misspelt, or a `Report-Only` header where the enforcing one was meant all pass a string comparison and block nothing. The four negative assertions are what stop "it did not run" from meaning "the page never loaded". |
| **Where** | `mesh_silos/security/csp.py`, `mesh_silos/launcher.py::_csp_coverage_warning`, `tools/_verify_csp.py` |
| **Verdict** | **CORRECT, and it now skips loudly instead of passing quietly.** No Chromium means the test `pytest.skip`s with a message saying the control is **unverified** — a skip that reads as green is the defect this whole report is about. |

---

### A4-9 — The dangerous-code sweep

Every occurrence, with a verdict. No row without one.

#### `subprocess` — 4 occurrences, 0 reachable from a request

| Where | What it runs | Client input? | Verdict |
| --- | --- | --- | --- |
| `mesh_silos/launcher.py:426` `subprocess.Popen` | the desktop launcher re-executes itself with a flag | **no** — argv is built from constants and the caller's own path | **CORRECT** |
| `mesh_silos/security/permissions.py:62,87,171` `subprocess.run` | `icacls` / Windows ACL verbs on a path this process just created | **no** — the path is the bootstrap credential file's, not a caller's | **CORRECT** |
| `tools/_audit_*.py`, `tools/_verify_*.py`, `tools/_browser_journeys.py` | probes and gates | n/a — not request surface, per the scope rule | out of scope by definition |

#### `eval` / `exec` / `pickle.load` / `marshal.load` — **0 occurrences**

`grep -rn "\beval(\|\bexec(\|pickle\.load\|marshal\.load" mesh_silos/` returns
nothing. The one `__import__` is `mesh_silos/connectors/__init__.py:52`, which
imports from a **module-level tuple of literal names** — the loop is
`for _mod in (...)` with a `del _mod` after, so no caller can influence it.
**Verdict: CORRECT.**

#### `yaml` — 3 references, all `safe_load`, and the intake endpoint does not parse YAML

| Where | Call | Verdict |
| --- | --- | --- |
| `mesh_silos/matching/workers/framework_worker.py:83` | `yaml.safe_load` | **CORRECT** — the safe loader |
| `mesh_silos/fabric/registry.py:130` | a docstring *about* `yaml.safe_load` | not a call |
| `mesh_silos/fabric/routes_to_data_quality.py:274` | a comment | not a call |

**`yaml.load` without `SafeLoader`: zero occurrences.** And the obvious candidate
— the intake endpoint — turns out not to parse YAML at all: `POST /api/intake/save`
validates length, UTF-8 and a `!!python/` blocklist, then writes the text (A8-2
pins this). So the risk the plan anticipated is not present, and the reason is
that the parse happens later, in the worker, through the safe loader.

#### `open()` with a client-derived path — 6 routes accept a name, 6 are guarded

| route | parameter | guard | verdict |
| --- | --- | --- | --- |
| `GET /api/silos/{name}/assets` | silo slug | registry lookup (a dict), never a path | **CORRECT** — an unknown slug is a typed `404`, measured |
| `DELETE /api/silos/{name}` | silo slug | registry lookup | **CORRECT** |
| `GET /api/jobs/{job_id}` | job id | in-memory job table | **CORRECT** |
| `GET /api/artifacts/{name:path}` | **a path** | `_safe_artifact_path` → `_is_within(out_dir)` | **CORRECT**, and traversal measured: `404` |
| `GET /api/compliance/{doc_name}` | a name | **allowlist dict** `{"DPIA.MD": "DPIA.md", …}` | **CORRECT**, and *stronger* than containment: the client string never becomes a path component |
| `POST /api/silos` | `uri` (a DSN or a path) | `_require_within_root` against `$MESH_DATA_ROOT` | **CORRECT** — `csv:/etc/passwd` → `400`, measured |

**Zero routes accept a filesystem name and reach `open()` without one of those
three guards.** The three guards are different *kinds* — containment, allowlist,
and registry lookup — and naming which route uses which is the point: an
allowlist is unbreakable where containment is a judgement call.

**Repro for the whole sweep:** the greps above, plus
`python tools/_audit_route_failures.py` for the two refusals (`silo_bad_scheme → 400`,
`silo_outside_root → 400`) and `tests/integration/test_data_root_boundary.py`
(291 tests in that module and its neighbours, all green).

---

## A5 — Chain integrity and artefact integrity

**This is the most serious surface in the audit, and it produced the worst defect.**

### A5-1 — A chain that could not be read reported `verified=True`

| | |
| --- | --- |
| **What** | `SignedAuditLog.verify()` reads the file, walks the entries, and answers `(True, n)`. The walk is **vacuously** true when it finds zero entries — and it found zero for any file whose content was no longer a chain. Measured: a chain destroyed to **one byte** answered `(True, 0)`. A chain plus a line that is not an entry answered `(True, 6)`, silently dropping the unparsed block. |
| **Repro** | `python -m pytest tests/unit/test_signed_audit_chain.py::TestChainThatCannotBeReadIsNotVerified -q` |
| **Why it matters** | This is the same class as the anchor defect v0.8.36 fixed, and its complement. That fix stopped an attacker **re-signing** a tampered chain. This one is cheaper: an attacker with write access did not need to forge anything — **empty the file**. Every signed decision disappears from the record *and* the custody control that the DPIA publishes as an ENS integrity measure reports success. "Verified" over a file you did not read is exactly the claim the compliance documents forbid. |
| **Where** | `mesh_silos/compliance/signed_audit_log.py::verify`, `::_iter_entries` |
| **Verdict** | **FIXED**, with four tests that fail before the fix. |

The red, before the fix:

```
SUBFAILED(label='one-byte')     ... reported verified=True with 0 entries
SUBFAILED(label='one-newline')  ... reported verified=True with 0 entries
SUBFAILED(label='whitespace')   ... reported verified=True with 0 entries
SUBFAILED(label='not-a-chain')  ... reported verified=True with 0 entries
FAILED test_an_unparseable_tail_is_not_silently_dropped
        AssertionError: True is not False : an unreadable tail was dropped and
        the chain reported verified=True with 3 entries
5 failed, 11 passed
```

The fix deliberately keeps one answer: **zero bytes still verifies as `(True, 0)`**.
A brand-new log has nothing recorded, and that is not a lie. Everything else — a
blank file, a whitespace file, one byte, an HTML error page, a valid chain with an
unreadable tail — is `(False, 0)`. Nothing on disk can distinguish "new" from
"emptied", so the empty file keeps its answer and every other unreadable content
loses it. `_iter_entries` grew `strict=True` for the verifier only; the readers
that want the records they can read (`AuditLog.entries` in
`mesh_silos/slm/inference_log.py`) keep the tolerant default.

### A5-2 — A truncated *prefix* still verifies, and that is correct

| | |
| --- | --- |
| **What** | Cutting a valid chain down to its first *n* entries still reports `True`. |
| **Repro** | `python -m pytest tests/unit/test_signed_audit_chain.py -q -k truncated_prefix` |
| **Why it matters** | It looks like the defect A5-1 fixed. It is not: detection is of *modification*, and a shorter prefix carries no evidence of it. The chain is append-only and the count is published separately (`verify()` returns it; `mesh_silos/compliance/readiness.py` states the scope). |
| **Where** | `mesh_silos/compliance/signed_audit_log.py::verify` |
| **Verdict** | **CORRECT, and pinned so nobody "fixes" it into a false alarm.** |

### A5-3 — Tampering table, measured

Reproduce with `python tools/_verify_audit_chain.py`, or a probe that writes each
mutation as bytes and asserts the file on disk is the mutation.

| mutation | before this goal | after |
| --- | --- | --- |
| baseline (6 entries) | `(True, 6)` | `(True, 6)` |
| payload edited | `(False, 2)` | `(False, 2)` |
| entry removed from the middle | `(False, 1)` | `(False, 1)` |
| entries reordered | `(False, 1)` | `(False, 1)` |
| truncated mid-entry (crash during append) | `(False, 6)` | `(False, 6)` |
| truncated at an entry boundary | `(True, 0)` | `(False, 0)` |
| mid-entry truncation, then garbage appended | `(False, 1)` | `(False, 1)` |
| garbage line appended to a valid chain | `(True, 6)` | `(False, 0)` |
| **blanked to one byte** | **`(True, 0)`** | **`(False, 0)`** |
| empty file | `(True, 0)` | `(True, 0)` — by design |
| missing file | raises `FileNotFoundError` | raises — see A5-4 |
| a directory | raises `PermissionError` | raises — see A5-4 |

### A5-4 — `verify()` raises instead of answering, for two of the audit's stated cases

| | |
| --- | --- |
| **What** | The audit's expectation was "empty / missing / a directory ⇒ `False`, not a 500". Measured: a missing file raises `FileNotFoundError` and a directory raises `PermissionError`. |
| **Repro** | `SignedAuditLog(Path("/does/not/exist")).verify()` |
| **Why it matters** | Every in-tree caller wraps it (`app.py` and `generators.py` catch `OSError` and report `verified=False`; `cli.py` lets it become a non-zero exit), so **no shipped path answers 500 today**. But the *contract of the method* is a tuple, and the next caller that forgets the wrapper gets an exception where the type says `tuple[bool, int]`. |
| **Where** | `mesh_silos/compliance/signed_audit_log.py::verify` |
| **Verdict** | **OPEN, P3 — documented rather than changed.** Changing it to return `(False, 0)` would hide a real distinction: `backup.py:439` and `cli.py:780` both want to know that the file the operator named is not there, and a silent `False` would make a mistyped `--out` look like a tampered chain. The honest fix is a separate `verify_raising` / `verify_or_none`, which is a change to the callers rather than to the contract. Recorded here so the expectation is on the record and the next reader is not surprised. |

---

## A6 — Concurrency

| | |
| --- | --- |
| **What** | Two write paths, five locks. The question was whether the locks do what their comments say. |
| **Repro** | 8 threads × 6 `POST /api/review` and 4 threads × 4 `POST /api/intake/save` against a real `TestClient`, then verify the chain and read back every file. |
| **Why it matters** | `_AUDIT_CHAIN_LOCK`'s own comment says two concurrent callers would "read the same head, both sign against it, and both write: two entries sharing one `prev`, which `verify()` reports as a broken chain". A custody log whose own concurrency manufactures a tamper alarm is worse than no log. |
| **Where** | `mesh_silos/backend/app.py::_AUDIT_CHAIN_LOCK`, `::_audit_mirror_lock`, `::_verify_cache_lock`, `mesh_silos/backend/state.py::ProjectState._lock`, `mesh_silos/backend/jobs.py::JobQueue` |
| **Verdict** | **CORRECT for both write paths.** Measured: |

```
/review   statuses: {201: 20, 429: 28}     entries on disk: 20
          verify=True reported=20
          distinct prev values: 20 of 20  (duplicated: 0)

/intake   200s: 16 of 16
          write failures: 0   read failures: 0   torn files: 0
          final file: one whole payload
```

The `429`s are the write rate limiter doing its job (20 writes per 60 s window),
not a failure. Every entry that reached the chain got a distinct `prev`, and the
chain verified afterwards — which is the exact property the lock exists for, now
measured instead of argued.

Two narrower notes, recorded rather than fixed:

1. **`_verify_cache` is keyed on `(path, size, mtime_ns, anchor)`.** An append
   that leaves the size *and* the `mtime_ns` unchanged would serve a stale
   verdict. On Windows the clock ticks at ~2 ms and signing is faster than that,
   so the case is reachable in principle. It is not reachable in practice through
   the API, because every append goes through `_AUDIT_CHAIN_LOCK` and adds
   bytes. Documented at the cache's declaration with the measured cost it saves
   (132.6 ms at 1 202 entries).
2. **`ProjectState.audit_entries` is read without the project lock** at
   `mesh_silos/backend/app.py:2867` and inside `record_audit`, while
   `mesh_silos/backend/jobs.py` appends to it under `lock_project()`. List
   `append` is atomic under the GIL; the eviction in `record_audit`
   (`del entries[:evicted]`) is not, and a reader paginating during an eviction
   could see a shift. The window is one slice assignment and the consequence is
   a page boundary moving by a few entries. **OPEN, P3**, recorded here.

---

## A7 — Ceilings

| | |
| --- | --- |
| **What** | Four budget axes are asserted as numbers by `tools/ci.py::step_budget`: wall time and peak heap per 1 000 rows, per 1 000 tables/columns, SQL statements per column, and response bytes per route. |
| **Repro** | `python tools/ci.py budget` |
| **Why it matters** | A budget nobody re-measures is a number in a document. None of these is a duration in disguise: the statements-per-column axis is invisible in a function-level profile and obvious in a count, and the byte axis is what `GZipMiddleware` does not fix. |
| **Where** | `tools/ci.py::step_budget` |
| **Verdict** | **all four axes PASS on a quiet machine — re-measured 2026-10-21, see A7-4.** At measurement time the rows axis was RED under load and it was reported red rather than claimed green; the same tool on the same tree thirteen minutes later read 196–197 ms. The full account is A7-1, A7-3 and A7-4. |

### A7-3 — The rows axis was red again, and this time the report does not call it a pass

At the end of BACK-B5, `ci.py budget` and four isolated `--rows 10000` runs gave:

```
724.7 (via ci.py budget)  729.4  783.8  712.6 ms / 1k rows      ceiling 400
```

All four are red, and they agree with each other — which is exactly the shape
that fooled me in A7-1. So the discriminating work was done instead of a fifth
run:

| check | result |
| --- | --- |
| Did the weave path change? | **No.** `git diff --stat 41c95e9..HEAD -- mesh_silos/` reports only `app.py` (+29 lines: the A8-4 compliance fields) and `csp_hashes.json`. Nothing under `matching/`, `profilers/` or `connectors/`. |
| Is the machine loaded? | **Yes.** `msedge` at **824 s** CPU across six processes and climbing, with the front band building throughout. |
| Is there a load-independent invariant? | **Yes, and it is the decisive one.** `--statements 300` reports `1.50 per column (weaving 1.13)` — **identical to every previous run in this document**. A statement count is a property of the code path, not of the clock. If the weave had regressed algorithmically, that number would have moved. It did not. |
| Do the other timing axes move? | **Yes, and together.** `--tables 300` weave went from `273` to `1 148` ms per 1k columns — 4× slower and **still under its 1 500 ceiling**; the rows axis went ~5× slower and crossed 400. Two independent timings degrading by similar factors on one machine, with the code-path invariant unchanged, is load. |

**Verdict: RED, NOT CLAIMED.** The honest statement is that on 2026-10-21, on this
machine, in this load, the rows axis measured 712.6–783.8 ms against a 400 ms
ceiling, and that the cause is very probably contention rather than code — a
conclusion supported by a load-independent invariant, not by a fifth measurement.

**What BACK-B4 should have done differently, stated plainly.** In A7-1 I ran the
same tool five times, saw agreement, and called it a regression; the sixth run on
a drained machine said 133.4 ms. The lesson is not "run it again". It is **find an
invariant that the load cannot touch**, and `SQL statements per column` was
available the whole time — it is one of the four axes this very gate measures.
A timing number with a companion count beside it is falsifiable; a timing number
alone is an opinion about a laptop.

### A7-4 — Re-measured on a quiet machine

At the end of RELEASE-1 the same tool was run four more times on the same tree, on
the same host, with nothing else compiling. The first two were still red, the last
two were not, and **the only variable between them was the machine**:

```
18:31   763.1 ms / 1k rows   (ceiling 400)   FAIL
18:34   703.2 ms / 1k rows   (ceiling 400)   FAIL
18:43   197.4 ms / 1k rows   (ceiling 400)   PASS
18:44   196.2 ms / 1k rows   (ceiling 400)   PASS
```

The two passing runs: `wall 7.894 s` and `wall 7.849 s`, peak heap `270` and
`258` KB per 1k rows against a 4 000 ceiling. Thirteen minutes separate the 763 ms
and the 196 ms reading, and **no commit separates them**: `git status --short` was
empty across all four, and nothing under `matching/`, `profilers/` or `connectors/`
changed.

`wall` is **weave only**, and that matters for reading the number: the fixture is
built and the connectors are opened before the timer starts
(`tools/_measure_weave_budget.py:108-117`), so the build and the file handles are
outside every figure in this section. The axis measures what the orchestrator
spends, not what the fixture costs to create.

**The cause A7-3 argued was correct; what was wrong was the verdict.** A7-3
concluded from an invariant that the code path had not regressed — and it was
right. But it then wrote `RED, NOT CLAIMED` as the state of the surface, and a
verdict is not a measurement with a timestamp: it is a claim about the tree that
outlives the load it was taken in. The verdict described *the moment of the
measurement*, and this document presented it as the property of a version.

**And the invariant still holds, which is the part worth keeping.** `--statements
300` reports `1.50 per column (weaving 1.13)` at 18:46 — byte-identical to every
earlier run in this document, including the ones taken under load and the ones
taken quiet. That is why the four readings above can coexist without any of them
being a lie: a statement count is a property of the code, and a duration is a
property of the code **plus the box**. The number to gate on is the first one; the
second is what a customer will experience on their own hardware, and it is why the
ceiling has 2× headroom over the quiet reading rather than 4×.

**What this does not license.** It does not license calling the rows axis green in
general — 703 ms was a real 703 ms, and an operator whose appliance is also
running a virus scan will see it. It licenses saying something narrower, which is
what the surfaces table now says: on a quiet machine the axis passes, on a loaded
one it does not, and the code path is identical either way.

### A7-1 — The rows axis is wall-clock, and I nearly reported contention as a regression

This is the finding the goal's own §(c) exists for.

**What happened.** The first `ci.py all` run put `budget` red at **627.3 ms / 1k rows**
against a ceiling of 400. I then ran `--rows 10000` twice "isolated" and got
**655.7** and **637.4 ms**, and — because the numbers agreed with each other —
concluded the ceiling was genuinely breached, and wrote down that it was "stable,
not load". Then, to rule out this band as the cause, I measured the same tool in a
clean `git worktree` at `HEAD` and got **642.6 ms**, which looked like confirmation.

**What was actually true.** None of those four runs was isolated. The integration
suite (4 min 17 s) had just finished, the front band was building, and OneDrive was
syncing a checkout under a OneDrive folder. Run immediately after those processes
drained, the same tool reported:

```
[budget] wall           : 5.337 s
[budget] time           : 133.4 ms / 1k rows (ceiling 400)
[budget] PASS: within budget
```

and two consecutive repetitions gave **162.0** and **142.6 ms**. `ci.py budget`
then passed end to end.

**Why it matters.** Agreement between runs is not isolation. Four numbers that
agree can share one cause — here, one busy machine — and the reasoning "they agree
with each other, so it is not noise" is exactly the reasoning that turns a loaded
laptop into a phantom regression in a report. What settled it was not another run:
it was *changing a variable* (drain the machine) and *checking the tree's own
recorded baseline* (109.4 ms in the tool's header comment), and then noticing that
25.5 s of wall time at 10 000 rows/silo could not be per-row cost at all, because
**10× the rows finished in less time** (18.1 s at 100 000 rows/silo).

**Where** | `tools/_measure_weave_budget.py::BUDGET_MS_PER_1K_ROWS`
**Verdict** | **CORRECT — the gate and the tree are fine; my measurement was not.** Recorded here rather than deleted, because a report that only shows the corrected number is hiding the method that produced the wrong one.

### A7-2 — All four axes, measured

Figures below from the 2026-10-21 re-measurement (A7-4), except where a cell
says otherwise.

| axis | measured | ceiling | verdict |
| --- | --- | --- | --- |
| `--rows 10000` (4 silos, 40 000 rows, 307 pairs) | 196.2 / 197.4 ms per 1k rows (2026-10-21, quiet; 703–763 ms under load) | 400 | **PASS on a quiet machine** |
| peak heap, same run | 258–270 KB per 1k rows | 4000 | **PASS** |
| `--tables 300` (600 tables, 4 800 columns) | register 428 ms/1k tables; weave 300 ms/1k columns | 1500 / 1500 | **PASS** |
| `--statements 300` | 1.50 per column (weaving 1.13) | 1.8 | **PASS** |
| `_measure_api_budget.py --tables 300` | within budget on every route | per-route | **PASS** |

**The coverage floor has no headroom, and this goal bought a little.** Before this
goal's tests the report was `10874 statements, 1802 missed`: exactly the
coverage floor of 83%, declared as `COVERAGE_MIN` in `tools/ci.py:275`. With the 24
new tests from A5-1 and A8 it is `10874 statements, 1732 missed`, one point above
the floor. The floor was **not** moved: the number went up because the tests came
with the fix, which is the only reason a coverage figure should ever move.

---

## A8 — Route contract surface

| | |
| --- | --- |
| **What** | The routes were tested for behaviour and not for shape. `/api/graph` got a contract test in BACK-B3; the two *write* paths had none. |
| **Repro** | `python -m pytest tests/integration/test_graph_contract.py tests/integration/test_review_and_intake_contract.py -q` |
| **Why it matters** | A read route whose shape changes draws a wrong screen. A write route whose shape changes corrupts a record. `/review` is the custody trail and its `audit` receipt is the only evidence a caller gets that the decision was signed; `/intake/save` is the only endpoint that rewrites a file in place and the only thing letting an auditor prove the draft on disk is the draft submitted. |
| **Where** | `tests/integration/test_review_and_intake_contract.py` (new, 20 tests) |
| **Verdict** | **FIXED — the two write paths are now pinned, and pinning them found two real defects.** |

### A8-1 — The intake receipt described a file that was not on disk

| | |
| --- | --- |
| **What** | `_write_no_follow` opened the destination in text mode without `newline=""`, so on Windows every `\n` became `\r\n` **after** the digest was taken. Measured: a five-line draft was stored with five extra bytes. Additionally, `bytes` in the response was `len(str)` — characters — while the digest was over the UTF-8 encoding, so for a draft containing "ñ" the two halves of the receipt described different files. |
| **Repro** | `python -m pytest tests/integration/test_review_and_intake_contract.py -q -k describes_the_bytes` — it asserts the file on disk equals the submitted text, `bytes` equals the UTF-8 length, and the digest matches the file an auditor would read. |
| **Why it matters** | The receipt exists for exactly one purpose: letting an auditor recompute a digest and compare. On Windows it could not be used for that. A receipt that does not describe the artefact is worse than no receipt, because it is evidence-shaped. |
| **Where** | `mesh_silos/backend/app.py::_write_no_follow`, `::save_intake` |
| **Verdict** | **FIXED**, with the test above failing before the change (`\r\n` on disk, `bytes` off by the number of multi-byte characters). |

### A8-2 — Two documented behaviours that this band did not change

Both are pinned as tests so that changing them is a decision rather than an accident:

1. **`MESH_AUTH_MODE=system` (the default) answers a credential-less request as
   the local operator, with the steward role.** Measured: `POST /api/review`
   without a token answers `201` in `system` mode and `401` in `local` mode,
   same process. Both are now asserted, so a change to the default cannot land
   silently.
2. **`POST /api/intake/save` does not parse YAML.** It checks length, UTF-8 and a
   python-tag blocklist, then writes the text. A syntactically invalid draft is
   persisted (`200`) and the failure surfaces wherever it is later parsed. Pinned
   as `test_syntactically_invalid_yaml_is_accepted_and_stored`, whose docstring
   says the behaviour is measured and not endorsed, and whose failure message
   says what to do when somebody adds validation.

### A8-3 — Every route, provoked: does it tell "empty" from "could not read"?

This is the question the plan calls the product's thesis, and BACK-B4 did not
answer it. It is answered now, by provoking the failure rather than by reading
the handler.

```
python tools/_audit_route_failures.py
```

A real two-silo weave through the CLI (not a hand-written `weave.json`, which
produces an empty graph and makes every route look ambiguous for the same
reason), then four scenarios: **happy**, **mangled** (valid JSON replaced with
`{`), **absent** (the file deleted), **gone** (the whole `out/` directory
deleted). Plus one unknown slug and one traversal attempt.

Three verdicts, and all three count as answers:

* **YES** — a typed error, or a field that separates the cases.
* **NO, and correct** — the state is in memory; there is no read to fail.
* **NO, and it is a defect** — `[]`/`{}`/a smaller number, indistinguishable.

| route | docstring promises | happy | mangled | absent | gone | distinguishes? |
| --- | --- | --- | --- | --- | --- | --- |
| `GET /healthz` | liveness | `200 ok` | — | — | — | **NO, correct** — constant string, nothing to read |
| `GET /api/version` | version + air-gap | `200` | — | — | — | **NO, correct** |
| `GET /api/overview` | silo counters | `200` | `200` | `200` | `200` | **NO, correct** — in-memory state; it never claims to report the weave |
| `GET /api/silos` | registered silos | `200` | `200` | `200` | `200` | **NO, correct** — in-memory registry |
| `GET /api/silos/{name}/assets` | a silo's catalogue | `200` | `200` | `200` | `200` | **YES** — unknown slug is a typed `404 MESH_E007`, measured |
| `GET /api/pairs` | paged pairs | `200` 4 pairs | `500 MESH_E500` | **`200 {}`** | **`200 {}`** | **YES, via `/api/health/routes`** — see below |
| `GET /api/graph` | table graph | `200` 4 pairs | `500 MESH_E500` | **`200` all zeros** | **`200` all zeros** | **YES, via `/api/health/routes`** |
| `GET /api/audit` | paged decision trail | `200` | `200` | `200` | `200` | **NO, correct** — in-memory mirror, and the payload carries `scope` saying so |
| `GET /api/jobs` | job list | `200 []` | `200 []` | `200 []` | `200 []` | **NO, correct** — an empty list of jobs is exactly what a fresh install has |
| `GET /api/jobs/{id}` | one job | `200` | `200` | `200` | `200` | **YES** — `404 MESH_E007`, measured |
| `GET /api/compliance` | readiness scores | `200` 0.85 | `200` 0.85 | `200` 0.85 | **`200` 0.57** | **WAS NO — FIXED in this goal**, see A8-4 |
| `GET /api/artifacts` | what is on disk | `200` 20 items | `200` 19 | `200` 19 | `200` `missing_groups: [all]` | **YES** — the envelope from BACK-B2's B6 |
| `GET /api/compliance/{doc}` | one document | `200` 19 620 B | `404 MESH_E007` | `404 MESH_E007` | `404 MESH_E007` | **YES** — typed error, not an empty body |
| `GET /api/health/routes` | per-route health | `ok:true` | `unhealthy:2` | `unhealthy:2` | `unhealthy:3` | **YES** — and this is the route that carries the reason for the others |
| `GET /api/intake/capabilities` | what this install decodes | `200` | — | — | — | **NO, correct** — probes the interpreter, not the disk |
| `GET /air-gap` | the probe | `200 ok` | — | — | — | **NO, correct** |
| `GET /api/auth/users` | accounts | `200` | `200` | `200` | `200` | **NO, correct** — the auth db, not the weave |
| `GET /api/artifacts/../../etc/passwd` | — | `404` | | | | **YES** — traversal refused |
| `GET /api/openapi.json` | the schema | `200` | — | — | — | **NO, correct** |

Write routes, same principle — every one refuses with a status, none degrades
silently:

| route | bad input | measured |
| --- | --- | --- |
| `POST /api/review` | `pair_key` without `<->` | `422` |
| `POST /api/review` | `decision: "maybe"` | `422` |
| `POST /api/review` | engineer role | `403` |
| `POST /api/review` | chain unwritable | `503` |
| `POST /api/pairs/direction` | `direction: "many"` | `422` |
| `POST /api/silos` | `ftp://…` | `400` |
| `POST /api/silos` | `csv:/etc/passwd` | `400` |
| `POST /api/intake/save` | `!!python/object/apply` | `422` |
| `POST /api/intake/document` | oversize body | `413` |

**The two rows that needed reading twice — `/api/pairs` and `/api/graph`.**
They answer empty when the file is absent, and that looked like the exact P1 the
plan predicts. It is not, and the reason is a **third pattern** neither the plan
nor BACK-B4 anticipated:

`_route_health_report` already distinguishes the three states, per route, in its
own words:

```
/api/pairs   False | weave.json is missing
/api/graph   False | unreadable crosswalk (JSONDecodeError)
/api/pairs   False | no weave yet — the route answers empty, not an error
```

So the reason is published — **on a different route**. The data route answers
empty by design and a companion route carries why. That is the same pattern B6
established for `/api/artifacts`, applied one level up, and it is why these are
`NO, and correct` rather than defects. The caveat worth stating: a consumer that
reads *only* `/api/pairs` sees zeros, so the distinction is one request away
rather than in the payload.

### A8-4 — `/api/compliance` published a score whose inputs it threw away

| | |
| --- | --- |
| **What** | `_compliance_payload` computed **seven** booleans, summed them into `base = 0.5 + 0.07 * artefacts`, and published the sum as four readiness scores. Two of the seven were also published by name (`sbom_present`, `chain_of_custody_present`); the other four — DPIA, DPA, Annex IV, ENS readiness — were **counted and then discarded**. |
| **Repro** | `python tools/_audit_route_failures.py`: happy → `rgpd_score 0.85`; delete `out/` → `rgpd_score 0.57`, and **the key set is byte-identical**. `python -m pytest tests/integration/test_compliance_controls.py -q` — 5 failed before the fix, 5 passed after. |
| **Why it matters** | A reader cannot tell "your posture is 57 %" from "I could not read your artefacts and scored you as if none existed". That is the plan's definition of a P1, and it reached the one route a customer reads to decide whether to believe the product. It is also the *same* defect `_artifact_payload` fixed in BACK-B2 — a number cannot say what is not there — surviving one route over, which is the strongest argument in this report for auditing your own prior fixes' neighbours. |
| **Where** | `mesh_silos/backend/app.py::_compliance_payload` |
| **Verdict** | **FIXED.** The payload now carries `controls` (the seven named booleans), `controls_present`, `controls_total` and `out_dir_present`. The test asserts the published score is exactly `0.5 + 0.07 * controls_present`, so the number can no longer describe a derivation it does not perform, and it deletes one document to prove exactly that control flips. |

**The score formula itself was not touched.** `0.5 + 0.07 × n` is a heuristic and
`docs/COMPLIANCE.md` territory, not this band's; what changed is that it can now
be audited by arithmetic instead of taken on trust.

### A8-5 — Contract tests, and the one this band added

| route | contract test | state |
| --- | --- | --- |
| `GET /api/graph` | `tests/integration/test_graph_contract.py` | present, BACK-B3 |
| `GET /api/audit` | `tests/integration/test_zz_audit_and_time_contract.py` | present |
| `GET /api/artifacts` | `tests/integration/test_artifact_consumer_contract.py` | present, BACK-B3 |
| `POST /api/review`, `POST /api/intake/save` | `tests/integration/test_review_and_intake_contract.py` | **added by this band**, BACK-B4 |
| `GET /api/compliance` | `tests/integration/test_compliance_controls.py` | **added by this band**, BACK-B5 |
| `GET /api/pairs` | `tests/integration/test_pairs_contract.py` (17 tests) | **added by RELEASE-2**, once the reason for deferring it had expired |

`/api/pairs` is the one read route with no shape pin, and it is the one that moved
most this session (`matched` was added for the results page, and that page reads
it at four call sites). It was `DECLARED` rather than written because the front
band was editing that page right then: pinning the payload while the consumer is
moving would produce a test that has to be rewritten in the same week, and a
contract test rewritten whenever it fails is not a contract. The remedy was named
— a new contract module beside the other three, with the literal key list taken
from `frontend/lib/api.ts`'s `PagedPairs`.

**Closed in RELEASE-2, and the deferral is the part worth reading.** The front
band closed (`4f3b161`), which made the stated reason expire; nothing else
changed, and the test was then written exactly as the remedy described. What it
pins: the six top-level keys against `PagedPairs`, the item shape against
`CandidatePair` one level down, `total` after every filter against `matched`
before pagination, that `facets` do **not** narrow by `promotion` or `silo`, the
`limit` cap, and the empty-envelope-200 for a project that has never been woven.
It wove for real through the CLI and let `hydrate_project_state()` pick it up,
because a hand-written `weave.json` produced an empty payload on an earlier
attempt `[M]`.

**Demonstrated that it can fail**, rather than assumed: `facet_promotion` was
temporarily narrowed by the `promotion` filter — the exact "fix" a refactor makes
when it decides the counts should equal `total` — and the facet test failed with
`{'MATCH': 1, 'NO': 3} -> {'MATCH': 1}`. Restored, `git diff --stat` on `app.py`
empty.

---

## A9 — Structural debt

| | |
| --- | --- |
| **What** | `mesh_silos/backend/app.py` is 3 384 lines and holds route handlers, audit plumbing, security middleware, CSP loading, path containment, intake writing, and the YAML validators. |
| **Repro** | `(Get-Content mesh_silos/backend/app.py | Measure-Object -Line).Lines` |
| **Why it matters** | It is the file every backend change touches, so it is where a merge conflict is most expensive and where a reader is least able to see the whole of anything. |
| **Where** | `mesh_silos/backend/app.py` |
| **Verdict** | **OPEN, P3 — recorded, not split.** Splitting it in an audit goal would be a large risky edit in the same commits as defect fixes, which is how a fixed defect comes back. The named remedy is to move the audit plumbing (`_AUDIT_CHAIN_LOCK` through `audit_trail_status`) into a new `audit` module under `backend/`, and the CSP loader into the existing `mesh_silos/security/csp.py`. |

**Measured: `mesh_silos/` contains zero real `TODO`/`FIXME`/`XXX`/`HACK` markers.**
The 11 grep hits are all false positives, and each is named here so the next
reader does not re-investigate them: `cli.py:1743-1754` use `todo` as a variable
name; `compliance/identity.py:42,46` hold `__TODO__: controller name` as an
*intentional user-facing placeholder*; `fixtures/multi_vertical/build_fixture.py:71`
contains ICD-10 codes such as `W19.XXXA`; `:145` documents a postal-code range
`01xxx-52xxx`; `slm/inference_log.py:167` shows a phone mask `6XX XXX XXX`;
`slm/reasoner.py:208` contains the word "whack-a-mole". That is a genuinely clean
result for a tree this size.

---

## A10 — Dependencies

| | |
| --- | --- |
| **What** | 96 installed packages were checked for compatibility and audited against advisories; the declared lower bounds were read against the imports. |
| **Repro** | `uv pip check --python .venv/Scripts/python.exe` → `All installed packages are compatible`; `python tools/ci.py deps` |
| **Why it matters** | An air-gapped install cannot resolve a conflict online. The wheel has to work on the machine it lands on, and a declared bound that disagrees with the tree is discovered at install time on the customer's premises. |
| **Where** | `pyproject.toml`, `tools/ci.py::step_deps` |
| **Verdict** | **two findings, one fixed and one recorded.** |

### A10-1 — The `[ocr]` extra pinned a Pillow release with eight decoder CVEs

| | |
| --- | --- |
| **What** | The `deps` gate was **red**: `pillow 12.3.0` affected by **8** advisories with a fix available at 13.0.0, reached by `[ocr]`'s `Pillow>=10.0`. |
| **Repro** | `python tools/ci.py deps` on the pre-fix tree → `[deps] FAIL: pillow 12.3.0 is affected by CVE-2026-112395/112397/112400/112404/112896/112897/112899/112895`. |
| **Why it matters** | This is not a transitive package nothing calls. `mesh_silos/extractors/ocr.py:166` imports `PIL.Image`, and the route that reaches it is `POST /api/intake/document` — **which decodes images a user uploads**. A decoder CVE there is on the reachable attack surface of a tool whose entire selling point is that it processes hostile enterprise data safely. The gate's own message offers the alternative (an allowlist entry with a reason it cannot reach us); taking it would have been a false statement about reachability. |
| **Where** | `pyproject.toml` (`[project.optional-dependencies].ocr`), `mesh_silos/extractors/ocr.py::extract` |
| **Verdict** | **FIXED** — the bound is now `Pillow>=13.0.0`, with the reason written beside it. `ci.py deps` → `PASS: every finding is either absent or explicitly accepted with a reason`. |

### A10-2 — `certifi` was stale in the environment, not in the declaration

`PYSEC-2026-4320` affected `certifi 2026.7.22` (`fix: 2026.10.19`). It is
transitive (via `httpx`), so there is no bound in `pyproject.toml` to raise: a
fresh install resolves the current release and does not have the problem. The
finding is about the **checkout's venv**, which is exactly what this gate reads.
Upgraded. Recorded because the distinction matters: a red dependency gate can mean
"the tree ships a vulnerable pin" (A10-1, fixed in `pyproject.toml`) or "this
venv is old" (A10-2, fixed with one `uv pip install`), and only the first is a
defect in the deliverable. Conflating them is how an allowlist entry gets written
for a problem that does not exist in the artefact.

### A10-3 — Lower bounds only, and why that is the right trade here

Every core dependency is a **lower bound only** (`pyarrow>=25.0.1`,
`cryptography>=50.0.1`, `fastapi>=0.141.1`, …), each annotated with the version it
was tested against. A breaking major release would install unprompted. For an
air-gapped compliance product that is the correct trade — a tight upper bound makes
a security patch uninstallable on a machine with no operator able to resolve it —
but it belongs in the record rather than in nobody's head. **OPEN, P3.**

---

## The five findings that surprised me most

The plan asked for this section and BACK-B4 did not write it. Severity, and the
reproduction, per finding. There are five; the ranking is by *surprise*, not by
severity, and that distinction is the point — the worst defect (A5-1) is fourth,
because a custody control that says `verified` about a blank file is the kind of
thing an adversarial audit expects to find.

**1. The strongest result was a positive one.** `[A1-3]` · **no severity — it holds.**
Two `verify` runs under different hash seeds: 25 common files, 19 byte-identical,
6 different — and the 6 are *exactly* the artefacts the manifest declares unhashed.
I expected to find the reproducibility claim quietly false, because that claim is
the one a reader is most entitled to doubt and the one least likely to be
re-measured. It survives contact with its own documentation.
`python tools/_audit_silent_failures.py`-adjacent probe; §A1-3.

**2. The README was the dishonest half and the module was the honest one.** `[A1-1]` · **P2.**
The front page said the air gap "refuses outbound connections and DNS resolution".
`socket.gethostbyname` goes straight through. But `UNGUARDED_ENTRY_POINTS` in
`mesh_silos/security/air_gap.py` **names all four unpatched resolvers**, and
`status()` and `probe()` publish them. In every other finding in this report the
code was the thing that lied to the document. Here the document lied about the
code, which inverts the fix: nothing in `mesh_silos/` changed.
`python tools/_audit_air_gap_probe.py`.

**3. A route published a number whose inputs it discarded.** `[A8-4]` · **P1.**
`/api/compliance` computed seven booleans, summed them, and published only the
sum — plus a `sbom_present` here and a `chain_of_custody_present` there, so it
*looked* auditable. Delete `out/` and every score moves (0.85 → 0.57) while the
key set stays byte-identical. What makes this the most useful finding is that
BACK-B2 had already fixed the identical defect on `/api/artifacts` and did not
look at the route next door.
`python tools/_audit_route_failures.py`.

**4. Deleting the evidence was cheaper than forging it.** `[A5-1]` · **P1, the worst.**
A chain truncated mid-entry is caught. A chain **emptied to one byte** answered
`(True, 0)` — every signed decision gone, and the ENS integrity control reporting
success. v0.8.36 fixed the expensive attack (re-sign everything with your own key,
which the missing anchor allowed); this is the cheap one, and it survived that fix
because both live in the same loop.
`python -m pytest tests/unit/test_signed_audit_chain.py -k CannotBeRead`.

**5. The CSRF control does not apply where CSRF comes from.** `[A4-3]` · **P2.**
`if method not in SAFE_METHODS and origin_str and origin_ok:` — a disallowed
`Origin` does not *fail* the check, it **skips** it. Measured: `DISALLOWED Origin,
no token → 201`. It is P2 only because the credential is a bearer token a
cross-origin page cannot read, which the test also measures (`401` without one).
`python -m pytest tests/integration/test_csrf.py -q`.

---

## What I did not look at — the surfaces table

This is the section that decides whether the report is a summary or a guarantee.
BACK-B4's version was a bullet list, and a bullet list cannot be checked against a
plan. This one is a row per surface, with the plan's own scope as the yardstick.

| # | Surface | What the plan asked for | Covered | What is missing |
| --- | --- | --- | --- | --- |
| A1 | Claims the product makes | the 30 most consequential, verified one by one | **partial** — 6 findings + **22 verified** out of an estimated 125 absolute-claim lines | ~80 lines named as a population, not individually. §A1-7 lists four named non-verifications with reasons. |
| A2 | Silent failures | every handler, classified | **partial** — 216 handlers classified by AST; **11** judged by hand | **66 unjudged.** The tool makes each argument cheap; none of the 66 has been argued yet. |
| A3 | Assertions that cannot fail | the whole suite | **measured, not fixed** — 27 bare `assertIsNotNone`; 0 non-strict `xfail`; 0 unreasoned `skip` | the 27 stay. DECLARED: rewriting them without understanding each subject produces 27 assertions that pass for the wrong reason. |
| A4 | Security controls | 8 controls, each with an experiment | **complete — 8 of 8** | nothing. A4-1 path containment, A4-2 air gap, A4-3 CSRF, A4-4 rate limits, A4-5 auth fail-closed, A4-6 message leaks, A4-7 secrets, A4-8 CSP. Plus the dangerous-code sweep (A4-9), 0 rows without a verdict. |
| A5 | Chain and artefact integrity | tampering, truncation, missing file, directory | **complete for the chain; partial for artefacts** | A5-4 (`verify()` raises for a missing file and for a directory) is **OPEN, P3** with the reason. Artefact *content* integrity is only covered by the manifest hashes, not by an independent re-read. |
| A6 | Concurrency | every lock, under load | **partial** — `/review` and `/intake/save` driven with 8 and 4 threads; 5 locks enumerated | the job queue's interaction with a concurrent weave was not driven. Two P3 notes recorded (verify-cache key; `audit_entries` eviction window). |
| A7 | Ceilings | all four budget axes measured | **complete — 4 of 4 PASS**, re-measured 2026-10-21 (A7-4: 196.2 and 197.4 ms per 1k rows, ceiling 400) | nothing, **on a quiet machine**. The same axis read 703–763 ms an hour earlier under load (§A7-3), so the surface carries a load caveat rather than a clean bill: identical code path, different box. |
| A8 | Route contract surface | one row per route + the empty-vs-unreadable question | **complete — 19 read routes and 9 write refusals provoked**; `controls` added to `/api/compliance` | nothing. `GET /api/pairs` was the last route without a shape pin and it is **closed in RELEASE-2** (`tests/integration/test_pairs_contract.py`) |
| A9 | Structural debt | `app.py` responsibilities, dead code, TODOs | **measured** — 3 384 lines; **0** real TODO/FIXME markers, all 11 grep hits named | the split is **OPEN, P3** with the remedy named. Not attempted: it would be a large move in the same commits as three defect fixes. |
| A10 | Dependencies | advisory audit + version bounds | **complete** — `deps` gate red then green; 96 packages compatible | **upper bounds absent** (`OPEN, P3`). Five `[cloud]` extras not installable here, so not audited. |

**Surfaces outside the ten, and their status** — named for the same reason:

| Area | Status |
| --- | --- |
| `frontend/**` | **not looked at.** §0. Read only where it consumes a backend payload or breaks a backend gate. |
| `mesh_silos/slm/train/**` | **not run.** Needs torch + a GPU; not exercised by CI here. Its exception handlers *are* classified (A2). |
| `mesh_silos/connectors/cloud.py`, the five `[cloud]` extras | **not run.** No credentials. |
| the `.spec` / PyInstaller build | **not run.** `build_standalone` is out of scope (§6). |
| the Docker image | **not built.** No daemon on this machine; `ci.py dockerfile` proves the file is consistent with the tree, not that it builds. |
| `docs/PERFORMANCE.md`'s tables | **not re-measured.** They belong to the `budget` gate; this report records the gate's verdict only. |
| `tools/_audit_silent_failures.py`'s precision | **not validated.** String matching on the handler body; 11 of 77 hand-read. |
| the three live servers | **not reachable.** `EXIT=3` SKIP; recorded as B-02 with a named remedy. |

**Read this row before quoting the report.** A4 and A7 are complete, and A7 is
complete *only on a quiet machine* — §A7-4 records the four readings that make
that qualification load-bearing rather than cautious. A1, A2, A6 and A9 are
partial, and the size of the gap is written down in each row rather than
summarised. A report that says "10 surfaces audited" while four of them are
partial is doing to its reader exactly what A8-4's compliance score did to its
own: presenting a number that cannot be decomposed.

---

## This document is itself gated, and the gate counts it

`docs/BACKEND_AUDIT.md` is registered in `tools/_verify_doc_citations.py`'s
`LIVE_DOCS` and in `tools/_verify_doc_numbers.py`'s, which means every anchor this
report writes — a path with a line number, or a path with a double-colon symbol —
must resolve on the current tree, and every quantity with an unambiguous unit must
either match a declared source or be listed as `[UNSOURCED]`.

That is not decoration. Four citations in the first draft were wrong — a test in
the wrong directory, a lock that is an attribute of `JobQueue` rather than a module
name, and a module that does not exist — and the gate caught all four before a
reader did. Six of this document's quantities now have **executable sources**:
the collected test count, the handler count (recounted by the audit tool itself),
the coverage floor (read out of `tools/ci.py`), the declared artefact count, and
— added in RELEASE-1 — the gzipped `/map` and `/results` budgets, which
`_measure_ui_budget.py` reports for a fixed export and computes with `mtime=0`,
so the same export always produces the same number.

The `[UNSOURCED]` count moved from **60 to 66** across the two goals that grew
this document, and from 66 to **65** when RELEASE-1 attributed two of them. The
delta is accounted for rather than waved at: one silo count and one peak-heap
figure in the A7-2 budget table (both per-run measurements from
`_measure_weave_budget.py`, and giving them a source would mean running a
six-second weave inside a documentation gate), plus the route and control tables
added in BACK-B5, whose numbers are this band's own probe output. They are listed,
not failed. `--list` names them by file and line.

They are also **described rather than quoted here**, deliberately. The first draft
of this paragraph reproduced them, which added two more `[UNSOURCED]` entries while
explaining the existing ones — the same self-reference that made this document fail
`test_doc_citation_gate.py` earlier, when a phrase in its prose parsed as a
citation. A document inside a gate is inside the gate.
