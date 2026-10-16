"""Focused unit tests for the backend internals.

The integration tests in ``tests/integration/test_backend.py`` cover the
FastAPI surface end-to-end via ``TestClient``. This module targets the
internal classes (``JobQueue``, ``StateManager``, ``MeshSilosError``,
``make_error``) directly so we can exercise branches the HTTP layer
can't easily reach — empty state, lock contention, error code mapping.
"""

from __future__ import annotations

import csv
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
os.environ.setdefault("MESH_API_SECRET", "dev-secret")

# Importing ``mesh_silos.connectors`` registers the CSV/JSON/Parquet/SQLite
# schemes in the connector registry. Without this the JobQueue can't
# resolve a URI like ``csv:./demo.csv``. The sub-modules register on
# import; the package ``__init__`` doesn't pull them in automatically.
import mesh_silos.connectors  # noqa: F401 - side-effect import
import mesh_silos.connectors.csv_connector      # noqa: F401
import mesh_silos.connectors.json_connector     # noqa: F401
import mesh_silos.connectors.parquet_connector  # noqa: F401
import mesh_silos.connectors.sqlite_connector   # noqa: F401

from mesh_silos.backend.errors import (
    E001_INVALID_URI, E002_FILE_NOT_FOUND, E003_PAYLOAD_TOO_LARGE,
    E004_UNAUTHORIZED, E005_FORBIDDEN, E006_INVALID_YAML,
    E007_PROJECT_NOT_FOUND, E008_ALREADY_RUNNING,
    E010_RATE_LIMITED,
    E101_CONNECTOR_TIMEOUT, E102_PROFILE_FAILED, E103_WORKER_CRASHED,
    E104_NO_MESH_SILOS, E201_PAYROLL_DETECTED, E202_AUDIT_TAMPERED,
    E203_AIRGAP_VIOLATION,
    MeshSilosError, http_status_for, make_error,
)
from mesh_silos.backend.state import JobRecord, ProjectState, StateManager


class TestErrors(unittest.TestCase):

    def test_make_error_returns_silos_error(self):
        err = make_error(E008_ALREADY_RUNNING, "busy", http_status=409)
        self.assertIsInstance(err, MeshSilosError)
        self.assertEqual(err.code, "MESH_E008")
        self.assertEqual(err.message, "busy")
        self.assertEqual(err.http_status, 409)
        self.assertEqual(http_status_for(err.code), 409)

    def test_http_status_for_known_codes(self):
        self.assertEqual(http_status_for("MESH_E001"), 400)
        self.assertEqual(http_status_for("MESH_E004"), 401)
        self.assertEqual(http_status_for("MESH_E005"), 403)
        self.assertEqual(http_status_for("MESH_E002"), 404)
        self.assertEqual(http_status_for("MESH_E008"), 409)
        self.assertEqual(http_status_for("MESH_E201"), 422)
        self.assertEqual(http_status_for("MESH_E202"), 422)
        self.assertEqual(http_status_for("MESH_E203"), 422)
        self.assertEqual(http_status_for("MESH_E010"), 429)  # rate limited
        self.assertEqual(http_status_for("MESH_E999"), 400)  # unknown -> 400

    def test_rate_limited_error_carries_retry_after(self):
        err = make_error(E010_RATE_LIMITED, "Too many requests", http_status=429, retry_after=42)
        self.assertEqual(err.http_status, 429)
        self.assertEqual(http_status_for(err.code), 429)
        self.assertEqual(err.to_payload()["details"]["retry_after"], 42)

    def test_silos_error_to_payload(self):
        err = make_error(E103_WORKER_CRASHED, "boom", http_status=500)
        payload = err.to_payload()
        self.assertEqual(payload["code"], "MESH_E103")
        self.assertEqual(payload["message"], "boom")
        self.assertEqual(payload["http_status"], 500)

    def test_silos_error_str(self):
        err = make_error(E201_PAYROLL_DETECTED, "hold")
        s = str(err)
        self.assertIn("MESH_E201", s)
        self.assertIn("hold", s)

    def test_make_error_attaches_details(self):
        err = make_error(E006_INVALID_YAML, "bad yaml", path="/tmp/x.yaml")
        self.assertEqual(err.details, {"path": "/tmp/x.yaml"})


class TestProjectState(unittest.TestCase):

    def test_register_silo_appends_dict(self):
        st = ProjectState(name="demo")
        st.register_silo("csv:./a.csv", "a", assets=[{"name": "t", "columns": ["x", "y"]}])
        self.assertEqual(len(st.silos), 1)
        self.assertEqual(st.silos[0]["uri"], "csv:./a.csv")

    def test_append_audit_stamps_id_and_ts(self):
        st = ProjectState(name="demo")
        st.append_audit("seed", {"k": "v"})
        e = st.audit_entries[0]
        self.assertEqual(e["kind"], "seed")
        self.assertIn("ts", e)
        self.assertIn("id", e)
        self.assertEqual(len(e["id"]), 32)  # uuid4 hex

    def test_total_columns_and_rows_aggregate(self):
        st = ProjectState(name="demo", silos=[
            {"name": "a", "uri": "csv:./a", "assets": [
                {"columns": ["x", "y"], "row_count": 100},
                {"columns": ["z"], "row_count": 50},
            ]},
            {"name": "b", "uri": "csv:./b", "assets": [
                {"columns": ["q"], "row_count": 10},
            ]},
        ])
        self.assertEqual(st.total_columns(), 4)
        self.assertEqual(st.total_rows(), 160)

    def test_promotion_counts_aggregate_across_jobs(self):
        st = ProjectState(name="demo")
        j1 = JobRecord(id="j1", status="succeeded", started_at=0,
                       finished_at=0, promotion_counts={"MATCH": 5, "NO": 10})
        j2 = JobRecord(id="j2", status="succeeded", started_at=0,
                       finished_at=0, promotion_counts={"MATCH": 3, "CANDIDATE_LIKELY": 7})
        st.append_job(j1)
        st.append_job(j2)
        counts = st.cumulative_promotion_counts()
        self.assertEqual(counts["MATCH"], 8)
        self.assertEqual(counts["CANDIDATE_LIKELY"], 7)
        self.assertEqual(counts["NO"], 10)
        self.assertEqual(counts["EXCLUDED"], 0)
        self.assertEqual(st.runs_with_counts(), 2)

    def test_the_single_run_figure_is_the_newest_run(self):
        """`/api/pairs` serves the newest run's crosswalk, so the Overview's
        headline verdict counts must be that run's — not the lifetime sum.

        `append_job` inserts at position 0, so `jobs[0]` is the newest. With
        both figures summed, the Overview reported twice the pairs the
        Crosswalk listed and the review queue disagreed with the link to it.
        """
        st = ProjectState(name="demo")
        older = JobRecord(id="j1", status="succeeded", started_at=0,
                          finished_at=0, promotion_counts={"MATCH": 5, "NO": 10})
        newer = JobRecord(id="j2", status="succeeded", started_at=1,
                          finished_at=1, promotion_counts={"MATCH": 3, "CANDIDATE_LIKELY": 7})
        st.append_job(older)
        st.append_job(newer)
        latest = st.latest_run_promotion_counts()
        self.assertEqual(latest["MATCH"], 3)
        self.assertEqual(latest["CANDIDATE_LIKELY"], 7)
        self.assertEqual(latest["NO"], 0, "the older run's NO must not leak in")
        self.assertEqual(latest["EXCLUDED"], 0)
        # And the two really do differ, which is the whole reason both exist.
        self.assertNotEqual(latest, st.cumulative_promotion_counts())

    def test_single_run_figures_match_the_cumulative_one_run_deep(self):
        """With one run the two scopes coincide — the common case."""
        st = ProjectState(name="demo")
        st.append_job(JobRecord(id="j1", status="succeeded", started_at=0,
                                finished_at=0, promotion_counts={"MATCH": 2, "NO": 1}))
        self.assertEqual(st.latest_run_promotion_counts(), st.cumulative_promotion_counts())
        self.assertEqual(st.runs_with_counts(), 1)

    def test_a_job_without_counts_is_skipped_by_both(self):
        """A failed run records no verdicts and must not blank the figures."""
        st = ProjectState(name="demo")
        st.append_job(JobRecord(id="j0", status="failed", started_at=0, finished_at=0))
        st.append_job(JobRecord(id="j1", status="succeeded", started_at=1,
                                finished_at=1, promotion_counts={"MATCH": 2}))
        self.assertEqual(st.latest_run_promotion_counts()["MATCH"], 2)
        self.assertEqual(st.runs_with_counts(), 1)

    def test_no_runs_yields_a_zeroed_shape(self):
        """Every key present, so the interface never has to guard for it."""
        st = ProjectState(name="demo")
        for fn in (st.latest_run_promotion_counts, st.cumulative_promotion_counts):
            counts = fn()
            self.assertEqual(
                set(counts), {"MATCH", "CANDIDATE_LIKELY", "NO", "EXCLUDED", "REDUCED"}
            )
            self.assertTrue(all(v == 0 for v in counts.values()))

    def test_require_silos_raises_when_empty(self):
        st = ProjectState(name="demo")
        with self.assertRaises(MeshSilosError) as ctx:
            st.require_silos()
        self.assertEqual(ctx.exception.code, "MESH_E104")
        self.assertEqual(ctx.exception.http_status, 404)

    def test_latest_job_returns_first_inserted(self):
        st = ProjectState(name="demo")
        st.append_job(JobRecord(id="old", status="succeeded", started_at=1.0))
        st.append_job(JobRecord(id="new", status="running", started_at=2.0))
        self.assertEqual(st.latest_job().id, "new")


class TestStateManager(unittest.TestCase):

    def test_project_is_default(self):
        sm = StateManager()
        self.assertEqual(sm.project.name, "default")

    def test_lock_project_returns_rlock(self):
        sm = StateManager()
        lock = sm.lock_project()
        self.assertIsInstance(lock, type(threading.RLock()))
        with lock:
            sm.project.append_audit("inside", {"k": "v"})
        self.assertEqual(len(sm.project.audit_entries), 1)

    def test_lock_project_serializes_writers(self):
        sm = StateManager()
        holder_in = threading.Event()
        other_done = threading.Event()

        def holder():
            with sm.lock_project():
                holder_in.set()
                # Hold the lock for 200 ms; the other writer must wait.
                other_done.wait(timeout=1.0)

        t = threading.Thread(target=holder)
        t.start()
        holder_in.wait(timeout=1.0)

        start = time.time()
        with sm.lock_project():
            elapsed = time.time() - start
        other_done.set()
        t.join()
        self.assertGreaterEqual(elapsed, 0.05,
            "second lock_project() should block until first releases")

    def test_mark_running_and_done(self):
        sm = StateManager()
        ev = sm.mark_running("j1")
        self.assertTrue(sm.is_busy())
        ev.set()
        # mark_done removes it from the inflight table.
        sm.mark_done("j1")
        self.assertFalse(sm.is_busy())

    def test_reset_clears_state(self):
        sm = StateManager()
        sm.project.append_audit("x", {})
        sm.mark_running("j1")
        sm.reset(name="fresh")
        self.assertEqual(sm.project.name, "fresh")
        self.assertEqual(sm.project.audit_entries, [])
        self.assertFalse(sm.is_busy())


class TestJobQueue(unittest.TestCase):

    def test_submit_with_no_silos_fails_e104(self):
        sm = StateManager()
        with tempfile.TemporaryDirectory() as td:
            from mesh_silos.backend.jobs import JobQueue
            q = JobQueue(sm, out_dir=Path(td))
            job = q.submit_weave()
            # Job was returned as queued, but the executor will flip it to
            # 'failed' before we observe it; check the *finished* record.
            for _ in range(100):
                if not q.is_busy():
                    break
                time.sleep(0.05)
            finished = sm.project.jobs[0]
            self.assertEqual(finished.id, job.id)
            self.assertEqual(finished.status, "failed")
            self.assertEqual(finished.error_code, "MESH_E104")
            self.assertIn("No silos", finished.error_message)

    def test_submit_when_busy_returns_409(self):
        sm = StateManager()
        with tempfile.TemporaryDirectory() as td:
            from mesh_silos.backend.jobs import JobQueue
            q = JobQueue(sm, out_dir=Path(td))
            # Manually flip the inflight flag without going through _lock.
            q._inflight = JobRecord(id="placeholder", status="running",
                                    started_at=time.time())
            try:
                with self.assertRaises(MeshSilosError) as ctx:
                    q.submit_weave()
                self.assertEqual(ctx.exception.http_status, 409)
                self.assertEqual(ctx.exception.code, "MESH_E008")
            finally:
                q._inflight = None

    def test_run_with_invalid_uri_fails_e001_or_e103(self):
        sm = StateManager()
        sm.project.silos.append({"name": "broken", "uri": "csv:./nope.csv"})
        with tempfile.TemporaryDirectory() as td:
            from mesh_silos.backend.jobs import JobQueue
            q = JobQueue(sm, out_dir=Path(td))
            job = q.submit_weave()
            for _ in range(100):
                if not q.is_busy():
                    break
                time.sleep(0.05)
            finished = sm.project.jobs[0]
            self.assertIn(finished.error_code, ("MESH_E001", "MESH_E103"))
            self.assertEqual(finished.status, "failed")

    def test_run_with_valid_csv_silo_succeeds_and_writes_artefacts(self):
        """End-to-end happy path: register one CSV silo, run a weave,
        verify the job succeeds and writes weave.json + promoted.json."""
        sm = StateManager()
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "demo.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["id", "name", "email"])
                w.writerow(["1", "Alice", "alice@example.com"])
                w.writerow(["2", "Bob", "bob@example.com"])
            sm.project.silos.append({"name": "demo", "uri": f"csv:{csv_path}"})
            from mesh_silos.backend.jobs import JobQueue
            q = JobQueue(sm, out_dir=Path(td) / "jobs")
            job = q.submit_weave()
            for _ in range(100):
                if not q.is_busy():
                    break
                time.sleep(0.05)
            finished = sm.project.jobs[0]
            self.assertEqual(finished.status, "succeeded",
                f"job failed: {finished.error_code} {finished.error_message}")
            self.assertIsNotNone(finished.out_dir)
            out = Path(finished.out_dir)
            self.assertTrue((out / "weave.json").exists())
            self.assertTrue((out / "promoted.json").exists())


if __name__ == "__main__":
    unittest.main()