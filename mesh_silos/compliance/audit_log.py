"""Append-only signed audit log (Sprint 1, Ed25519 stub).

The full cryptographic signer lands in 0.2. For now we record a JSONL
log with a SHA-256 chain so tampered rows are detectable. We also
expose a deterministic JSON-line formatter so the tests can assert
on the structure.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


class AuditLog:
    """Append-only structured log of MESH_SILOS decisions."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._prev_hash = self._load_prev_hash()

    def append(self, kind: str, payload: dict) -> str:
        ts = datetime.now(timezone.utc).isoformat()
        record = {
            "ts": ts,
            "kind": kind,
            "payload": payload,
            "prev": self._prev_hash,
        }
        line = json.dumps(record, sort_keys=True, separators=(",", ":"))
        h = hashlib.sha256(line.encode("utf-8")).hexdigest()
        with self._path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        self._prev_hash = h
        return h

    def _load_prev_hash(self) -> str:
        if not self._path.exists():
            return "0" * 64
        last = ""
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                last = line
        if not last:
            return "0" * 64
        try:
            return hashlib.sha256(last.encode("utf-8")).hexdigest()
        except Exception:
            return "0" * 64

    def entries(self) -> Iterable[dict]:
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            yield json.loads(line)
