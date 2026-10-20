"""Unit tests for the FastAPI backend (in-process; no socket needed).

0.1.1 update: the API now uses real Argon2-hashed multi-user auth
instead of the old HMAC-only scheme. Tests bootstrap a known user
via ``bootstrap_admin`` + ``create_user`` instead of issuing tokens
ad-hoc.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

# Tests opt out of the air-gap guard.
os.environ["MESH_ALLOW_NETWORK"] = "1"
os.environ.setdefault("MESH_AUTH_DB", ":memory:")  # not honoured — see setUpClass
os.environ.setdefault("MESH_BOOTSTRAP_USER", "")   # silence bootstrap admin prints

from fastapi.testclient import TestClient

# We need to point the user store at a temp SQLite BEFORE the app
# module-level singleton is created, so we patch the env var and
# force a fresh import.
os.environ["MESH_AUTH_DB"] = str(Path(tempfile.mkdtemp(prefix="mesh_silos_auth_")) / "auth.sqlite")
os.environ["MESH_BOOTSTRAP_USER"] = ""  # turn off bootstrap admin in tests
os.environ["MESH_BOOTSTRAP_PASSWORD"] = ""
os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"  # tests hammer /auth/token
os.environ["MESH_DATA_ROOT"] = str(Path(tempfile.gettempdir()).resolve())  # allow temp DBs

# Force re-import of mesh_silos.backend.app so it picks up the patched env var.
import importlib
import mesh_silos.connectors  # noqa: F401 - side-effect: registers CSV/JSON/Parquet/SQLite
import mesh_silos.connectors.csv_connector  # noqa: F401
import mesh_silos.connectors.json_connector  # noqa: F401
import mesh_silos.connectors.parquet_connector  # noqa: F401
import mesh_silos.connectors.sqlite_connector  # noqa: F401
import mesh_silos.backend.app as _app_module  # noqa: E402
importlib.reload(_app_module)
from mesh_silos.backend.app import app as fastapi_app  # noqa: E402


def _user_store():
    """Return the current ``_user_store`` on the live mesh_silos.backend.app module.

    Other test modules may have called ``importlib.reload`` on
    ``mesh_silos.backend.app`` after we last imported it; the binding cached
    in this module's namespace would then point at a stale store.
    Always reach through the live module to avoid that.
    """
    import mesh_silos.backend.app as live
    return live._user_store

from mesh_silos.backend.auth import issue_token, verify_token
from mesh_silos.backend.errors import E004_UNAUTHORIZED, E005_FORBIDDEN


class TestBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(fastapi_app)
        # Make sure we have a registered silo (the synthetic bank).
        from tests.fixtures.synthetic_bank.build_fixture import build
        cls.fx_dir = Path(tempfile.mkdtemp(prefix="mesh_silos_backend_"))
        build(cls.fx_dir)
        # Seed two users. Reach through the live module so other
        # test modules that reload mesh_silos.backend.app don't desync us.
        store = _user_store()
        store.create_user("alice", "alice-passphrase-1", "engineer")
        store.create_user("bob", "bob-passphrase-1", "reviewer")
        store.create_user("carol", "carol-passphrase-1", "steward")

    def _token(self, user: str, pw: str, role: str) -> str:
        r = self.client.post("/api/auth/token", json={"username": user, "password": pw})
        self.assertEqual(r.status_code, 200, msg=f"auth failed for {user}: {r.text}")
        return r.json()["access_token"]

    def test_healthz(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text, "ok")

    def test_version(self):
        r = self.client.get("/version")
        self.assertEqual(r.status_code, 200)
        self.assertIn("version", r.json())

    def test_auth_token_success(self):
        r = self.client.post("/api/auth/token",
                             json={"username": "alice", "password": "alice-passphrase-1"})
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["token_type"], "Bearer")
        self.assertEqual(j["role"], "engineer")
        self.assertEqual(j["sub"], "alice")
        self.assertTrue(j["access_token"])

    def test_auth_token_wrong_password(self):
        r = self.client.post("/api/auth/token",
                             json={"username": "alice", "password": "wrong-password"})
        self.assertEqual(r.status_code, 401)

    def test_auth_token_unknown_user(self):
        r = self.client.post("/api/auth/token",
                             json={"username": "ghost", "password": "whatever-passphrase"})
        self.assertEqual(r.status_code, 401)

    def test_auth_token_short_password_rejected_at_creation(self):
        # 12-char minimum.
        with self.assertRaises(Exception) as ctx:
            _user_store().create_user("x", "short", "auditor")
        self.assertEqual(getattr(ctx.exception, "code", None), E005_FORBIDDEN)

    def test_endpoints_require_auth(self):
        for path in ("/api/overview", "/api/silos", "/api/pairs", "/api/audit", "/api/jobs", "/api/compliance", "/api/artifacts", "/air-gap"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 401, msg=f"{path} should require auth")

    def test_security_headers_present(self):
        r = self.client.get("/healthz")
        for h in ("content-security-policy", "x-content-type-options",
                  "x-frame-options", "referrer-policy", "permissions-policy"):
            self.assertIn(h, r.headers, msg=f"missing security header: {h}")
        self.assertEqual(r.headers["x-frame-options"], "DENY")

    def test_overview_with_token(self):
        token = self._token("carol", "carol-passphrase-1", "steward")
        r = self.client.get("/api/overview", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["name"], "default")
        self.assertIn("compliance", j)

    def test_register_and_list_silo(self):
        token = self._token("alice", "alice-passphrase-1", "engineer")
        # URIs registered as plain local paths (no scheme) get rewritten
        # to ``file+csv:`` by the validator; sqlite needs the sqlite scheme.
        uri = f"sqlite:{self.fx_dir / 'customers_es.sqlite'}"
        r = self.client.post(
            "/api/silos",
            json={"name": "customers_es_test", "uri": uri},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 201, msg=r.text)
        r2 = self.client.get("/api/silos", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r2.status_code, 200)
        # A paged envelope since v0.8.67: the catalogue moved to
        # `/api/silos/{name}/assets`, so this list is summaries.
        body = r2.json()
        self.assertEqual(body["total"], body["count"])
        names = [s["name"] for s in body["items"]]
        self.assertIn("customers_es_test", names)

    def test_register_path_traversal_blocked(self):
        token = self._token("alice", "alice-passphrase-1", "engineer")
        r = self.client.post(
            "/api/silos",
            json={"name": "evil", "uri": "csv:../../etc/passwd"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json().get("code"), "MESH_E001")

    def test_register_unknown_scheme_blocked(self):
        token = self._token("alice", "alice-passphrase-1", "engineer")
        r = self.client.post(
            "/api/silos",
            json={"name": "evil", "uri": "telnet://internal-host:23"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json().get("code"), "MESH_E001")

    def test_register_invalid_uri(self):
        token = self._token("alice", "alice-passphrase-1", "engineer")
        r = self.client.post(
            "/api/silos",
            json={"name": "x", "uri": "nope-no-scheme"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json().get("code"), "MESH_E001")

    def test_reviewer_cannot_register_silo(self):
        token = self._token("bob", "bob-passphrase-1", "reviewer")
        uri = f"sqlite:{self.fx_dir / 'customers_es.sqlite'}"
        r = self.client.post(
            "/api/silos",
            json={"name": "x", "uri": uri},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 403)

    def test_jobs_weave_without_silos(self):
        token = self._token("carol", "carol-passphrase-1", "steward")
        r = self.client.post(
            "/api/jobs/weave",
            headers={"Authorization": f"Bearer {token}"},
        )
        # Either 404 (no silos) or 409 (busy) — depending on state.
        self.assertIn(r.status_code, (404, 409))

    def test_user_create_requires_steward(self):
        # Engineer cannot create users
        token = self._token("alice", "alice-passphrase-1", "engineer")
        r = self.client.post(
            "/api/auth/users",
            json={"username": "dave", "password": "dave-passphrase-1", "role": "auditor"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 403)
        # Steward can
        token = self._token("carol", "carol-passphrase-1", "steward")
        r = self.client.post(
            "/api/auth/users",
            json={"username": "dave2", "password": "dave-passphrase-2", "role": "auditor"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 201)


class TestAuth(unittest.TestCase):
    def test_token_round_trip(self):
        tok = issue_token("alice", "engineer")
        p = verify_token(tok)
        self.assertEqual(p.sub, "alice")
        self.assertEqual(p.role, "engineer")
        self.assertGreater(p.expires_at, p.issued_at)
        self.assertTrue(p.jti)

    def test_invalid_token_rejected(self):
        try:
            verify_token("garbage")
            self.fail("expected MeshSilosError")
        except Exception as e:
            self.assertEqual(getattr(e, "code", None), E004_UNAUTHORIZED)

    def test_token_with_unknown_role_rejected(self):
        import unittest
        # issue_token validates role server-side, but we can craft a
        # forged token by tampering with the signature.
        tok = issue_token("alice", "auditor")
        parts = tok.split(".")
        import json as _json, base64 as _b64
        payload = _json.loads(_b64.urlsafe_b64decode(parts[1] + "==="))
        payload["role"] = "superadmin"
        parts[1] = _b64.urlsafe_b64encode(
            _json.dumps(payload, separators=(",", ":")).encode()
        ).rstrip(b"=").decode()
        forged = ".".join(parts)
        with self.assertRaises(Exception) as ctx:
            verify_token(forged)
        self.assertEqual(getattr(ctx.exception, "code", None), E004_UNAUTHORIZED)


class TestNewEndpoints(unittest.TestCase):
    """Covers the 0.3 wiring: artefacts download, DPIA/DPA, review, intake."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(fastapi_app)
        # Make sure we have a registered silo (the synthetic bank).
        from tests.fixtures.synthetic_bank.build_fixture import build
        cls.fx_dir = Path(tempfile.mkdtemp(prefix="mesh_silos_new_"))
        build(cls.fx_dir)
        # Seed the same users as TestBackend — they're idempotent on a
        # live _user_store, so we can run this class standalone.
        store = _user_store()
        existing = {u["username"] for u in store.list_users()}
        if "alice" not in existing:
            store.create_user("alice", "alice-passphrase-1", "engineer")
        if "bob" not in existing:
            store.create_user("bob", "bob-passphrase-1", "reviewer")
        if "carol" not in existing:
            store.create_user("carol", "carol-passphrase-1", "steward")

    def _token(self, user: str, pw: str) -> str:
        r = self.client.post("/api/auth/token", json={"username": user, "password": pw})
        self.assertEqual(r.status_code, 200, msg=f"auth failed for {user}: {r.text}")
        return r.json()["access_token"]

    def test_artifact_download_traversal_blocked(self):
        token = self._token("carol", "carol-passphrase-1")
        # Traversal and shapes that cannot name an artefact under ``out/``. A
        # *relative path* is no longer in this list: ``translation_tables/x.csv``
        # is a legitimate name now (the product writes those files inside a
        # directory), and it is asserted where it belongs, in
        # ``test_artifact_directories.py``. Leaving it here would have said the
        # opposite — that a nested name is a traversal attempt — and would have
        # hidden the next loosening instead of catching it.
        for evil in ("../etc/passwd", "..\\windows\\system32", "a/b/c.csv", "abs.csv"):
            r = self.client.get(
                f"/api/artifacts/{evil}",
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertIn(r.status_code, (400, 404), msg=f"{evil} returned {r.status_code}")

    def test_artifact_download_missing_returns_404(self):
        token = self._token("carol", "carol-passphrase-1")
        r = self.client.get(
            "/api/artifacts/no_such_artefact.csv",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 404)

    def test_review_endpoint_audit_logged(self):
        token = self._token("bob", "bob-passphrase-1")
        r = self.client.post(
            "/api/review",
            json={"pair_key": "left.col<->right.col", "decision": "accept",
                  "rationale": "validated by reviewer"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 201, msg=r.text)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["reviewer"], "bob")
        # Verify the audit log captured it.
        r2 = self.client.get(
            "/api/audit",
            headers={"Authorization": f"Bearer {token}"},
        )
        kinds = [e["kind"] for e in r2.json().get("items", r2.json())]
        self.assertIn("review.decision", kinds)

    def test_review_invalid_decision_rejected(self):
        token = self._token("bob", "bob-passphrase-1")
        r = self.client.post(
            "/api/review",
            json={"pair_key": "x", "decision": "totally-not-allowed"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 422)

    def test_intake_save_writes_file_and_audits(self):
        token = self._token("alice", "alice-passphrase-1")
        yaml = (
            "empresa:\n  nombre: Test Co\n"
            "procesos_negocio: []\nentidades_criticas: {}\n"
        )
        r = self.client.post(
            "/api/intake/save",
            json={"framework_yaml": yaml},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 200, msg=r.text)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["bytes"], len(yaml.encode()))
        self.assertEqual(len(body["sha256"]), 64)
        # Confirm on disk.
        from pathlib import Path as _P
        target = _P(body["path"])
        self.assertTrue(target.exists())
        self.assertEqual(target.read_text(encoding="utf-8"), yaml)

    def test_compliance_md_downloads(self):
        from pathlib import Path as _P
        token = self._token("carol", "carol-passphrase-1")
        # Create stub files so we can test the happy path. Written to the
        # directory the endpoint actually reads -- `_out_dir()` honours
        # `$MESH_OUT_DIR` and resolves a relative value against the configured
        # data root, so `./out` (this module sets MESH_DATA_ROOT to the temp
        # dir) is not it. Writing to a hard-coded `./out` made this test pass
        # only while the endpoint was reading the process CWD, which is the
        # defect `test_artefact_paths_follow_the_data_root` pins.
        comp_dir = _app_module._out_dir() / "compliance"
        comp_dir.mkdir(parents=True, exist_ok=True)
        dpia = comp_dir / "DPIA.md"
        dpa = comp_dir / "DPA.md"
        dpia.write_text("# DPIA test\n", encoding="utf-8")
        dpa.write_text("# DPA test\n", encoding="utf-8")
        try:
            for f in ("DPIA.md", "DPA.md"):
                r = self.client.get(
                    f"/api/compliance/{f}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                self.assertEqual(r.status_code, 200, msg=f"{f}: {r.status_code} {r.text}")
                self.assertIn("attachment", r.headers.get("content-disposition", ""))
        finally:
            # Clean up so other tests see the real generated files.
            if dpia.exists() and "test" in dpia.read_text(encoding="utf-8"):
                dpia.unlink()
            if dpa.exists() and "test" in dpa.read_text(encoding="utf-8"):
                dpa.unlink()

    def test_intake_yaml_rejects_python_tag(self):
        token = self._token("alice", "alice-passphrase-1")
        evil = "empresa:\n  !!python/object/apply:os.system ['echo pwned']\n"
        r = self.client.post(
            "/api/intake/save",
            json={"framework_yaml": evil},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 422, msg=r.text)

    def test_intake_yaml_rejects_deep_nesting(self):
        token = self._token("alice", "alice-passphrase-1")
        # 30 levels of nesting (allowed = 12).
        evil = "empresa:\n" + "\n".join(
            f"{'  ' * i}level_{i}:" for i in range(30)
        ) + "\n  value: x"
        r = self.client.post(
            "/api/intake/save",
            json={"framework_yaml": evil},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 422, msg=r.text)

    def test_review_rejects_invalid_pair_key(self):
        token = self._token("bob", "bob-passphrase-1")
        r = self.client.post(
            "/api/review",
            json={"pair_key": "no_arrow_here", "decision": "accept"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 422)

    def test_review_rejects_control_chars_in_pair_key(self):
        token = self._token("bob", "bob-passphrase-1")
        r = self.client.post(
            "/api/review",
            json={"pair_key": "left\x00col<->right.col", "decision": "accept"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 422)

    def test_request_body_size_limit_413(self):
        """A body that exceeds the in-memory middleware cap returns 413.

        The middleware reads ``$MESH_REQUEST_MAX_BYTES`` per-request
        so we just set the env var (no module reload required) and
        expect the next request to be rejected with 413.
        """
        import os as _os
        old = _os.environ.get("MESH_REQUEST_MAX_BYTES")
        _os.environ["MESH_REQUEST_MAX_BYTES"] = "1024"
        try:
            token = self.client.post(
                "/api/auth/token",
                json={"username": "alice", "password": "alice-passphrase-1"},
            ).json()["access_token"]
            payload = "x" * 2048
            r = self.client.post(
                "/api/intake/save",
                json={"framework_yaml": payload},
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(r.status_code, 413, msg=r.status_code)
        finally:
            if old is None:
                _os.environ.pop("MESH_REQUEST_MAX_BYTES", None)
            else:
                _os.environ["MESH_REQUEST_MAX_BYTES"] = old

    def test_security_headers_present(self):
        r = self.client.get("/healthz")
        h = r.headers
        self.assertIn("content-security-policy", h)
        self.assertIn("x-content-type-options", h)
        self.assertIn("x-frame-options", h)
        self.assertIn("referrer-policy", h)
        self.assertIn("permissions-policy", h)


if __name__ == "__main__":
    unittest.main()