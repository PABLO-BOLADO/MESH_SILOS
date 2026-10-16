"""B1 — the real-engine fixture weaves across engines and finds a bridge.

Builds :mod:`mesh_silos.fixtures.real_engines` (CSV + Parquet + SQLite, plus
DuckDB when its driver is present), registers every silo through the **API** with
its real URI (no ``data/`` prefix), weaves, and checks that:

  * there are at least two engines;
  * the weave produces pairs that **cross engines** (a CSV ``dni`` matched to a
    Parquet ``dni``), not just within-source pairs;
  * ``/api/graph`` reports at least one **bridge** — the SQLite ``puente`` table
    links a person key to a company key and so reaches two other silos.

The server runs in a **fresh subprocess** so registering silos here cannot
perturb the session-wide ``state`` singleton the rest of the suite shares.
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

from mesh_silos.fixtures.real_engines import ENGINES, build  # noqa: E402

_SERVER_SCRIPT = textwrap.dedent(
    """
    import json, os, sys, time
    from pathlib import Path
    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app

    root = Path(os.environ["REAL_ENGINES_DIR"])
    c = TestClient(app.app)

    candidates = [
        ("csv_bank", "csv", f"csv:clientes.csv"),
        ("parquet_ins", "parquet", f"parquet:polizas.parquet"),
        ("sqlite_erp", "sqlite", f"sqlite:erp.sqlite"),
    ]
    if (root / "analitica.duckdb").exists():
        candidates.append(("duckdb_analytics", "duckdb",
                           f"sqlalchemy+duckdb:///analitica.duckdb"))

    registered, skipped = [], {}
    for name, engine, uri in candidates:
        r = c.post("/api/silos", json={"name": name, "uri": uri})
        if r.status_code == 201:
            registered.append({"name": name, "engine": engine})
        else:
            skipped[engine] = {"uri": uri, "status": r.status_code, "body": r.text[:200]}

    c.post("/api/jobs/weave")
    status = "unknown"
    for _ in range(240):
        jobs = c.get("/api/jobs").json()
        if jobs and jobs[0]["status"] in ("succeeded", "failed"):
            status = jobs[0]["status"]
            break
        time.sleep(0.25)

    silos = c.get("/api/silos").json()
    graph = c.get("/api/graph").json()
    pairs = c.get("/api/pairs?limit=1000").json()
    eng = {n["id"]: n["engine"] for n in graph["nodes"]}
    cross = sum(1 for e in graph["edges"] if eng.get(e["left"]) != eng.get(e["right"]))
    print("<<<JSON>>>" + json.dumps({
        "registered": registered,
        "skipped": skipped,
        "weave_status": status,
        "silos_total": silos["total"],
        "pairs_total": pairs["total"],
        "graph": graph["summary"],
        "cross_engine_edges": cross,
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "bridges": len(graph["bridges"]),
    }) + "<<<END>>>")
    """
)


def _server_on(root: Path) -> dict:
    env = dict(os.environ)
    env.pop("MESH_ALLOW_NETWORK", None)
    env.pop("MESH_EGRESS_ALLOW", None)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["MESH_AUTH_MODE"] = "system"
    env["MESH_LLM_DISABLED"] = "1"
    env["MESH_CSRF_DISABLE"] = "1"
    env["REAL_ENGINES_DIR"] = str(root)
    env["MESH_DATA_ROOT"] = str(root)
    env["MESH_DATA_ROOTS"] = str(root)
    env["MESH_PROJECT_ROOT"] = str(root)
    env["MESH_OUT_DIR"] = str(root / "out")
    env["MESH_AUTH_DB"] = str(root / "auth.sqlite")
    env["MESH_API_AUDIT_LOG"] = str(root / ".silos" / "api-audit.jsonl")
    r = subprocess.run([sys.executable, "-c", _SERVER_SCRIPT], cwd=str(REPO),
                       env=env, capture_output=True, text=True, timeout=400)
    assert r.returncode == 0, f"server process failed:\n{r.stdout}\n{r.stderr}"
    return json.loads(r.stdout.split("<<<JSON>>>", 1)[1].split("<<<END>>>", 1)[0])


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> dict:
    out = tmp_path_factory.mktemp("real-engines")
    manifest = build(out)
    data = _server_on(out)
    return {"manifest": manifest, "server": data}


class TestRealEngineFixture:
    def test_the_builder_reports_what_it_built(self, built):
        manifest = built["manifest"]
        assert set(manifest["engines"]) >= {"csv", "parquet", "sqlite"}, manifest
        assert manifest["common_key"] == "dni"
        # Never silently drop an engine: whichever one was not built is named.
        assert set(manifest["engines"]) | set(manifest["skipped"]) == set(ENGINES)

    def test_engines_registered_through_the_api(self, built):
        server = built["server"]
        engines = {s["engine"] for s in server["registered"]}
        assert engines >= {"csv", "parquet", "sqlite"}, server["registered"]
        assert server["silos_total"] >= 3

    def test_the_weave_succeeds(self, built):
        assert built["server"]["weave_status"] == "succeeded", built["server"]

    def test_pairs_cross_engines(self, built):
        server = built["server"]
        assert server["pairs_total"] > 0, server
        assert server["cross_engine_edges"] >= 1, server

    def test_a_bridge_is_found(self, built):
        server = built["server"]
        assert server["nodes"] > 0, server
        assert server["edges"] > 0, server
        assert server["bridges"] >= 1, server
