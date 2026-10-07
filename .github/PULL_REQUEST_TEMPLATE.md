# Pull request

Keep this short. The repository's rules are in `CONTRIBUTING.md` —
read the section "What we do not accept" before proposing a change.

## What this changes

<!-- One or two sentences. What behaviour is different after this? -->

## Why

<!-- The problem, not the solution. Link the issue if there is one. -->

## How it was verified

Tick what you actually ran, and paste the relevant output.

- [ ] `pytest` — all green
- [ ] `ruff check .`
- [ ] `python tools/_verify_wheel_install.py`
- [ ] `python tools/_verify_readme.py`
- [ ] `python tools/_verify_audit_chain.py`
- [ ] `python tools/_verify_csp.py` (only if `frontend/` changed)
- [ ] `cd frontend && npm run build` (only if `frontend/` changed)

## For changes to matching or promotion

These are the sensitive paths. Say explicitly:

- [ ] A new test fails when this change is reverted (mutation-checked).
- [ ] Golden-set precision/recall re-measured, with the numbers before
      and after — `tools/golden_bench.py`.
- [ ] No new strong evidence type that no worker emits.
      `tests/unit/test_evidence_types_reachable.py` enforces this.

## For changes to security, auth or compliance

State which control is affected and what an auditor would see:

- [ ] The control can fail. If a change makes a control unfailable,
      that is a bug — say so.
- [ ] The regression test exercises the real code path, not a mock of it.

## Notes for the reviewer

<!-- Anything surprising, anything you were unsure about, anything that
     needs a decision you could not make yourself. -->