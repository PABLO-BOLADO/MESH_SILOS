"""End-to-end test for the one-click launcher.

Boots the FastAPI app + static frontend in a background thread and
hits every public endpoint + the static index page over HTTP.
This is the closest thing we have to "double-click and verify it
works" without actually building the PyInstaller binary.
"""

from __future__ import annotations

# CRITICAL: env vars must be set BEFORE importing backend.app so the
# module-level singleton picks them up.
import os
import tempfile

_AUTH_DB = tempfile.mktemp(prefix="silos_launcher_e2e_") + "/auth.sqlite"
os.environ.setdefault("SILOS_ALLOW_NETWORK", "1")
os.environ.setdefault("SILOS_API_SECRET", "dev-secret")
os.environ["SILOS_AUTH_DB"] = _AUTH_DB
# Bootstrap an admin so we can log in via /auth/token. The bootstrap
# function reads these env vars at module import; setting them here
# means the reloaded backend.app will create the user with our exact
# credentials (instead of a random password).
os.environ["SILOS_BOOTSTRAP_USER"] = "admin"
os.environ["SILOS_BOOTSTRAP_PASSWORD"] = "admin-passphrase-1"
os.environ["SILOS_AUTH_RATELIMIT_DISABLE"] = "1"

import json
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Force a fresh backend.app singleton pointed at our temp DB.
# Other test modules may have imported backend.app earlier with
# the default settings; reloading here ensures we own the auth DB.
import importlib
import backend.app as _backend_app_mod  # noqa: E402
importlib.reload(_backend_app_mod)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http_get(url: str) -> tuple[int, str]:
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def _http_post(url: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8") or "{}")


class TestLauncherEndToEnd(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        import uvicorn  # type: ignore

        from backend.app import app
        from silos.launcher import _mount_static

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        frontend_out = REPO / "frontend" / "out"
        if frontend_out.exists() and (frontend_out / "index.html").exists():
            _mount_static(frontend_out)
            cls.has_static = True
        else:
            cls.has_static = False

        config = uvicorn.Config(app, host="127.0.0.1", port=cls.port,
                                log_level="warning", access_log=False)
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()

        # Wait for the server to come up.
        for _ in range(50):
            time.sleep(0.1)
            try:
                with socket.create_connection(("127.0.0.1", cls.port), timeout=0.5):
                    break
            except OSError:
                continue

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.should_exit = True
        cls.thread.join(timeout=5)

    def test_healthz(self):
        status, body = _http_get(f"{self.base}/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body, "ok")

    def test_version(self):
        status, body = _http_get(f"{self.base}/version")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertIn("version", data)
        # v0.6.3 audit finding F7: /version stays public for the launcher
        # and for monitoring, so it now publishes the two fields an
        # operator needs instead of the interpreter build and OS, which
        # handed an unauthenticated caller a CVE-targeting fingerprint.
        self.assertIn("outbound_network_blocked", data)
        self.assertNotIn("python", data)
        self.assertNotIn("platform", data)

    def test_security_headers(self):
        status, _ = _http_get(f"{self.base}/healthz")
        # Fetch again with headers captured.
        import urllib.request
        with urllib.request.urlopen(f"{self.base}/healthz", timeout=5) as r:
            self.assertEqual(r.headers.get("x-frame-options"), "DENY")
            self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
            self.assertIn("content-security-policy", {k.lower() for k in r.headers.keys()})

    def test_auth_token_then_overview(self):
        # The bootstrap_admin() at module import already seeded the
        # admin user with the SILOS_BOOTSTRAP_PASSWORD we set above.
        status, payload = _http_post(
            f"{self.base}/api/auth/token",
            {"username": "admin", "password": "admin-passphrase-1"},
        )
        self.assertEqual(status, 200, msg=payload)
        token = payload["access_token"]

        req = urllib.request.Request(
            f"{self.base}/api/overview",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data["name"], "default")
            self.assertIn("compliance", data)

    def test_unauthorized_request_returns_401(self):
        status, _ = _http_get(f"{self.base}/api/overview")
        self.assertEqual(status, 401)

    def test_static_index_returns_html(self):
        """The newest static mount must be the one that answers.

        v0.6.1: this re-mounts immediately before asserting rather than
        trusting whatever a previously-executed test module left on the
        process-global app. An earlier version failed here for reasons
        that had nothing to do with the launcher: another module had
        mounted a temporary directory, and Starlette matches routes in
        registration order, so the first mount kept answering.

        It is also a direct regression test for ``_mount_static``
        idempotency, which is a genuine product property: re-mounting
        after a frontend rebuild must serve the new build.
        """
        if not self.has_static:
            self.skipTest("frontend/out/ not built in this environment")
        from silos.launcher import _mount_static
        frontend_out = REPO / "frontend" / "out"
        _mount_static(frontend_out)

        status, body = _http_get(f"{self.base}/")
        self.assertEqual(status, 200)
        self.assertIn("<html", body.lower())
        self.assertTrue("_next" in body or "next" in body.lower())


if __name__ == "__main__":
    unittest.main()