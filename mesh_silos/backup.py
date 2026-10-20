"""Backup and restore for the state that cannot be regenerated (K3).

**The asymmetry this closes.** ``mesh_silos uninstall`` removes three
directories and says exactly what they are. Nothing could put them back. Of
everything this product writes, exactly one artefact cannot be reproduced by
any command, at any price: the **signed audit chain**. A crosswalk can be
re-woven, a profile cache re-filled, a DPIA re-generated — but a chain of
custody is either the log you wrote or it is nothing. An operator who tidies
up after an evaluation, migrates the appliance to a new host, or loses a disk
loses that today, and no gate in this repository noticed, because a *missing
backup* is not a failing test.

**Policy is a decision, not a copy.** :func:`plan` classifies every file it
finds, in both directions, and **every row carries a reason**: either why the
file cannot be regenerated, or the command that regenerates it. There is no
glob and no deny-list of things that look like junk, because the two failure
modes are not symmetric:

* dropping a file nobody thought about is silent, permanent data loss;
* carrying a derived file nobody thought about costs bytes.

So an unrecognised file under a walked directory is **carried, and named as
unclassified** — see :data:`UNCLASSIFIED`. Exclusions are the explicit ones,
and each names the command that rebuilds what it drops, so "we do not carry
this" is a claim a reader can check.

**What this will not do.**

* **No network, ever.** The archive is a local copy; nothing here opens a
  socket. This backs up an air-gapped appliance, so it has to work on the
  appliance.
* **Never write inside its own subject.** ``backup`` refuses a destination
  inside the project it is archiving: the copy would carry a copy of itself,
  and it would put the credentials it exists to protect back into the tree
  they came from.
* **Never carry the at-rest key** (D-K3-01). An archive holding both the
  ciphertext and its key is not encrypted; it is obfuscated. See
  :func:`key_mismatch`.
* **Never silently destructive on restore.** ``--yes`` is not enough once a
  destination file exists; that needs ``--overwrite`` as well, because "put
  the archive back" and "clobber what is there now" are two different
  instructions and the second one is the one that loses work. And a chain of
  custody is never replaced at all, not even then: see
  :data:`APPEND_ONLY_RELS`.

**The archived chain is the chain as of the copy.** ``backup.created`` is
appended to the live chain *after* ``out/audit.jsonl`` has been copied,
because the payload of that entry is the manifest digest and the manifest
cannot name its own digest. The archive therefore holds the chain up to the
moment of the copy, and the backup's own entry is the next line on the live
chain. That is a well-defined statement, so it is stated rather than left for
a reader to discover.

**Verify, then write.** Every entry's SHA-256 is checked *before* the first
byte is written, never as it goes. A restore that fails halfway leaves a
project that is neither the old one nor the new one, and nothing in the
product could then say which of its files came from where. An archive is also
a file that may have arrived on a USB stick from somewhere else, so its entry
paths are **untrusted input**: see :func:`_path_problem`.

Run::

    mesh_silos backup  /media/usb/silos-2026-10-16
    mesh_silos backup  --list                       # what would travel, and why
    mesh_silos restore /media/usb/silos-2026-10-16 --into . --yes
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

__all__ = [
    "CACHE_REL",
    "FORMAT_VERSION",
    "MANIFEST_NAME",
    "NOT_WALKED",
    "STATE_DIR",
    "BackupError",
    "Carried",
    "Left",
    "Manifest",
    "apply",
    "create",
    "key_mismatch",
    "plan",
    "read_manifest",
    "verify_archive",
]

#: Bumped when the on-disk layout changes in a way an older reader would
#: misread. A reader refuses an unknown version rather than guessing at a
#: layout it does not know; see :func:`read_manifest`.
FORMAT_VERSION = 1

#: The manifest, at the archive root. Its presence is what makes a directory
#: an archive, and a second one in the same directory is refused.
MANIFEST_NAME = "MANIFEST.json"

#: Where the payload lives inside the archive. One level down, so the archive
#: root holds the manifest and exactly one thing to walk.
STATE_DIR = "state"

#: Root-level paths the walk even looks at.
#:
#: Everything else in the project root is not inspected. A backup that walks a
#: tree it does not understand is how a backup comes to copy the operator's
#: tens of gigabytes of source data without being asked, and ``data/`` is the
#: operator's source of truth, read in place by the connectors — the same
#: reason ``mesh_silos uninstall`` refuses to touch it. Each exclusion is
#: listed with its reason in :data:`NOT_WALKED`.
WALKED_ROOT: tuple[str, ...] = ("mesh_silos.json", ".silos", "out")

#: Files directly inside ``out/`` that cannot be regenerated, each with why.
OUT_KEEP: dict[str, str] = {
    "weave.json": "the last crosswalk; re-weaving re-reads every source",
    "cache.sqlite": "the profile cache; re-profiling re-reads every source",
    "audit.jsonl": "the signed chain of custody — no command can re-create it",
    "pair_directions.json": "the operator's pair-direction decisions",
}

#: ``out/`` subdirectories that are derived, each naming the command that
#: rebuilds what it drops.
OUT_SKIP_DIRS: dict[str, str] = {
    "compliance": "regenerated by `mesh_silos export` from weave.json",
    "exports": "regenerated by `mesh_silos export` from weave.json",
    "fixtures": "synthetic; `mesh_silos fixtures` rebuilds it",
}

#: Files directly inside ``out/`` that are derived, each naming the command
#: that rebuilds it.
OUT_SKIP_FILES: dict[str, str] = {
    "map.html": "regenerated by `mesh_silos map` from weave.json",
}

#: Filenames never carried, wherever the walk meets them. The first entry is
#: the security decision of this module, not a size optimisation: carrying the
#: key next to the ciphertext would make the encryption decorative.
NEVER_CARRIED: dict[str, str] = {
    "at-rest.key": (
        "the at-rest key is deliberately NOT carried (D-K3-01): an archive that "
        "holds both the ciphertext and its key is not encrypted, so the archive "
        "records the key's fingerprint instead — see mesh_silos/backup.py"
    ),
}

#: What is inside ``.silos/``, each with why it travels. A name that is not
#: here and not in :data:`NEVER_CARRIED` is **still carried**, and named as
#: unclassified: a credential this module has not heard of is exactly the kind
#: of thing a backup must not drop.
#:
#: Named ``SECRETS_DIR_REASONS`` and not after the directory itself: the
#: directory's name begins with the retired product name, and
#: ``tests/unit/test_no_retired_name.py`` (correctly) reads that prefix as the
#: shape of an env var or an error code. A constant is not an env var, but the
#: gate cannot tell, and renaming the constant is the right answer — the gate is
#: right about the tree and this name describes what the directory holds.
SECRETS_DIR_REASONS: dict[str, str] = {
    "api-audit.jsonl": "the API's signed chain of custody — cannot be regenerated",
    "auth.sqlite": "users, Argon2 password hashes and tokens — not reproducible",
    "bootstrap-credentials.txt": "the first admin's credential, written once and printed nowhere",
}

#: Why the root-level entries outside :data:`WALKED_ROOT` are not inspected.
#: Printed by ``mesh_silos backup --list`` so the boundary is visible rather
#: than implied by silence.
NOT_WALKED: dict[str, str] = {
    "data": "your source data: read in place by the connectors, not ours to copy",
    "models": "~1 GB of weights, re-downloadable with `mesh_silos model download`",
    ".git": "version control, not appliance state",
    ".venv": "the virtual environment",
    "node_modules": "front-end dependencies",
    "build": "build output",
    "dist": "build output",
}

#: The reason a file under a walked directory gets when this module has no
#: opinion about it. Carrying it is the deliberate choice: the alternative is
#: losing a file because nobody wrote a rule for it.
UNCLASSIFIED = (
    "not in this module's table of regenerable artefacts: carried rather than "
    "dropped, because a backup that loses the file nobody thought about is the "
    "failure that matters"
)

#: The profile cache, named once: it is the one entry whose restorability
#: depends on a key this module refuses to carry.
CACHE_REL = "out/cache.sqlite"

#: Chains of custody, by path. A restore must never **replace** one of these
#: on a host that already has its own, and the reason is not tidiness:
#: ``SignedAuditLog`` documents at length that the log is append-only on
#: purpose, because "truncating it would delete signed decisions from the
#: record", and it is the one artefact here that no command can regenerate.
#: Two chains cannot be merged, so an archive's copy is written only when the
#: target has none; otherwise it is left in place, and the restore is recorded
#: in the chain that is already there.
APPEND_ONLY_RELS: tuple[str, ...] = ("out/audit.jsonl", ".silos/api-audit.jsonl")

#: Why an append-only entry that already exists is kept rather than written.
APPEND_ONLY_REASON = (
    "kept, not replaced: this is a chain of custody, append-only by design, and "
    "replacing it would delete signed decisions from the record. Two chains cannot "
    "be merged, so this restore is recorded in the chain already here; the archive's "
    "copy stays under the archive's state/ directory for inspection."
)


class BackupError(RuntimeError):
    """A backup or a restore that must not proceed as asked."""


@dataclass(frozen=True)
class Carried:
    """One file that travels, and why it has to.

    No size or digest here on purpose: ``plan`` is also what ``--list``
    prints, and hashing a gigabyte of cache to answer "what would you copy?"
    would make the question expensive enough that nobody asks it. The digest
    is computed while the file is being copied, in one pass.
    """

    rel: str
    source: Path
    reason: str


@dataclass(frozen=True)
class Left:
    """One file that does not travel, and why. The reason is never optional."""

    rel: str
    reason: str


@dataclass(frozen=True)
class Manifest:
    """What an archive holds, and what it deliberately does not.

    ``not_carried`` is in the manifest rather than only in this module's
    source because it is the half a reviewer needs: an archive that lists what
    it holds, and not what it excluded, cannot be checked for the omission
    that matters.
    """

    format: int
    created: str
    tool: str
    project: str
    entries: tuple[dict, ...] = field(default_factory=tuple)
    not_carried: tuple[dict, ...] = field(default_factory=tuple)
    audit: dict = field(default_factory=dict)
    key_included: bool = False
    key_fingerprint: str | None = None
    total_bytes: int = 0

    def to_dict(self) -> dict:
        return {
            "format": self.format,
            "created": self.created,
            "tool": self.tool,
            "project": self.project,
            "entries": list(self.entries),
            "not_carried": list(self.not_carried),
            "audit": dict(self.audit),
            "key_included": self.key_included,
            "key_fingerprint": self.key_fingerprint,
            "total_bytes": self.total_bytes,
        }

    def digest(self) -> str:
        """A stable digest of the manifest, for the audit chain.

        Canonical JSON — sorted keys, no padding — so the digest depends on
        the contents and not on how ``json.dumps`` happened to be called.
        Nothing in the manifest refers to this digest, so there is no
        self-reference to exclude.
        """
        blob = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# What travels.
# ---------------------------------------------------------------------------


def _rel(root: Path, path: Path) -> str:
    """The archive-relative path, POSIX-style whatever the host separator is.

    POSIX-style in the manifest because the archive outlives the host it was
    written on: a Windows ``out\\weave.json`` restored on Linux has to land in
    ``out/weave.json``, and a manifest that recorded the host separator would
    make that a portability bug in the artefact rather than in a reader.
    """
    return path.relative_to(root).as_posix()


def plan(root: Path) -> tuple[list[Carried], list[Left]]:
    """Which files travel and which do not — both, each with a reason.

    Every file under a walked directory is classified; nothing is dropped in
    silence in either direction. See the module docstring for why an
    unrecognised file is carried rather than skipped.
    """
    root = root.resolve()
    carried: list[Carried] = []
    left: list[Left] = []

    registry = root / "mesh_silos.json"
    if registry.is_file():
        carried.append(Carried("mesh_silos.json", registry, "the registered silos: your input, not our output"))
    else:
        left.append(Left("mesh_silos.json", "absent: no silo has been registered yet"))

    _walk_silos(root, carried, left)
    _walk_out(root, carried, left)

    carried.sort(key=lambda c: c.rel)
    left.sort(key=lambda item: item.rel)
    return carried, left


def _walk_silos(root: Path, carried: list[Carried], left: list[Left]) -> None:
    """``.silos/`` — secrets, credentials and the API's chain of custody."""
    base = root / ".silos"
    if not base.is_dir():
        left.append(Left(".silos", "absent: no credential or API audit log has been written"))
        return
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = _rel(root, path)
        if "__pycache__" in path.parts:
            left.append(Left(rel, "bytecode cache"))
        elif path.name in NEVER_CARRIED:
            left.append(Left(rel, NEVER_CARRIED[path.name]))
        else:
            reason = SECRETS_DIR_REASONS.get(path.name, UNCLASSIFIED)
            carried.append(Carried(rel, path, reason))


def _walk_out(root: Path, carried: list[Carried], left: list[Left]) -> None:
    """``out/`` — the artefacts, classified file by file."""
    base = root / "out"
    if not base.is_dir():
        left.append(Left("out", "absent: nothing has been woven yet"))
        return
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = _rel(root, path)
        parts = path.relative_to(base).parts
        if "__pycache__" in parts:
            left.append(Left(rel, "bytecode cache"))
        elif path.name in NEVER_CARRIED:
            left.append(Left(rel, NEVER_CARRIED[path.name]))
        elif len(parts) > 1 and parts[0] in OUT_SKIP_DIRS:
            left.append(Left(rel, OUT_SKIP_DIRS[parts[0]]))
        elif len(parts) == 1 and path.name in OUT_SKIP_FILES:
            left.append(Left(rel, OUT_SKIP_FILES[path.name]))
        elif len(parts) == 1 and path.name in OUT_KEEP:
            carried.append(Carried(rel, path, OUT_KEEP[path.name]))
        else:
            carried.append(Carried(rel, path, UNCLASSIFIED))


# ---------------------------------------------------------------------------
# Writing an archive.
# ---------------------------------------------------------------------------


def _is_within(candidate: Path, roots: list[Path]) -> bool:
    """Is ``candidate`` inside one of ``roots``?

    A *local* copy of the predicate :func:`mesh_silos.backend.app._is_within`
    implements, and the duplication is deliberate. Importing ``backend.app``
    for one path comparison would pull FastAPI and the whole application graph
    into ``mesh_silos backup``, which has to run on a host where the server
    was never installed. Two layers with different dependency budgets may each
    own the predicate; what must not happen is either of them guessing.
    """
    resolved = candidate.resolve()
    for root in roots:
        resolved_root = root.resolve()
        if resolved == resolved_root or resolved_root in resolved.parents:
            return True
    return False


def _copy_and_digest(source: Path, target: Path) -> tuple[int, str]:
    """Copy ``source`` to ``target``, returning ``(size, sha256)``.

    One pass for both. A backup that reads every byte twice doubles the cost
    of the slowest thing it does.
    """
    digest = hashlib.sha256()
    size = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, target.open("wb") as dst:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(chunk)
            dst.write(chunk)
            size += len(chunk)
    try:
        shutil.copystat(source, target)
    except OSError:
        # A timestamp that could not be carried is not a failed backup. The
        # digest is the integrity claim; the mtime is a convenience, and
        # aborting a good archive over a convenience is the wrong trade.
        pass
    return size, digest.hexdigest()


def _audit_summary(root: Path) -> dict:
    """Whether the chain of custody was intact at the moment of the backup.

    Read with the product's own verifier rather than with a second
    implementation of the chain check, because a second implementation is how
    a chain check comes to disagree with itself — which is the defect
    ``SignedAuditLog.__init__`` documents at length.

    ``anchored`` says which of the two answers this is: a custody proof
    against ``$MESH_AUDIT_PUBLIC_KEY_HEX``, or internal consistency with no
    external anchor. Publishing the first when you have the second is the
    failure ``SignedAuditLog.verify`` was rewritten to stop.
    """
    path = root / "out" / "audit.jsonl"
    if not path.is_file():
        return {"present": False, "detail": "no out/audit.jsonl: nothing has been verified into the log yet"}
    try:
        from .compliance.signed_audit_log import SignedAuditLog

        log = SignedAuditLog(path)
        ok, entries = log.verify()
        return {
            "present": True,
            "verified": bool(ok),
            "entries": int(entries),
            "anchored": bool(log.is_anchored()),
        }
    except Exception as exc:  # noqa: BLE001 - reported, never swallowed
        # A log that cannot be read is a fact about the backup, not a reason
        # to refuse to take one: the file still gets carried, and the operator
        # learns that this archive cannot claim an intact chain.
        return {"present": True, "verified": False, "error": f"{type(exc).__name__}: {exc}"}


def _local_key_fingerprint() -> str | None:
    """This host's at-rest key label, or ``None`` when encryption is off."""
    from .security import at_rest

    return at_rest.status().key_fingerprint


def create(root: Path, dest: Path, *, tool: str, now: datetime | None = None) -> Manifest:
    """Write an archive of ``root`` at ``dest``. Returns its manifest.

    ``dest`` is created when absent, and must not already hold a manifest: a
    second backup into the same directory would leave the first archive's
    files behind and yield a directory that is neither, which is silent
    corruption rather than a loud failure.
    """
    root = root.resolve()
    dest = dest.resolve()

    if _is_within(dest, [root]):
        raise BackupError(
            f"refusing to write the archive inside the project it archives: {dest} "
            f"is inside {root}. The copy would carry a copy of itself, and it would "
            f"put the credentials this archive exists to protect back into the tree "
            f"they came from."
        )
    if (dest / MANIFEST_NAME).exists():
        raise BackupError(
            f"{dest} already holds a {MANIFEST_NAME}: refusing to merge two archives "
            f"into one directory. Point the destination at a new directory, or move "
            f"the old archive aside."
        )

    carried, left = plan(root)
    if not carried:
        raise BackupError(
            f"nothing to archive under {root}: no mesh_silos.json, no .silos/ and no "
            f"out/. Run `mesh_silos weave` first, or name the right --project."
        )

    state = dest / STATE_DIR
    entries: list[dict] = []
    total = 0
    for item in carried:
        size, digest = _copy_and_digest(item.source, state / PurePosixPath(item.rel))
        total += size
        entries.append({"path": item.rel, "size": size, "sha256": digest, "reason": item.reason})

    created = (now or datetime.now(timezone.utc)).isoformat()
    manifest = Manifest(
        format=FORMAT_VERSION,
        created=created,
        tool=tool,
        project=root.name,
        entries=tuple(entries),
        not_carried=tuple({"path": item.rel, "reason": item.reason} for item in left),
        audit=_audit_summary(root),
        key_included=False,
        key_fingerprint=_local_key_fingerprint(),
        total_bytes=total,
    )
    dest.mkdir(parents=True, exist_ok=True)
    (dest / MANIFEST_NAME).write_text(
        json.dumps(manifest.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


# ---------------------------------------------------------------------------
# Reading an archive.
# ---------------------------------------------------------------------------


def read_manifest(src: Path) -> Manifest:
    """Read and validate the manifest of ``src``, or raise :class:`BackupError`."""
    path = src / MANIFEST_NAME
    if not path.is_file():
        raise BackupError(f"{src} does not hold a {MANIFEST_NAME}: it is not a mesh_silos archive")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise BackupError(f"{path} is not readable JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise BackupError(f"{path} holds a {type(data).__name__}, not an object")
    if data.get("format") != FORMAT_VERSION:
        raise BackupError(
            f"{path} says format {data.get('format')!r}; this build writes and reads "
            f"format {FORMAT_VERSION}. Refusing to guess at a layout it does not know."
        )
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise BackupError(f"{path} has no 'entries' list")
    for entry in entries:
        if not isinstance(entry, dict) or not {"path", "size", "sha256"} <= set(entry):
            raise BackupError(f"{path} has an entry missing 'path', 'size' or 'sha256': {entry!r}")
    return Manifest(
        format=int(data["format"]),
        created=str(data.get("created", "")),
        tool=str(data.get("tool", "")),
        project=str(data.get("project", "")),
        entries=tuple(entries),
        not_carried=tuple(data.get("not_carried") or ()),
        audit=dict(data.get("audit") or {}),
        key_included=bool(data.get("key_included", False)),
        key_fingerprint=data.get("key_fingerprint"),
        total_bytes=int(data.get("total_bytes", 0)),
    )


def _path_problem(rel: str, target: Path | None) -> str | None:
    """Why ``rel`` must not be written, or ``None``.

    An archive is a file that may have arrived on a USB stick from somewhere
    else, so its entry paths are **untrusted input**. Each hazard is named
    separately so the message says which one it is rather than "invalid path":
    an absolute path, a ``..`` component, a Windows drive letter (which
    ``Path("/a") / "C:/x"`` would silently discard the left operand for — the
    v0.6.1 bug in ``backend/artefacts.py``), and a ``\\`` separator that would
    make the manifest's spelling disagree with the host's.
    """
    if not rel:
        return "an entry with an empty path"
    posix = PurePosixPath(rel)
    if "\\" in rel:
        # A backslash is not a separator to ``PurePosixPath``, so it would pass
        # the round-trip check below as one long filename. It has to be named
        # separately, or a manifest written on a host that recorded host
        # separators comes back as a file called ``out\weave.json``.
        return f"{rel!r}: uses a backslash; an archive records POSIX paths"
    if rel != posix.as_posix():
        return f"{rel!r}: not a plain relative POSIX path (a './' prefix or a doubled separator)"
    if posix.is_absolute():
        return f"{rel}: absolute path in an archive"
    if ".." in posix.parts:
        return f"{rel}: contains '..', which would write outside the project"
    if ":" in posix.parts[0]:
        return f"{rel}: a drive letter or URI scheme has no place in an archive"
    if target is not None and not _is_within(target / posix, [target]):
        return f"{rel}: resolves outside {target}"
    return None


def _digest(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def verify_archive(src: Path, *, target: Path | None = None) -> tuple[Manifest, list[str]]:
    """Read ``src``'s manifest and check every fixed fact about the archive.

    Returns ``(manifest, problems)`` and writes nothing. The point of checking
    first is that a restore either applies completely or does not begin.
    """
    manifest = read_manifest(src)
    state = src / STATE_DIR
    problems: list[str] = []
    for entry in manifest.entries:
        rel = str(entry["path"])
        hazard = _path_problem(rel, target)
        if hazard:
            problems.append(hazard)
            continue
        payload = state / PurePosixPath(rel)
        if not payload.is_file():
            problems.append(f"{rel}: missing from {STATE_DIR}/ in the archive")
            continue
        size, digest = _digest(payload)
        if size != entry["size"]:
            problems.append(f"{rel}: the archive holds {size} byte(s), the manifest says {entry['size']}")
        elif digest != entry["sha256"]:
            problems.append(
                f"{rel}: sha256 {digest[:16]}... does not match the manifest's {str(entry['sha256'])[:16]}..."
            )
    return manifest, problems


def key_mismatch(manifest: Manifest) -> str | None:
    """Why this host cannot read the archive's profile cache, or ``None``.

    ``None`` covers both "they match" and "there is no cache in the archive",
    because in neither case is there anything to fail to read.

    D-K3-01: the at-rest key **does not travel** (:data:`NEVER_CARRIED`). The
    archive holds ``out/cache.sqlite`` as ciphertext and nothing else, and the
    manifest carries the *fingerprint* — a one-way label two deployments can
    compare without either disclosing a key.

    A mismatch is worth refusing over, and not for tidiness. An empty cache is
    worse than an absent one, because the orchestrator trusts a hit: a cache
    restored under the wrong key does not read as "no data", it reads as
    "these columns have no sample values" — a fact the profiler is supposed to
    have *measured*. Refusing is how the operator gets the choice between the
    right key and a slow but correct re-profile, instead of the wrong answer.
    """
    if not any(str(entry["path"]) == CACHE_REL for entry in manifest.entries):
        return None
    if manifest.key_fingerprint is None:
        return None
    local = _local_key_fingerprint()
    if local == manifest.key_fingerprint:
        return None
    where = local or "none configured"
    return (
        f"the archive's profile cache ({CACHE_REL}) was written under at-rest key "
        f"{manifest.key_fingerprint}, and this host has {where}. The key is deliberately "
        f"not in the archive, so those payloads would decrypt to nothing and the cache "
        f"would report empty columns as measured facts.\n"
        f"  Either export the matching key (MESH_AT_REST_KEY / MESH_AT_REST_KEY_FILE), or "
        f"re-run with --skip-cache to restore everything else and let the next weave "
        f"re-profile from the sources."
    )


def apply(
    src: Path,
    target: Path,
    *,
    overwrite: bool = False,
    skip: frozenset[str] = frozenset(),
) -> dict:
    """Restore ``src`` into ``target``. Returns a summary of what was written.

    Refuses, in this order, before writing anything: an archive that does not
    verify, a profile cache whose key does not match (:func:`key_mismatch`),
    and a destination that already holds a file this restore would replace
    unless ``overwrite`` was asked for explicitly.
    """
    target = target.resolve()
    manifest, problems = verify_archive(src, target=target)
    if problems:
        raise BackupError(
            "refusing to restore: the archive does not verify, and a partial restore "
            "would leave a tree that is neither the old one nor the new one.\n  "
            + "\n  ".join(problems)
        )

    entries = [entry for entry in manifest.entries if str(entry["path"]) not in skip]
    if any(str(entry["path"]) == CACHE_REL for entry in entries):
        mismatch = key_mismatch(manifest)
        if mismatch:
            raise BackupError(mismatch)

    state = src / STATE_DIR
    written: list[str] = []
    kept: list[dict] = []
    clashes: list[str] = []
    for entry in entries:
        rel = str(entry["path"])
        if not (target / PurePosixPath(rel)).exists():
            continue
        if rel in APPEND_ONLY_RELS:
            kept.append({"path": rel, "reason": APPEND_ONLY_REASON})
        else:
            clashes.append(rel)
    if clashes and not overwrite:
        raise BackupError(
            f"refusing to overwrite {len(clashes)} existing file(s) under {target}:\n  "
            + "\n  ".join(sorted(clashes))
            + "\n  Restoring the archive and replacing what is there now are two different "
            "instructions. Pass --overwrite if you mean the second one; nothing has been written."
        )

    total = 0
    for entry in entries:
        rel = str(entry["path"])
        if any(item["path"] == rel for item in kept):
            continue
        target_path = target / PurePosixPath(rel)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(state / PurePosixPath(rel), target_path)
        written.append(rel)
        total += int(entry["size"])

    return {
        "written": written,
        "kept": kept,
        "total_bytes": total,
        "skipped": sorted(skip),
        "manifest_digest": manifest.digest(),
    }
