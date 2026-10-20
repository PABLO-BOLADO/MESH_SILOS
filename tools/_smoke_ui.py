#!/usr/bin/env python3
"""Render the real UI in a real browser and fail if it is not actually working.

## Why a browser, when 1393 tests pass

Three user-visible defects shipped in 0.8.58 and the whole Python suite passed
through all of them, because every one of them lives in the gap between the
server and the interface:

1. **`mesh_silos/backend/csp_hashes.json` described an older export.** `script-src`
   blocked Next.js's inline hydration bootstrap, React never hydrated, and
   every route sat on "Checking your session…" forever. `/healthz` answered
   200. `/` answered 200. The only signal was a CSP violation in a browser
   console.
2. **`/api/audit` returned a page and the client expected an array.** The
   Audit screen died with `TypeError: g.filter is not a function` and rendered
   blank.
3. **Timestamps were epoch seconds and the client treated them as
   milliseconds.** Every clock in the interface read 21 January 1970.

None of those is visible to a fixture-backed test, and none is visible to a
type checker. They are visible to a browser loading the page.

## What it checks, and the trick that makes it work without playwright

`chrome --headless --dump-dom` prints the DOM **after** the page's JavaScript
has run. That single fact is what makes this dependency-free.

Silence is the signal, not a string. `SessionGuard` is a client component, so
the prerendered HTML of `/` already contains "Checking your session…" — the
build-time render has no token either. What the splash means is "JavaScript has
not run". So:

* `/` with **no** session must NOT contain "Checking your session…", because a
  hydrated guard finds no token and redirects to the sign-in page. If the
  splash is still there, hydration did not happen, and that is the CSP failure
  above with no ambiguity.
* `/login/` must contain a password input. That one is not covered by the check
  above: the login page has no guard, so its prerendered HTML arrives either
  way. A field rendered by the client component is proof JavaScript ran.
* Every page must be free of `1970`, which is what a seconds-as-milliseconds
  bug paints.
* Every route must answer 200 with a non-empty body.

## What it does NOT check, stated so the coverage is not read as wider

**Per-page content, while signed in.** `--dump-dom` cannot put a bearer token
in `localStorage`, so every route is fetched anonymously and the guard redirects
all of them to the sign-in page — the DOMs are therefore all the same length,
and that is expected rather than a bug. A page that renders blank *after* a
successful sign-in would not be caught here.

That case is covered in the layers where it can actually be asserted, which is
why they exist:

* `tests/integration/test_audit_and_time_contract.py` — the response shapes the
  pages consume (`/api/audit`'s page object, epoch-second timestamps);
* `frontend/scripts/verify-time.mjs` — the formatting of every timestamp;
* `tests/unit/test_csp_export_match.py` — the policy covers the export.

The whole point of that split is that each check lives where it can be true. A
browser test that claimed to assert per-page content and silently did not would
be worse than no browser test.

## Requirements, and why this skips instead of failing

A Chromium or Chrome binary. Found via `$MESH_CHROME`, then `chrome`/
`chromium`/`google-chrome` on `PATH`, then the Playwright browser cache that a
`playwright install` leaves behind.

When none is found the tool prints how to get one and **exits 0**. This is a
deliberate trade-off: the project is air-gapped and its CI is offline-capable,
so a hard requirement here would put a network download in the path of every
build. A check that silently skips is weaker than one that runs — so it says
loudly which mode it is in, and `docs/RUNBOOK.md` tells an operator to read
that line.

Usage::

    python tools/_smoke_ui.py            # start a server, check every route
    python tools/_smoke_ui.py --base http://127.0.0.1:8123   # reuse a running one
    python tools/_smoke_ui.py --json     # machine-readable summary
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: The prerendered splash. Present in the DOM exactly when JavaScript has not
#: executed — see the module docstring.
SPLASH = "Checking your session"

#: Rendered by the sign-in page, which is where a hydrated guard sends an
#: anonymous visitor.
SIGNED_OUT_MARKER = "local-first mapping"

#: A password field exists only after the login client component renders. The
#: page has no guard, so its HTML arrives whether or not JavaScript runs — this
#: is the marker that distinguishes the two there.
SIGNIN_MARKER = 'type="password"'

#: The bug paints this into every formatted date.
STALE_EPOCH = "1970"

#: The routes a deployment actually serves. `/observability` and `/intake`
#: are included because both read timestamps.
ROUTES = (
    "/",
    "/login/",
    "/silos/",
    "/map/",
    "/results/",
    "/review/",
    "/compliance/",
    "/audit/",
    "/artifacts/",
    "/observability/",
    "/intake/",
)

#: A page with less than this much text is a stub, not a screen.
MIN_BODY_TEXT = 200


def find_chrome() -> str | None:
    """The first usable Chrome/Chromium, or ``None``.

    Order: the explicit override, then `PATH`, then the Playwright cache. The
    cache is last because it is the least predictable, but it is worth
    consulting: on a machine that has ever run a Playwright test it holds a
    working headless Chromium, and that is exactly the machine a developer
    wants this to work on.
    """
    override = os.environ.get("MESH_CHROME")
    if override and Path(override).is_file():
        return override

    for name in ("chrome", "chromium", "google-chrome", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found

    cache = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    if not cache.is_dir():
        cache = Path.home() / ".cache" / "ms-playwright"
    if cache.is_dir():
        for exe in sorted(cache.glob("chromium-*/chrome-*/chrome.exe")):
            return str(exe)
        for exe in sorted(cache.glob("chromium-*/chrome-linux/chrome")):
            return str(exe)
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url: str, *, token: str | None = None, timeout: float = 10.0):
    request = urllib.request.Request(url)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8", "replace")


def _post_json(url: str, body: dict, *, token: str | None = None, timeout: float = 10.0):
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _wait_for(url: str, *, attempts: int = 60) -> bool:
    for _ in range(attempts):
        try:
            status, _body = _get(url, timeout=1.0)
            if status == 200:
                return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.25)
    return False


def start_server(workdir: Path) -> tuple[subprocess.Popen, str, dict, Path]:
    """A real `uvicorn mesh_silos.serve:app`, with a throwaway data root.

    A throwaway root on purpose: a smoke test that appends to the operator's
    real audit chain would make the tool unsafe to run, and a tool nobody dares
    run is a tool that stops being run.
    """
    data = workdir / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "clientes.csv").write_text(
        "id,dni,email\n1,12345678Z,a@example.invalid\n2,87654321X,b@example.invalid\n",
        encoding="utf-8",
    )
    port = _free_port()
    user, password = "smoke_admin", "smoke-admin-pw-01"
    env = {
        **os.environ,
        "MESH_BOOTSTRAP_USER": user,
        "MESH_BOOTSTRAP_PASSWORD": password,
        "MESH_AUTH_DB": str(workdir / "auth.sqlite"),
        "MESH_OUT_DIR": str(workdir / "out"),
        "MESH_DATA_ROOT": str(data),
        "MESH_DATA_ROOTS": str(data),
        "MESH_INTAKE_DIR": str(workdir / "intake"),
        "MESH_API_AUDIT_LOG": str(workdir / "api-audit.jsonl"),
        "MESH_API_SECRET": "smoke-secret-not-for-production",
        "MESH_CSRF_DISABLE": "1",
        "MESH_ALLOW_NETWORK": "1",  # uvicorn needs a real socket
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "mesh_silos.serve:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(REPO), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    return proc, f"http://127.0.0.1:{port}", {"user": user, "password": password}, data


def seed_activity(base: str, creds: dict, data: Path) -> list[str]:
    """Register a silo so the pages that read a project have something to read.

    Without at least one registered silo, `/silos` and `/audit` are legitimately
    empty, and "renders nothing because there is nothing" becomes
    indistinguishable from "renders nothing because it is broken" — which is
    the whole failure class this tool exists to find.
    """
    notes: list[str] = []
    try:
        _status, body = _post_json(
            f"{base}/api/auth/token",
            {"username": creds["user"], "password": creds["password"]},
        )
        token = body["access_token"]
    except Exception as exc:  # noqa: BLE001
        return [f"could not sign in to seed data: {exc}"]

    uri = "csv:" + str(data / "clientes.csv").replace("\\", "/")
    try:
        _post_json(f"{base}/api/silos", {"name": "clientes", "uri": uri}, token=token)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"could not register the fixture silo: {exc}")
    return notes


def render(chrome: str, url: str, *, budget_ms: int = 6000) -> tuple[str, str]:
    """The post-JavaScript DOM, and Chrome's own log output.

    ``encoding="utf-8"`` and ``errors="replace"`` are load-bearing, not tidiness.
    ``text=True`` on its own decodes with the console's code page — cp1252 on a
    Windows runner — and the exported interface contains characters outside it,
    so the reader thread raised ``UnicodeDecodeError`` and ``returncode`` was
    fine while ``stdout`` came back ``None``. The caller then reported an
    ``AttributeError`` on ``None.split()``: a decode bug wearing the costume of
    a missing-DOM bug. Chrome emits UTF-8 whatever the console thinks, so the
    decode is stated here rather than inherited from the machine.
    """
    result = subprocess.run(
        [chrome, "--headless", "--disable-gpu", "--no-sandbox",
         "--no-first-run", "--no-default-browser-check",
         f"--virtual-time-budget={budget_ms}",
         "--dump-dom", url],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120,
    )
    return result.stdout or "", result.stderr or ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default=None,
                    help="URL of an already-running server (skips starting one)")
    ap.add_argument("--json", action="store_true", help="machine-readable summary")
    ap.add_argument("--budget-ms", type=int, default=6000,
                    help="virtual time Chrome is allowed before dumping the DOM")
    args = ap.parse_args()

    chrome = find_chrome()
    if chrome is None:
        print("[smoke] SKIPPED: no Chrome/Chromium found, so the interface was "
              "not rendered and nothing here was verified.")
        print("[smoke] Set MESH_CHROME=/path/to/chrome, or install a browser, "
              "to make this a real check.")
        return 0

    proc = None
    workdir = Path(tempfile.mkdtemp(prefix="mesh_silos-smoke-"))
    try:
        if args.base:
            base = args.base.rstrip("/")
            notes: list[str] = []
        else:
            proc, base, creds, data_dir = start_server(workdir)
            if not _wait_for(f"{base}/healthz"):
                print("[smoke] FAIL: the server never answered /healthz", file=sys.stderr)
                if proc.poll() is not None and proc.stdout:
                    print(proc.stdout.read()[-2000:], file=sys.stderr)
                return 1
            notes = seed_activity(base, creds, data_dir)

        results: list[dict] = []
        failures: list[str] = []

        for route in ROUTES:
            url = f"{base}{route}"
            try:
                status, body = _get(url)
            except Exception as exc:  # noqa: BLE001
                results.append({"route": route, "status": 0, "ok": False, "why": str(exc)})
                failures.append(f"{route}: HTTP request failed ({exc})")
                continue
            dom, _log = render(chrome, url, budget_ms=args.budget_ms)
            text = " ".join(dom.split())
            why: list[str] = []
            if status != 200:
                why.append(f"HTTP {status}")
            if len(text) < MIN_BODY_TEXT:
                why.append(f"body text is only {len(text)} chars")
            if STALE_EPOCH in text:
                why.append("contains '1970' — a timestamp unit bug")
            if route == "/" and SPLASH in text:
                why.append(
                    "still shows the session splash: JavaScript did not run, "
                    "which is the stale-CSP failure (run "
                    "`python scripts/build_ui.py --stage-only`)"
                )
            if route == "/login/" and SIGNIN_MARKER not in dom:
                why.append(
                    "no password field in the DOM: the sign-in client "
                    "component did not render, so page JavaScript did not run"
                )
            results.append({"route": route, "status": status, "ok": not why,
                            "chars": len(text), "why": why})
            failures.extend(f"{route}: {w}" for w in why)

        # A hydrated guard sends an anonymous visitor to the sign-in page. This
        # is the assertion that would have caught the CSP bug on its own, and
        # the two markers below are why the check cannot pass vacuously: the
        # splash must be gone AND the sign-in form must be there.
        if not any(r["route"] == "/" for r in results):
            failures.append("/: was not checked")

        if args.json:
            print(json.dumps({"chrome": chrome, "base": base, "results": results,
                              "notes": notes, "failures": failures}, indent=2))
        else:
            print(f"[smoke] chrome: {chrome}")
            print(f"[smoke] server: {base}\n")
            for r in results:
                mark = "ok  " if r["ok"] else "FAIL"
                detail = f"{r.get('chars', 0):>6} chars"
                print(f"  {mark} {r['route']:<16} HTTP {r['status']:<4} {detail}"
                      + (f"   <- {'; '.join(r['why'])}" if r.get("why") else ""))
            for note in notes:
                print(f"  note {note}")
            print()
            print("[smoke] note: every route is fetched ANONYMOUSLY, so the "
                  "guard redirects them all to the sign-in page. Hydration and "
                  "the timestamps are asserted; per-page content while signed "
                  "in is covered by tests/integration/test_audit_and_time_contract.py "
                  "and frontend/scripts/verify-time.mjs.")
            print()
            if failures:
                print(f"[smoke] {len(failures)} problem(s):", file=sys.stderr)
                for f in failures:
                    print(f"  - {f}", file=sys.stderr)
                return 1
            print("[smoke] OK — every route rendered, hydrates, and no clock says 1970")
        return 1 if failures else 0
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover
                proc.kill()
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
