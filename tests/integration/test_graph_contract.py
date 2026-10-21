"""The `/api/graph` contract that `/map` reads, pinned in both directions (B13.2).

## Why this route and not `/review` or `/intake`

`/map` is the page that has moved most: K1 added the database-level projection,
B0b added `engine`, and `db_links` were folded client-side. It is also the page
with two consumers (`silo-map.tsx` and `map-table.tsx`) reading the same payload
for different purposes, so a field that changes shape breaks two things in two
different ways — one draws nothing, the other lists the wrong rows.

`/api/audit` had a contract test and these three did not (it is on
`docs/ROADMAP.md`'s Next list). This is that test for the busiest of them.

## What is asserted, and why each assertion earns its place

1. **The key set, in both directions.** A key the frontend reads and the server
   stopped sending is a broken screen; a key the server sends and the frontend
   does not read is drift waiting to become a defect. Both directions fail here,
   the same way `test_zz_audit_and_time_contract.py` pins `/api/audit`.
2. **Every edge endpoint resolves to a node.** `deriveDbLinks` (silo-map.tsx)
   builds `byId` from `graph.nodes` and **skips** an edge whose endpoint is
   missing — silently, because skipping is what a `continue` does. On a truncated
   edge list the nodes must still be complete, so this has to hold with
   `max_edges` set too.
3. **`row_count` is `-1`, never `0`, when the silo reported nothing.** The
   frontend's own type says so, and a `0` would render "0 rows" over a table
   nobody counted.
4. **`bridges` is complete when `edges` is cut**, which is what the payload's
   docstring promises and what makes `edges_truncated` honest.

## Why a subprocess

Same reason as `test_route_health.py`: importing the backend here perturbs the
session-wide state singleton the rest of the suite shares. A payload produced by
a real `TestClient` against a real woven project is the only thing that can prove
the *wire* shape rather than the builder's.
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

#: Keys `frontend/lib/types.ts::RelationshipGraph` declares. Literal on purpose:
#: a test that parses its expectation out of the file under test cannot notice
#: that file changing. When this list and the TypeScript diverge, the failure is
#: the reminder to update both — which is the whole point.
GRAPH_KEYS = {
    "nodes",
    "edges",
    "bridges",
    "edges_truncated",
    "summary",
    "databases",
    "db_edges",
}

#: Keys `frontend/lib/types.ts::RelationshipGraph` declares as **optional**. A
#: key here may be present or absent; it may never be joined by a third spelling.
GRAPH_KEYS_OPTIONAL = {"held_back"}

NODE_KEYS = {
    "id",
    "silo",
    "schema",
    "asset",
    "columns",
    "concepts",
    "silos_reached",
    "is_bridge",
    "row_count",
}

EDGE_KEYS = {"left", "right", "concept", "promotion", "score", "evidence"}

SUMMARY_KEYS = {"tables", "silos", "edges", "bridges", "held_back", "concepts"}

_SCRIPT = textwrap.dedent(
    """
    import json, os, subprocess, sys
    from pathlib import Path

    root = Path(os.environ["PROBE_DIR"])
    data = root / "data"
    project = root / "project"
    data.mkdir(parents=True, exist_ok=True)
    project.mkdir(parents=True, exist_ok=True)

    # A **real** weave, through the CLI, because the graph is built from the
    # promoted pairs by the same route model the SQL/dbt exporters use — a
    # hand-written `weave.json` produces an empty graph, and an empty graph would
    # let every key assertion pass while proving nothing `[M]`.
    dnis = [f"{i:08d}A" for i in range(1, 21)]
    (data / "clientes.csv").write_text(
        "dni,nombre\\n" + "\\n".join(f"{d},Cliente {i}" for i, d in enumerate(dnis, 1)) + "\\n",
        encoding="utf-8")
    (data / "crm.csv").write_text(
        "dni,segmento\\n" + "\\n".join(
            f"{d},{'premium' if i % 2 else 'basico'}" for i, d in enumerate(dnis, 1)) + "\\n",
        encoding="utf-8")

    cli_env = dict(os.environ)
    cli_env.update({"MESH_ALLOW_NETWORK": "1", "MESH_LLM_DISABLED": "1",
                    "MESH_DATA_ROOT": str(data), "MESH_DATA_ROOTS": str(data),
                    "PYTHONPATH": os.environ["PYTHONPATH"]})
    for name in ("clientes", "crm"):
        done = subprocess.run(
            [sys.executable, "-m", "mesh_silos", "silo", "add", str(data / f"{name}.csv"),
             "--name", name, "--project", str(project)],
            env=cli_env, capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stdout + done.stderr
    out = project / "out"
    done = subprocess.run(
        [sys.executable, "-m", "mesh_silos", "weave", "--project", str(project),
         "--out", str(out / "weave.json")],
        env=cli_env, capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stdout + done.stderr

    # Point the served state at that run **by importing the backend after it
    # exists**: `hydrate_project_state()` runs at import and reads
    # `$MESH_PROJECT_ROOT`, which is exactly what the launcher does. Assigning
    # the state by hand produced an empty graph on the first attempt `[M]`.
    os.environ["MESH_PROJECT_ROOT"] = str(project)
    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app
    app.hydrate_project_state()

    c = TestClient(app.app, raise_server_exceptions=False)
    full = c.get("/api/graph").json()
    cut = c.get("/api/graph", params={"max_edges": 0}).json()

    print("<<<JSON>>>" + json.dumps({"full": full, "cut": cut,
                                     "status": c.get("/api/graph").status_code}) + "<<<END>>>")
    """
)


@pytest.fixture(scope="module")
def graph(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("graph-contract")
    env = dict(os.environ)
    env.pop("MESH_ALLOW_NETWORK", None)
    env.pop("MESH_EGRESS_ALLOW", None)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["MESH_AUTH_MODE"] = "system"  # the subject is the payload, not the login
    env["MESH_LLM_DISABLED"] = "1"
    env["MESH_CSRF_DISABLE"] = "1"
    env["MESH_BOOTSTRAP_USER"] = ""
    env["MESH_BOOTSTRAP_PASSWORD"] = ""
    env["MESH_DATA_ROOT"] = str(tmp)
    env["MESH_DATA_ROOTS"] = str(tmp)
    env["MESH_PROJECT_ROOT"] = str(tmp)
    env["MESH_OUT_DIR"] = str(tmp / "out")
    env["MESH_AUTH_DB"] = str(tmp / "auth.sqlite")
    env["MESH_API_AUDIT_LOG"] = str(tmp / ".silos" / "api-audit.jsonl")
    env["PROBE_DIR"] = str(tmp)
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT], cwd=str(REPO), env=env,
        capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, f"probe failed:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout.split("<<<JSON>>>", 1)[1].split("<<<END>>>", 1)[0])


class TestTheKeySet:
    def test_the_top_level_keys_are_exactly_what_the_frontend_declares(self, graph):
        assert graph["status"] == 200
        got = set(graph["full"])
        assert GRAPH_KEYS <= got, (
            f"missing: {sorted(GRAPH_KEYS - got)}. A key the frontend reads and the "
            "server stopped sending is a broken screen. "
            "frontend/lib/types.ts::RelationshipGraph."
        )
        assert got <= GRAPH_KEYS | GRAPH_KEYS_OPTIONAL, (
            f"extra: {sorted(got - GRAPH_KEYS - GRAPH_KEYS_OPTIONAL)}. A key the server "
            "sends and nothing declares is drift waiting to become a defect: either "
            "the frontend reads it (then declare it there) or it should not travel."
        )

    def test_a_node_carries_the_fields_the_map_reads(self, graph):
        nodes = graph["full"]["nodes"]
        assert nodes, "the probe produced no nodes, so nothing about nodes was proven"
        for node in nodes:
            assert set(node) >= NODE_KEYS, (sorted(set(node)), sorted(NODE_KEYS))

    def test_a_node_may_carry_engine(self, graph):
        """Optional on the frontend's own terms, so it is not asserted present."""
        for node in graph["full"]["nodes"]:
            assert set(node) <= NODE_KEYS | {"engine"}, sorted(set(node))

    def test_an_edge_carries_the_fields_the_map_reads(self, graph):
        edges = graph["full"]["edges"]
        assert edges, "no edges, so the edge shape was not proven"
        for edge in edges:
            assert set(edge) >= EDGE_KEYS, (sorted(set(edge)), sorted(EDGE_KEYS))

    def test_the_summary_carries_the_counts_the_legend_renders(self, graph):
        summary = graph["full"]["summary"]
        assert set(summary) >= SUMMARY_KEYS, (sorted(set(summary)), sorted(SUMMARY_KEYS))


class TestTheGraphIsNavigable:
    def test_every_edge_endpoint_resolves_to_a_node(self, graph):
        """`deriveDbLinks` silently `continue`s on an unknown id.

        An edge to a node that is not in the list is a link the map drops without
        saying so — the count on screen and the count in the payload then differ
        and neither is obviously wrong.
        """
        ids = {n["id"] for n in graph["full"]["nodes"]}
        dangling = [
            (e["left"], e["right"]) for e in graph["full"]["edges"]
            if e["left"] not in ids or e["right"] not in ids
        ]
        assert dangling == [], f"{len(dangling)} edge(s) point at an unknown node: {dangling[:5]}"

    def test_the_truncated_payload_keeps_its_nodes(self, graph):
        """`max_edges=0` cuts the edges; nodes and bridges are still complete."""
        cut = graph["cut"]
        assert cut["edges"] == [], cut["edges"]
        assert cut["edges_truncated"] is True, cut["edges_truncated"]
        assert len(cut["nodes"]) == len(graph["full"]["nodes"]), (
            len(cut["nodes"]), len(graph["full"]["nodes"])
        )
        assert len(cut["bridges"]) == len(graph["full"]["bridges"])

    def test_the_truncated_payload_still_navigates(self, graph):
        """The same invariant on the cut payload: it is the one a page sees."""
        ids = {n["id"] for n in graph["cut"]["nodes"]}
        for node in graph["cut"]["bridges"]:
            assert node["id"] in ids, (
                f"bridge {node['id']} is not in `nodes`, so the map can draw a line "
                "to a node it does not have"
            )


class TestTheNumbersMeanWhatTheySay:
    def test_row_count_is_an_int_and_never_null(self, graph):
        """`-1` marks "not counted"; a `null` would render as `NaN` rows.

        The `-1` path itself cannot be produced by this fixture and is not
        pretended to be: a CSV silo always reports its row count (both here say
        `20`), so the sentinel is asserted where it is decided — on the builder,
        in the next test.
        """
        for node in graph["full"]["nodes"]:
            assert isinstance(node["row_count"], int), node
            assert node["row_count"] >= -1, node

    def test_the_builder_turns_a_missing_count_into_minus_one(self):
        """The sentinel, at the place that chooses it.

        `types.ts::GraphNode.row_count` documents "rows, or `-1` when the silo
        never reported a count". A `0` there would render "0 rows" over a table
        nobody counted — a wrong number rather than an absent one. `-1` is the
        field's default, so a caller that supplies no count gets it.
        """
        from mesh_silos.matching.relationship_graph import GraphNode

        node = GraphNode(id="s.t", silo="s", schema="", asset="t")
        payload = node.to_dict()
        assert payload["row_count"] == -1, payload
        assert payload["is_bridge"] is False, payload
        # And `is_bridge` is derived, not stored: two other silos reached is the
        # documented threshold, one is not.
        one = GraphNode(id="s.t", silo="s", schema="", asset="t", silos_reached=("s", "a"))
        two = GraphNode(
            id="s.t", silo="s", schema="", asset="t", silos_reached=("s", "a", "b")
        )
        assert one.to_dict()["is_bridge"] is False
        assert two.to_dict()["is_bridge"] is True

    def test_the_summary_counts_the_arrays_it_names(self, graph):
        full = graph["full"]
        summary = full["summary"]
        assert summary["tables"] == len(full["nodes"]), (summary["tables"], len(full["nodes"]))
        assert summary["edges"] == len(full["edges"]), (summary["edges"], len(full["edges"]))
        assert summary["bridges"] == len(full["bridges"])
        assert summary["silos"] == len({n["silo"] for n in full["nodes"]})

    def test_the_database_level_projection_agrees_with_its_own_breakdown(self, graph):
        """`direct + via_bridge` equals the rows in `db_edges`, as the docstring says."""
        full = graph["full"]
        breakdown = full["summary"]["db_edges"]
        assert sum(breakdown.values()) == len(full["db_edges"]), (breakdown, len(full["db_edges"]))
        kinds = {edge["kind"] for edge in full["db_edges"]}
        assert kinds <= {"direct", "via_bridge"}, kinds
