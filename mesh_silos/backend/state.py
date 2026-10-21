"""In-memory project state — replaced by SQLite in production deployments.

For Sprint 2 we keep everything in memory because we want the FastAPI
backend to run with zero external dependencies. The state object is
thread-safe; all mutations go through the ``RWLock``.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..i18n import t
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

    def register_silo(
        self,
        uri: str,
        name: str,
        assets: list[dict[str, Any]],
        diagnostics: dict[str, Any] | None = None,
    ) -> None:
        """Record a silo and what its catalogue could not read.

        ``diagnostics`` is the connector's :meth:`diagnostics` output, kept at
        the **silo** level because the distinction it carries — "this silo has
        tables and could not read three of them" versus "this silo is empty" —
        is a property of the source, not of any one table. It is optional so a
        caller with no catalogue to report (a fixture, a test, a file silo)
        needs no ceremony.
        """
        unreadable = list((diagnostics or {}).get("unreadable") or [])
        self.silos.append(
            {
                "name": name,
                "uri": uri,
                "assets": assets,
                "unreadable": unreadable,
                "unreadable_count": len(unreadable),
            }
        )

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
            raise make_error(E104_NO_MESH_SILOS, t("errors.no_silos_registered"), http_status=404)


def load_project_registry(path: Path) -> list[dict[str, Any]]:
    """Read a CLI project's ``mesh_silos.json`` into registered-silo records.

    The CLI and the server used to keep two registries with no bridge between
    them: ``mesh_silos silo add`` writes ``mesh_silos.json`` while the server's
    :class:`ProjectState` was populated **only** by ``POST /api/silos``. A
    project the CLI had fully built therefore answered ``/api/silos`` with
    ``total: 0`` (see ``docs/APPLIANCE_AUDIT.md`` §2.1).

    The returned records have the same shape :meth:`ProjectState.register_silo`
    stores, so an absorbed silo is indistinguishable from one registered through
    the API. A malformed file raises (``ValueError``/``OSError``) rather than
    silently returning nothing, so the caller can decide whether to warn; a
    missing file is the caller's own existence check. Rows without a ``name``
    and ``uri`` are dropped rather than turned into an unopenable silo.
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return []
    silos = payload.get("silos")
    if not isinstance(silos, list):
        return []
    out: list[dict[str, Any]] = []
    for raw in silos:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        uri = raw.get("uri")
        if not name or not uri:
            continue
        out.append({"name": name, "uri": uri, "assets": raw.get("assets") or []})
    return out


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

    def absorb_registry(self, silos: list[dict[str, Any]]) -> int:
        """Load CLI-registered silos into the project; return how many were new.

        Idempotent by silo **name**: hydrating twice (a restart, a re-import in
        tests) adds nothing the second time, and a silo already registered
        through the API is not duplicated. The most recently registered silo of
        a given name wins nothing — the first one is kept, because a duplicate
        name is a mistake in the registry, not an instruction to overwrite the
        server's own view.
        """
        with self._lock:
            known = {s.get("name") for s in self._project.silos}
            added = 0
            for silo in silos:
                name = silo.get("name")
                if not name or name in known:
                    continue
                self._project.silos.append(silo)
                known.add(name)
                added += 1
            return added

    def adopt_weave(self, weave_path: Path) -> bool:
        """Point the served-crosswalk slots at ``weave_path`` if they are empty.

        Returns True when the path was adopted. A run *served* by this process
        always wins: this only fills slots that are still ``None``, so an
        API-woven run and a disk-hydrated one can never disagree about which
        crosswalk ``/api/pairs``, ``/api/graph``, ``/api/artifacts`` and
        ``/api/compliance`` are showing.

        ``candidates_json_path`` and ``weave_json_path`` are both set to the
        same file on purpose: the CLI writes one artefact (``out/weave.json``)
        in the ``by_promotion`` shape that ``write_candidates_json`` produces,
        so it is simultaneously the crosswalk ``/api/pairs`` pages over and the
        anchor ``/api/artifacts`` lists the ``out/`` directory from.
        """
        with self._lock:
            if self._project.candidates_json_path is not None:
                return False
            self._project.weave_json_path = weave_path
            self._project.candidates_json_path = weave_path
            return True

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
