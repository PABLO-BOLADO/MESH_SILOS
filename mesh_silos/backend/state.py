"""In-memory project state — replaced by SQLite in production deployments.

For Sprint 2 we keep everything in memory because we want the FastAPI
backend to run with zero external dependencies. The state object is
thread-safe; all mutations go through the ``RWLock``.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import E104_NO_MESH_SILOS, make_error


@dataclass
class JobRecord:
    id: str
    status: str  # queued | running | succeeded | failed | cancelled
    started_at: float
    finished_at: float | None = None
    promotion_counts: dict[str, int] | None = None
    pair_count: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    out_dir: str | None = None


@dataclass
class ProjectState:
    name: str
    silos: list[dict[str, Any]] = field(default_factory=list)
    last_run_at: float | None = None
    version: str = "0.1.0"
    audit_entries: list[dict[str, Any]] = field(default_factory=list)
    jobs: list[JobRecord] = field(default_factory=list)
    weave_json_path: Path | None = None
    candidates_json_path: Path | None = None

    def register_silo(self, uri: str, name: str, assets: list[dict[str, Any]]) -> None:
        self.silos.append({"name": name, "uri": uri, "assets": assets})

    def total_columns(self) -> int:
        return sum(len(a.get("columns", [])) for s in self.silos for a in s.get("assets", []))

    def total_rows(self) -> int:
        return sum(max(0, a.get("row_count", 0)) for s in self.silos for a in s.get("assets", []))

    def cumulative_promotion_counts(self) -> dict[str, int]:
        """Verdict totals summed over **every** run this process has made.

        Lifetime figures. A pair that was compared on three runs is counted
        three times, so this is not the size of any crosswalk — it is a measure
        of work done. ``/api/overview`` used to publish these under the name
        ``promotion_counts`` and the interface read them as "the project's
        pairs", which put the Overview and the Crosswalk in direct
        contradiction: with two runs the Overview reported twice the pairs the
        Crosswalk listed, and "N pairs the orchestrator would not commit on"
        disagreed with the review queue's own size one click away.
        """
        counts = {"MATCH": 0, "CANDIDATE_LIKELY": 0, "NO": 0, "EXCLUDED": 0, "REDUCED": 0}
        for j in self.jobs:
            if j.promotion_counts:
                for k, v in j.promotion_counts.items():
                    counts[k] = counts.get(k, 0) + v
        return counts

    def latest_run_promotion_counts(self) -> dict[str, int]:
        """Verdict totals for the run whose crosswalk is being served.

        ``jobs`` is newest-first (``append_job`` inserts at 0), and each job
        overwrites ``candidates_json_path`` — the file ``/api/pairs`` reads. So
        the newest job that recorded counts is the run the Crosswalk, the review
        queue and the evidence map are all showing, and these are the counts
        that agree with them.
        """
        counts = {"MATCH": 0, "CANDIDATE_LIKELY": 0, "NO": 0, "EXCLUDED": 0, "REDUCED": 0}
        for j in self.jobs:
            if j.promotion_counts:
                for k, v in j.promotion_counts.items():
                    counts[k] = counts.get(k, 0) + v
                return counts
        return counts

    def runs_with_counts(self) -> int:
        """How many runs contributed to :meth:`cumulative_promotion_counts`."""
        return sum(1 for j in self.jobs if j.promotion_counts)

    def append_audit(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        durable: bool = False,
        chain_hash: str | None = None,
    ) -> None:
        """Append one entry to the in-memory read mirror.

        ``durable`` records whether this decision was *also* written to the
        signed on-disk chain (i.e. it arrived through
        :func:`mesh_silos.backend.app.record_audit`). It defaults to False because a bare
        ``append_audit`` call is a mirror-only event such as ``job.start``.
        Without the flag a reader of ``/api/audit`` could not tell a
        custody-grade decision from a process-memory log line, and the endpoint
        used to present both sets under one durable label.
        """
        self.audit_entries.append(
            {
                "ts": time.time(),
                "kind": kind,
                "payload": payload,
                "id": uuid.uuid4().hex,
                "durable": durable,
                "chain_hash": chain_hash,
            }
        )

    def append_job(self, j: JobRecord) -> None:
        self.jobs.insert(0, j)

    def latest_job(self) -> JobRecord | None:
        return self.jobs[0] if self.jobs else None

    def require_silos(self) -> None:
        if not self.silos:
            raise make_error(E104_NO_MESH_SILOS, "No silos registered", http_status=404)


class StateManager:
    """Thread-safe single-project state holder.

    For multi-project deployments, key instances per project. Sprint 2
    ships a single-project REST API per worker process; that's the
    on-prem deployment shape.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._project = ProjectState(name="default")
        self._inflight: dict[str, threading.Event] = {}

    @property
    def project(self) -> ProjectState:
        return self._project

    def reset(self, name: str = "default") -> None:
        with self._lock:
            self._project = ProjectState(name=name)
            self._inflight.clear()

    def lock_project(self) -> threading.RLock:
        return self._lock

    def mark_running(self, job_id: str) -> threading.Event:
        ev = threading.Event()
        with self._lock:
            self._inflight[job_id] = ev
        return ev

    def mark_done(self, job_id: str) -> None:
        with self._lock:
            self._inflight.pop(job_id, None)

    def is_busy(self) -> bool:
        with self._lock:
            return any(not ev.is_set() for ev in self._inflight.values())
