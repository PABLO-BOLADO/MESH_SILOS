"""Unit tests for the one-click launcher."""

from __future__ import annotations

import os
import socket
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
os.environ.setdefault("MESH_API_SECRET", "dev-secret")

from mesh_silos.launcher import _find_free_port, _resolve_static_dir, _PORT


def _app():
    """Resolve the live app the same way the launcher does.

    v0.6.1: binding ``from mesh_silos.backend.app import app`` at module import is
    exactly the bug this file also regresses against. Another test module
    reloads ``mesh_silos.backend.app``, so the test must resolve late too.
    """
    from mesh_silos.launcher import _current_app
    return _current_app()


class TestLauncherInternals(unittest.TestCase):

    def test_find_free_port_returns_a_listening_port(self):
        port = _find_free_port()
        self.assertGreater(port, 1024)
        self.assertLess(port, 65536)
        # We can't actually open the connection because the air-gap
        # guard patches ``socket.create_connection``. Bind a fresh
        # socket to the same port to assert it really was free.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                self.fail(f"port {port} reported free but bind failed")


def _set_env(key: str, value: str | None):
    """Set an env var and return a callable that restores the old value.

    v0.6.1: these tests used to leave ``MESH_FRONTEND_OUT`` pointing at
    a deleted temp directory. That leaked into the launcher end-to-end
    suite, which then resolved the static root to a vanished path and
    returned 404 on ``/`` — a failure with no connection to the code
    under test.
    """
    old = os.environ.get(key)
    if value is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = value

    def _restore() -> None:
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old

    return _restore


class TestResolveStaticDir(unittest.TestCase):

    def setUp(self) -> None:
        self._restorers = []

    def tearDown(self) -> None:
        for r in reversed(self._restorers):
            r()

    def test_resolve_static_dir_returns_none_for_missing(self):
        self._restorers.append(_set_env("MESH_FRONTEND_OUT", None))
        with tempfile.TemporaryDirectory() as td:
            self._restorers.append(_set_env(
                "MESH_FRONTEND_OUT", str(Path(td) / "no_such_dir")))
            self.assertIsNone(_resolve_static_dir())

    def test_resolve_static_dir_returns_path_when_index_present(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "index.html").write_text(
                "<html><body>silos</body></html>", encoding="utf-8")
            self._restorers.append(
                _set_env("MESH_FRONTEND_OUT", str(td_path)))
            self.assertEqual(_resolve_static_dir(), td_path)

    def test_port_global_starts_at_zero(self):
        # Module-level sentinel so we can reset between tests.
        self.assertEqual(_PORT, 0)


class TestMountStaticIsIdempotent(unittest.TestCase):
    """v0.6.1 regression.

    ``_mount_static`` used to stack a new ``/`` mount behind the old
    one. Starlette matches routes in registration order, so the FIRST
    mount kept serving forever: re-mounting after a frontend rebuild
    silently served the stale build instead of the new one.

    v0.8.14: these tests also mutated the process-wide app and never put
    it back. ``_mount_static`` appends ``StaticFiles(html=True)`` at ``/``
    -- a catch-all -- to the *global* application, and the tempdir these
    tests mount is deleted on exit. Every later test in the process
    inherited a dead catch-all, and ``test_f7_exposure`` (which asserts
    the OpenAPI shells answer 404) answered 500 instead.

    That is the worst shape a security assertion can take: it reported
    the control failing when the ordering had broken the control, and
    would have reported it *passing* had the stale mount happened to
    404. The route table is now restored in tearDown.
    """

    def setUp(self):
        self._routes_backup = list(_app().router.routes)
        self._middleware_backup = list(_app().user_middleware)

    def tearDown(self):
        _app().router.routes[:] = self._routes_backup
        _app().user_middleware[:] = self._middleware_backup

    @staticmethod
    def _mounts():
        from starlette.routing import Mount
        return sorted(getattr(r, "path", "") for r in _app().routes
                      if isinstance(r, Mount))

    def test_repeated_mounts_do_not_duplicate_routes(self):
        import tempfile
        from mesh_silos.launcher import _mount_static

        with tempfile.TemporaryDirectory() as td:
            static = Path(td)
            (static / "_next" / "static").mkdir(parents=True)
            (static / "index.html").write_text(
                "<html><body>v1</body></html>", encoding="utf-8")
            _mount_static(static)
            first = self._mounts()
            _mount_static(static)
            second = self._mounts()
            _mount_static(static)
            third = self._mounts()

        self.assertEqual(first, second)
        self.assertEqual(second, third)
        self.assertEqual(len(third), len(set(third)),
                         f"duplicate mounts accumulated: {third}")

    def test_remount_switches_to_the_new_directory(self):
        """The newest mount must be the one that answers.

        Deliberately does NOT use ``TestClient``: entering and leaving a
        TestClient runs the ASGI lifespan on the process-global app,
        which destabilises a later suite that starts a real uvicorn
        server on the same app object. We drive the mounted StaticFiles
        directly instead, which tests the property we actually care
        about without touching app lifecycle.
        """
        import asyncio
        import tempfile

        from mesh_silos.launcher import _mount_static
        from starlette.routing import Mount

        async def _body(mount) -> str:
            scope = {"type": "http", "method": "GET", "path": "/",
                     "headers": []}
            sent: list = []

            async def receive():
                return {"type": "http.request", "body": b"",
                        "more_body": False}

            async def send(message):
                sent.append(message)

            await mount(scope, receive, send)
            start = next(m for m in sent if m["type"] == "http.response.start")
            assert start["status"] == 200, start["status"]
            return b"".join(
                m.get("body", b"") for m in sent
                if m["type"] == "http.response.body"
            ).decode("utf-8", errors="replace")

        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a"
            b = Path(td) / "b"
            for d, body in ((a, "BUILD-A"), (b, "BUILD-B")):
                (d / "_next" / "static").mkdir(parents=True)
                (d / "index.html").write_text(
                    f"<html><body>{body}</body></html>", encoding="utf-8")

            _mount_static(a)
            root = next(r for r in _app().routes
                        if isinstance(r, Mount) and r.path == "")
            self.assertIn("BUILD-A", asyncio.run(_body(root.app)))

            _mount_static(b)
            root = next(r for r in _app().routes
                        if isinstance(r, Mount) and r.path == "")
            self.assertIn("BUILD-B", asyncio.run(_body(root.app)))


if __name__ == "__main__":
    unittest.main()