# MESH_SILOS 0.8.68 — released

Released: 2026-10-21 · published 2026-10-22 · EUPL-1.2 ·
<https://github.com/PABLO-BOLADO/MESH_SILOS>

**One page, and the last one in this record.** If you are deciding whether to spend
an afternoon on this software, read this and then read
[`LOOSE_ENDS.md`](LOOSE_ENDS.md) — because the second document is longer, and that
is deliberate.

## Which commit, exactly

**Do not look for a hash in this file.** A document cannot contain the hash of the
commit that contains it: writing one down makes it stale the moment it is
committed, and correcting it makes it stale again. That failure has its own entry
in [`CLOSURE_BACK.md`](CLOSURE_BACK.md), seven times over.

Measure it instead:

```
git rev-list -n1 v0.8.68          # the commit the release tag points at
git describe --tags --exact-match # -> v0.8.68, in the tree you are holding
```

If `git describe` answers `v0.8.67-<n>-g<sha>` instead, you are on a tree that
predates the version, or the tag was not fetched: `git fetch --tags`.

## Three numbers

| what | value | how to check it |
| --- | --- | --- |
| the Python suite | **2403 tests collected**, 0 failed | `pytest tests --collect-only -q` |
| the heaviest screen | `/map` at **319.8 KB** gzipped, ceiling 500 | `python tools/_measure_ui_budget.py` |
| the whole gate list | **8 of 8 PASS** in one command | `python tools/ci.py all` |

The third is the one that matters, and it is also the one that took longest to
become true: the aggregate had never been run as a single command in this project's
history until it surfaced two defects in its first execution — a moved test pin and
three published CVEs in the PDF parser — both of which are closed, which is why it
is green now.

## What this release does not claim

Not repeated here, because a summary that restates another document is a second
copy that can disagree with the first:

* **What is knowingly not done**, with an owner and a closing criterion for
  everything, is [`LOOSE_ENDS.md`](LOOSE_ENDS.md).
* **What the audit did not look at** — the surfaces table — is
  [`BACKEND_AUDIT.md`](BACKEND_AUDIT.md), section *What I did not look at*.
* **What changed and why**, version by version, is
  [`RELEASE_NOTES_0.8.68.md`](../RELEASE_NOTES_0.8.68.md) for this version and
  [`CHANGELOG.md`](../CHANGELOG.md) for all of them.

The short version, so you know what you are buying: the three live database
servers are untested against a real server on the machine the measurements came
from; the `except` handlers are classified but not judged one by one; the backend
application module is not split; the connectors declare lower bounds rather than
upper ones; and the PyInstaller binaries under `dist/` are a local build, not part
of this release.

## How this project runs from now on

**There is no CI.** No hosted pipeline watches this repository, no bot comments on
a pull request, and nothing runs when you push. That is a property of the thing,
not an oversight: it is built to be verified on an air-gapped appliance, so the
verification has to be something you can run with no network.

```
python tools/ci.py all        # the eight steps, ~19 minutes
python tools/ci.py docs       # only the documentation gates, ~2 seconds
```

**Five documentation gates run by hand, and each one fails on its own:**

| gate | the question it answers | what it caught |
| --- | --- | --- |
| `_verify_doc_citations.py` | does every `file:line` anchor land on the line it quotes? | ~13 anchors in the runbook that had drifted |
| `_verify_doc_numbers.py` | is every quantity still true of this tree? | a test count, twice, and a note describing a version it no longer matched |
| `_verify_doc_index.py` | can a reader reach this document at all? | three audits committed and linked from nowhere |
| `_verify_doc_claims.py` | does a sentence about the remote still match `git`? | three documents asserting a push state that had moved |
| `_verify_publication.py` | do the four places the version lives agree? | a `CITATION.cff` two releases behind |

They exist because the same defect was met seven times in different clothes: **an
object that claims to describe another one, and quietly stopped doing so.** A
version string, a bundle, a tag, the scan set of a gate, a sentence about a remote,
a heading naming a goal, and a summary page. Each fix was the same shape — measure
the thing instead of restating it — and that is the only reason this page has no
hash in it.
