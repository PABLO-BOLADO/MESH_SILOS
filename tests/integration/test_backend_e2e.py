"""End-to-end integration test of the SILOS FastAPI backend.

This is the test that answers "is the backend actually wired to the
real pipeline, or does it only work against fixtures?". Every endpoint
is exercised against a real weave produced by the real orchestrator
over real files on disk.

Unlike the unit tests, this does NOT stub ``silos_mesh.matching.weave``: the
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
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

# The backend installs an air-gap guard at import time. We do not need
# outbound sockets, so we leave the guard on — that is the production
# configuration and the tests should exercise it.
os.environ.setdefault("SILOS_CSRF_DISABLE", "1")
os.environ.setdefault("SILOS_OUT_DIR", str(REPO / "out" / "_integration_api"))
os.environ.setdefault("SILOS_LLM_DISABLED", "1")
# Deterministic test credentials. Setting these explicitly means the
# tests never depend on (or trip over) the random bootstrap path.
os.environ.setdefault("SILOS_BOOTSTRAP_USER", "integration-admin")
os.environ.setdefault("SILOS_BOOTSTRAP_PASSWORD", "integration-password-9f3a")
os.environ.setdefault("SILOS_API_SECRET", "integration-secret-not-for-production")
# Isolate the auth DB from any real deployment on this machine.
os.environ.setdefault("SILOS_AUTH_DB",
                      str(REPO / "out" / "_integration_api" / "auth.sqlite"))
# v0.6.1: do NOT set SILOS_ALLOW_NETWORK here.
#
# backend.app installs an air-gap guard at *import* time that patches
# socket.create_connection. A previous version of this module set
# SILOS_ALLOW_NETWORK=0 at module scope, which — because integration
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
    "SILOS_CSRF_DISABLE",
    "SILOS_OUT_DIR",
    "SILOS_LLM_DISABLED",
    "SILOS_BOOTSTRAP_USER",
    "SILOS_BOOTSTRAP_PASSWORD",
    "SILOS_API_SECRET",
    "SILOS_AUTH_DB",
    "SILOS_DATA_ROOTS",
    "SILOS_DATA_ROOT",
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
    # SILOS_DATA_ROOT / SILOS_DATA_ROOTS. _validate_uri reads this at
    # request time, so setting it here (before the first API call) is
    # enough.
    os.environ["SILOS_DATA_ROOTS"] = str(root)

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
    from backend.app import app

    # The API state is a module-level singleton shared by every test in
    # this process. Another integration module may have registered its
    # own silos before us; without a reset, GET /pairs would return
    # their data too and the "no fixture leakage" assertion below would
    # fail for reasons that have nothing to do with this module.
    import backend.app as app_mod
    app_mod._state.reset()

    with TestClient(app) as c:
        # The API is authenticated in production, so the test suite must
        # authenticate too. Logging in here proves the whole auth path
        # (argon2 verify -> token issue -> bearer auth) works.
        r = c.post("/api/auth/token", json={
            "username": os.environ["SILOS_BOOTSTRAP_USER"],
            "password": os.environ["SILOS_BOOTSTRAP_PASSWORD"],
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
        assert "silos_" in r.text

    def test_deep_healthcheck_reports_structure(self, client: TestClient):
        r = client.get("/healthz/deep")
        assert r.status_code == 200
        body = r.json()
        assert "checks" in body


class TestWeavePipeline:
    """The core claim: the API runs the real orchestrator."""

    def test_register_then_weave_then_pairs(self, client: TestClient, world):
        _register_silos(client, world)

        r = client.get("/api/silos")
        assert r.status_code == 200
        names = {s["name"] for s in r.json()}
        assert {"bank_a", "crm"} <= names, names

        # Kick off a weave and wait for it to finish.
        r = client.post("/api/jobs/weave")
        assert r.status_code in (200, 202), r.text
        job_id = r.json()["id"]

        import time
        deadline = time.time() + 120
        state = None
        while time.time() < deadline:
            j = client.get(f"/api/jobs/{job_id}")
            if j.status_code == 200:
                state = j.json().get("status")
                if state in {"succeeded", "failed", "error", "done"}:
                    break
            time.sleep(0.5)
        assert state not in (None, "failed", "error"), (
            f"weave did not succeed, last status={state}")

        # Now the pairs endpoint must return REAL pairs — not fixtures.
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

    def test_dni_columns_are_promoted_to_match(self, client: TestClient, world):
        """The join we know is real must actually be promoted."""
        r = client.get("/api/pairs?limit=500&promotion=MATCH")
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


class TestNoFixtureLeakage:
    """The API must never serve demo data pretending to be real."""

    def test_pairs_come_from_the_graph_not_fixtures(self, client: TestClient,
                                                    world):
        r = client.get("/api/pairs?limit=500")
        items = r.json()["items"]
        silos = set()
        for it in items:
            silos.add(it["left"]["silo"])
            silos.add(it["right"]["silo"])
        # Only our two registered silos may appear.
        assert silos <= {"bank_a", "crm"}, (
            f"unexpected silos in API response: {silos - {'bank_a', 'crm'}}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))