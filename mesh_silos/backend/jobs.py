"""Async job runner - wraps the synchronous orchestrator with a thread pool.

For Sprint 2 we use ``concurrent.futures.ThreadPoolExecutor`` and a
``threading.Lock`` for the busy flag. This is sufficient for
single-tenant / single-user installations (the target deployment
shape per master prompt §10). When we move to multi-tenant in 0.3,
the runner is replaced with ARQ (Redis-backed) - the public interface
(``JobQueue.submit_weave()``) stays the same.

Why no asyncio? Because FastAPI's ``TestClient`` runs the request
inside an event loop, but our unit tests invoke ``submit_weave``
from a plain worker thread. ``asyncio.get_event_loop()`` raises
``RuntimeError`` outside the main thread on Python 3.12+. The
simpler design - direct done callback + lock-protected flag - works
in both contexts.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from mesh_silos.connectors import open_silo
from mesh_silos.matching import OrchestratorConfig, weave
from mesh_silos.outputs import write_candidates_json

from .errors import E008_ALREADY_RUNNING, make_error
from .state import JobRecord, StateManager

_MAX_WORKERS = 4


class JobQueue:
    """Serial job runner.

    Jobs are processed FIFO in a thread pool; ``is_busy`` flips back
    to False when the queue is empty. Each job writes its evidence
    graph to ``<out_dir>/weave.json``; the project state references
    the latest path.
    """

    def __init__(self, state: StateManager, *, out_dir: Path) -> None:
        self._state = state
        self._out_dir = Path(out_dir)
        self._out_dir.mkdir(parents=True, exist_ok=True)
        self._executor = ThreadPoolExecutor(max_workers=_MAX_WORKERS)
        self._lock = threading.Lock()
        self._inflight: Optional[JobRecord] = None

    def is_busy(self) -> bool:
        with self._lock:
            return self._inflight is not None

    def submit_weave(self) -> JobRecord:
        if self.is_busy():
            raise make_error(E008_ALREADY_RUNNING, "A weave is already running", http_status=409)

        job = JobRecord(
            id=f"job-{uuid.uuid4().hex[:8]}",
            status="queued",
            started_at=time.time(),
        )
        self._state.project.append_job(job)
        self._state.project.append_audit("job.start", {"job_id": job.id})

        with self._lock:
            self._inflight = job

        future: Future = self._executor.submit(self._run, job)
        # Done callback fires inside the executor thread; ``_finish`` only
        # touches ``self._lock``-protected state, which is safe from any
        # thread.
        future.add_done_callback(self._finish)
        return job

    # ---- internals ---------------------------------------------------------

    def _run(self, job: JobRecord) -> None:
        job.status = "running"

        silos = self._state.project.silos
        if not silos:
            job.status = "failed"
            job.finished_at = time.time()
            job.error_code = "MESH_E104"
            job.error_message = "No silos registered."
            return

        out_dir = self._out_dir / job.id
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            connectors = [open_silo(s["uri"], name=s["name"]) for s in silos]
        except Exception as e:
            job.status = "failed"
            job.error_code = "MESH_E001"
            job.error_message = f"Connector URI invalid: {e}"
            job.finished_at = time.time()
            return
        # Per-job, not per-queue: two jobs must never share a counter, and the
        # numbers are reported through the job's own audit entry below.
        cache_stats: dict[str, object] = {}
        try:
            # Same incremental profile cache the CLI uses, kept beside this
            # job's own output so an API weave and a CLI weave over one
            # warehouse do not each pay for the full profile pass. The path is
            # this job's out dir rather than a shared location on purpose: a
            # job is a unit the operator can delete.
            graph = weave(
                connectors,
                config=OrchestratorConfig(cache_path=out_dir / "cache.sqlite"),
                cache_stats=cache_stats,
            )
        except Exception as e:
            job.status = "failed"
            job.error_code = "MESH_E103"
            job.error_message = f"Worker crashed: {e}"
            job.finished_at = time.time()
            return
        finally:
            for c in connectors:
                c.close()

        weave_path = out_dir / "weave.json"
        write_candidates_json(graph, weave_path)
        promoted = [
            p.to_dict()
            for pairs in graph.by_promotion().values()
            for p in pairs
            if p.promotion in ("MATCH", "CANDIDATE_LIKELY")
        ]
        (out_dir / "promoted.json").write_text(json.dumps(promoted, indent=2, default=str), encoding="utf-8")

        with self._state.lock_project():
            self._state.project.weave_json_path = weave_path
            self._state.project.candidates_json_path = out_dir / "candidates.json"
            write_candidates_json(graph, self._state.project.candidates_json_path)
            self._state.project.last_run_at = time.time()
            self._state.project.append_audit(
                "job.end",
                {
                    "job_id": job.id,
                    "pair_count": len(list(graph.all_pairs())),
                    # What the profile cache did, so an incremental run is
                    # distinguishable from a full one in the audit trail rather
                    # than only in how long it took.
                    "cache": cache_stats,
                },
            )

        counts = {k: len(v) for k, v in graph.by_promotion().items()}
        job.status = "succeeded"
        job.finished_at = time.time()
        job.promotion_counts = counts
        job.pair_count = sum(counts.values())
        job.out_dir = str(out_dir)

    def _finish(self, _future: Future) -> None:
        with self._lock:
            self._inflight = None
