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
| **What** | `README.md` and `docs/USER_GUIDE.md` stated 2294 collected tests; the tree collects 2318. |
| **Repro** | `python -m pytest tests --collect-only -q` → `2318 tests collected`. |
| **Why it matters** | `tests/unit/test_readme_truth.py` exists precisely so a number in prose cannot drift. It fired — but only because this band ran the whole suite; the number had drifted when tests were added without the claim being updated. The number is small; the failure mode is not: the same drift applied to a coverage figure or a budget would be a claim nobody re-measured. |
| **Where** | `README.md:586`, `docs/USER_GUIDE.md:189`, `tests/unit/test_readme_truth.py::TestReadmeNumbers::test_stated_test_count_matches_reality` |
| **Verdict** | **FIXED.** Both documents now state 2318, measured after this band's 24 new tests landed. |

### A1-3 — The reproducibility claim holds, and the six exceptions are the declared ones

| | |
| --- | --- |
| **What** | The product claims a `verify` run is reproducible. Two runs under different `PYTHONHASHSEED` values were compared file by file. |
| **Repro** | Two `mesh_silos verify` runs into separate `--out` directories, `PYTHONHASHSEED=0` and `PYTHONHASHSEED=12345`, then compare every common file by SHA-256. |
| **Why it matters** | If the claim were false, an auditor diffing two runs would see noise and stop trusting the diffs that matter. |
| **Where** | the `NOT_HASHED` set in the artefact writer |
| **Verdict** | **CORRECT.** 25 common files, 19 byte-identical, 6 different — and the 6 are exactly the artefacts the manifest declares unhashed (`audit.jsonl`, `compliance/DPA.md`, `compliance/DPIA.md`, `compliance/annex_iv.json`, `compliance/annex_iv.md`, `compliance/ens_readiness.md`). The rule the manifest states is the rule the tree follows. This is the audit's strongest *positive* result: it was measured, not read. |

### A1-4 — The retired-name gate is red, in a file this band may not edit

| | |
| --- | --- |
| **What** | `tests/unit/test_no_retired_name.py` fails. The only offender is `frontend/scripts/i18n-scan.mjs:70`, which spells the retired uppercase product name in its i18n exception set. |
| **Repro** | `python -m pytest tests/unit/test_no_retired_name.py -q` → the assertion lists exactly that path and no other. |
| **Why it matters** | The gate is not advisory: it is the reason the rename stayed complete. While it is red, every contributor sees a red suite and learns to ignore it, which is how a real offender later hides. |
| **Where** | `tests/unit/test_no_retired_name.py::TestNoRetiredName::test_no_tracked_file_names_the_retired_project` |
| **Verdict** | **OPEN — not this band's to fix.** §0 forbids editing `frontend/**`. The fix is one string in that file. Recorded in `docs/CLOSURE_BACK.md` as a blocker against the front band, with the exact path. |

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
| **Verdict** | **PASS on all four axes — and the first measurement of the rows axis was wrong, in a way worth recording.** |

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

### A7-2 — Three of the four axes, measured

| axis | measured | ceiling | verdict |
| --- | --- | --- | --- |
| `--rows 10000` (4 silos, 40 000 rows, 307 pairs) | 133.4 / 142.6 / 162.0 ms per 1k rows | 400 | **PASS** |
| peak heap, same run | 303 KB per 1k rows | 4000 | **PASS** |
| `--tables 300` (600 tables, 4 800 columns) | register 393 ms/1k tables; weave 273 ms/1k columns | 1500 / 1500 | **PASS** |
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

## What I did not look at

Named so the report's silence is not mistaken for a clean bill:

- **`frontend/**`.** Out of scope by §0. Read only where it consumes a backend
  payload (`lib/api.ts`, `app/results/page.tsx`) and where it breaks a backend
  gate (A1-4).
- **`mesh_silos/slm/train/**` beyond its exception handlers.** The training path
  needs torch and a GPU; it is not exercised by CI in this configuration, so any
  claim about it would be `[UNSOURCED]`.
- **`mesh_silos/connectors/cloud.py` and the five `[cloud]` extras.** No
  credentials, so no runs.
- **The `.spec` / PyInstaller build.** Building the standalone executable is a
  separate gate and was not run in this goal.
- **Performance.** `docs/PERFORMANCE.md`'s numbers belong to the `budget` step,
  not to an audit; this report only records the gate's verdict.
- **`tools/_audit_silent_failures.py`'s own precision.** The 77 `silent` plus
  `empty-return` handlers were counted by string matching on the handler body.
  Eleven were hand-read (A2). The other 66 are classified, not judged.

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
reader did. Three of this document's quantities are now **attributed** and checked
against an executable source: the collected test count, the handler count (recounted
by the audit tool itself) and the coverage floor (read out of `tools/ci.py`).

The `[UNSOURCED]` count moved by **+2** when this document joined the scanned set,
and that is exactly right: two of the numbers below carry an unambiguous unit and
have no declared source — the silo count and the peak-heap figure in the A7-2 budget
table. Both are this goal's own measurements from `_measure_weave_budget.py`, and
giving them a source would mean running a six-second weave inside a documentation
gate. They are listed, not failed. `--list` names them by file and line.

They are also **described rather than quoted here**, deliberately. The first draft
of this paragraph reproduced them, which added two more `[UNSOURCED]` entries while
explaining the existing ones — the same self-reference that made this document fail
`test_doc_citation_gate.py` earlier, when a phrase in its prose parsed as a
citation. A document inside a gate is inside the gate.
