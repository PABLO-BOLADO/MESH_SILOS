"""The CLI <-> server link (B0).

A project the CLI has fully built — ``mesh_silos.json`` plus ``out/weave.json`` —
must be **readable through the server**, without re-registering a silo and
without weaving again by hand. Before this, the server's ``ProjectState`` was
populated *only* by ``POST /api/silos`` and its graph built *only* from a run the
server itself had served, so a project the CLI had woven answered
``/api/silos -> total: 0`` and ``/api/graph -> nodes: 0, edges: 0``
(``docs/APPLIANCE_AUDIT.md`` §2.1). The mesh was empty even though the program's
own CLI had just filled it.

Both halves of the contract are exercised against the **real CLI** and a **real
server process**, in subprocesses, so the test cannot pass by importing the
product's own helper and agreeing with itself:

  * the CLI writes the project (``silo add`` x2, ``weave``);
  * a fresh server process starts on it and is asked over HTTP.

The engines are the ones that need no server: CSV + CSV sharing an identifier
column. The live-server variants (Postgres, MySQL, Mongo) live in the opt-in
``tools/ci.py live`` suite, not here.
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

#: The server side of the contract, run in its own interpreter so importing the
#: backend here cannot perturb the session-wide ``state`` singleton that the
#: rest of the suite shares.
_SERVER_SCRIPT = textwrap.dedent(
    """
    import json, sys
    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app
    client = TestClient(app.app)
    payload = {
        "hydrated": app._hydrated,
        "silos": client.get("/api/silos").json(),
        "graph": client.get("/api/graph").json(),
        "overview": client.get("/api/overview").json(),
    }
    sys.stdout.write("<<<JSON>>>" + json.dumps(payload) + "<<<END>>>")
    """
)


def _run(argv: list[str], *, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=180
    )


def _base_env(tmp: Path) -> dict[str, str]:
    """Env for both subprocesses: no network hatch, system identity, isolated IO."""
    env = dict(os.environ)
    env.pop("MESH_ALLOW_NETWORK", None)
    env.pop("MESH_EGRESS_ALLOW", None)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["MESH_AUTH_MODE"] = "system"
    env["MESH_LLM_DISABLED"] = "1"
    env["MESH_CSRF_DISABLE"] = "1"
    env["MESH_AUTH_DB"] = str(tmp / "auth.sqlite")
    env["MESH_API_AUDIT_LOG"] = str(tmp / ".silos" / "api-audit.jsonl")
    return env


@pytest.fixture()
def cli_project(tmp_path: Path) -> dict:
    """A project the CLI builds: two CSV silos sharing an identifier + a weave."""
    project = tmp_path / "project"
    project.mkdir()
    dnis = [f"{i:08d}A" for i in range(1, 21)]
    names = [f"Cliente {i}" for i in range(len(dnis))]
    emails = [f"cliente{i}@example.es" for i in range(len(dnis))]

    bank = project / "bank.csv"
    bank.write_text(
        "dni,nombre,email\n"
        + "\n".join(f"{d},{n},{e}" for d, n, e in zip(dnis, names, emails))
        + "\n",
        encoding="utf-8",
    )
    crm = project / "crm.csv"
    crm.write_text(
        "dni,nombre,email,segmento\n"
        + "\n".join(
            f"{d},{n},{e},{'premium' if i % 2 else 'basico'}"
            for i, (d, n, e) in enumerate(zip(dnis, names, emails))
        )
        + "\n",
        encoding="utf-8",
    )

    env = _base_env(tmp_path)
    for name, path in (("bank", bank), ("crm", crm)):
        r = _run(
            [sys.executable, "-m", "mesh_silos", "silo", "add", str(path),
             "--name", name, "--project", str(project)],
            env=env, cwd=REPO,
        )
        assert r.returncode == 0, f"silo add failed:\n{r.stdout}\n{r.stderr}"

    r = _run(
        [sys.executable, "-m", "mesh_silos", "weave",
         "--project", str(project), "--out", str(project / "out" / "weave.json")],
        env=env, cwd=REPO,
    )
    assert r.returncode == 0, f"weave failed:\n{r.stdout}\n{r.stderr}"

    registry = project / "mesh_silos.json"
    weave = project / "out" / "weave.json"
    assert registry.exists(), "the CLI did not write mesh_silos.json"
    assert weave.exists(), "the CLI did not write out/weave.json"
    return {"project": project, "registry": registry, "weave": weave, "tmp": tmp_path}


def _server_on(project: Path, tmp: Path) -> dict:
    """Start the backend on ``project`` in a fresh process and read its answers."""
    env = _base_env(tmp)
    env["MESH_PROJECT_ROOT"] = str(project)
    env["MESH_DATA_ROOT"] = str(project)
    env["MESH_OUT_DIR"] = str(project / "out")
    env["MESH_DATA_ROOTS"] = str(project)
    r = _run([sys.executable, "-c", _SERVER_SCRIPT], env=env, cwd=REPO)
    assert r.returncode == 0, f"server process failed:\n{r.stdout}\n{r.stderr}"
    body = r.stdout.split("<<<JSON>>>", 1)[1].split("<<<END>>>", 1)[0]
    return json.loads(body)


class TestCliToServerLink:
    """The acceptance the front's Phase C depends on: a woven CLI project is served."""

    def test_hydration_reports_what_it_loaded(self, cli_project):
        data = _server_on(cli_project["project"], cli_project["tmp"])
        hyd = data["hydrated"]
        assert hyd["silos_added"] == 2, hyd
        assert hyd["registry"] == str(cli_project["registry"]), hyd
        assert hyd["weave"] == str(cli_project["weave"]), hyd

    def test_api_silos_is_not_empty_without_re_registering(self, cli_project):
        data = _server_on(cli_project["project"], cli_project["tmp"])
        silos = data["silos"]
        assert silos["total"] > 0, silos
        assert silos["total"] == 2, silos
        assert {s["name"] for s in silos["items"]} == {"bank", "crm"}

    def test_api_overview_counts_the_hydrated_silos(self, cli_project):
        data = _server_on(cli_project["project"], cli_project["tmp"])
        overview = data["overview"]
        assert len(overview["silos"]) == 2, overview
        assert {s["name"] for s in overview["silos"]} == {"bank", "crm"}
        assert overview["total_columns"] > 0, overview

    def test_api_graph_has_nodes_and_edges_without_weaving_again(self, cli_project):
        """The heart of B0: nodes > 0 and edges > 0 with no server-side weave."""
        data = _server_on(cli_project["project"], cli_project["tmp"])
        graph = data["graph"]
        assert graph["summary"]["tables"] > 0, graph["summary"]
        assert len(graph["nodes"]) > 0
        assert len(graph["edges"]) > 0, "the on-disk weave produced no graph edges"

    def test_graph_nodes_carry_an_engine(self, cli_project):
        """B0b: every node names the engine of the silo it came from."""
        data = _server_on(cli_project["project"], cli_project["tmp"])
        graph = data["graph"]
        engines = {n["engine"] for n in graph["nodes"]}
        assert engines == {"csv"}, engines
        assert graph["summary"]["engines"] == {"csv": graph["summary"]["tables"]}
        # The bridges list is the same node shape, so it carries the engine too.
        for bridge in graph["bridges"]:
            assert bridge["engine"] == "csv"
