"""The CSP is enforced by a browser, not by a string (BACK-B5, A4 control 6).

## Why this cannot be a unit test

`tools/_verify_csp.py` proves the *policy* lists every inline script that exists.
That is necessary and not sufficient: a policy is only a control if a browser
refuses the script it does not list. Between the two statements sits the whole
class of defect this file exists to rule out — a header that is never sent, a
directive misspelt, `script-src` shadowed by a laxer default, or a
`Content-Security-Policy-Report-Only` where the enforcing header was meant.

So the experiment is the real thing: doctor a **copy** of the staged export with
an inline `<script>` that has no hash, serve that copy through the real ASGI app,
load it in a real Chromium, and read whether the script ran.

## What each assertion earns

1. **The injected script did not run.** This is the control. If it runs, the
   product's browser-side defence is a document, not a mechanism.
2. **The browser reported a CSP violation.** Otherwise "did not run" could be a
   parse error, a 404, or a page that never loaded — a false green of exactly the
   kind this report keeps finding.
3. **The shipped hashed bootstrap still ran.** The negative direction: a policy
   that blocks everything is also "enforced" and ships a blank page, which is the
   v0.8.58 defect the hashes were added to fix.
4. **The gate the CI runs agrees.** `uncovered_hashes()` — the function
   `tools/_verify_csp.py` calls — applied to the doctored copy must name the
   injected script. A static gate that passes on the clean tree and stays silent
   on the doctored one is a gate whose silence means nothing.

## Skip, never green

No Chromium on this machine means the control was **not exercised**. The test
skips with a reason that says so, and `tools/_audit_security_controls.py` prints
that skip rather than counting it as a pass.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXPORT = REPO / "mesh_silos" / "frontend" / "out"

pytest.importorskip("websockets", reason="the CDP driver needs websockets")

INLINE_BODY = "window.__b5_inline_ran = true;"


def _journeys():
    """The browser driver, loaded by path.

    `tools/` has no `__init__.py` (the tools are scripts), and this tree has
    exactly one CDP client. A second copy here would be a second thing to keep
    working.

    The module is registered in ``sys.modules`` **before** it executes, which is
    not optional: it defines ``@dataclass`` classes whose annotations are
    resolved through ``sys.modules[cls.__module__].__dict__``, and a module
    executed without a ``sys.modules`` entry makes every one of them raise
    ``AttributeError: 'NoneType' object has no attribute '__dict__'``. Measured
    on the first attempt at this file.
    """
    import importlib.util

    name = "_b5_journeys"
    path = REPO / "tools" / "_browser_journeys.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        pass  # keep it registered: the dataclasses resolve lazily
    return module


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(url: str, attempts: int = 160) -> bool:
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.25)
    return False


def _doctored_export(root: Path) -> Path:
    """A copy of the staged export with one unhashed inline script in `<head>`.

    Injected *before* the existing hashed bootstrap so the browser meets it
    first: a script CSP blocks must be blocked wherever it appears, and putting
    it first removes any question of ordering.
    """
    copy = root / "out"
    shutil.copytree(EXPORT, copy)
    index = copy / "index.html"
    html = index.read_text(encoding="utf-8")
    marker = f"<script>{INLINE_BODY}</script>"
    at = html.lower().find("<head>")
    assert at != -1, "the staged export has no <head>; this probe assumes the shipped shape"
    at += len("<head>")
    index.write_text(html[:at] + marker + html[at:], encoding="utf-8")
    return copy


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    """A real ASGI server serving the doctored copy, on a real port."""
    if not EXPORT.is_dir():
        pytest.skip("the UI export is not staged, so there is no export to enforce a CSP over")
    journeys = _journeys()
    chrome = journeys.find_chrome()
    if chrome is None:
        pytest.skip(
            "no Chrome/Chromium found, so the CSP was NOT exercised in a browser "
            "and this control is unverified. Set MESH_CHROME, or run "
            "`playwright install chromium`."
        )

    root = tmp_path_factory.mktemp("b5-csp")
    copy = _doctored_export(root)
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("MESH_")}
    env.update({
        "MESH_FRONTEND_OUT": str(copy),
        "MESH_ALLOW_NETWORK": "1",       # uvicorn binds a socket
        "MESH_LLM_DISABLED": "1",
        "MESH_AUTH_MODE": "local",
        "MESH_DATA_ROOT": str(root / "data"),
        "MESH_DATA_ROOTS": str(root / "data"),
        "MESH_OUT_DIR": str(root / "out"),
        "MESH_AUTH_DB": str(root / "auth.sqlite"),
        "MESH_INTAKE_DIR": str(root / "intake"),
        "MESH_API_AUDIT_LOG": str(root / ".silos" / "api-audit.jsonl"),
        "MESH_API_SECRET": "b5-csp-secret-not-for-production",
        "MESH_CSRF_DISABLE": "1",
    })
    (root / "data").mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "mesh_silos.serve:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(REPO), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        if not _wait_for(url + "/healthz"):
            proc.kill()
            out = proc.communicate()[0]
            pytest.fail(f"the server never answered on {url}:\n{out}")
        yield {"url": url, "copy": copy, "chrome": chrome,
               "journeys": journeys, "root": root}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="module")
def page(served):
    """One browser, one load of `/`, and everything it observed.

    Loaded once for the assertions that share it: three Chromium launches would
    triple the cost for no extra evidence, and the *same* observation should not
    be re-derived from three separate runs.
    """
    journeys = served["journeys"]
    browser = journeys.Browser(
        exe=served["chrome"],
        port=_free_port(),
        profile=served["root"] / "profile",
    )
    browser.start()
    try:
        since = browser.mark()
        browser.navigate(served["url"] + "/")
        # A violation lands on the Log domain asynchronously, after the load.
        time.sleep(1.0)
        ran = browser.evaluate("window.__b5_inline_ran === true")
        hydrated = browser.evaluate(
            "typeof window.__next_f !== 'undefined' || "
            "!!document.querySelector('script[src*=\"_next\"]')"
        )
        unexpected, explained = browser.console_errors(since)
        yield {
            "ran": ran,
            "hydrated": hydrated,
            "errors": unexpected + explained,
            "html_bytes": browser.evaluate("document.documentElement.outerHTML.length") or 0,
        }
    finally:
        browser.close()


class TestThePolicyIsAMechanism:
    def test_an_unhashed_inline_script_does_not_run(self, page):
        """The control. If this fails, the CSP is a document, not a defence."""
        assert page["ran"] is False, (
            "an inline <script> with no sha256 in the policy executed in the "
            "browser. `script-src 'self'` is therefore not being enforced, and "
            "the CSP claim in docs/SECURITY.md is false."
        )

    def test_the_browser_says_it_blocked_something(self, page):
        """`did not run` must mean *blocked*, not *never loaded*."""
        texts = " ".join(str(e.get("text", "")) for e in page["errors"])
        assert "Content Security Policy" in texts or "Refused to execute" in texts, (
            "the injected script did not run, but the browser reported no CSP "
            "violation — so 'did not run' may only mean the page never loaded. "
            f"Observed: {texts[:500]!r}"
        )

    def test_the_page_actually_rendered(self, page):
        """A blank page would also pass the first assertion, for the wrong reason."""
        assert page["html_bytes"] and page["html_bytes"] > 500, page["html_bytes"]

    def test_the_shipped_bootstrap_survived_the_policy(self, page):
        """The other direction: the hashed inline scripts must still execute.

        A policy that blocks everything is also 'enforced' and ships a blank
        page — the v0.8.58 defect the hashes were added to fix.
        """
        assert page["hydrated"] is True, (
            "the hashed bootstrap did not run, so the policy is blocking the "
            "shipped scripts too and every route would stay on the splash"
        )


class TestTheStaticGateAgreesWithTheBrowser:
    def test_the_gate_names_the_script_the_browser_blocked(self, served):
        """Same predicate the CI gate uses, pointed at the doctored copy.

        `uncovered_hashes()` is the function `tools/_verify_csp.py` calls. If it
        does not name the injected script, then the gate would have stayed green
        on a build that ships an unhashed inline script — and its silence in CI
        would be worth nothing.
        """
        from mesh_silos.security.csp import uncovered_hashes

        policy = ["'sha256-" + "A" * 43 + "='"]  # a policy that matches nothing
        uncovered = uncovered_hashes(served["copy"], policy)

        digest = hashlib.sha256(INLINE_BODY.encode("utf-8")).digest()
        injected = "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"
        assert injected in uncovered, (
            "the static gate did not report the injected inline script as "
            f"uncovered. It reported {len(uncovered)} hash(es): {uncovered[:3]}"
        )
