"""C6 — per-route health, proven with a route that is genuinely down.

The interface used to derive a single ``unverified`` flag from **one** probe to
``/api/overview``: if ``/overview`` answered and ``/artifacts`` was down, every
page was reported verified while a panel was serving nothing. ``GET
/api/health/routes`` answers per route instead.

This test does not simulate the failure by mocking a boolean. It points the
crosswalk at a **corrupt** file, so ``/api/pairs`` and ``/api/graph`` really
break, and checks that the health report says so for exactly those routes while
``/api/overview`` stays healthy — and that the report flips back to healthy when
the file is good again.

Run in a **fresh subprocess** so mutating the process-wide state here cannot
perturb the rest of the suite.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

_SCRIPT = textwrap.dedent(
    """
    import json, os
    from pathlib import Path
    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app

    tmp = Path(os.environ["C6_DIR"])
    good = tmp / "good.json"
    bad = tmp / "bad.json"
    good.write_text(json.dumps({"by_promotion": {"MATCH": [{
        "left": {"silo": "a", "asset": "t", "column": "c"},
        "right": {"silo": "b", "asset": "u", "column": "d"},
        "promotion": "MATCH", "evidence": [], "best_score": 1.0,
    }]}}))
    bad.write_text("{ this is not json")

    c = TestClient(app.app, raise_server_exceptions=False)

    app._state.project.candidates_json_path = bad
    app._state.project.weave_json_path = bad
    down = c.get("/api/health/routes").json()
    pairs_status = c.get("/api/pairs").status_code
    overview_status = c.get("/api/overview").status_code

    app._state.project.candidates_json_path = good
    app._state.project.weave_json_path = good
    up = c.get("/api/health/routes").json()

    print("<<<JSON>>>" + json.dumps({
        "down": down,
        "up": up,
        "pairs_status_when_corrupt": pairs_status,
        "overview_status_when_corrupt": overview_status,
    }) + "<<<END>>>")
    """
)


@pytest.fixture(scope="module")
def report(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("c6")
    env = dict(os.environ)
    env.pop("MESH_ALLOW_NETWORK", None)
    env.pop("MESH_EGRESS_ALLOW", None)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["MESH_AUTH_MODE"] = "system"
    env["MESH_LLM_DISABLED"] = "1"
    env["C6_DIR"] = str(tmp)
    env["MESH_DATA_ROOT"] = str(tmp)
    env["MESH_DATA_ROOTS"] = str(tmp)
    env["MESH_PROJECT_ROOT"] = str(tmp)
    env["MESH_OUT_DIR"] = str(tmp / "out")
    env["MESH_AUTH_DB"] = str(tmp / "auth.sqlite")
    env["MESH_API_AUDIT_LOG"] = str(tmp / ".silos" / "api-audit.jsonl")
    r = subprocess.run([sys.executable, "-c", _SCRIPT], cwd=str(REPO), env=env,
                       capture_output=True, text=True, timeout=200)
    assert r.returncode == 0, f"subprocess failed:\n{r.stdout}\n{r.stderr}"
    return json.loads(r.stdout.split("<<<JSON>>>", 1)[1].split("<<<END>>>", 1)[0])


class TestRouteHealth:
    def test_shape_is_the_documented_contract(self, report):
        for key in ("ok", "checked", "unhealthy", "routes"):
            assert key in report["down"], report["down"]
        for entry in report["down"]["routes"]:
            assert set(entry) == {"path", "ok", "detail"}, entry
            assert isinstance(entry["ok"], bool)

    def test_one_downed_route_is_reported_and_others_stay_up(self, report):
        down = report["down"]
        by_path = {r["path"]: r for r in down["routes"]}
        # The corrupt crosswalk is the only failure.
        assert by_path["/api/pairs"]["ok"] is False, by_path["/api/pairs"]
        assert by_path["/api/graph"]["ok"] is False, by_path["/api/graph"]
        # Everything else is healthy: this is exactly what a single probe to
        # /api/overview could not express.
        assert by_path["/api/overview"]["ok"] is True, by_path["/api/overview"]
        assert by_path["/api/silos"]["ok"] is True
        assert by_path["/api/artifacts"]["ok"] is True
        assert down["ok"] is False
        assert down["unhealthy"] == 2, down

    def test_the_route_really_is_down(self, report):
        """The health report is not the only witness: the route itself breaks."""
        assert report["pairs_status_when_corrupt"] >= 500, report
        assert report["overview_status_when_corrupt"] == 200, report

    def test_health_recovers_when_the_route_recovers(self, report):
        up = report["up"]
        assert up["ok"] is True, up
        assert up["unhealthy"] == 0, up
        by_path = {r["path"]: r for r in up["routes"]}
        assert by_path["/api/pairs"]["ok"] is True
        assert by_path["/api/graph"]["ok"] is True
