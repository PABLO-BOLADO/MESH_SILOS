"""End-to-end integration test of the MESH_SILOS FastAPI backend.

This is the test that answers "is the backend actually wired to the
real pipeline, or does it only work against fixtures?". Every endpoint
is exercised against a real weave produced by the real orchestrator
over real files on disk.

Unlike the unit tests, this does NOT stub ``mesh_silos.matching.weave``: the
point is to prove that ``POST /jobs/weave`` actually runs the workers
and that ``GET /pairs`` then serves the results.

Run with::

    python -m pytest tests/integration/test_backend_e2e.py -v

Requires fastapi + httpx + pyyaml (all in the runtime extra).
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

# The backend installs an air-gap guard at import time. We do not need
# outbound sockets, so we leave the guard on — that is the production
# configuration and the tests should exercise it.
os.environ.setdefault("MESH_CSRF_DISABLE", "1")
os.environ.setdefault("MESH_OUT_DIR", str(REPO / "out" / "_integration_api"))
os.environ.setdefault("MESH_LLM_DISABLED", "1")
# Deterministic test credentials. Setting these explicitly means the
# tests never depend on (or trip over) the random bootstrap path.
os.environ.setdefault("MESH_BOOTSTRAP_USER", "integration-admin")
os.environ.setdefault("MESH_BOOTSTRAP_PASSWORD", "integration-password-9f3a")
os.environ.setdefault("MESH_API_SECRET", "integration-secret-not-for-production")
# Isolate the auth DB from any real deployment on this machine.
os.environ.setdefault("MESH_AUTH_DB",
                      str(REPO / "out" / "_integration_api" / "auth.sqlite"))
# v0.6.1: do NOT set MESH_ALLOW_NETWORK here.
#
# mesh_silos.backend.app installs an air-gap guard at *import* time that patches
# socket.create_connection. A previous version of this module set
# MESH_ALLOW_NETWORK=0 at module scope, which — because integration
# tests run before unit tests — armed that guard for the whole pytest
# process and broke the launcher end-to-end suite (its free-port probe
# and its HTTP client both need real sockets). The TestClient used
# here does not open sockets, so the honest value is "leave it to the
# process that owns it".
#
# The air-gap posture itself is asserted by
# tests/integration/test_production_regressions.py against
# /healthz/deep, without touching global socket state.

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

#: Env vars this module sets, restored after the module finishes.
_MANAGED_ENV = (
    "MESH_CSRF_DISABLE",
    "MESH_OUT_DIR",
    "MESH_LLM_DISABLED",
    "MESH_BOOTSTRAP_USER",
    "MESH_BOOTSTRAP_PASSWORD",
    "MESH_API_SECRET",
    "MESH_AUTH_DB",
    "MESH_DATA_ROOTS",
    "MESH_DATA_ROOT",
)


@pytest.fixture(scope="module", autouse=True)
def _restore_env():
    """Put back every env var this module touched.

    Env is process-global; leaking it into later test modules produces
    failures that look like product bugs but are not. This is the same
    class of defect as the one it guards against in the launcher tests.
    """
    saved = {k: os.environ.get(k) for k in _MANAGED_ENV}
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


# ---------------------------------------------------------------------------
# Fixture: a small two-silo world with genuinely shared customers.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def world(tmp_path_factory) -> dict:
    """Two silos sharing customers, so a correct matcher must link them."""
    root = tmp_path_factory.mktemp("silos-e2e")

    # The silo files live in a pytest tmpdir, outside ./data. Declare it
    # as an allowed data root — exactly what an operator does with
    # MESH_DATA_ROOT / MESH_DATA_ROOTS. _validate_uri reads this at
    # request time, so setting it here (before the first API call) is
    # enough.
    os.environ["MESH_DATA_ROOTS"] = str(root)

    dnis = ["12345678A", "23456789B", "34567890C", "45678901D",
            "56789012E", "67890123F", "78901234G", "89012345H",
            "90123456J", "11234567K", "21234567L", "31234567M",
            "41234567N", "51234567P", "61234567Q", "71234567R"]
    names = [f"Cliente {i}" for i in range(len(dnis))]

    # Silo A: sqlite
    a = root / "bank_a.sqlite"
    conn = sqlite3.connect(a)
    conn.execute("CREATE TABLE clientes (dni TEXT, nombre TEXT, "
                 "email TEXT, iban TEXT)")
    for dni, nombre in zip(dnis, names):
        conn.execute("INSERT INTO clientes VALUES (?,?,?,?)",
                     (dni, nombre,
                      f"{nombre.lower().replace(' ', '.')}@a.example",
                      f"ES{dni[:20]:0<20}"))
    conn.commit()
    conn.close()

    # Silo B: csv
    b = root / "crm.csv"
    with b.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["nif", "nombre_completo", "correo"])
        for dni, nombre in zip(dnis, names):
            w.writerow([dni, nombre,
                        f"{nombre.lower().replace(' ', '.')}@a.example"])

    return {"root": root, "sqlite": a, "csv": b, "dnis": dnis}


@pytest.fixture(scope="module")
def client(world) -> TestClient:
    from mesh_silos.backend.app import app

    # The API state is a module-level singleton shared by every test in
    # this process. Another integration module may have registered its
    # own silos before us; without a reset, GET /pairs would return
    # their data too and the "no fixture leakage" assertion below would
    # fail for reasons that have nothing to do with this module.
    import mesh_silos.backend.app as app_mod
    app_mod._state.reset()

    with TestClient(app) as c:
        # The API is authenticated in production, so the test suite must
        # authenticate too. Logging in here proves the whole auth path
        # (argon2 verify -> token issue -> bearer auth) works.
        r = c.post("/api/auth/token", json={
            "username": os.environ["MESH_BOOTSTRAP_USER"],
            "password": os.environ["MESH_BOOTSTRAP_PASSWORD"],
        })
        assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
        token = r.json()["access_token"]
        c.headers.update({"Authorization": f"Bearer {token}"})
        yield c
        app_mod._state.reset()


def _register_silos(c: TestClient, world: dict) -> None:
    r = c.post("/api/silos", json={"name": "bank_a",
                               "uri": f"sqlite:{world['sqlite']}"})
    assert r.status_code in (200, 201), r.text
    r = c.post("/api/silos", json={"name": "crm",
                               "uri": f"csv:{world['csv']}"})
    assert r.status_code in (200, 201), r.text


def _weave_and_wait(c: TestClient, timeout: float = 120) -> None:
    """Kick off a weave and block until it settles.

    Raises rather than returning a status, so a caller cannot go on to assert
    things about a graph that was never built.
    """
    r = c.post("/api/jobs/weave")
    assert r.status_code in (200, 202), r.text
    job_id = r.json()["id"]

    deadline = time.time() + timeout
    state = None
    while time.time() < deadline:
        j = c.get(f"/api/jobs/{job_id}")
        if j.status_code == 200:
            state = j.json().get("status")
            if state in {"succeeded", "failed", "error", "done"}:
                break
        time.sleep(0.25)
    assert state in {"succeeded", "done"}, f"weave did not succeed, latest status={state}"


@pytest.fixture(scope="module")
def woven(client: TestClient, world: dict) -> TestClient:
    """A registered, woven graph — shared by every test that reads pairs.

    Module-scoped so the weave happens once, and *explicitly* depended on so
    the pair tests do not inherit state from whichever test happened to run
    first. The module previously relied on that ordering: `TestWeavePipeline`
    registered and wove, and `TestNoFixtureLeakage` below it asserted over the
    leftovers.
    """
    _register_silos(client, world)
    _weave_and_wait(client)

    r = client.get("/api/pairs?limit=1000")
    assert r.status_code == 200, r.text
    assert r.json()["total"] > 0, "the weave produced no candidate pairs"
    return client


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestSecurityFirst:
    """These must pass before anything else is meaningful."""

    def test_security_headers_present(self, client: TestClient):
        r = client.get("/healthz")
        assert "content-security-policy" in r.headers
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert "strict-transport-security" in r.headers

    def test_path_traversal_is_blocked(self, client: TestClient, world):
        r = client.post("/api/silos", json={
            "name": "evil",
            "uri": f"csv:{world['root'] / '..' / '..' / 'etc' / 'passwd'}",
        })
        assert r.status_code in (400, 403, 422), r.text

    def test_unknown_scheme_is_rejected(self, client: TestClient, world):
        r = client.post("/api/silos", json={
            "name": "evil", "uri": f"ftp://{world['csv']}"})
        assert r.status_code in (400, 403, 422), r.text

    def test_oversized_body_is_rejected(self, client: TestClient):
        # 6 MiB of junk exceeds the 5 MiB default limit.
        payload = {"name": "x" * (6 * 1024 * 1024), "uri": "csv:x.csv"}
        r = client.post("/api/silos", json=payload)
        assert r.status_code in (413, 422, 400), r.status_code


class TestHealthAndMetrics:
    def test_healthz(self, client: TestClient):
        r = client.get("/healthz")
        assert r.status_code == 200

    def test_metrics_endpoint_exposes_prometheus(self, client: TestClient):
        r = client.get("/metrics")
        assert r.status_code == 200
        assert "mesh_silos_" in r.text

    def test_deep_healthcheck_reports_structure(self, client: TestClient):
        r = client.get("/healthz/deep")
        assert r.status_code == 200
        body = r.json()
        assert "checks" in body


class TestWeavePipeline:
    """The core claim: the API runs the real orchestrator."""

    def test_register_then_weave_then_pairs(self, woven: TestClient, world):
        client = woven
        r = client.get("/api/silos")
        assert r.status_code == 200
        # Paged envelope since v0.8.67; the catalogue is
        # `/api/silos/{name}/assets` now.
        names = {s["name"] for s in r.json()["items"]}
        assert {"bank_a", "crm"} <= names, names

        # The `woven` fixture has already run a weave to completion. What
        # this test adds is the assertion that the endpoint serves REAL pairs
        # produced by it — not fixtures.
        r = client.get("/api/pairs?limit=200")
        assert r.status_code == 200
        body = r.json()
        assert "items" in body and "total" in body, body.keys()
        items = body["items"]
        assert len(items) > 0, "weave produced no candidate pairs"

        # Every item must carry a promotion and evidence list.
        for it in items[:20]:
            assert "promotion" in it
            assert isinstance(it.get("evidence"), list)
            assert "left" in it and "right" in it

    def test_dni_columns_are_promoted_to_match(self, woven: TestClient):
        """The join we know is real must actually be promoted."""
        r = woven.get("/api/pairs?limit=500&promotion=MATCH")
        assert r.status_code == 200
        matches = r.json()["items"]
        assert matches, "no MATCH pairs promoted for a known-good join"

        pairs_seen = {
            (m["left"]["column"].lower(), m["right"]["column"].lower())
            for m in matches
        }
        # dni (sqlite) <-> nif (csv) is the ground-truth join.
        joined = [
            p for p in pairs_seen
            if ("dni" in p and "nif" in p)
        ]
        assert joined, (
            f"dni<->nif not promoted to MATCH; saw {pairs_seen}")

    # -----------------------------------------------------------------------
    # The verdict filter takes a SET, not one value.
    #
    # The review queue's unit of work is "everything a human still has to look
    # at", which is three promotions. Asking one at a time and concatenating
    # pages would put the caller back to arithmetic on `offset` — the exact
    # reasoning recorded in `mesh_silos/backend/app.py::pairs`.
    # -----------------------------------------------------------------------

    def test_promotion_filter_accepts_a_comma_separated_set(self, woven: TestClient):
        body = woven.get("/api/pairs?limit=1000&promotion=MATCH,CANDIDATE_LIKELY,NO").json()
        singles = sum(
            woven.get(f"/api/pairs?limit=1000&promotion={p}").json()["total"]
            for p in ("MATCH", "CANDIDATE_LIKELY", "NO")
        )
        assert body["total"] == singles, (
            "filtering on the set must equal the sum of the members — a set "
            "filter that drops or duplicates rows is worse than no filter"
        )
        assert body["items"], "the filter matched nothing, so it proved nothing"
        assert all(
            item["promotion"] in ("MATCH", "CANDIDATE_LIKELY", "NO")
            for item in body["items"]
        )

    def test_the_promotion_set_is_a_subset_of_the_unfiltered_total(self, woven: TestClient):
        unfiltered = woven.get("/api/pairs?limit=1000").json()["total"]
        filtered = woven.get("/api/pairs?limit=1000&promotion=MATCH,NO").json()["total"]
        assert 0 < filtered <= unfiltered

    def test_one_promotion_still_means_exactly_that_one(self, woven: TestClient):
        """Back-compat: adding set support must not widen a single value."""
        one = woven.get("/api/pairs?limit=1000&promotion=MATCH").json()
        assert one["total"] == woven.get("/api/pairs?limit=1000&promotion=MATCH,").json()["total"]
        assert one["items"], "no MATCH pairs — the assertion below would be vacuous"
        assert all(item["promotion"] == "MATCH" for item in one["items"])

    def test_limit_is_clamped_to_the_documented_cap(self, woven: TestClient):
        """`limit` is clamped at 1000, which is what makes callers' 1000 meaningful.

        Every screen asks for `limit=1000` to mean "all of it". If the cap
        moved, those screens would silently go back to showing a fraction —
        which is the defect this whole section exists to catch.
        """
        body = woven.get("/api/pairs?limit=99999").json()
        assert body["limit"] == 1000, body["limit"]

    # -----------------------------------------------------------------------
    # The Overview and the Crosswalk must count the SAME set of pairs.
    #
    # `/api/overview` used to publish `promotion_counts` summed over every job
    # the process had run, while `/api/pairs` serves only the latest run's
    # crosswalk (each job overwrites `candidates_json_path`). With two runs the
    # Overview reported twice the pairs the Crosswalk listed, and "N pairs the
    # orchestrator would not commit on" contradicted the review queue one click
    # away. Nothing threw; both screens were internally consistent.
    # -----------------------------------------------------------------------

    def test_overview_verdict_counts_agree_with_the_crosswalk(self, woven: TestClient):
        overview = woven.get("/api/overview").json()
        pairs_total = woven.get("/api/pairs?limit=1000").json()["total"]
        counted = sum(overview["promotion_counts"].values())
        assert counted == pairs_total, (
            f"the Overview counts {counted} pairs and the Crosswalk lists "
            f"{pairs_total}. One of them is describing a different run."
        )

    def test_a_second_run_does_not_inflate_the_overview(self, woven: TestClient):
        """Re-woven, the pairs are the same set — the counts must not grow."""
        before = woven.get("/api/overview").json()
        before_pairs = woven.get("/api/pairs?limit=1000").json()["total"]

        _weave_and_wait(woven)

        after = woven.get("/api/overview").json()
        after_pairs = woven.get("/api/pairs?limit=1000").json()["total"]

        assert after_pairs == before_pairs, (
            "the same silos over the same files produced a different number of "
            "pairs on the second run"
        )
        assert sum(after["promotion_counts"].values()) == after_pairs, (
            "the headline figures drifted from the crosswalk after a re-run — "
            "this is the cumulative-vs-latest confusion coming back"
        )
        assert after["runs_counted"] > before["runs_counted"], (
            "runs_counted did not advance, so the two scopes cannot be told apart"
        )
        # The lifetime figure is larger on purpose: a pair scored twice counts
        # twice. It is a measure of work done, not of pairs found.
        assert after["promotion_counts_cumulative"]["MATCH"] == (
            before["promotion_counts_cumulative"]["MATCH"]
            + after["promotion_counts"]["MATCH"]
        ), "the cumulative figure stopped accumulating"
        assert (
            after["promotion_counts_scope"]
            and "latest run" in after["promotion_counts_scope"]
        ), "the endpoint no longer names the scope of its headline figure"


class TestRelationshipGraph:
    """``GET /api/graph`` — the crosswalk seen as tables, with the bridges.

    The column views answer "which columns look the same". This endpoint
    answers the question a steward asks instead: "which **tables** join these
    silos, and is any of them standing between two silos?" Both must be true
    of the same weave, so the assertions below cross-check the graph against
    ``/api/pairs`` rather than against a second computation.
    """

    def test_graph_is_served_and_shape_is_stable(self, woven: TestClient):
        r = woven.get("/api/graph")
        assert r.status_code == 200, r.text
        body = r.json()
        for key in ("nodes", "edges", "bridges", "edges_truncated", "summary"):
            assert key in body, f"GET /api/graph stopped reporting {key}"
        assert body["summary"]["tables"] > 0, "the weave produced no tables"

    def test_every_graph_node_is_one_of_our_two_silos(self, woven: TestClient):
        body = woven.get("/api/graph").json()
        silos = {n["silo"] for n in body["nodes"]}
        assert silos <= {"bank_a", "crm"}, f"unexpected silos in the graph: {silos}"

    def test_node_ids_carry_the_schema_when_there_is_one(self, woven: TestClient):
        # A node id is ``silo[.schema].asset``; the same value must be
        # reproducible from the node's own fields, or the id is decoration.
        for node in woven.get("/api/graph").json()["nodes"]:
            expected = ".".join(p for p in (node["silo"], node["schema"], node["asset"]) if p)
            assert node["id"] == expected, f"{node['id']} != {expected}"

    def test_edges_agree_with_the_promoted_pairs(self, woven: TestClient):
        """An edge exists only where a promoted pair joins the two tables.

        This is the assertion that keeps the two views honest: if the graph
        invented an edge, it would claim a relationship the crosswalk does not
        have.
        """
        graph = woven.get("/api/graph").json()
        pairs = woven.get("/api/pairs?limit=1000&promotion=MATCH,CANDIDATE_LIKELY").json()

        def table_of(ref: dict) -> str:
            return ".".join(p for p in (ref["silo"], ref.get("schema", ""), ref["asset"]) if p)

        real = {
            tuple(sorted((table_of(p["left"]), table_of(p["right"]))))
            for p in pairs["items"]
        }
        for edge in graph["edges"]:
            key = tuple(sorted((edge["left"], edge["right"])))
            if key[0] != key[1]:
                assert key in real, f"graph edge {key} has no promoted pair behind it"

    def test_bridge_tables_are_the_ones_reaching_two_silos(self, woven: TestClient):
        """A bridge must reach ≥2 silos other than its own — no more, no less.

        Recomputing the rule from the payload is what makes this a check on
        the endpoint rather than a restatement of it.
        """
        body = woven.get("/api/graph").json()
        edges = body["edges"]
        if body["edges_truncated"]:
            pytest.skip("edges truncated, so reachability cannot be recomputed")
        silo_of = {n["id"]: n["silo"] for n in body["nodes"]}
        reached: dict[str, set[str]] = {n["id"]: set() for n in body["nodes"]}
        for e in edges:
            reached[e["left"]].add(silo_of[e["right"]])
            reached[e["right"]].add(silo_of[e["left"]])
        expected = {
            tid
            for tid, others in reached.items()
            if len(others - {silo_of[tid]}) >= 2
        }
        assert {b["id"] for b in body["bridges"]} == expected

    def test_two_silos_cannot_produce_a_bridge(self, woven: TestClient):
        """Structural truth, asserted rather than assumed.

        This world has exactly two silos, and a bridge is a table reaching two
        silos *other than its own* — which two silos cannot supply. So the
        bridge list here must be empty, and the bridge tests in this class are
        verifying agreement and shape, not a bridge. The positive cases live in
        ``tests/unit/test_relationship_graph.py``, where a third silo can be
        built.
        """
        body = woven.get("/api/graph").json()
        assert {n["silo"] for n in body["nodes"]} == {"bank_a", "crm"}
        assert body["bridges"] == []

    def test_bridges_are_never_truncated_even_when_edges_are(self, woven: TestClient):
        """The bridge list is the answer; it may not fall off a page."""
        full = woven.get("/api/graph?max_edges=1000000").json()
        cut = woven.get("/api/graph?max_edges=0").json()
        assert cut["edges"] == []
        assert cut["edges_truncated"] is True
        assert [b["id"] for b in cut["bridges"]] == [b["id"] for b in full["bridges"]]

    def test_every_bridge_is_marked_as_one_in_the_node_list(self, woven: TestClient):
        body = woven.get("/api/graph").json()
        bridge_ids = {b["id"] for b in body["bridges"]}
        flagged = {n["id"] for n in body["nodes"] if n["is_bridge"]}
        assert flagged == bridge_ids, "is_bridge and the bridge list disagree"

    def test_graph_without_a_run_is_empty_not_an_error(self, client: TestClient):
        """The honest empty state: no weave yet is a payload, not a 500.

        The state object is a process-wide singleton, so the original project
        is put back before returning — a test that leaked a wiped state into
        its neighbours would be the very defect this module's fixtures exist
        to prevent.
        """
        import mesh_silos.backend.app as app_mod

        original = app_mod._state._project
        app_mod._state.reset()
        try:
            r = client.get("/api/graph")
        finally:
            app_mod._state._project = original
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["summary"]["tables"] == 0
        assert body["nodes"] == []
        assert body["bridges"] == []
        assert body["edges_truncated"] is False


@pytest.fixture(scope="module")
def warehouse(world: dict) -> Path:
    """A SQLite database with one more table than the deferral threshold.

    Built inside ``world["root"]`` on purpose: that directory is the one the
    ``world`` fixture declared as ``MESH_DATA_ROOTS``, so ``_validate_uri``
    accepts the DSN and the test is exercising the registration path rather than
    the boundary guard.
    """
    from mesh_silos.connectors.sqlalchemy_connector import _ROW_COUNT_MAX_ASSETS

    path = world["root"] / "warehouse.db"
    conn = sqlite3.connect(path)
    for i in range(_ROW_COUNT_MAX_ASSETS + 1):
        conn.execute(f"CREATE TABLE t{i} (a INTEGER, b TEXT)")
    conn.commit()
    conn.close()
    return path


class TestSiloRegistrationCost:
    """``POST /api/silos`` must not scan the whole warehouse.

    Registering a silo used to take one ``SELECT COUNT(*)`` per table — a full
    scan each — so a warehouse-scale source left the operator watching a spinner
    for minutes, doing work no caller had asked for. The connector now defers
    those counts above a table threshold and the endpoint hands the deferral
    through instead of filling the numbers in afterwards.

    Asserted at the endpoint and not only at the connector, because the risk here
    is specifically that the API *re-adds* the cost: it had a ``conn.assets()``
    call and a per-asset loop of its own, and a future one would be equally easy
    to add.
    """

    def _register(self, client: TestClient, warehouse: Path) -> dict:
        """Register the warehouse, assert the metadata, and unregister it.

        The silo is removed on the way out because the API state is a
        process-wide singleton: a leftover registration here would be visible to
        every later test in the process, which is the class of leak this module's
        fixtures exist to prevent.
        """
        r = client.post(
            "/api/silos",
            json={"name": "warehouse", "uri": f"sqlalchemy+sqlite:///{warehouse}"},
        )
        try:
            assert r.status_code in (200, 201), r.text
            return r.json()
        finally:
            # Only tear down on success; on failure the response is the evidence.
            if r.status_code in (200, 201):
                client.delete("/api/silos/warehouse")

    def test_registration_defers_the_counts_and_says_why(self, client: TestClient, warehouse: Path):
        from mesh_silos.connectors.sqlalchemy_connector import _ROW_COUNT_MAX_ASSETS

        body = self._register(client, warehouse)
        assets = body["assets"]
        assert len(assets) == _ROW_COUNT_MAX_ASSETS + 1
        assert all(a["row_count"] == -1 for a in assets), (
            "the endpoint paid a COUNT(*) per table"
        )
        assert all(a["extras"].get("row_count_deferred") for a in assets), (
            "the payload reports an unavailable count without saying it was "
            "deferred — 'we chose not to count' and 'the table is empty' must "
            "not look the same"
        )

    def test_the_metadata_is_not_degraded_by_the_deferral(self, client: TestClient, warehouse: Path):
        """A skipped scan must not cost the caller anything else."""
        first = self._register(client, warehouse)["assets"][0]
        assert first["columns"] == ["a", "b"]
        assert first["extras"]["keys_reflected"] is True


class TestNoFixtureLeakage:
    """The API must never serve demo data pretending to be real."""

    def test_pairs_come_from_the_graph_not_fixtures(self, woven: TestClient):
        r = woven.get("/api/pairs?limit=500")
        items = r.json()["items"]
        silos = set()
        for it in items:
            silos.add(it["left"]["silo"])
            silos.add(it["right"]["silo"])
        # Only our two registered silos may appear.
        assert silos <= {"bank_a", "crm"}, (
            f"unexpected silos in API response: {silos - {'bank_a', 'crm'}}")


class TestTheCatalogueIsPagedNotInlined:
    """The shape that keeps a 3 000-table warehouse from costing a megabyte.

    Before this, `/api/silos` returned every column of every table inline and
    `/api/overview` did it a second time. A dashboard that reads
    ``silos.length`` parsed the whole warehouse to do it.
    """

    def test_silos_is_a_page_of_summaries_without_a_catalogue(self, woven: TestClient):
        body = woven.get("/api/silos").json()
        assert set(body) >= {"items", "total", "count", "offset", "limit"}, body
        assert body["total"] == len(body["items"])
        by_name = {s["name"]: s for s in body["items"]}
        assert {"bank_a", "crm"} <= set(by_name)
        for summary in body["items"]:
            assert isinstance(summary["assets"], int), (
                "the catalogue came back inline; the assets field must be a count"
            )
            assert isinstance(summary["columns"], int)

    def test_the_overview_carries_the_same_summaries(self, woven: TestClient):
        body = woven.get("/api/overview").json()
        for summary in body["silos"]:
            assert isinstance(summary["assets"], int)
            assert isinstance(summary["columns"], int)
        # The counters the dashboard actually reads must still be right.
        assert body["total_columns"] == sum(s["columns"] for s in body["silos"])

    def test_a_silo_has_a_paged_asset_catalogue(self, woven: TestClient):
        page = woven.get("/api/silos/bank_a/assets?limit=2").json()
        assert set(page) >= {"items", "total", "count", "offset", "limit"}
        assert page["limit"] == 2
        assert page["count"] <= 2
        assert page["total"] >= page["count"]
        for asset in page["items"]:
            assert "columns" in asset and "name" in asset

    def test_the_catalogue_pages_cover_the_silo_exactly_once(self, woven: TestClient):
        """Paging must partition, not sample or duplicate."""
        first = woven.get("/api/silos/bank_a/assets?limit=1000").json()
        names = [a["name"] for a in first["items"]]
        assert len(names) == first["total"]
        assert len(set(names)) == len(names), "a page repeated an asset"

    def test_the_catalogue_can_be_filtered_server_side(self, woven: TestClient):
        all_assets = woven.get("/api/silos/bank_a/assets?limit=1000").json()
        if all_assets["total"] < 2:
            pytest.skip("fixture too small to filter meaningfully")
        target = all_assets["items"][0]["name"]
        hit = woven.get(f"/api/silos/bank_a/assets?q={target}").json()
        assert hit["total"] >= 1
        assert all(target.lower() in a["name"].lower() for a in hit["items"])

    def test_an_unknown_silo_is_a_404_not_an_empty_page(self, woven: TestClient):
        r = woven.get("/api/silos/no-such-silo/assets")
        assert r.status_code == 404, (
            "an unknown silo answered as if it existed and had no tables"
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))