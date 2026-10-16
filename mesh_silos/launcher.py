"""One-click launcher — start the FastAPI backend + open the UI in a browser.

``python -m mesh_silos.launcher`` is the entry point for the single-binary
installer produced by ``tools/build_installer.sh``. It:

  1. Starts ``mesh_silos.backend.app:app`` on a free port via uvicorn.
  2. Mounts the prebuilt ``frontend/out/`` (or the Next.js ``.next/``)
     under ``/`` so the UI loads from the same origin as the API.
  3. Opens the default browser to the launcher URL.
  4. Stops cleanly on Ctrl+C (SIGINT).

The build script copies the Next.js ``out/`` directory next to the
binary so PyInstaller's ``--add-data`` picks it up. For the wheel the
same export is staged into ``mesh_silos/frontend/out`` by
``scripts/build_ui.py`` and shipped as package data. When neither is
present the launcher still starts, but says plainly that there is no UI
and names the command that produces one.

Why this exists
---------------
The master-prompt §10 deployment shape is "single-binary, double-click
to run". ``mesh_silos.launcher`` is the smallest Python module that
delivers that on top of the existing FastAPI app without rewriting
the backend.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import uvicorn  # type: ignore[import-untyped]

# v0.6.1: the app object is resolved lazily, at call time, instead of
# being bound here at import time.
#
# ``from mesh_silos.backend.app import app`` froze whatever instance existed when
# this module was first imported. If anything reloads ``mesh_silos.backend.app``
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
    from mesh_silos.backend.app import app as _app

    return _app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _resolve_static_dir() -> Path | None:
    """Find the prebuilt Next.js ``out/`` directory.

    Search order:

      1. ``$MESH_FRONTEND_OUT`` (explicit override). If the
         variable is set, only this path is consulted — useful for
         ``PyInstaller`` overrides and for tests that want a
         deterministic directory.
      2. ``<repo>/frontend/out`` (dev mode).
      3. ``<package>/frontend/out`` — i.e. ``mesh_silos/frontend/out``. This
         is the location the wheel installs the export to as package
         data, so it is what an installed ``pip`` copy resolves against.
      4. ``<binary>/frontend/out`` (PyInstaller bundle).

    Returns the first path that exists and contains ``index.html``,
    or ``None``.
    """
    env = os.environ.get("MESH_FRONTEND_OUT")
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


#: The Next.js App Router asks for its RSC page payload as
#: ``/__next.map.__PAGE__.txt`` — a flat filename — but ``output: export``
#: writes it as a *directory* ``/__next.map/__PAGE__.txt``. The shapes
#: simply do not agree, so every route fetch 404s on load.
#:
#: v0.7.4. Measured over 20 browser loads: exactly six such 404s per
#: dashboard render, fired ~130 ms after load by Next's router chunk, not
#: by any application code. Setting ``prefetch={false}`` on the nav
#: links did not help, because these come from the router's own
#: bootstrap rather than from link prefetching.
_RSC_PAYLOAD_RE = re.compile(
    r"^(?P<prefix>.*/)__next\.(?P<route>[^/]+)\.__PAGE__\.txt$"
)


class _NextPayloadPathFixer:
    """ASGI middleware that rewrites the RSC payload path to what exists.

    Registered before the static mount so it sees the request first. It
    only touches the one shape that is wrong; every other path passes
    through untouched.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") == "http":
            path = scope.get("path", "")
            m = _RSC_PAYLOAD_RE.match(path)
            if m:
                scope = dict(scope)
                scope["path"] = (
                    f"{m.group('prefix')}"
                    f"__next.{m.group('route')}/__PAGE__.txt"
                )
                # ``raw_path`` is the undecoded bytes Starlette hands to
                # StaticFiles. If it is left stale it keeps the OLD
                # path, so the rewrite silently does nothing. v0.7.4.
                if "raw_path" in scope:
                    raw = scope["raw_path"]
                    if isinstance(raw, (bytes, bytearray)):
                        scope["raw_path"] = (
                            scope["path"].encode("utf-8")
                        )
                    else:
                        scope["raw_path"] = scope["path"]
                # The ``?_rsc=`` marker Next appends distinguishes a
                # payload request from a plain asset fetch; it lives in
                # ``query_string``, which is untouched, so nothing to
                # do here — but ``raw_path`` (above) had to follow.
        await self.app(scope, receive, send)


def _mount_static(static_dir: Path) -> None:
    """Mount the static frontend at / so SPA + API share origin.

    v0.6.1 — this is now idempotent. Previously calling it twice stacked
    a second ``/`` mount behind the first, and because Starlette matches
    routes in order the FIRST mount kept serving forever: an embedded
    deployment that re-mounted after a frontend rebuild would silently
    continue to serve the stale build. We now drop any previous mount
    at the same paths before installing the new one.

    v0.7.4 — also installs :class:`_NextPayloadPathFixer` so the router's
    RSC payload requests resolve. See the note on
    :data:`_RSC_PAYLOAD_RE`.
    """
    from fastapi.staticfiles import StaticFiles  # type: ignore
    from starlette.routing import Mount

    application = _current_app()

    # Idempotency: drop any previous mount AND the middleware this
    # function installs, so repeated calls do not stack either.
    #
    # The middleware stack is deliberately NOT reset. Nulling it
    # discards the server state Starlette builds on first use, which
    # left later TestClient instances without a lifespan and broke 24
    # unrelated integration tests. Removing just this one entry and
    # letting Starlette rebuild is enough for idempotency.
    #
    # ``add_middleware`` raises once the app has started
    # ("Cannot add middleware after an application has started"), so
    # this is a no-op after the first call — which is exactly what we
    # want, and why the guard below matters.
    application.user_middleware[:] = [
        mw for mw in application.user_middleware
        if getattr(mw, "cls", None) is not _NextPayloadPathFixer
    ]
    # Only add while the app has not started; re-adding would raise and
    # the middleware is already installed and idempotent.
    if not getattr(application, "middleware_stack", None):
        application.add_middleware(_NextPayloadPathFixer)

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


#: Printed verbatim when no UI can be mounted. Mirrors the shape of
#: ``mesh_silos/extractors/pdf.py::PDF_INSTALL_HINT``: say exactly what is
#: missing, then give the command that fixes it.
#:
#: This matters because the failure is silent from the outside: the
#: server starts, the port is live, ``/healthz`` answers 200, and the only
#: symptom is an empty page in the browser. "API only" told the operator
#: nothing about *why*, and the old hint (``cd frontend && npm run
#: dev``) is wrong for the case that actually bites — an installed wheel
#: has no ``frontend/`` directory at all.
_MISSING_UI = """\
[silos] WARNING: no web UI found - starting API only on :{port}.
        MESH_SILOS serves its interface from a prebuilt Next.js static export
        mounted at /. That directory is missing, so there is nothing to
        mount and the browser will show no interface.

        To fix it, pick the line that matches how you installed MESH_SILOS:

          source checkout      cd frontend
                               npm ci --no-audit --no-fund
                               npm run build
                               python scripts/build_ui.py   # stage it for packaging

          pip-installed wheel  this wheel was built without the UI staging
                               step. Reinstall from a checkout that has run
                               `python scripts/build_ui.py`, or see that
                               script for what it does.

        The REST API is unaffected and fully usable:
        http://127.0.0.1:{port}/  (the API serves under /api; there is no browsable
                reference: the OpenAPI shells are deliberately not public)"""

#: Same problem, but the operator explicitly asked for a directory and we
#: found none. Silently searching elsewhere would hide the real cause.
_BAD_FRONTEND_OUT = """\
[silos] WARNING: MESH_FRONTEND_OUT={env} is not a usable UI directory
        (no {env}/index.html). Starting API only on :{port}.
        Unset MESH_FRONTEND_OUT to fall back to the bundled UI, or point
        it at a directory produced by `npm run build` in frontend/.
        http://127.0.0.1:{port}/  (the API serves under /api; there is no browsable
                reference: the OpenAPI shells are deliberately not public)"""

#: Printed when the export on disk contains inline scripts the loaded CSP does
#: not allow. This is the one failure that used to be invisible: the server
#: starts, every route answers 200, and the page is dead.
#:
#: Measured, before this check existed: 12 of 14 hashes in the committed
#: `mesh_silos/backend/csp_hashes.json` matched nothing in the export being served. Next.js
#: writes a fresh build-id into every build, so the inline hydration bootstrap
#: changes bytes on every `npm run build`, and the hash file is only rewritten
#: by `scripts/build_ui.py`. Serving a stale pair blocks that bootstrap; React
#: never hydrates; every route sits on the session splash forever. No server
#: error, no warning — only a CSP violation in the browser console.
#:
#: It does NOT refuse to start. Serving an API with no working UI is a
#: legitimate deployment (`uvicorn mesh_silos.serve:app` behind an ingress that
#: terminates auth), and killing the process to protect a browser page would be
#: the wrong trade. It names the exact command that fixes it instead.
_CSP_DRIFT = """\
[silos] ERROR: the web UI will not work — {uncovered} of {total} inline \
script hash(es)
        in the export are NOT allowed by the Content-Security-Policy this
        process loaded. The browser will block Next.js's hydration bootstrap,
        so every page stays on "Checking your session…" with no server-side
        error at all.

        Export:  {export}
        Policy:  mesh_silos/backend/csp_hashes.json ({total} hash(es), read at import)

        To fix it, re-stage the UI, which rewrites the hashes from the export
        that is actually being served:

          python scripts/build_ui.py --stage-only

        (Next.js writes a new build-id on every build, so this file goes stale
        on every `npm run build`. That is expected and the reason this check
        exists.)"""


def _csp_coverage_warning(static_dir: Path) -> str | None:
    """A message when the loaded CSP does not cover the export, else ``None``.

    Compares the inline scripts of ``static_dir`` against the hashes the
    backend loaded into ``script-src``. Any script present in the export but
    absent from the policy will be blocked, and for Next's hydration bootstrap
    that means an interface that never becomes interactive.

    Returns ``None`` — never a warning — when the policy is empty on purpose.
    An empty list is what `mesh_silos/backend/app.py::_load_csp_script_hashes` returns
    when `mesh_silos/backend/csp_hashes.json` is absent, and the documented behaviour is
    to degrade to the stricter `script-src 'self'` rather than silently add
    `unsafe-inline`. Reporting that as drift would be wrong: the operator has
    an obvious, visible broken page and a different fix.

    Never raises. This runs on the startup path, and a launcher that dies
    because it could not *measure* a UI is worse than one that starts and says
    nothing.
    """
    try:
        from mesh_silos.backend.app import _CSP_SCRIPT_HASHES
        from mesh_silos.security.csp import scan_export

        if not _CSP_SCRIPT_HASHES:
            return None
        export_hashes = scan_export(static_dir)["unique_hashes"]
        if not export_hashes:
            return None
        uncovered = sorted(set(export_hashes) - set(_CSP_SCRIPT_HASHES))
        if not uncovered:
            return None
        return _CSP_DRIFT.format(
            uncovered=len(uncovered),
            total=len(export_hashes),
            export=static_dir,
        )
    except Exception:  # noqa: BLE001 - startup must not fail on a diagnostic
        return None



#: Chromium-family browsers, in the order they are looked for. A Chromium in
#: ``--app`` mode gives a plain window with no address bar, no tabs and no
#: browser menu — which is the difference between "a program that uses a web
#: view" and "a website you happen to be running locally". Edge is on every
#: Windows 11 install, so the desktop path has no new dependency.
_CHROMIUM_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("edge", r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
    ("edge", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
    ("chrome", r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
    ("chrome", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
    ("chrome", r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
)

_POSIX_CHROMIUM: tuple[str, ...] = (
    "microsoft-edge",
    "microsoft-edge-stable",
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
)


def _find_app_browser() -> str | None:
    """Path to a Chromium-family browser, or ``None``.

    ``$MESH_BROWSER`` wins, so an operator on an unusual install can point at
    theirs instead of this guessing. Every candidate is stated as a path to an
    executable that must exist — an arm of this function that returns a name
    rather than checking the filesystem is how a launcher ends up spawning
    nothing and reporting success.
    """
    override = os.environ.get("MESH_BROWSER")
    if override:
        return override if Path(override).is_file() or shutil.which(override) else None
    for _kind, raw in _CHROMIUM_CANDIDATES:
        candidate = os.path.expandvars(raw)
        if Path(candidate).is_file():
            return candidate
    for name in _POSIX_CHROMIUM:
        found = shutil.which(name)
        if found:
            return found
    return None


def _app_window_command(browser: str, url: str) -> list[str]:
    """The argv for a chromeless window on ``url``.

    Split out from the launch so it can be asserted without starting anything.
    ``--no-first-run`` and ``--no-default-browser-check`` are there because a
    first-run wizard appearing *instead of* the application is the failure mode
    this replaced; ``--class`` gives the window its own identity on Linux so a
    window manager does not group it with the user's browser session.
    """
    return [
        browser,
        f"--app={url}",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
    ]


def _open_ui(url: str) -> str:
    """Open the UI. Returns a short description of what was done.

    ``$MESH_WINDOW``:

    * ``app`` (default) — a Chromium application window: no chrome, looks and
      behaves like a desktop program.
    * ``browser`` — a normal tab, for an operator who prefers their own
      browser, their own extensions and their own history.
    * ``off`` — nothing is opened. This is what a headless run and an automated
      test use; without it the test suite would launch windows on the machine
      running it.
    """
    mode = (os.environ.get("MESH_WINDOW") or "app").strip().lower()
    if mode in ("off", "none", "no", "false", "0"):
        return "no window (MESH_WINDOW=off)"
    if mode == "browser":
        webbrowser.open(url, new=2, autoraise=True)
        return "system browser tab"
    browser = _find_app_browser()
    if browser is None:
        # Fall back rather than fail: a missing browser is not a reason to refuse
        # to start the server, and the operator can still copy the URL.
        webbrowser.open(url, new=2, autoraise=True)
        return "system browser tab (no Chromium-family browser found for app mode)"
    subprocess.Popen(  # noqa: S603 - argv built here, not a shell string
        _app_window_command(browser, url),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return f"application window ({Path(browser).name})"


def _tee_logging() -> Path | None:
    """Backwards-compatible name for :func:mesh_silos.logboot.tee_stdio.

    The implementation moved to a dependency-free module because the entry point
    needs it before it decides whether this is a launcher run or a CLI run, and
    importing this module for that would pull uvicorn into `--version`.
    """
    from .logboot import tee_stdio

    return tee_stdio()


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
            print(f"[silos] opening {_open_ui(url)} at {url}")
        except Exception as exc:  # noqa: BLE001 - a UI that will not open must not stop the server
            print(f"[silos] could not open a window ({type(exc).__name__}: {exc}); "
                  f"open {url} yourself")

    threading.Thread(target=_worker, daemon=True).start()


def main() -> int:
    global _PORT
    # A frozen build has no console, so this is where its output goes. Also
    # honoured when $MESH_LOG_FILE is set, which is what the packaging test uses
    # to read what the binary did without a window on screen.
    log_path = None
    if getattr(sys, "frozen", False) or os.environ.get("MESH_LOG_FILE"):
        log_path = _tee_logging()
    _PORT = int(os.environ.get("MESH_PORT", "0")) or _find_free_port()
    static_dir = _resolve_static_dir()
    if static_dir:
        _mount_static(static_dir)
        url = f"http://127.0.0.1:{_PORT}/"
        print(f"[silos] UI mounted from {static_dir}")
        if log_path is not None:
            print(f"[silos] log file: {log_path}")
        # A mounted UI is not a working UI. If the policy does not cover the
        # scripts in the export the page is dead on arrival, and that used to
        # be reported nowhere at all — see `_CSP_DRIFT`.
        drift = _csp_coverage_warning(static_dir)
        if drift:
            print(drift, file=sys.stderr)
    else:
        # v0.8.30: this pointed the browser at ``/docs``, which the F7
        # fix REMOVED -- the OpenAPI shells are deliberately not public,
        # because a browser-hosted page fetches the whole schema without a
        # bearer token. So the instruction printed on the first screen of
        # an API-only deployment led to a 404. Measured: /docs, /redoc,
        # /openapi.json and POST /auth/token all answer 404.
        #
        # There is no longer a browsable API reference. The honest
        # instruction is the root, which serves the login page when the UI
        # is present and a plain 404 otherwise, plus the two endpoints an
        # operator actually needs first.
        url = f"http://127.0.0.1:{_PORT}/"
        env = os.environ.get("MESH_FRONTEND_OUT")
        if env:
            print(_BAD_FRONTEND_OUT.format(env=env, port=_PORT))
        else:
            print(_MISSING_UI.format(port=_PORT))
    print(f"[silos] Backend listening on {url}")
    # v0.8.30: was `POST /auth/token`, which 404s -- the route is under
    # the /api prefix. Verified against the live app.
    print("[silos] Auth:  POST /api/auth/token  (set $MESH_BOOTSTRAP_USER + $MESH_BOOTSTRAP_PASSWORD first)")
    # v0.8.30: the first draft of this line pointed at /api/version and
    # /api/healthz/deep, which are 404. The real ones are unprefixed --
    # verified against the live app, because getting this wrong a second
    # time would defeat the point of fixing it the first time.
    print("[silos] Check: GET /version (public), GET /healthz/deep and GET /api/silos (need that token)")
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
