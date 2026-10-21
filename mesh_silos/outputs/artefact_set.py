"""One definition of the artefact set, so every entry point writes the same one.

## Why this module exists

``mesh_silos verify`` wrote sixteen things. ``mesh_silos export`` — the command
the README tells an operator to run on *their own* data — wrote ten of them.
``cmd_export``'s own docstring claimed the opposite ("Both paths now render the
same set from the same source"), and nothing tested it, so the claim survived
from v0.7.1 to v0.8.66 while a user of the documented workflow got no DPIA, no
DPA, no EU AI Act Annex IV, no ENS readiness and no checksum manifest.

The three missing artefacts were the *compliance* ones, which for this product
is the headline output. `verify` produced them, and `verify` ignores the
operator's data entirely: it builds the bundled synthetic bank and weaves that.
So the only way to obtain a DPIA was to run it against a fixture, and there was
no command that produced one about the silos the operator actually registered.

The fix is not "add three calls to `cmd_export`". It is to give the artefact set
one definition that every entry point uses, which is this module, plus the test
that pins each entry point against :data:`PRODUCED_BY_EVERY_PATH`. Adding calls
would have fixed the instance and left the class of defect.

## What is in here, and what is deliberately not

:func:`write_compliance_documents` and :func:`write_checksum_manifest` — the two
things that were missing everywhere except `verify`.

`audit.jsonl` is **not** here. The signed, hash-chained decision trail is
written where the decisions are made, by the command holding the in-memory
graph, because it is append-only: re-emitting it from a derived artefact would
either duplicate signed entries or rewrite a chain of custody, and both are
worse than its absence. See :data:`VERIFY_ONLY`.

And :data:`NOT_HASHED` is the other half of that picture: the manifest covers
what is byte-reproducible, and the two artefacts that embed a generation
timestamp are excluded on purpose. Before v0.8.66 that rule lived only in a
test, so a writer could not see it — which is how `cmd_export` came to hash the
compliance bundle and produce a manifest that changed on every run.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Sequence

from ..compliance.identity import DocumentIdentity, named_project

__all__ = [
    "GROUP_EXPLANATION_NAME",
    "NOT_HASHED",
    "NOT_IN_MANIFEST",
    "PRODUCED_BY_EVERY_PATH",
    "VERIFY_ONLY",
    "ChecksumManifest",
    "DocumentIdentity",
    "write_checksum_manifest",
    "write_compliance_documents",
]

#: Directory, relative to an out-dir, that the compliance documents go in.
COMPLIANCE_DIRNAME = "compliance"

#: Filename of the chain-of-custody manifest (MASTER_PROMPT §2.10).
MANIFEST_NAME = "artefacts.sha256"

#: Filename of the signed decision trail, written by `verify`.
AUDIT_LOG_NAME = "audit.jsonl"

#: The file a produced directory may carry to explain itself, and which is
#: **not an artefact of that group**.
#:
#: `translation_tables/` is created by every run and populated by none: the CSV
#: writer needs a `fetch_values` provider, and no shipped entry point passes one
#: (BACK-B3 §3 measured it — the two `cli.py` call sites pass nothing, and the
#: only callers with a provider are tests). Rather than leave an empty directory
#: with no explanation in it, the writer puts this file there.
#:
#: The distinction matters to more than cosmetics. `GET /api/artifacts` reports a
#: group as produced when it **holds an artefact**, so that a project with no
#: enum-shaped columns is distinguishable from one nobody looked at. If an
#: explanation counted, the folder would report as delivered on exactly the runs
#: that have nothing to deliver — the field would be decoration in the case it
#: exists for. One constant, read by the writer that creates it and by the route
#: that counts it, so the two cannot disagree.
GROUP_EXPLANATION_NAME = "README.txt"

#: The artefacts **every** entry point that writes a set must produce. A test
#: asserts this against `export` and `verify`, which is what stops the two
#: drifting apart again the way they did between v0.7.1 and v0.8.66.
#:
#: Named as filenames where the artefact is one file, and as a directory (with a
#: trailing slash) where the writer produces several.
PRODUCED_BY_EVERY_PATH: tuple[str, ...] = (
    "id_crosswalk.csv",
    "id_crosswalk.parquet",
    "golden_records.csv",
    "validation_rules.yaml",
    "fk_candidates.csv",
    "temporal_windows.csv",
    "translation_tables/",
    "executive_summary.html",
    "compliance_readiness.html",
    "map.html",
    f"{COMPLIANCE_DIRNAME}/",
    MANIFEST_NAME,
)

#: Artefacts that only a command holding the in-memory graph can produce, with
#: the reason each one cannot be reconstructed from `weave.json`.
#:
#: This is the part of the picture a "both paths are identical" claim gets
#: wrong, so it is stated as data rather than left to prose.
VERIFY_ONLY: tuple[tuple[str, str], ...] = (
    (
        AUDIT_LOG_NAME,
        "The signed, hash-chained decision trail is append-only. It is written "
        "where the decisions are made, by the command that holds the graph and "
        "the signing key. Re-emitting it from a derived artefact would either "
        "duplicate signed entries or rewrite a chain of custody. It appears here "
        "*and* in NOT_HASHED, and the two are different statements: `export` does "
        "not write it at all, and `verify` writes it but cannot hash it.",
    ),
    (
        "weave.json",
        "Produced by `weave`, which owns the run. `export` reads it as its input.",
    ),
    (
        "declared_keys.csv",
        "Written from the live catalogue, while the connections are open, "
        "because a primary or foreign key is a property of the source and cannot "
        "be recovered from the pairs. `weave` leaves `declared_keys.json` beside "
        "the run for `export` to read back, so `export` emits this whenever the "
        "sidecar exists — the absence is conditional on how the run was made, "
        "not on which command is writing.",
    ),
    (
        "fixtures/",
        "The synthetic bank `verify` builds for itself. It is the one command "
        "whose input is a bundled fixture rather than the operator's silos, "
        "which is exactly why it must not be the only one producing the "
        "compliance documents.",
    ),
)

#: Artefacts that are **deliberately** not byte-reproducible, and therefore
#: never hashed into the manifest, with the reason.
#:
#: v0.8.66. This fact lived only in `tests/unit/test_reproducibility.py`
#: (``_TIMESTAMPED_ARTEFACTS``) — the contract was real and enforced, but it was
#: invisible to anyone writing a writer. `cmd_export` had to re-derive the
#: manifest from scratch, guessed wrong, and hashed the compliance documents;
#: the manifest then changed on every run, which is the one thing a chain of
#: custody may not do. A rule that only a test knows is a rule that gets broken
#: by the next person to write code instead of tests.
#:
#: Hashing these is not mildly wrong, it is self-defeating: a manifest whose
#: purpose is to prove the set is unchanged, and which changes every time,
#: certifies nothing.
NOT_HASHED: tuple[tuple[str, str], ...] = (
    (
        AUDIT_LOG_NAME,
        "Every entry carries ``datetime.now(timezone.utc)``, so its payload "
        "digest, its ``prev`` chain and its Ed25519 signature are run-unique. "
        "That is what makes it a signed log rather than a transcript.",
    ),
    (
        f"{COMPLIANCE_DIRNAME}/",
        "Each document stamps its generation time, and the DPIA hashes its own "
        "contents, so the whole bundle moves with the clock. Its *content* is "
        "deterministic — with the timestamps masked, two runs are byte "
        "identical, which `tests/unit/test_reproducibility.py` asserts.",
    ),
)

#: Prefix a manifest entry may never have, and the name it may never be: the
#: machine-checkable form of :data:`NOT_HASHED`. A test asserts every manifest
#: the commands write against this, so the rule cannot be forgotten in a writer
#: the way it was in `cmd_export`.
NOT_IN_MANIFEST: tuple[str, ...] = (f"{COMPLIANCE_DIRNAME}/", AUDIT_LOG_NAME, MANIFEST_NAME)


class ChecksumManifest:
    """The result of hashing a set of artefacts.

    Returned rather than printed so a caller can assert on it. `verify` used to
    print a count that had drifted from the number of files it actually hashed
    (it said 4 while hashing 10), which is exactly the kind of number a CI log
    reader trusts and should not.
    """

    __slots__ = ("path", "hashed")

    def __init__(self, path: Path, hashed: tuple[str, ...]) -> None:
        self.path = path
        self.hashed = hashed

    def __len__(self) -> int:
        return len(self.hashed)


def write_compliance_documents(
    out_dir: Path,
    *,
    pairs: Sequence[Any],
    identity: DocumentIdentity,
) -> list[Path]:
    """Write the DPIA / DPA / EU AI Act Annex IV / ENS readiness bundle.

    ### Pass the **full** pair list, not the promoted subset

    Both callers used to pass `promoted`, which silently made three numbers in
    the DPIA structural zeros: ``EXCLUDED``, ``REDUCED`` and therefore
    ``Pairs assessed``. The generators derive them by counting promotions in the
    list they are handed (``generators.py`` lines 548-551, 829-833), and an
    EXCLUDED (payroll) or REDUCED (Art. 9) pair is by definition *not* promoted,
    so it can never appear in `promoted`. A DPIA therefore reported
    ``EXCLUDED=0`` and "0 pair(s) excluded this run" while a payroll column had
    been detected and withheld — in the register whose premise is that every
    number it prints is measured. Proven by
    ``tests/unit/test_artefact_set.py::TestCountsAreNotStructural``.

    Passing the full list is also **safe**, and that was checked rather than
    assumed: the generators read exactly two things off the pairs — promotion
    counts and the set of ``ref.silo`` names. They never render a column name
    (no ``.column`` attribute access appears anywhere in
    ``mesh_silos/compliance/generators.py``), so the P0 Art. 9 rule is not
    weakened: a REDUCED pair's *column headers* are the sensitive signal, and no
    header is emitted. A silo that only appears among the excluded pairs belongs
    in "Silos in scope" regardless.

    Imports the generators lazily: they pull in the control register and the
    readiness tables, and a command that never writes documents should not pay
    for them at import time.
    """
    from ..compliance.generators import write_compliance_bundle

    compliance_dir = Path(out_dir) / COMPLIANCE_DIRNAME
    return write_compliance_bundle(
        named_project(identity),
        list(pairs),
        compliance_dir,
        **identity.generator_kwargs(),
    )


def write_checksum_manifest(
    out_dir: Path,
    artefacts: Sequence[Path],
    *,
    extra: Sequence[Path] = (),
) -> ChecksumManifest:
    """Hash ``artefacts`` into ``artefacts.sha256`` (MASTER_PROMPT §2.10).

    Names are **relative to ``out_dir``**, not bare filenames: a nested artefact
    such as ``compliance/DPIA.md`` has to be recorded as ``compliance/DPIA.md``
    or a reader resolving the entry against the output directory gets
    ``FileNotFoundError``, and two artefacts in different directories could
    collide on one name.

    Absolute paths are refused rather than relativised: the manifest travels
    with the output directory, and an absolute path in it records the machine
    that built the set instead of the set.

    Sorted by name so two runs over the same artefacts produce the same file —
    which is the whole point, and the reason :data:`NOT_HASHED` exists.

    A missing artefact raises rather than being skipped. A manifest that
    silently omits what it could not read is a manifest whose completeness
    nobody can check — and completeness is the only thing it is for.
    """
    out_dir = Path(out_dir).resolve()
    files = sorted({Path(p) for p in (*artefacts, *extra)}, key=lambda p: p.name)
    lines: list[str] = []
    names: list[str] = []
    for path in files:
        if not path.exists():
            raise FileNotFoundError(
                f"cannot build {MANIFEST_NAME}: {path} does not exist. A manifest "
                f"that omits what it could not read cannot be checked for "
                f"completeness, which is the only thing it is for."
            )
        resolved = path.resolve()
        try:
            name = resolved.relative_to(out_dir).as_posix()
        except ValueError as exc:
            raise ValueError(
                f"{resolved} is outside {out_dir}, so it cannot be named in "
                f"{MANIFEST_NAME}. The manifest travels with the output "
                f"directory; an absolute path in it would record the machine "
                f"that built the set rather than the set."
            ) from exc
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {name}")
        names.append(name)
    manifest = out_dir / MANIFEST_NAME
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ChecksumManifest(manifest, tuple(names))
