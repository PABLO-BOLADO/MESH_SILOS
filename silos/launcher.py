"""One-click launcher — start the FastAPI backend + open the UI in a browser.

``python -m silos.launcher`` is the entry point for the single-binary
installer produced by ``tools/build_installer.sh``. It:

  1. Starts ``backend.app:app`` on a free port via uvicorn.
  2. Mounts the prebuilt ``frontend/out/`` (or the Next.js ``.next/``)
     under ``/`` so the UI loads from the same origin as the API.
  3. Opens the default browser to the launcher URL.
  4. Stops cleanly on Ctrl+C (SIGINT).

The build script copies the Next.js ``out/`` directory next to the
binary so PyInstaller's ``--add-data`` picks it up. In dev mode
the launcher falls back to ``http://localhost:3000`` and tells the
user to run ``npm run dev`` themselves.

Why this exists
---------------
The master-prompt §10 deployment shape is "single-binary, double-click
to run". ``silos.launcher`` is the smallest Python module that
delivers that on top of the existing FastAPI app without rewriting
the backend.
"""

from __future__ import annotations

import os
import socket
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn  # type: ignore[import-untyped]

# v0.6.1: the app object is resolved lazily, at call time, instead of
# being bound here at import time.
#
# ``from backend.app import app`` froze whatever instance existed when
# this module was first imported. If anything reloads ``backend.app``
# afterwards — which the test suite does, to point the auth database at
# a temp dir — every function in this module keeps mutating the dead
# object while the server serves the new one. The visible symptom was
# a 404 on ``/``: ``_mount_static`` had happily mounted the frontend
# onto an app nobody was listening on.
#
# Nothing in production reloads the module, but resolving lazily costs
# one dict lookup and removes a whole class of desynchronisation.


def _current_app():
    """The live FastAPI application instance."""
    from backend.app import app as _app

    return _app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _resolve_static_dir() -> Path | None:
    """Find the prebuilt Next.js ``out/`` directory.

    Search order:

      1. ``$SILOS_FRONTEND_OUT`` (explicit override). If the
         variable is set, only this path is consulted — useful for
         ``PyInstaller`` overrides and for tests that want a
         deterministic directory.
      2. ``<repo>/frontend/out`` (dev mode).
      3. ``<binary>/frontend/out`` (PyInstaller bundle).

    Returns the first path that exists and contains ``index.html``,
    or ``None``.
    """
    env = os.environ.get("SILOS_FRONTEND_OUT")
    if env:
        candidate = Path(env)
        if candidate.exists() and (candidate / "index.html").exists():
            return candidate
        # Env var set but path unusable — don't silently fall back to
        # the bundled one; the caller wanted control.
        return None
    candidates = [
        Path(__file__).resolve().parent.parent / "frontend" / "out",
        Path(__file__).resolve().parent / "frontend" / "out",
    ]
    for c in candidates:
        if c.exists() and (c / "index.html").exists():
            return c
    return None


def _mount_static(static_dir: Path) -> None:
    """Mount the static frontend at / so SPA + API share origin.

    v0.6.1 — this is now idempotent. Previously calling it twice stacked
    a second ``/`` mount behind the first, and because Starlette matches
    routes in order the FIRST mount kept serving forever: an embedded
    deployment that re-mounted after a frontend rebuild would silently
    continue to serve the stale build. We now drop any previous mount
    at the same paths before installing the new one.
    """
    from fastapi.staticfiles import StaticFiles  # type: ignore
    from starlette.routing import Mount

    application = _current_app()

    # Next.js export emits assets under _next/static and the HTML at
    # index.html. The ``html=True`` flag makes StaticFiles serve
    # index.html as the fallback for unknown paths.
    for target in ("/_next/static", "/"):
        # Starlette normalises a root mount's path to "", so a "/" mount
        # must be matched by both spellings or the stale one survives.
        aliases = {target, target.rstrip("/")}
        application.router.routes[:] = [
            r for r in application.router.routes if not (isinstance(r, Mount) and getattr(r, "path", None) in aliases)
        ]

    application.mount("/_next/static", StaticFiles(directory=str(static_dir / "_next" / "static")), name="next-static")
    application.mount("/", StaticFiles(directory=str(static_dir), html=True), name="frontend")


def _open_browser_when_ready(url: str) -> None:
    def _worker():
        for _ in range(50):  # wait up to 5 s for the server to come up
            time.sleep(0.1)
            try:
                with socket.create_connection(("127.0.0.1", _PORT), timeout=0.5):
                    break
            except OSError:
                continue
        try:
            webbrowser.open(url, new=2, autoraise=True)
        except Exception:  # pragma: no cover - browser not available
            pass

    threading.Thread(target=_worker, daemon=True).start()


def main() -> int:
    global _PORT
    _PORT = int(os.environ.get("SILOS_PORT", "0")) or _find_free_port()
    static_dir = _resolve_static_dir()
    if static_dir:
        _mount_static(static_dir)
        url = f"http://127.0.0.1:{_PORT}/"
        print(f"[silos] UI mounted from {static_dir}")
    else:
        url = "http://127.0.0.1:3000"
        print(
            f"[silos] No built frontend found. API only on :{_PORT}.\n"
            f"      To see the UI, run `cd frontend && npm run dev` in another shell\n"
            f"      and open {url}"
        )
    print(f"[silos] Backend listening on {url}")
    print("[silos] Auth:  POST /auth/token  (set $SILOS_BOOTSTRAP_USER + $SILOS_BOOTSTRAP_PASSWORD first)")
    print("[silos] Press Ctrl+C to stop.")

    _open_browser_when_ready(url)

    uvicorn.run(
        _current_app(),
        host="127.0.0.1",
        port=_PORT,
        log_level="info",
        access_log=False,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


_PORT: int = 0
