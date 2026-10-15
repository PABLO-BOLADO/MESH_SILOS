"""Incremental signature cache.

Profiles are cached per (silo, asset, column, file mtime, file sha256).
Re-runs of the orchestrator only re-profile what has changed. The cache
is a single SQLite database — human-portable, fits in git LFS if
needed, easy to wipe with one command.

Cache key:

    (silo, asset, column, file_signature)

where ``file_signature`` is a tuple ``(mtime_ns, sha256_prefix8)`` of
the source file. The full sha256 is recomputed when the mtime changes
but the prefix matches — that's the cheap "this file moved a few bytes
but probably the same" guard.

If a column disappears from a silo, its cache row is orphaned but
harmless. We never delete cache rows on lookup miss (preserves audit
trail); a separate ``vacuum()`` method is exposed.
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

logger = logging.getLogger(__name__)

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


class SignatureCache:
    """Thread-safe SQLite-backed signature cache.

    The schema keeps multiple historical entries per column so we can
    audit "did this column change between runs". For lookup we use
    the most recent entry whose ``file_sha256`` matches the current
    file's prefix.
    """

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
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
        try:
            return DistSignature.from_dict(json.loads(row["payload"]))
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
        """Persist one signature.

        P0 (2026-10) — LATENT LEAK PATH, dormant but real.
        ``DistSignature.to_dict()`` copies ``sample_values`` verbatim, so
        every row value this cache stores is written to SQLite in
        cleartext. Not reachable from the shipped CLI today:
        ``OrchestratorConfig.cache_path`` defaults to ``None`` and the
        orchestrator also requires ``use_cache``, so the cache is off unless
        a caller opts in — and any caller that sets it turns this into a
        file of personal data.

        Not redacted here on purpose. A cache *hit* returns the signature
        straight back to the workers, so masking on write would silently
        degrade matching on every run after the first — see the note in
        :mod:`mesh_silos.profilers.stats`. What used to make this worse was
        the name: the field was called something that claimed redaction, so
        the file lied about its own contents. The rename to
        ``sample_values`` landed, so the field name is now neutral and the
        remaining exposure is the cleartext itself. Treat a populated cache
        file as personal data when handling it.
        """
        payload = json.dumps(signature.to_dict(), sort_keys=True, ensure_ascii=False)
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
            for row in cur:
                try:
                    yield row["silo"], row["asset"], row["column"], DistSignature.from_dict(json.loads(row["payload"]))
                except Exception:
                    continue
