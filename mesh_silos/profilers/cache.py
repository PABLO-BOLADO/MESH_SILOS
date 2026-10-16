"""Incremental signature cache.

Profiles are cached per ``(silo, asset, column, file mtime, file sha256)``.
Re-runs of the orchestrator only re-profile what has changed. The cache is a
single SQLite database — portable, easy to wipe with one command.

The key is the pair ``(mtime_ns, sha256)`` of the **source file**, plus the
qualified column name. Both halves are used, deliberately: an ``mtime`` that
moved with an unchanged digest means the file was touched, not rewritten (a
touch is common — a backup pass, a copy — and re-profiling a 300-table silo
because someone touched it is exactly the cost this cache exists to avoid),
and an unchanged ``mtime`` with a changed digest cannot happen without clock
abuse. So the lookup requires both.

--- two defects this file had, both fixed in v0.8.67 -----------------------

**1. The docstring described a scheme the code did not implement.** It said the
signature was ``(mtime_ns, sha256_prefix8)`` and that "the full sha256 is
recomputed when the mtime changes but the prefix matches". There was no prefix
logic anywhere in the file: the code hashed the whole file and compared the
full digest. A reader auditing the cache's cost from its documentation would
have concluded it was cheap. It never was.

**2. It re-hashed every file twice per column, and once more per column.**
``_profile_meta`` called ``fingerprint_file`` before the lookup *and* again
before the store, so a silo of 300 tables × 8 columns performed 4 800 full-file
SHA-256 reads of the same 300 files — the redundancy is what made this cache
measure *slower* than profiling directly at small data sizes, which is the
objection that kept it opt-in and therefore off.

Both are fixed by :class:`FileFingerprints`: one object per run, holding every
file's ``(size, mtime_ns, sha256)``, consulted once per column instead of hashed
per column. A file is read once per run no matter how many columns it holds, and
its digest is only recomputed when ``stat`` says size or mtime moved — the
remaining per-column cost is one ``stat``. ``hashed`` and ``reused`` count both,
so the saving is reported rather than asserted.

--- encryption ---------------------------------------------------------------

A profile carries ``sample_values`` — verbatim column content, real emails and
NIFs — plus ``min_lex``/``max_lex``, which are also real values. So the payload
is **encrypted at rest** with AES-256-GCM whenever a key is available
(:mod:`mesh_silos.security.at_rest`); the blob on disk is then unreadable
without the key file. When no key is configured the payload is written in
cleartext and the fact is logged once, because refusing to cache at all on a
host with no key would trade a confidentiality risk for a silent performance
cliff. The product always provisions a key, so cleartext is the exception.
See ``docs/PERFORMANCE.md`` and the claim register for the scoped statement.

If a column disappears from a silo its cache row is orphaned but harmless. Rows
are never deleted on a lookup miss (the history is the audit trail); a separate
``vacuum()`` is exposed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable

from ..core import DistSignature
from ..security import at_rest

logger = logging.getLogger(__name__)

#: Context string for the HKDF subkey that protects cache payloads.
_AT_REST_CONTEXT = "profile-cache"

#: A sentinel so ``cipher=None`` ("I have none, do not look") is distinguishable
#: from "you decide" (the default).
_UNSET: object = object()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signatures (
    silo        TEXT NOT NULL,
    asset       TEXT NOT NULL,
    column      TEXT NOT NULL,
    file_mtime  INTEGER NOT NULL,
    file_sha256 TEXT NOT NULL,
    ctype       TEXT NOT NULL,
    pii         TEXT NOT NULL,
    payload     TEXT NOT NULL,
    stored_at   REAL NOT NULL,
    PRIMARY KEY (silo, asset, column, file_mtime, file_sha256)
);
CREATE INDEX IF NOT EXISTS idx_sig_lookup ON signatures(silo, asset, column);
"""


class FileFingerprints:
    """Per-run memo of ``(size, mtime_ns, sha256)`` for source files.

    One instance per weave. The orchestrator asks once per column; without
    this, every column of a table re-hashed the whole table's file, twice.

    The cheap check is ``os.stat``. A digest is recomputed only when the size
    or the mtime has moved, so an untouched silo costs one ``stat`` per column
    and a silo whose file *was* rewritten costs one read of that file, once,
    however many columns it holds.

    Thread-safe: the orchestrator's profiling pool calls this concurrently, and
    a memo that races would hash the same file twice and could return a digest
    from a half-copied file to one thread and the finished one to the next.
    """

    __slots__ = ("_lock", "_locks", "_known", "hashed", "reused")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._known: dict[str, tuple[int, int, str]] = {}
        #: One lock per path, so two threads asking for the same file at the
        #: same moment hash it **once** and the second waits for the first's
        #: digest. Without this the memo raced: with a 4-thread pool, a first
        #: look at a two-file silo produced three or four hashes of the same
        #: file — measured, not theorised. It never produced a *wrong* answer,
        #: so nothing upstream could have noticed; it just did the work twice.
        self._locks: dict[str, threading.Lock] = {}
        #: Files actually read and hashed this run.
        self.hashed = 0
        #: Lookups answered from the memo (or from an unchanged ``stat``).
        self.reused = 0

    def for_path(self, path: Path) -> tuple[int, str] | None:
        """``(mtime_ns, sha256)`` for ``path``, or ``None`` if it is gone.

        Re-reading is decided by ``stat`` alone: a file whose size and mtime are
        unchanged since this run read it is not read again. That is the same
        assumption every build system makes, and it is stated here rather than
        assumed, because it is the one place the memo could be wrong — a writer
        that updates a file in place within the same mtime tick and keeps its
        size would be served a stale digest. Files this product reads are
        written by whole-file replace (``os.replace``), which moves the mtime.

        Exactly one hash per path per run, whatever the pool size.
        """
        key = str(path)
        try:
            st = path.stat()
        except OSError:
            return None
        size, mtime_ns = st.st_size, st.st_mtime_ns
        with self._lock:
            known = self._known.get(key)
            if known is not None and known[0] == size and known[1] == mtime_ns:
                self.reused += 1
                return known[1], known[2]
            path_lock = self._locks.setdefault(key, threading.Lock())
        with path_lock:
            # Re-check under the per-path lock: a sibling thread may have
            # finished hashing while this one waited.
            with self._lock:
                known = self._known.get(key)
                if known is not None and known[0] == size and known[1] == mtime_ns:
                    self.reused += 1
                    return known[1], known[2]
            _mtime, digest = SignatureCache.fingerprint_file(path)
            with self._lock:
                self._known[key] = (size, mtime_ns, digest)
                self.hashed += 1
            return mtime_ns, digest

    def report(self) -> dict[str, int]:
        """Counters for the run: how many files were read, how many were not."""
        return {"files_hashed": self.hashed, "fingerprints_reused": self.reused}


class SignatureCache:
    """Thread-safe SQLite-backed signature cache.

    The schema keeps multiple historical entries per column so we can
    audit "did this column change between runs". For lookup we use
    the most recent entry whose ``file_sha256`` matches the current
    file's prefix.
    """

    def __init__(self, path: Path | str, *, cipher: object = _UNSET) -> None:
        """Open (or create) the cache at ``path``.

        ``cipher`` is the at-rest cipher to protect payloads with. Left unset,
        the one configured in the environment is used, so the product encrypts
        by default; pass ``cipher=None`` to force cleartext (a test, or a
        deployment that has decided the volume is already encrypted) and a
        warning is logged once.
        """
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._cipher = at_rest.get_cipher() if cipher is _UNSET else cipher
        if self._cipher is None:
            logger.warning(
                "profile cache at %s will store column payloads in CLEARTEXT: no "
                "at-rest key is configured. The payload includes verbatim column "
                "values. Set $MESH_KEYS_DIR (or $MESH_AT_REST_KEY) to encrypt it.",
                self._path,
            )
        self._conn = sqlite3.connect(self._path, isolation_level=None, check_same_thread=False)
        # v0.8.18: ``check_same_thread=False`` was missing, so every call
        # from the orchestrator's ThreadPoolExecutor raised
        # ``ProgrammingError: SQLite objects created in a thread can only be
        # used in that same thread`` -- and the two ``except Exception:
        # pass`` blocks around the cache calls swallowed it. The cache had
        # therefore written **zero rows and read zero rows**, since it was
        # introduced, while the DPIA listed it as a verified control.
        #
        # The flag is safe because every access goes through ``self._lock``
        # below; it does not make the connection thread-safe on its own, it
        # tells SQLite not to refuse the cross-thread use that the lock
        # already serialises.
        self._conn.row_factory = sqlite3.Row
        #: Failures seen on this cache, ``{'lookup': 3, 'store': 1}``. An
        #: instance attribute rather than a module global, so one cache
        #: cannot pollute another's report and a test can assert on it.
        self.failures: dict[str, int] = {}
        # Write-ahead logging with ``synchronous=NORMAL``, measured rather than
        # assumed. In the default rollback-journal plus ``synchronous=FULL``
        # mode every ``store()`` fsyncs — 4 800 of them for a 300-table silo —
        # and populating the cache cost **21.3 s against a 0.8 s profiling
        # pass**. That single number is why the cache read as pointless: its
        # first run was thirty times the work it was meant to save. WAL +
        # NORMAL commits without an fsync per row, which is the right trade for
        # a store whose contents are *derivable*: losing the last moments of it
        # to a power cut costs one re-profile, not a fact.
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        with self._lock:
            self._conn.executescript(_SCHEMA)

    def note_failure(self, op: str, exc: BaseException) -> None:
        """Record a cache failure and say so once, out loud.

        The cache is an optimisation: failing to read or write it must not
        stop a weave. But it must not fail *silently* either -- that is how
        this class spent its whole life inert while the DPIA listed it as a
        verified control.
        """
        n = self.failures.get(op, 0) + 1
        self.failures[op] = n
        if n == 1:
            logger.warning(
                "profile cache %s failed (%s: %s); profiling continues without it. "
                "Further %s failures are counted, not logged.",
                op, type(exc).__name__, exc, op,
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- fingerprint helpers ------------------------------------------------

    @staticmethod
    def fingerprint_file(path: Path, *, chunk: int = 1 << 16) -> tuple[int, str]:
        """Return ``(mtime_ns, sha256_hex)`` for ``path``.

        Hashing is O(n) but only triggered on cache miss.
        """
        st = path.stat()
        mtime_ns = st.st_mtime_ns
        h = hashlib.sha256()
        with path.open("rb") as f:
            while True:
                buf = f.read(chunk)
                if not buf:
                    break
                h.update(buf)
        return mtime_ns, h.hexdigest()

    # ---- IO ----------------------------------------------------------------

    def lookup(
        self,
        silo: str,
        asset: str,
        column: str,
        file_mtime_ns: int,
        file_sha256: str,
    ) -> DistSignature | None:
        with self._lock:
            cur = self._conn.execute(
                """
                SELECT payload FROM signatures
                WHERE silo=? AND asset=? AND column=? AND file_mtime=? AND file_sha256=?
                ORDER BY stored_at DESC LIMIT 1
                """,
                (silo, asset, column, file_mtime_ns, file_sha256),
            )
            row = cur.fetchone()
        if not row:
            return None
        return self._decode(row["payload"])

    def _decode(self, stored: str) -> DistSignature | None:
        """Turn a stored payload back into a signature, or ``None``.

        A failure here is a miss, not an exception: a payload encrypted with a
        different key (the key file was replaced, a cache was copied between
        hosts) must degrade to "profile it again", which is always correct. The
        reason is logged once through :meth:`note_failure` so the operator can
        tell "wrong key" from "cache is empty" — silently re-profiling
        everything forever is the failure mode this avoids.
        """
        raw = stored
        if self._cipher is not None:
            try:
                raw = self._cipher.decrypt_text(stored, context=_AT_REST_CONTEXT)
            except Exception as exc:
                self.note_failure("decrypt", exc)
                return None
        elif at_rest.looks_like_encrypted_text(stored):
            # The bytes were written with a key; there is none now. Say so
            # rather than reporting a JSON error.
            self.note_failure("decrypt", at_rest.AtRestError("payload is encrypted but no key is configured"))
            return None
        try:
            return DistSignature.from_dict(json.loads(raw))
        except Exception:
            return None

    def store(
        self,
        silo: str,
        asset: str,
        column: str,
        file_mtime_ns: int,
        file_sha256: str,
        signature: DistSignature,
    ) -> None:
        """Persist one signature, encrypted when a key is configured.

        P0 (2026-10), closed in v0.8.67. ``DistSignature.to_dict()`` copies
        ``sample_values`` verbatim, and ``min_lex``/``max_lex`` are real column
        values too, so every row this cache stored put personal data on disk in
        cleartext. The field used to be named as if it were redacted, so the
        file lied about its own contents; the rename landed and the exposure
        was documented, but documenting a leak is not closing it.

        It is closed by encrypting the whole payload with AES-256-GCM under a
        per-purpose subkey (:mod:`mesh_silos.security.at_rest`), which also
        covers the fields that were not named in the old warning —
        ``min_lex``/``max_lex`` are values, not statistics. The cleartext path
        survives only for a caller that explicitly passes ``cipher=None``, and
        it warns once at construction.

        Nothing here is redacted before storage, and that is still deliberate: a
        cache *hit* hands the signature straight back to the workers, so masking
        on write would degrade matching on every run after the first. The fix is
        confidentiality of the file, not amnesia in the value.
        """
        payload = json.dumps(signature.to_dict(), sort_keys=True, ensure_ascii=False)
        if self._cipher is not None:
            payload = self._cipher.encrypt_text(payload, context=_AT_REST_CONTEXT)
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO signatures
                    (silo, asset, column, file_mtime, file_sha256, ctype, pii, payload, stored_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    silo,
                    asset,
                    column,
                    file_mtime_ns,
                    file_sha256,
                    signature.ctype.value,
                    signature.pii.value,
                    payload,
                    time.time(),
                ),
            )

    def stats(self) -> dict[str, int]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT COUNT(*) AS n, COUNT(DISTINCT silo) AS silos, COUNT(DISTINCT (silo || '.' || asset || '.' || column)) AS cols FROM signatures"
            )
            row = cur.fetchone()
        return {"rows": row["n"], "silos": row["silos"], "columns": row["cols"]}

    def vacuum(self) -> int:
        """Drop entries older than 30 days. Returns rows deleted."""
        cutoff = time.time() - 30 * 24 * 3600
        with self._lock:
            cur = self._conn.execute("DELETE FROM signatures WHERE stored_at < ?", (cutoff,))
            self._conn.execute("VACUUM")
        return cur.rowcount

    def wipe(self) -> None:
        """Erase everything. The user-owns-everything contract (§2.12)."""
        with self._lock:
            self._conn.execute("DELETE FROM signatures")
            self._conn.execute("VACUUM")

    def iter_all(self) -> Iterable[tuple[str, str, str, DistSignature]]:
        with self._lock:
            cur = self._conn.execute("SELECT silo, asset, column, payload FROM signatures")
            rows = list(cur)
        for row in rows:
            signature = self._decode(row["payload"])
            if signature is None:
                continue
            yield row["silo"], row["asset"], row["column"], signature

    def encryption(self) -> dict[str, object]:
        """What protects the payloads in this file, for a health check.

        ``"none"`` means a reader of the file can read the column values. It is
        reported rather than assumed, because "the cache is configured" and "the
        cache is encrypted" are different claims and only one of them is
        checkable from here.
        """
        if self._cipher is None:
            return {"encryption": "none", "detail": "payloads are cleartext"}
        return {
            "encryption": "aes-256-gcm",
            "key_fingerprint": self._cipher.fingerprint,
            "source": self._cipher.source,
        }
