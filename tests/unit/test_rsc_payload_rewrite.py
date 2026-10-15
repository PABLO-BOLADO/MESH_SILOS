"""The Next.js RSC payload URLs the router requests must resolve.

v0.7.4. The App Router asks for its per-route payload as a flat
filename::

    GET /map/__next.map.__PAGE__.txt

but ``output: export`` writes it as a *directory*::

    out/map/__next.map/__PAGE__.txt

The two shapes never agreed, so every route fetch 404'd on load —
measured over 20 browser loads at exactly six 404s per dashboard
render, fired ~130 ms after load by Next's router chunk rather than by
any application code. Setting ``prefetch={false}`` on the nav links did
not help: the requests come from the router's own bootstrap.

``mesh_silos.launcher`` installs a narrow middleware that rewrites only this
one shape.

These tests exercise the middleware in isolation, against a throwaway
ASGI app, rather than mutating the process-global FastAPI instance —
mounting static on the shared app leaks a middleware into every later
test module in the run. The end-to-end consequence is covered by
``test_launcher_e2e.py``, which already drives the real app.
"""

from __future__ import annotations

import unittest

from mesh_silos.launcher import _NextPayloadPathFixer


class _RecordingApp:
    """Captures whatever path finally reaches the static handler."""

    def __init__(self) -> None:
        self.paths: list[str] = []

    async def __call__(self, scope, receive, send) -> None:
        self.paths.append(scope.get("path", ""))


async def _run(path: str) -> tuple[str, str]:
    recorder = _RecordingApp()
    middleware = _NextPayloadPathFixer(recorder)
    head, _, query = path.partition("?")
    scope = {"type": "http", "method": "GET", "path": head, "headers": [],
             "query_string": query}
    await middleware(scope, None, None)
    final_query = scope["query_string"]
    if isinstance(final_query, (bytes, bytearray)):
        final_query = final_query.decode()
    return recorder.paths[-1], final_query


class TestRscPayloadRewrite(unittest.TestCase):
    """The rewrite is narrow: only the RSC payload shape changes."""

    def test_flat_request_becomes_the_directory_that_exists(self):
        self.assertEqual(
            _run_sync("/map/__next.map.__PAGE__.txt"),
            "/map/__next.map/__PAGE__.txt",
        )

    def test_every_shipped_route(self):
        for route in ("silos", "map", "review", "results",
                      "compliance", "observability"):
            with self.subTest(route=route):
                self.assertEqual(
                    _run_sync(f"/{route}/__next.{route}.__PAGE__.txt"),
                    f"/{route}/__next.{route}/__PAGE__.txt",
                )

    def test_query_string_survives_the_rewrite(self):
        """Next appends ?_rsc=... to these requests. The path must be
        corrected while the marker — which is what distinguishes a
        payload request from a plain asset fetch — is left alone."""
        final_path, query = _run_full("/map/__next.map.__PAGE__.txt?_rsc=ZK1eHM")
        self.assertEqual(final_path, "/map/__next.map/__PAGE__.txt")
        self.assertEqual(query, "_rsc=ZK1eHM")

    def test_unrelated_paths_are_untouched(self):
        for path in ("/", "/login", "/healthz", "/api/overview",
                     "/_next/static/chunks/app.js", "/silos/index.html",
                     "/map/index.txt", "/map/__next.map/data.json"):
            with self.subTest(path=path):
                self.assertEqual(_run_sync(path), path)

    def test_raw_path_follows_the_rewrite(self):
        """StaticFiles reads ``raw_path``; a stale value silently voids
        the rewrite. The middleware copies the scope, so assert on what
        the downstream app actually received."""
        import asyncio
        recorder = _RecordingApp()
        middleware = _NextPayloadPathFixer(recorder)
        scope = {"type": "http", "method": "GET", "headers": [],
                 "path": "/map/__next.map.__PAGE__.txt",
                 "query_string": "", "raw_path": b"/map/__next.map.__PAGE__.txt"}
        asyncio.run(middleware(scope, None, None))
        self.assertEqual(recorder.paths[-1], "/map/__next.map/__PAGE__.txt")

    def test_non_http_scopes_pass_through(self):
        """A websocket or lifespan scope must not be rewritten."""
        recorder = _RecordingApp()
        middleware = _NextPayloadPathFixer(recorder)
        scope = {"type": "websocket", "path": "/map/__next.map.__PAGE__.txt"}

        import asyncio

        async def _call():
            await middleware(scope, None, None)

        asyncio.run(_call())
        self.assertEqual(recorder.paths, ["/map/__next.map.__PAGE__.txt"])

    def test_the_shape_that_exists_on_disk_is_what_we_request(self):
        """Ground the test in the real export layout."""
        from pathlib import Path
        out = Path(__file__).resolve().parents[2] / "frontend" / "out"
        if not (out / "index.html").exists():
            self.skipTest("frontend/out not built")
        for route in ("map", "silos"):
            target = out / route / f"__next.{route}" / "__PAGE__.txt"
            with self.subTest(route=route):
                self.assertTrue(
                    target.exists(),
                    f"expected the export to write {target}; the rewrite "
                    f"targets this exact shape",
                )


def _run_sync(path: str) -> str:
    return _run_full(path)[0]


def _run_full(path: str) -> tuple[str, str]:
    import asyncio
    return asyncio.run(_run(path))


if __name__ == "__main__":
    unittest.main()