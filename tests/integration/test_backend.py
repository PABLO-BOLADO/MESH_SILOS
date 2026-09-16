"""Unit tests for the FastAPI backend (in-process; no socket needed)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

# Tests opt out of the air-gap guard.
os.environ["SILOS_ALLOW_NETWORK"] = "1"

from fastapi.testclient import TestClient

from backend.app import app as fastapi_app
from backend.auth import issue_token, verify_token
from backend.errors import E004_UNAUTHORIZED, E005_FORBIDDEN


class TestBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(fastapi_app)
        # Make sure we have a registered silo (the synthetic bank).
        from tests.fixtures.synthetic_bank.build_fixture import build
        cls.fx_dir = Path(tempfile.mkdtemp(prefix="silos_backend_"))
        build(cls.fx_dir)

    def test_healthz(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text, "ok")

    def test_version(self):
        r = self.client.get("/version")
        self.assertEqual(r.status_code, 200)
        self.assertIn("version", r.json())

    def test_auth_token(self):
        r = self.client.post("/auth/token", json={"sub": "test", "role": "steward"})
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["token_type"], "Bearer")
        self.assertTrue(j["access_token"])

    def test_auth_token_rejects_unknown_role(self):
        r = self.client.post("/auth/token", json={"sub": "test", "role": "hacker"})
        self.assertEqual(r.status_code, 403)

    def test_endpoints_require_auth(self):
        for path in ("/overview", "/silos", "/pairs", "/audit", "/jobs", "/compliance", "/artifacts", "/air-gap"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 401, msg=f"{path} should require auth")

    def test_overview_with_token(self):
        token = issue_token("test", "steward")
        r = self.client.get("/overview", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["name"], "default")
        self.assertIn("compliance", j)

    def test_register_and_list_silo(self):
        token = issue_token("test", "engineer")
        uri = str(self.fx_dir / "customers_es.sqlite")
        r = self.client.post(
            "/silos",
            json={"name": "customers_es_test", "uri": uri},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 201)
        # list
        r2 = self.client.get("/silos", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r2.status_code, 200)
        names = [s["name"] for s in r2.json()]
        self.assertIn("customers_es_test", names)

    def test_register_invalid_uri(self):
        token = issue_token("test", "engineer")
        r = self.client.post(
            "/silos",
            json={"name": "x", "uri": "x:///nope.unknown_ext"},
            headers={"Authorization": f"Bearer {token}"},
        )
        # SilosError → flat JSON ``{"code": ..., "message": ...}``.
        self.assertEqual(r.status_code, 400)
        body = r.json()
        self.assertEqual(body.get("code"), "SILOS_E001")

    def test_reviewer_cannot_register_silo(self):
        token = issue_token("test", "reviewer")
        r = self.client.post(
            "/silos",
            json={"name": "x", "uri": "sqlite:///tmp/nope.sqlite"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 403)

    def test_jobs_weave_without_silos(self):
        token = issue_token("test", "steward")
        r = self.client.post(
            "/jobs/weave",
            headers={"Authorization": f"Bearer {token}"},
        )
        # Either 404 (no silos) or 409 (busy) — depending on state.
        self.assertIn(r.status_code, (404, 409))


class TestAuth(unittest.TestCase):
    def test_token_round_trip(self):
        tok = issue_token("alice", "engineer")
        p = verify_token(tok)
        self.assertEqual(p.sub, "alice")
        self.assertEqual(p.role, "engineer")

    def test_invalid_token_rejected(self):
        import unittest
        try:
            verify_token("garbage")
            self.fail("expected SilosError")
        except Exception as e:
            self.assertEqual(getattr(e, "code", None), E004_UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()