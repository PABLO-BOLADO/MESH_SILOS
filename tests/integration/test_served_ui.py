"""The container/server entry point must serve the UI, not just the API.

``uvicorn mesh_silos.backend.app:app`` mounts no interface: the frontend is mounted by
:mod:`mesh_silos.launcher`, a *desktop* entry point (localhost, free port,
opens a browser). A container needs a fixed host/port and the UI at ``/``.
``mesh_silos/serve.py`` is that middle: it mounts the staged export and
exposes the same app.

This pins the property that regressed silently in the Docker image — the
wheel shipped 112 UI files, the build checked them, and ``/`` returned 404
because the ``CMD`` pointed at ``mesh_silos.backend.app:app``. The check that matters
is not "is the UI staged" (that was already tested) but "does the server
the container runs actually serve it".

**Run in a subprocess, deliberately.** Importing ``mesh_silos.serve``
mounts the UI onto the shared ``mesh_silos.backend.app.app`` singleton — which is
exactly right for an ASGI entry point and exactly wrong to do inside the
test process, where it makes an unknown path serve ``index.html`` and
breaks unrelated tests that expect a 404. The container runs in a fresh
process, so the test does too.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: Import mesh_silos.serve in a clean process and probe the app it exposes.
_PROBE = r"""
import json, os, tempfile
os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
os.environ.setdefault("MESH_API_SECRET", "serve-ui-probe")
os.environ["MESH_AUTH_DB"] = tempfile.mktemp(prefix="mesh_silos-serve-") + "/auth.sqlite"
from fastapi.testclient import TestClient
from starlette.routing import Mount
import mesh_silos.serve as serve
from mesh_silos.launcher import _resolve_static_dir

static = _resolve_static_dir()
mounted = [r for r in serve.app.router.routes
           if isinstance(r, Mount) and getattr(r, "path", None) in ("", "/")]
out = {"static_dir": str(static) if static else "", "root_mounts": len(mounted)}
c = TestClient(serve.app)
r = c.get("/")
out["root_status"] = r.status_code
out["root_html"] = "text/html" in r.headers.get("content-type", "")
out["version_status"] = c.get("/version").status_code
out["healthz_status"] = c.get("/healthz").status_code
out["silos_status"] = c.get("/api/silos").status_code
out["version_body"] = c.get("/version").json()
print(json.dumps(out))
"""


class TestServeMountsUi(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        staged = REPO / "mesh_silos" / "frontend" / "out" / "index.html"
        if not staged.is_file():
            raise unittest.SkipTest(
                "no staged UI export (gitignored); run `python scripts/build_ui.py` "
                "to exercise this — the property is only meaningful with a UI present"
            )
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        env["PYTHONPATH"] = str(REPO)
        proc = subprocess.run(
            [sys.executable, "-c", _PROBE],
            capture_output=True, text=True, cwd=str(REPO), env=env, timeout=120,
        )
        if proc.returncode != 0:
            raise AssertionError("the serve probe failed:\n" + proc.stderr[-1500:])
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])

    def test_the_app_mounts_the_ui_at_root(self):
        self.assertGreaterEqual(self.out["root_mounts"], 1,
                                "no static mount at '/' — the server is API-only")

    def test_root_serves_html(self):
        self.assertEqual(self.out["root_status"], 200)
        self.assertTrue(self.out["root_html"])

    def test_the_api_still_works_beside_the_ui(self):
        self.assertEqual(self.out["version_status"], 200)
        self.assertEqual(self.out["healthz_status"], 200)
        # `/api/silos` used to be asserted as 401, which stood in for "the API
        # is mounted and reachable". There is no login by default now, so that
        # shorthand is wrong: what this test should pin is that the API
        # answers at all. The gating itself is asserted by
        # `test_role_matrix.py`, in both modes, against the in-process app.
        self.assertIn(self.out["silos_status"], (200, 401))
        self.assertNotIn(self.out["silos_status"], (404, 405, 500),
                         "the API is not mounted beside the UI")

    def test_version_publishes_the_air_gap_field(self):
        body = self.out["version_body"]
        self.assertIn("outbound_network_blocked", body)
        self.assertIsInstance(body["outbound_network_blocked"], bool)


if __name__ == "__main__":
    unittest.main()
