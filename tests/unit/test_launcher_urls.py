"""The launcher must not print an instruction that 404s.

`mesh_silos/launcher.py` is the first thing an operator sees. It told them to
open ``/docs`` -- a route the F7 fix deliberately removed, because a
browser-hosted docs page fetches the whole OpenAPI schema without a
bearer token -- and to POST a token to ``/auth/token``, which lives under
the ``/api`` prefix. Both 404.

Measured: ``/docs``, ``/redoc``, ``/openapi.json`` and
``POST /auth/token`` all answer 404; ``/version`` answers 200 and
``/healthz/deep`` answers 401 (exists, needs a token).

This asserts the launcher only names paths that actually exist, by
extracting every ``/...`` path out of its printed strings and probing
each one. Writing the fix by reading the diff was not enough: the first
version of this file's replacement text proposed ``/api/version``, which
is *also* 404 -- the same mistake it was correcting.
"""

from __future__ import annotations

import ast
import os
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LAUNCHER = REPO / "mesh_silos" / "launcher.py"

#: Paths the launcher is allowed to name, with how each answers.
#: A 401 is a route that exists and demands a token, which is the point.
EXPECTED = {
    "/auth/token": (404, "POST"),          # never printed any more
    "/api/auth/token": (401, "POST"),      # the real one
    "/docs": (404, "GET"),                 # removed by the F7 fix
    "/redoc": (404, "GET"),
    "/openapi.json": (404, "GET"),
    "/version": (200, "GET"),
    "/healthz": (200, "GET"),
    "/healthz/deep": (401, "GET"),
    "/api/silos": (401, "GET"),
}


#: ``/api`` appears in prose ("the API serves under /api") as a prefix,
#: and ``/index.html`` in a message about a directory on disk. Neither is
#: an HTTP route, and probing them would 404 for a reason that has
#: nothing to do with the launcher being wrong.
PREFIXES = {"/api"}
FILESYSTEM_PATHS = {"/index.html"}

def printed_paths() -> set[str]:
    """Every ``/path`` the launcher can print, read from its string literals."""
    found: set[str] = set()
    tree = ast.parse(LAUNCHER.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Only strings that look like operator-facing text, so a path
            # used internally is not mistaken for an instruction.
            if not any(mark in node.value for mark in ("[silos]", "http://", "GET ", "POST ")):
                continue
            found.update(
                p
                for p in re.findall(r"(?<![\w.])/(?:api/)?[a-z][\w./-]*", node.value)
                if p not in PREFIXES and p not in FILESYSTEM_PATHS
            )
    return found


class TestLauncherNamesOnlyRealRoutes(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
        os.environ.setdefault("MESH_API_SECRET", "dev-secret")
        os.environ.setdefault("MESH_CSRF_DISABLE", "1")

        from fastapi.testclient import TestClient

        import mesh_silos.connectors  # noqa: F401
        from mesh_silos.backend.app import app

        cls.client = TestClient(app)

    def test_every_path_the_launcher_names_answers_as_expected(self):
        """Nothing the launcher prints may 404.

        The exact status is not the property under test. ``/api/auth/token``
        answers 422 to a deliberately invalid body and 403 once the rate
        limiter has seen a probe; both mean the route is there and refused
        us. ``404`` is the only answer that means the instruction was
        wrong, and it is the one the launcher used to print three times.
        """
        named = sorted(printed_paths())
        self.assertTrue(named, "no operator-facing paths found; the scan is broken")

        problems = []
        for path in named:
            if path not in EXPECTED:
                problems.append(f"{path}: printed by the launcher but not a known route")
                continue
            _status, method = EXPECTED[path]
            fn = self.client.get if method == "GET" else self.client.post
            kwargs = {"json": {"username": "probe-user", "password": "probe-pass"}} if method == "POST" else {}
            actual = fn(path, **kwargs).status_code
            if actual == 404:
                problems.append(f"{method} {path} answers 404: the instruction is wrong")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_the_dead_paths_are_gone_from_the_launcher(self):
        named = printed_paths()
        for dead in ("/docs", "/redoc", "/openapi.json", "/auth/token"):
            self.assertNotIn(dead, named, msg=f"{dead} is removed but the launcher still names it")

    def test_the_token_route_is_named(self):
        self.assertIn("/api/auth/token", printed_paths())


if __name__ == "__main__":
    unittest.main()