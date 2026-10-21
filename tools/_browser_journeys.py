#!/usr/bin/env python3
"""Browser journeys: the five walk-throughs `_smoke_ui.py` explicitly cannot do.

## Why this exists, in the smoke test's own words

`tools/_smoke_ui.py` renders every route with `chrome --headless --dump-dom` and
asserts the DOM after JavaScript has run. It says, correctly, what that cannot
cover:

> **Per-page content, while signed in.** `--dump-dom` cannot put a bearer token
> in `localStorage`, so every route is fetched anonymously and the guard
> redirects all of them to the sign-in page.

That is the gap this tool closes. It speaks the Chrome DevTools Protocol, so it
can sign in, keep the token the page stored, and then *drive* the pages: press
keys, type into the YAML editor, click a decision, and read what landed on disk.
The five journeys are the ones a structural dump cannot express:

1. **sign in** and land on the shell, with **zero console errors**;
2. **`/map` by keyboard**: open a database, open a table, `Escape` back, and the
   **focus never leaves** the map while doing it;
3. **`/intake`**: type YAML into the editor, press Save, and compare the file on
   disk to the bytes typed — the acceptance the front band left open and that
   nothing had ever executed;
4. **`/review`**: press Accept on a real pair and confirm the decision reached
   the audit chain, recording where focus ends up;
5. **`/artifacts`**: the route nothing opened, which is how a client that cannot
   read its own endpoint stayed green through three UI gates. It asserts zero
   console errors, at least one rendered row, and that the number of rows equals
   `len(items)` from `/api/artifacts` asked in the page's own session `[M]`.

## The driver: `websockets`, not `playwright` — measured, not assumed

Three facts decided it `[M]`:

| option | bytes added | reuses the cached Chromium? |
| --- | --- | --- |
| `pip install playwright` | **106.7 MB** installed | **no** — 1.64 asks for `chromium_headless_shell-1248`; this
machine caches `-1243`, so `launch()` fails and asks for a ~130 MB download |
| `pip install websockets` | **797 KB**, no transitive deps | **yes** — speaks CDP to the Chrome already here |

137x less, and the second column is the one that matters for the product this
tool verifies: an air-gapped appliance cannot download a browser, and a
verification tool that needs a network fetch is a tool that never runs where it
matters. The browser is located with
:func:`_smoke_ui.find_chrome` — **reused, not copied** — so the two tools cannot
disagree about which binary is the product's browser.

## What it does NOT prove, so the coverage is not read as wider

* One browser, one platform, one window size. No visual regression, no
  cross-browser claim.
* It asserts **behaviour it can observe**: focus containment, disk bytes, audit
  entries, console errors. Not aesthetics.
* A journey that finds a defect in a *front-owned* file reports it as a
  **finding** and says so; it does not edit the front band's files.

## Exit codes, and why a skip is not a pass

``0`` every journey passed · ``1`` a journey failed · ``3`` **SKIP**: no browser,
or `websockets` missing. Deliberately **not** in ``ci.py all`` nor
``make verify``, matching ``ci.py live``: a machine without a browser must not
report red, and must not report green either. ``[SKIP]`` is printed literally.

Run::

    python tools/_browser_journeys.py            # start a server, drive it
    python tools/_browser_journeys.py --json     # machine-readable report
    python tools/_browser_journeys.py --base http://127.0.0.1:8000   # reuse one
    python tools/_browser_journeys.py --keep     # leave the throwaway project
    python tools/_browser_journeys.py --only artifacts_envelope   # one journey

``--only`` exists because the runner stops at the first failure — a later journey
would drive a page whose state the previous one left mid-flight. Without it, one
defect in a front-owned page hides every journey after it, and the report says
"1 journey failed" as if that were the whole picture.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

REPO = Path(__file__).resolve().parent.parent

PASS, FAIL, SKIP = 0, 1, 3

#: A CDP reply that would otherwise hang the run. Generous: a cold Next.js export
#: served by uvicorn answers in well under a second, but CI machines are slower
#: than this one and a flaky timeout is worse than a slow green.
TIMEOUT_S = 30.0


# ---------------------------------------------------------------------------
# The browser, found the same way the smoke test finds it.
# ---------------------------------------------------------------------------


def _smoke_module():
    """Load ``tools/_smoke_ui.py`` as a module.

    One copy of the discovery rule, not two. `tools/` has no ``__init__.py``
    (the tools are scripts, not a package) and importing it as ``_smoke_ui``
    would collide with anything else on the path, so it is loaded by path --
    the same technique the doc-citation test uses for its gate.
    """
    path = REPO / "tools" / "_smoke_ui.py"
    name = "_mesh_silos_smoke_ui_for_journeys"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


def find_chrome() -> str | None:
    """The browser the smoke test would use, or ``None``."""
    return _smoke_module().find_chrome()


# ---------------------------------------------------------------------------
# The CDP client.
# ---------------------------------------------------------------------------


class CdpError(RuntimeError):
    """The browser said no, or stopped answering.

    Also the carrier of whatever a journey had already observed: the runner
    builds a fresh `Journey` for a failure, so a `journey.findings` entry
    appended before the raise used to vanish from the report — the tool found
    the defect and the reader never saw it. :func:`_fail` is what fills these
    in; they have no behaviour of their own.
    """

    findings: list[str] = []
    facts: dict[str, Any] = {}


def _fail(journey: "Journey", message: str) -> NoReturn:
    """Raise a :class:`CdpError` that remembers the journey's findings and facts."""
    exc = CdpError(message)
    exc.findings = list(journey.findings)
    exc.facts = dict(journey.facts)
    raise exc


@dataclass
class Browser:
    """A headless Chromium, its DevTools socket, and the events it emitted.

    Deliberately synchronous and single-connection: the protocol is
    request/response with events interleaved, and one driver thread is enough to
    drive one tab. Concurrency here would add the only class of bug a
    verification tool must not have -- a race that makes it flaky.
    """

    exe: str
    port: int
    profile: Path
    proc: subprocess.Popen | None = None
    ws: Any = None
    _cm: Any = None
    events: list[dict] = field(default_factory=list)
    _id: int = 0
    _session: str | None = None
    _tag_seq: int = 0

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        from websockets.sync.client import connect

        args = [
            self.exe,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            # A throwaway profile: never touch the operator's own Chrome, and
            # never inherit an extension or a saved session that could make a
            # journey pass for a reason the product did not provide.
            f"--user-data-dir={self.profile}",
            f"--remote-debugging-port={self.port}",
            "about:blank",
        ]
        self.proc = subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
        )
        info = self._await_devtools()
        try:
            # `connect` is a context manager in websockets >= 14, and entering it
            # explicitly is what keeps one long-lived connection open for the run.
            self._cm = connect(info["webSocketDebuggerUrl"], max_size=None, open_timeout=TIMEOUT_S)
            self.ws = self._cm.__enter__()
        except Exception as exc:  # noqa: BLE001 - surfaced as CdpError
            raise CdpError(f"could not connect to the DevTools socket: {exc}") from exc

        target = self.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        self._session = self.call(
            "Target.attachToTarget", {"targetId": target, "flatten": True}
        )["sessionId"]
        for domain in ("Page", "Runtime", "Log"):
            self.call(f"{domain}.enable", session=self._session)
        # A desktop viewport, because that is what this product is: an appliance
        # console an analyst uses at a desk. The headless default is 800x600,
        # and at that size controls legitimately fall below the fold -- which
        # turns a layout assumption into a silent click at a coordinate where
        # `document.elementFromPoint` answers `null` `[M]`.
        self.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
            session=self._session,
        )

    def _await_devtools(self) -> dict:
        """Poll ``/json/version`` until the browser has a debugging socket.

        A file named ``DevToolsActivePort`` inside the profile would be the
        other way to learn the port; polling the documented HTTP endpoint is
        used instead because it proves the socket works, not merely that a file
        was written.
        """
        url = f"http://127.0.0.1:{self.port}/json/version"
        deadline = time.monotonic() + TIMEOUT_S
        last: Exception | None = None
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=2) as response:
                    return json.loads(response.read().decode("utf-8"))
            except Exception as exc:  # noqa: BLE001 - retried until the deadline
                last = exc
                if self.proc is not None and self.proc.poll() is not None:
                    tail = (self.proc.stderr.read() if self.proc.stderr else "")[-800:]
                    raise CdpError(f"the browser exited before DevTools came up:\n{tail}")
                time.sleep(0.1)
        raise CdpError(f"DevTools never answered on {url}: {last}")

    def close(self) -> None:
        try:
            if self._cm is not None:
                self._cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001 - teardown must never mask a result
            pass
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover
                self.proc.kill()

    # -- protocol ----------------------------------------------------------

    def call(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        """Send one command, return its ``result``, and stash the events.

        Interleaved events are **kept**, not discarded: they are the console
        errors the run is asked to count, and dropping them would make the
        "zero console errors" acceptance unmeasurable.
        """
        self._id += 1
        message: dict[str, Any] = {"id": self._id, "method": method, "params": params or {}}
        use = session if session is not None else (self._session if method != "Target.createTarget" else None)
        if use:
            message["sessionId"] = use
        self.ws.send(json.dumps(message))
        deadline = time.monotonic() + TIMEOUT_S
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CdpError(f"{method} did not answer within {TIMEOUT_S:.0f}s")
            try:
                reply = json.loads(self.ws.recv(timeout=remaining))
            except TimeoutError as exc:
                raise CdpError(f"{method} did not answer within {TIMEOUT_S:.0f}s") from exc
            if reply.get("id") == self._id:
                if "error" in reply:
                    raise CdpError(f"{method}: {reply['error'].get('message')}")
                return reply.get("result", {})
            self.events.append(reply)

    # -- page helpers ------------------------------------------------------

    def evaluate(self, expression: str, *, await_promise: bool = False) -> Any:
        """Evaluate ``expression`` in the page and return its JSON value."""
        result = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
                "userGesture": True,
            },
        )
        if "exceptionDetails" in result:
            detail = result["exceptionDetails"]
            thrown = detail.get("exception", {}).get("description", "")
            raise CdpError(f"page JavaScript threw: {detail.get('text')} {thrown}")
        return result.get("result", {}).get("value")

    def navigate(self, url: str) -> None:
        """Navigate and wait for the load event, then for the app to settle."""
        self.call("Page.navigate", {"url": url})
        self.wait_for("document.readyState === 'complete'", what=f"load of {url}")

    def wait_for(self, expression: str, *, what: str = "condition", timeout: float = TIMEOUT_S) -> Any:
        """Poll ``expression`` until it is truthy; return its value."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                value = self.evaluate(expression)
            except CdpError:
                value = None
            if value:
                return value
            time.sleep(0.05)
        raise CdpError(f"timed out waiting for {what} ({expression[:120]})")

    def location(self) -> str:
        return self.evaluate("location.pathname + location.search") or ""

    def focus(self) -> str:
        """A short, comparable description of ``document.activeElement``."""
        return self.evaluate(
            """(() => {
                 const a = document.activeElement;
                 if (!a) return 'none';
                 if (a === document.body) return 'body';
                 const label = a.getAttribute && a.getAttribute('aria-label');
                 const role = a.getAttribute && a.getAttribute('role');
                 return [a.tagName.toLowerCase(), role ? 'role=' + role : '',
                         label ? 'label=' + label.slice(0, 60) : ''].filter(Boolean).join(' ');
               })()"""
        ) or "none"

    def focus_is(self, selector: str) -> bool:
        """Is ``document.activeElement`` the element ``selector`` names?

        Compared by identity, not by description: the map's description has no
        class name in it, so a substring check on :meth:`focus` would have said
        "the focus left the map" while the map held it. The first version of
        this journey did exactly that, and the tool was wrong, not the product.
        """
        return bool(
            self.evaluate(
                "(() => { const el = document.querySelector(%s);"
                " return !!el && document.activeElement === el; })()" % json.dumps(selector)
            )
        )

    def key(self, key: str, code: str, vk: int, text: str | None = None) -> None:
        """A real key press: two trusted events, as a keyboard produces them.

        ``text`` is what makes the key a **character** event rather than a bare
        scan code. Enter and Space need it: without it Chrome reports the key
        and performs no default action, so a focused `<button>` never receives
        the activation click it would get from a human `[M]`. Tab does not need
        it, which is why it worked first and hid the distinction.
        """
        base: dict[str, Any] = {
            "key": key, "code": code,
            "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk,
        }
        if text is not None:
            base["text"] = text
            base["unmodifiedText"] = text
        self.call("Input.dispatchKeyEvent", {**base, "type": "keyDown"})
        self.call("Input.dispatchKeyEvent", {**base, "type": "keyUp"})

    def type_text(self, text: str) -> None:
        """Insert text as trusted input (``Input.insertText``), not as DOM assignment.

        Assigning `textarea.value` would not fire React's `onChange`, so the page
        would render the old value and Save would write the old value -- a
        journey that passes while testing nothing.
        """
        self.call("Input.insertText", {"text": text})

    def click(self, selector: str) -> None:
        """Click the centre of the first element matching ``selector``.

        A trusted mouse event, not `element.click()`: the product's keyboard
        journeys depend on *focus* moving to what was clicked, and a scripted
        click does not move focus. Using one would have made the `/review`
        finding below an artefact of the tool rather than a fact about the
        product.

        Two things make it land, and both were needed `[M]`: the page animates
        its content in on mount (``PageTransition``), so the element **moves
        between measuring and clicking**; and an overlay can sit on the point.
        So the rectangle is required to be **stable across two samples** before
        the click is dispatched, and the element actually under the pointer is
        verified to be the one asked for. Without either, a click silently lands
        on the wrong thing and the journey reports a product defect that is the
        tool's own.
        """
        box = self._stable_box(selector)
        x, y = box["x"], box["y"]
        under = self.evaluate(
            """(() => {
                 const el = document.elementFromPoint(%f, %f);
                 if (!el) return null;
                 const want = document.querySelector(%s);
                 if (!want) return 'gone';
                 return (el === want || want.contains(el) || el.contains(want))
                   ? 'ok'
                   : el.tagName.toLowerCase() + (el.id ? '#' + el.id : '')
                     + (el.getAttribute('aria-label') ? '[' + el.getAttribute('aria-label').slice(0,40) + ']' : '');
               })()""" % (x, y, json.dumps(selector))
        )
        if under != "ok":
            raise CdpError(
                f"the point at ({x:.0f}, {y:.0f}) over {selector!r} holds {under!r}, "
                "not the element asked for — an overlay would have swallowed the click"
            )
        # ``buttons`` is the *bitmask* of what is held down, and Chrome expects it
        # to track the press: 1 on mousePressed, 0 on mouseReleased. Leaving it
        # out is not an error the protocol reports -- the click is simply not
        # synthesised, and the journey then blames the product for a press the
        # browser never delivered `[M]`.
        #
        # ``mouseMoved`` first: without a move there is no hover, and a button
        # whose activation depends on hover state never receives the click `[M]`.
        self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        for kind, held in (("mousePressed", 1), ("mouseReleased", 0)):
            self.call(
                "Input.dispatchMouseEvent",
                {"type": kind, "x": x, "y": y, "button": "left",
                 "buttons": held, "clickCount": 1},
            )

    def _stable_box(self, selector: str, *, samples: int = 6) -> dict:
        """The element's viewport box, once it has stopped moving."""
        probe = """(() => {
             const el = document.querySelector(%s);
             if (!el) return null;
             const r = el.getBoundingClientRect();
             return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height};
           })()""" % json.dumps(selector)
        self.evaluate(
            "(() => { const el = document.querySelector(%s);"
            " if (el) el.scrollIntoView({block: 'center'}); })()" % json.dumps(selector)
        )
        previous: dict | None = None
        for _ in range(samples * 4):
            current = self.evaluate(probe)
            if not current:
                raise CdpError(f"no element matches {selector!r}")
            if not current.get("w") or not current.get("h"):
                raise CdpError(f"{selector!r} has no area (box={current})")
            if (
                previous
                and abs(current["x"] - previous["x"]) < 0.5
                and abs(current["y"] - previous["y"]) < 0.5
            ):
                return current
            previous = current
            time.sleep(0.05)
        raise CdpError(f"{selector!r} never stopped moving; refusing to click a moving target")

    def type_into(self, selector: str, text: str) -> None:
        """Focus a field and type into it, clearing what was there."""
        self.click(selector)
        self.evaluate(
            """(() => { const el = document.querySelector(%s); if (el) { el.select && el.select(); } })()"""
            % json.dumps(selector)
        )
        self.call("Input.dispatchKeyEvent", {
            "type": "keyDown", "key": "Backspace", "code": "Backspace",
            "windowsVirtualKeyCode": 8, "nativeVirtualKeyCode": 8,
        })
        self.call("Input.dispatchKeyEvent", {
            "type": "keyUp", "key": "Backspace", "code": "Backspace",
            "windowsVirtualKeyCode": 8, "nativeVirtualKeyCode": 8,
        })
        self.type_text(text)

    def tab_until(self, predicate: str, *, what: str, limit: int = 80) -> int:
        """Press Tab until ``predicate`` (a JS expression) is true.

        Returns how many presses it took. Raises when it never becomes true,
        because a control that cannot be reached with Tab is a control only a
        pointer can use -- and this product's accessibility claims are about the
        keyboard.
        """
        self.evaluate("(() => { if (document.activeElement) document.activeElement.blur(); })()")
        for presses in range(1, limit + 1):
            self.key("Tab", "Tab", 9)
            if self.evaluate(predicate):
                return presses
            time.sleep(0.02)
        raise CdpError(
            f"could not reach {what} with Tab in {limit} presses "
            f"(activeElement is {self.focus()!r})"
        )

    def tab_until_focused(self, selector: str, *, limit: int = 80) -> int:
        """Press Tab until ``selector`` holds the focus; return how many presses.

        The real path, and the one this product has to support: a keyboard user
        reaches the map by tabbing to it. It is also the only reliable way to
        focus a Cytoscape canvas -- the library handles `mousedown` on its own
        canvas, so a pointer click does not move the focus there `[M]`.
        """
        return self.tab_until(
            "(() => { const el = document.querySelector(%s);"
            " return !!el && document.activeElement === el; })()" % json.dumps(selector),
            what=repr(selector), limit=limit,
        )

    def tag_for_click(self, finder_js: str, *, what: str) -> str:
        """Mark the element ``finder_js`` returns, and return a selector for it.

        The tag value is **unique per call** and every previous tag is cleared
        first. Both halves are required: the first version used a fixed value and
        left it on the element after clicking, so a later call's
        ``document.querySelector('[data-journey-target]')`` resolved to the
        *earlier* element — the journey then clicked the YAML tab again instead of
        Save and reported that the product had not written the file `[M]`. A
        verification tool that clicks the wrong element and blames the product is
        worse than no tool.
        """
        self._tag_seq += 1
        token = f"j{self._tag_seq}"
        found = self.evaluate(
            """(() => {
                 document.querySelectorAll('[data-journey-target]').forEach(
                   e => e.removeAttribute('data-journey-target'));
                 const el = (%s);
                 if (!el) return null;
                 el.setAttribute('data-journey-target', %s);
                 return el.tagName.toLowerCase() + (el.textContent || '').trim().slice(0, 40);
               })()""" % (finder_js, json.dumps(token))
        )
        if found is None:
            raise CdpError(f"could not find {what}")
        return f'[data-journey-target="{token}"]'

    def clear_tag(self) -> None:
        self.evaluate(
            "(() => document.querySelectorAll('[data-journey-target]')"
            ".forEach(e => e.removeAttribute('data-journey-target')))()"
        )

    def click_button_by_text(self, text: str, *, index: int = 0) -> str:
        """Click the ``index``-th enabled ``<button>`` whose trimmed text is ``text``.

        By text and not by a CSS path: the product's buttons carry no stable
        id, and a selector built from a class name would start failing the day
        the front band restyles a component -- a false red is the one thing a
        verification tool must not produce.
        """
        finder = """Array.from(document.querySelectorAll('button'))
             .filter(b => b.textContent.trim() === %s && !b.disabled)[%d]""" % (
            json.dumps(text), index,
        )
        selector = self.tag_for_click(finder, what=f"an enabled button whose text is {text!r}")
        self.click(selector)
        self.clear_tag()
        return text

    # -- console -----------------------------------------------------------

    def mark(self) -> int:
        """Index into :attr:`events`; pass it to :meth:`console_errors` later."""
        return len(self.events)

    def console_errors(self, since: int, *, allow: tuple[tuple[str, str], ...] = ()) -> tuple[list[dict], list[dict]]:
        """Errors the page reported since ``since``, split into explained and not.

        Three sources, because one is not enough: ``Runtime.consoleAPICalled``
        catches `console.error`, ``Runtime.exceptionThrown`` catches an
        unhandled throw (React render errors land here), and ``Log.entryAdded``
        catches what the browser itself reports — **including a CSP violation**,
        which is the exact failure that made every screen sit on the splash in
        0.8.58 and which no `console.error` ever saw.

        ``allow`` is a list of ``(source prefix, substring)`` pairs naming
        errors that are **expected and explained**, and it returns them
        separately rather than dropping them: the caller reports the count. An
        allowlist that hides what it allows is how a verification tool starts
        certifying nothing.
        """
        unexpected: list[dict] = []
        explained: list[dict] = []
        for event in self.events[since:]:
            method = event.get("method")
            params = event.get("params") or {}
            item: dict | None = None
            if method == "Runtime.consoleAPICalled" and params.get("type") in ("error", "assert"):
                text = " ".join(
                    str(arg.get("value", arg.get("description", ""))) for arg in params.get("args", [])
                )
                item = {"source": "console", "text": text.strip()[:400]}
            elif method == "Runtime.exceptionThrown":
                detail = params.get("exceptionDetails") or {}
                text = detail.get("exception", {}).get("description") or detail.get("text") or ""
                item = {"source": "exception", "text": str(text).strip()[:400]}
            elif method == "Log.entryAdded":
                entry = params.get("entry") or {}
                if entry.get("level") == "error":
                    item = {
                        "source": f"log:{entry.get('source', '?')}",
                        "text": str(entry.get("text", "")).strip()[:400],
                    }
            if item is None:
                continue
            if any(item["source"].startswith(src) and sub in item["text"] for src, sub in allow):
                explained.append(item)
            else:
                unexpected.append(item)
        return unexpected, explained


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------------
# A project the journeys can actually walk.
# ---------------------------------------------------------------------------


def prepare_project(root: Path) -> dict[str, Path]:
    """Two CSV silos sharing an identifier, woven, so every screen has data.

    Built with the **CLI**, not by writing JSON by hand: the screens read what
    the CLI writes, and a fixture assembled in Python would be a third writer
    of the same registry — the defect `mesh_silos/outputs/artefact_set.py` exists
    to prevent one level down.
    """
    data = root / "data"
    project = root / "project"
    data.mkdir(parents=True, exist_ok=True)
    project.mkdir(parents=True, exist_ok=True)

    dnis = [f"{i:08d}A" for i in range(1, 21)]
    rows = [f"{d},Cliente {i},cliente{i}@example.es" for i, d in enumerate(dnis, 1)]
    (data / "clientes.csv").write_text("dni,nombre,email\n" + "\n".join(rows) + "\n", encoding="utf-8")
    rows2 = [
        f"{d},Cliente {i},cliente{i}@example.es,{'premium' if i % 2 else 'basico'}"
        for i, d in enumerate(dnis, 1)
    ]
    (data / "crm.csv").write_text(
        "dni,nombre,email,segmento\n" + "\n".join(rows2) + "\n", encoding="utf-8"
    )

    env = dict(os.environ)
    env.update({
        "MESH_ALLOW_NETWORK": "1",  # the CLI imports the connector stack
        "MESH_LLM_DISABLED": "1",
        "MESH_DATA_ROOT": str(data),
        "MESH_DATA_ROOTS": str(data),
        "PYTHONPATH": str(REPO),
    })
    for name, path in (("clientes", data / "clientes.csv"), ("crm", data / "crm.csv")):
        done = subprocess.run(
            [sys.executable, "-m", "mesh_silos", "silo", "add", str(path),
             "--name", name, "--project", str(project)],
            cwd=str(REPO), env=env, capture_output=True, text=True, timeout=300,
        )
        if done.returncode != 0:
            raise CdpError(f"`silo add {name}` failed:\n{done.stdout}\n{done.stderr}")
    done = subprocess.run(
        [sys.executable, "-m", "mesh_silos", "weave", "--project", str(project),
         "--out", str(project / "out" / "weave.json")],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=600,
    )
    if done.returncode != 0:
        raise CdpError(f"`weave` failed:\n{done.stdout}\n{done.stderr}")

    # The documented second step, and the one that fills `out/` with the artefact
    # set. Without it the `/artifacts` journey would be asserting "zero rows for
    # zero items" — true, and worth nothing. `export` reads the weave this run
    # just wrote, exactly as an operator would.
    done = subprocess.run(
        [sys.executable, "-m", "mesh_silos", "export",
         "--from", str(project / "out" / "weave.json"),
         "--out-dir", str(project / "out")],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=600,
    )
    if done.returncode != 0:
        raise CdpError(f"`export` failed:\n{done.stdout}\n{done.stderr}")

    return {"data": data, "project": project, "out": project / "out"}


def start_server(root: Path, project: dict[str, Path]) -> tuple[subprocess.Popen, str, dict]:
    """`uvicorn mesh_silos.serve:app` on a free port, with a throwaway state root.

    **The program, not the dev server.** `npm run dev` would test a bundler; the
    product ships a staged static export served by this ASGI app, and that is
    what a journey must drive.
    """
    port = _free_port()
    # A throwaway operator created for this run only, in a temp root that is
    # deleted afterwards. It is a literal on purpose — the journeys have to sign
    # in for real — and it is not a credential in the sense the scanner means, so
    # the allowlist marker says why rather than the scanner being weakened.
    user, password = (  # allowlist-secret: throwaway local operator, deleted temp root
        "journey_admin",
        "journey-passphrase-01",
    )
    intake = root / "intake"
    env = {
        **os.environ,
        "MESH_BOOTSTRAP_USER": user,
        "MESH_BOOTSTRAP_PASSWORD": password,
        "MESH_AUTH_MODE": "local",  # the journeys sign in for real
        "MESH_AUTH_DB": str(root / "auth.sqlite"),
        "MESH_OUT_DIR": str(project["out"]),
        "MESH_DATA_ROOT": str(project["data"]),
        "MESH_DATA_ROOTS": str(project["data"]),
        "MESH_PROJECT_ROOT": str(project["project"]),
        "MESH_INTAKE_DIR": str(intake),
        "MESH_API_AUDIT_LOG": str(root / ".silos" / "api-audit.jsonl"),
        "MESH_API_SECRET": "journey-secret-not-for-production",
        "MESH_LLM_DISABLED": "1",
        "MESH_ALLOW_NETWORK": "1",  # uvicorn binds a socket
        # CSRF is disabled for the same reason `_smoke_ui.py` disables it, and
        # the reason is measured, not copied: with the shipped default the
        # middleware only *enforces* when `Origin` matches `$MESH_CORS_ORIGINS`,
        # and the journey's origin (`http://127.0.0.1:<port>`) is not in the
        # default (`http://localhost:3000`). Enabling it from an allowed origin
        # would instead 403 every browser POST, because the front sends no
        # `X-CSRF-Token`. Both halves are reported as findings; neither is a
        # journey's subject.
        "MESH_CSRF_DISABLE": "1",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "mesh_silos.serve:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    return proc, f"http://127.0.0.1:{port}", {"user": user, "password": password, "intake": intake}


def _wait_for_http(url: str, *, attempts: int = 120) -> bool:
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.25)
    return False


# ---------------------------------------------------------------------------
# Journey results.
# ---------------------------------------------------------------------------


@dataclass
class Journey:
    """One walk-through: a name, the steps taken, and what was observed."""

    name: str
    steps: list[str] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    findings: list[str] = field(default_factory=list)
    failure: str | None = None

    def step(self, text: str) -> None:
        self.steps.append(text)

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "ok": self.failure is None,
            "steps": len(self.steps),
            "step_list": self.steps,
            "facts": self.facts,
            "findings": self.findings,
            "failure": self.failure,
        }


# ---------------------------------------------------------------------------
# The four journeys.
# ---------------------------------------------------------------------------

#: Content typed into the YAML editor and required back from disk, byte for byte.
#: The marker is random per run so a stale file from an earlier run cannot
#: satisfy the assertion, and it carries a non-ASCII character so the round trip
#: is a UTF-8 test as well as a text one.
YAML_TEMPLATE = """# written by tools/_browser_journeys.py
empresa:
  nombre: PABLO-BOLADO Holdings
  sectores: banca, seguros
  mercados: ES, PT
marca: {marker}
entidades_criticas:
  - cliente
  - poliza
"""


def journey_signin(browser: Browser, base: str, creds: dict) -> Journey:
    """Sign in through the form, and prove the shell loaded without noise."""
    journey = Journey("signin")
    before = browser.mark()

    browser.navigate(f"{base}/login/")
    journey.step("navigated to /login/")

    browser.wait_for(
        "document.querySelector('#silos-username') !== null", what="the sign-in form"
    )
    journey.step("sign-in form rendered (a client component: so JS ran)")

    browser.type_into("#silos-username", creds["user"])
    browser.type_into("#silos-password", creds["password"])
    journey.step("typed the operator's credentials")

    browser.click("button[type=submit]")
    journey.step("submitted the form")

    browser.wait_for("location.pathname === '/'", what="the redirect after sign-in")
    journey.step("landed on /")

    token = browser.evaluate("window.localStorage.getItem('mesh_silos_token')")
    journey.facts["token_in_localstorage"] = bool(token)
    if not token:
        raise CdpError("signed in but no token was stored; the guard will bounce back")

    # The shell is what a hydrated layout renders. Asserting it rather than the
    # splash is the difference between "the page replied 200" and "the app is on
    # screen", which is the whole point of driving a browser.
    browser.wait_for(
        "document.body.innerText.length > 200", what="the shell to render text"
    )
    splash = browser.evaluate("document.body.innerText.includes('Checking your session')")
    journey.facts["splash_visible"] = bool(splash)
    if splash:
        raise CdpError("the session splash is still on screen after a successful sign-in")

    # The login page probes /api/overview before a token exists, by design:
    # `frontend/components/data-source-provider.tsx::probe` classifies the 401 as
    # "unauthenticated" rather than as a failure. The browser still paints it red,
    # so it is **allowed here with that reason and reported as a finding** — an
    # allowlist that hides what it allows is how a verification tool starts
    # certifying nothing.
    unexpected, explained = browser.console_errors(before, allow=(("log:network", "401"),))
    journey.facts["console_errors"] = unexpected
    journey.facts["console_errors_explained"] = explained
    if explained:
        journey.findings.append(
            f"{len(explained)} red console entry(ies) during sign-in, all the pre-auth "
            "probe's 401 (`data-source-provider.tsx` asks /api/overview with no token). "
            "Expected by that component's own design; visible to an operator as a red "
            "network error in the console."
        )
    if unexpected:
        raise CdpError(f"console errors during sign-in: {unexpected}")
    journey.step("0 unexpected console errors (console, unhandled exceptions, browser log)")
    return journey


def _ensure_signed_in(browser: Browser, base: str, creds: dict, journey: Journey) -> None:
    """Make sure the page has a session, signing in if it does not.

    Signing in is a **precondition**, not a subject. `--only` exists so one
    journey can be run on its own — precisely because the runner stops at the
    first failure — and a journey that only works after another one has run is a
    journey that cannot be run alone, which would make the flag a lie `[M]`.

    The origin has to exist before `localStorage` can be read at all: on
    `about:blank` the property throws
    `SecurityError: Access is denied for this document`, which reads as "no
    session" and is a lie about the page.
    """
    browser.navigate(f"{base}/login/")
    if browser.evaluate("!!window.localStorage.getItem('mesh_silos_token')"):
        return
    signin = journey_signin(browser, base, creds)
    journey.steps.extend(f"precondition: {step}" for step in signin.steps)
    journey.findings.extend(signin.findings)


def journey_map_keyboard(browser: Browser, base: str, creds: dict) -> Journey:
    """Open a database, open a table, Escape back — and never lose the focus."""
    journey = Journey("map_keyboard")
    _ensure_signed_in(browser, base, creds, journey)
    errors_before = browser.mark()

    browser.navigate(f"{base}/map/")
    browser.wait_for(
        "document.querySelector('.cy-container[role=img]') !== null", what="the map canvas"
    )
    # **A non-zero count, not "any count".** The first version matched
    # `/\d+ databases/`, which "0 databases" satisfies — so the wait returned the
    # instant the canvas mounted, before `/api/graph` had answered, and the
    # journey reported the map as empty on a project with two databases `[M]`.
    # The page paints `0 databases` for as long as the fetch is in flight, so
    # the assertion has to wait for the data rather than for the component.
    browser.wait_for(
        "(() => { const m = document.querySelector('.cy-container');"
        " const l = (m && m.getAttribute('aria-label')) || '';"
        " const n = parseInt((l.match(/(\\d+) databases/) || [])[1] || '0', 10);"
        " return n > 0; })()",
        what="the map to report a non-zero database count",
    )
    journey.step("map rendered with its role=img, keyboard-focusable canvas")

    label_db = browser.evaluate("document.querySelector('.cy-container').getAttribute('aria-label')")
    journey.facts["aria_label_at_db_level"] = label_db
    count = _leading_int(label_db)
    journey.facts["databases"] = count
    if not count:
        raise CdpError(f"the map reports no databases, so there is nothing to open: {label_db!r}")

    # Reach the widget the way a keyboard user does -- by tabbing to it. A
    # pointer click does not work here and that is *not* a defect: Cytoscape
    # handles `mousedown` on its own canvas, so the browser never applies the
    # default focus action for the wrapping div. Tabbing is the path the product
    # promises, so it is the path that gets tested.
    presses = browser.tab_until_focused(".cy-container")
    journey.step(f"focus reached the canvas with {presses} Tab press(es) (it is tabIndex=0)")
    journey.facts["tab_presses_to_map"] = presses
    journey.facts["focus_entry"] = browser.focus()

    focus_trail: list[str] = []
    lost = 0

    def note_focus(where: str) -> None:
        """Record where the focus is, and count it if it is not the map."""
        nonlocal lost
        focus_trail.append(browser.focus())
        if not browser.focus_is(".cy-container"):
            lost += 1
        journey.step(f"focus after {where}: {'on the map' if not lost else 'LOST'}")

    for key, code, vk in (("ArrowRight", "ArrowRight", 39), ("ArrowDown", "ArrowDown", 40)):
        browser.key(key, code, vk)
        note_focus(key)

    # The aria-live region is the only thing a screen reader hears when the
    # cursor moves, so its text is the observable effect of the arrow keys.
    # Waited for, not read once: the region is re-rendered by React after the
    # key handler runs, so a single read can land between the two and see the
    # previous value. A bounded wait separates "slow" from "never", which is the
    # difference between a flaky tool and a finding.
    _LIVE = (
        "(() => { const p = document.querySelector('[aria-live=\"polite\"].sr-only');"
        " return p ? p.textContent.trim() : ''; })()"
    )
    try:
        announcement = browser.wait_for(
            _LIVE, what="the live region to announce the cursor move", timeout=5.0
        )
    except CdpError:
        announcement = browser.evaluate(_LIVE) or ""
    journey.facts["announcement_after_arrows"] = announcement
    if not announcement:
        raise CdpError(
            "the arrow keys moved the cursor but announced nothing after 5 s "
            "(aria-live is empty). frontend/components/silo-map.tsx owns the "
            "region; a cursor move with no announcement is silent for a screen "
            "reader even though the canvas aria-label changed."
        )
    journey.step("arrow keys moved the cursor and the live region announced it")

    browser.key("Enter", "Enter", 13, "\r")
    _await_map_level(browser, r"Enter opens a table", absent=None,
                     what="the map to descend into a database")
    journey.step("Enter opened a database (aria-label now says 'Enter opens a table')")
    journey.facts["aria_label_at_table_level"] = _map_label(browser)
    note_focus("opening a database")

    # A measured subtlety, reported rather than skipped: on entering a database
    # the cursor restarts at index 0, and index 0 is the *compound* database
    # node, not a table. `enter()` on a compound re-opens the same database, so
    # Enter there is a no-op -- which is correct by the component's own rule
    # ("a compound parent is drilled into, not read"); it just means a keyboard
    # user gets no visible response on the first Enter after descending.
    label_before_noop = _map_level(browser)
    browser.key("Enter", "Enter", 13, "\r")
    time.sleep(0.4)
    label_after_noop = _map_level(browser)
    journey.facts["enter_on_compound_is_noop"] = label_before_noop == label_after_noop
    if label_before_noop == label_after_noop:
        journey.findings.append(
            "after opening a database the cursor starts on the compound database node, "
            "so the next Enter does nothing visible (measured: the map's level is "
            "unchanged). Correct per the component's 'a compound parent is drilled "
            "into, not read' rule, but silent for a keyboard user until they press an "
            "arrow key. frontend/components/silo-map.tsx."
        )
        journey.step("Enter on the compound node is a no-op (measured, reported)")

    # Move onto a real table node, then open it.
    browser.key("ArrowRight", "ArrowRight", 39)
    journey.step("ArrowRight moved the cursor from the compound onto a table")
    note_focus("ArrowRight on a table level")

    browser.key("Enter", "Enter", 13, "\r")
    _await_map_level(browser, r"\d+ columns?\.", absent=r"Enter opens a table",
                     what="the map to descend into a table")
    journey.step("Enter opened a table (the label reports a column count)")
    journey.facts["aria_label_at_column_level"] = _map_label(browser)
    note_focus("opening a table")

    browser.key("Escape", "Escape", 27)
    _await_map_level(browser, r"Enter opens a database", absent=None,
                     what="Escape to return to the database level")
    journey.step("Escape returned to the database level")
    note_focus("Escape")

    journey.facts["focus_trail"] = focus_trail
    journey.facts["focus_lost_count"] = lost
    if lost:
        raise CdpError(f"the focus left the map during keyboard navigation: {focus_trail}")

    unexpected, explained = browser.console_errors(errors_before)
    journey.facts["console_errors"] = unexpected
    journey.facts["console_errors_explained"] = explained
    if unexpected:
        raise CdpError(f"console errors while navigating the map: {unexpected}")
    journey.step(f"{len(focus_trail)} key presses, focus retained on every one, 0 console errors")
    return journey


def _map_label(browser: Browser) -> str:
    """The map widget's current aria-label, which is how it reports its level."""
    return browser.evaluate(
        "(() => { const m = document.querySelector('.cy-container');"
        " return m ? (m.getAttribute('aria-label') || '') : ''; })()"
    ) or ""


def _await_map_level(browser: Browser, pattern: str, *, absent: str | None, what: str) -> str:
    """Wait for the map's label to match ``pattern`` (and not ``absent``).

    The label *is* the level: the component derives it from `level` and the
    node counts, so waiting on it is waiting on the state the keyboard just
    changed. On timeout it reports the label it actually saw — a timeout that
    does not say what it saw is a timeout nobody can act on.
    """
    deadline = time.monotonic() + TIMEOUT_S
    seen = ""
    while time.monotonic() < deadline:
        seen = _map_label(browser)
        if re.search(pattern, seen) and not (absent and re.search(absent, seen)):
            return seen
        time.sleep(0.05)
    raise CdpError(f"timed out waiting for {what}; the label still says {seen!r}")


def _map_level(browser: Browser) -> str:
    """The map's current level, derived from how its label describes the next key.

    Read from the label and not from a private React state: the label is the
    contract the component publishes to assistive technology, so it is the only
    thing a keyboard user can know. Comparing whole labels was the first
    version and it was flaky -- the counts in the sentence change when the
    graph settles, so "the label did not change" is not the same question as
    "the level did not change".
    """
    label = _map_label(browser)
    if re.search(r"Enter opens a database", label):
        return "db"
    if re.search(r"Enter opens a table", label):
        return "table"
    if re.search(r"\d+ columns?\.", label):
        return "column"
    return "?"


def _leading_int(label: str | None) -> int:
    """The database count out of the map's aria-label.

    The label is prefixed by the widget's own name ("Silo map. 2 databases, ..."),
    so the first token is not the number; matching the noun is what makes this
    independent of that prefix.
    """
    match = re.search(r"(\d+)\s+databases?", label or "")
    return int(match.group(1)) if match else 0


def journey_intake_yaml(browser: Browser, base: str, intake_dir: Path, creds: dict) -> Journey:
    """Type YAML, press Save, and compare the file on disk to the bytes typed."""
    journey = Journey("intake_yaml")
    _ensure_signed_in(browser, base, creds, journey)
    errors_before = browser.mark()
    marker = f"MESH-PROOF-{int(time.time() * 1000) % 10_000_000}"
    typed = YAML_TEMPLATE.format(marker=marker)

    browser.navigate(f"{base}/intake/")
    browser.wait_for("document.querySelector('[role=tab]') !== null", what="the intake tabs")
    journey.step("navigated to /intake/")

    tabs = browser.evaluate(
        "Array.from(document.querySelectorAll('[role=tab]')).map(t => t.textContent.trim())"
    )
    journey.facts["tabs"] = tabs
    if "YAML" not in (tabs or []):
        raise CdpError(f"the YAML tab is not on the page: {tabs}")

    clicked_tab = browser.tag_for_click(
        "Array.from(document.querySelectorAll('[role=tab]'))"
        ".find(t => t.textContent.trim() === 'YAML')",
        what="the YAML tab",
    )
    browser.click(clicked_tab)
    browser.clear_tag()
    browser.wait_for("document.querySelector('#framework-yaml') !== null", what="the YAML editor")
    journey.step("opened the YAML tab and found the #framework-yaml editor")

    # Select-all then type, so what is on screen is *only* what this run typed.
    browser.click("#framework-yaml")
    browser.evaluate(
        "(() => { const t = document.querySelector('#framework-yaml'); t.focus(); t.select(); })()"
    )
    browser.type_text(typed)
    on_screen = browser.evaluate("document.querySelector('#framework-yaml').value")
    if on_screen != typed:
        raise CdpError(
            "the editor did not take the typed text; refusing to test Save against "
            f"a value this run did not write (screen={on_screen[:120]!r})"
        )
    journey.step("typed the YAML into the editor (Input.insertText, so React saw it)")

    target = intake_dir / "framework.yml"
    if target.exists():
        target.unlink()  # so a pre-existing file cannot satisfy the assertion
    journey.facts["file_before_save"] = target.exists()
    if target.exists():
        raise CdpError(f"could not clear {target} before the save")

    save = browser.evaluate(
        """(() => {
             const b = Array.from(document.querySelectorAll('button'))
               .find(b => b.textContent.trim() === 'Save');
             return b ? b.disabled : null;
           })()"""
    )
    journey.facts["save_button_present"] = save is not None
    if save is None:
        raise CdpError("no Save button next to the YAML editor")

    browser.click_button_by_text("Save")
    journey.step("pressed Save")

    deadline = time.monotonic() + TIMEOUT_S
    while time.monotonic() < deadline and not target.exists():
        time.sleep(0.1)
    if not target.exists():
        # A timeout that does not say what the page said is a timeout nobody can
        # act on, so gather the three things that diagnose this class of failure:
        # whether the session survived, what the page last told the operator, and
        # what the console said (including the entries the journey expected).
        unexpected, explained = browser.console_errors(errors_before)
        signed_in = bool(browser.evaluate("!!window.localStorage.getItem('mesh_silos_token')"))
        tail = (browser.evaluate("document.body.innerText") or "")[-400:].replace("\n", " | ")
        raise CdpError(
            f"Save did not write {target} within {TIMEOUT_S:.0f}s. "
            f"token_present={signed_in}; console={unexpected + explained}; "
            f"page text tail={tail!r}"
        )

    on_disk = target.read_text(encoding="utf-8")
    journey.facts["path"] = str(target)
    journey.facts["typed_bytes"] = len(typed.encode("utf-8"))
    journey.facts["on_disk_bytes"] = len(on_disk.encode("utf-8"))
    journey.facts["marker"] = marker
    journey.facts["exact_match"] = on_disk == typed
    journey.facts["typed_first_line"] = typed.splitlines()[0]
    journey.facts["on_disk_first_line"] = on_disk.splitlines()[0]
    if not journey.facts["exact_match"]:
        raise CdpError(
            "the file on disk is not what was typed: "
            f"{len(on_disk)} bytes on disk vs {len(typed)} typed; "
            f"first line on disk={on_disk.splitlines()[0]!r}"
        )
    journey.step("read it back from disk: byte-identical to what was typed")

    unexpected, explained = browser.console_errors(errors_before)
    journey.facts["console_errors"] = unexpected
    journey.facts["console_errors_explained"] = explained
    if unexpected:
        raise CdpError(f"console errors while saving intake: {unexpected}")
    journey.step("0 console errors")
    return journey


def journey_review_decision(browser: Browser, base: str, audit_path: Path, creds: dict) -> Journey:
    """Decide a real pair, confirm it reached the audit chain, measure the focus."""
    journey = Journey("review_decision")
    _ensure_signed_in(browser, base, creds, journey)
    errors_before = browser.mark()

    browser.navigate(f"{base}/review/")
    groups = browser.wait_for(
        "(() => { const g = document.querySelectorAll('[role=group][aria-label^=\"Decide \"]');"
        " return g.length ? g.length : 0; })()",
        what="at least one undecided pair",
    )
    journey.steps.append(f"navigated to /review/ and found {groups} undecided pair(s)")
    first_label = browser.evaluate(
        "document.querySelector('[role=group][aria-label^=\"Decide \"]').getAttribute('aria-label')"
    )
    journey.facts["pairs_on_first_page"] = groups
    journey.facts["first_pair"] = first_label

    # Keyboard, not pointer: `Input.dispatchMouseEvent` does not move the focus
    # in headless Chrome `[M]`, so a journey that clicked would be unable to say
    # anything true about where the focus went -- and where the focus goes *is*
    # the question this step exists to answer.
    presses = browser.tab_until(
        "(() => { const g = document.querySelector('[role=group][aria-label^=\"Decide \"]');"
        " return !!g && g.contains(document.activeElement); })()",
        what="the first decision group",
    )
    journey.facts["tab_presses_to_first_decision"] = presses
    journey.facts["focus_on_accept_button"] = browser.focus()
    journey.step(f"tabbed to the first decision group in {presses} press(es): {browser.focus()}")

    audit_before = _audit_count(audit_path)
    journey.facts["audit_entries_before"] = audit_before

    browser.key("Enter", "Enter", 13, "\r")
    journey.step("pressed Enter on the focused Accept button")

    # The group is replaced by a badge once the decision lands, so its
    # disappearance is the page's own confirmation that the request resolved.
    try:
        browser.wait_for(
            "(document.querySelectorAll('[role=group][aria-label^=\"Decide \"]').length || 0) < %d"
            % groups,
            what="the decided pair to leave the undecided list",
            timeout=20.0,
        )
    except CdpError as exc:
        unexpected, explained = browser.console_errors(errors_before)
        tail = (browser.evaluate("document.body.innerText") or "")[-400:].replace("\n", " | ")
        raise CdpError(
            f"{exc}. focus={browser.focus()!r}; console={unexpected + explained}; "
            f"audit={_audit_count(audit_path)} (was {audit_before}); page text tail={tail!r}"
        ) from exc
    journey.step("the pair left the undecided list")

    audit_after = _audit_count(audit_path)
    journey.facts["audit_entries_after"] = audit_after
    journey.facts["audit_entries_added"] = audit_after - audit_before
    if audit_after <= audit_before:
        raise CdpError(
            "the decision never reached the signed audit chain "
            f"({audit_before} -> {audit_after} entries)"
        )
    journey.step(f"the signed audit chain grew by {audit_after - audit_before} entry")

    focus_after = browser.focus()
    journey.facts["focus_after_decision"] = focus_after
    if focus_after in ("body", "none"):
        # Reported, not raised: the button the user pressed is removed from the
        # DOM, so focus falls to <body> and a keyboard user restarts from the top
        # of the document. The login page solves exactly this with `pendingFocus`
        # after a failed sign-in; the review queue does not. The file is the front
        # band's, so this is a finding with a measurement, not an edit.
        journey.findings.append(
            "focus is lost after a decision: the pressed button is removed from the "
            f"DOM and document.activeElement became <{focus_after}>. A keyboard user "
            "restarts at the top of the document. frontend/app/review/page.tsx has no "
            "focus restoration, unlike frontend/app/login/page.tsx (pendingFocus)."
        )
        journey.step("focus was NOT restored: activeElement is <body> (recorded)")
    else:
        journey.step(f"focus after the decision: {focus_after}")

    unexpected, explained = browser.console_errors(errors_before)
    journey.facts["console_errors"] = unexpected
    journey.facts["console_errors_explained"] = explained
    # A toast is rendered on success; a failed request would log. Zero here.
    if unexpected:
        raise CdpError(f"console errors while deciding: {unexpected}")
    journey.step("0 console errors")
    return journey


def _audit_count(path: Path) -> int:
    """Entries in the signed API chain, counted the way the chain counts them."""
    if not path.exists():
        return 0
    text = path.read_text(encoding="utf-8", errors="replace")
    return text.count('"kind"')


#: The shapes of a client-side hydration crash, as the browser words them.
#:
#: Journey 1 already asserts "zero unexpected console errors" for the shell; the
#: four strings below are the *specific* family this journey was added to catch,
#: named so the finding can quote them rather than say "something was red". They
#: are a `any()` over the collected entries, not a second detection mechanism —
#: the detection stays `Browser.console_errors`, which reads
#: `Runtime.exceptionThrown` as well as `console.error`.
_CRASH_SHAPES = ("TypeError", "RuntimeError", "Uncaught", "is not a function")


def journey_artifacts_envelope(browser: Browser, base: str, creds: dict) -> Journey:
    """`/artifacts` renders one row per entry the endpoint listed — and no crash.

    ## Why this is a journey and not another unit test

    Four journeys covered sign-in, `/map`, `/intake` and `/review`. **None
    visited `/artifacts`**, so the page could throw during hydration and all
    three UI gates stayed green: `_smoke_ui.py` renders anonymously and is
    redirected to sign-in, `build_ui.py --check` compares a staged copy to a
    fresh build (both equally broken), and `_verify_csp.py` reads the policy.
    A screen nothing opens is a screen nothing verifies.

    ## The defect this journey is written to find

    `GET /api/artifacts` returned a bare array until BACK-B2 changed it to an
    envelope `{items, produced_groups, missing_groups}`. The client still
    declares `Promise<ArtifactEntry[]>` and calls `raw.map(...)`, which throws
    `TypeError: raw.map is not a function` on an object. The backend change is
    this band's; the client is the front band's, and this tool does not edit it.
    So the journey asserts the three things that would have caught it:

    1. **zero console errors**, with the crash shapes named;
    2. **at least one row** when the project has artefacts — an empty state over
       a populated `out/` means the client could not read what it was given;
    3. **the rendered row count equals `len(items)`** from the endpoint.

    The third is the check this project has used against six earlier defects —
    *does this number count the set it says it counts* — applied to this route
    for the first time. It is deliberately not compared to a literal: the
    endpoint is asked at run time, through the page's own session, so the two
    numbers describe the same instant.
    """
    journey = Journey("artifacts_envelope")
    _ensure_signed_in(browser, base, creds, journey)
    errors_before = browser.mark()

    browser.navigate(f"{base}/artifacts/")
    journey.step("navigated to /artifacts/")

    # The endpoint, asked from inside the page with the token the page stored:
    # the same server, the same session, the same instant as the render.
    payload = browser.evaluate(
        """(async () => {
             const token = window.localStorage.getItem('mesh_silos_token');
             const r = await fetch('/api/artifacts', {
               headers: token ? {Authorization: 'Bearer ' + token} : {},
             });
             return {status: r.status, body: await r.json()};
           })()""",
        await_promise=True,
    )
    if not isinstance(payload, dict) or payload.get("status") != 200:
        raise CdpError(f"/api/artifacts did not answer 200 from the page: {payload!r}")
    body = payload["body"]

    # The shape gate runs before the render gate on purpose: if the body is not
    # the documented envelope, "zero rows" is a client bug and saying so needs
    # the shape, not the row count.
    if not isinstance(body, dict) or "items" not in body:
        journey.facts["endpoint_shape"] = type(body).__name__
        raise CdpError(
            f"/api/artifacts did not return the documented envelope; got "
            f"{type(body).__name__}: {str(body)[:200]}"
        )
    items = body["items"]
    journey.facts["items"] = len(items)
    journey.facts["produced_groups"] = body.get("produced_groups")
    journey.facts["missing_groups"] = body.get("missing_groups")
    journey.step(f"/api/artifacts answered 200 with {len(items)} item(s) and the envelope's three keys")

    names = [item.get("name") for item in items if isinstance(item, dict)]
    if not names:
        # Nothing to render means nothing is proven about rendering. The
        # throwaway project is woven and exported, so this is a fixture defect
        # and must be said instead of passing vacuously.
        raise CdpError("the throwaway project has no artefacts, so nothing about rendering was proven")

    # Wait for the page to stop loading. `Checking your session` is the splash;
    # `…` shimmers are the skeleton. Both gone means the read settled.
    browser.wait_for(
        "!document.body.innerText.includes('Checking your session')",
        what="the session splash to go",
    )
    browser.wait_for("document.body.innerText.length > 200", what="the page to render text")
    journey.step("the page rendered past its splash")

    # A row is a <code> whose text is exactly a name the endpoint listed. It
    # cannot be satisfied by a heading, a toast or a skeleton: those do not
    # carry the endpoint's names.
    rendered = browser.evaluate(
        """(() => {
             const names = new Set(%s);
             return Array.from(document.querySelectorAll('code'))
               .map(c => (c.textContent || '').trim())
               .filter(t => names.has(t)).length;
           })()""" % json.dumps(names)
    )
    journey.facts["rows_rendered"] = rendered
    journey.facts["first_names"] = names[:3]

    unexpected, explained = browser.console_errors(errors_before)
    journey.facts["console_errors"] = unexpected
    journey.facts["console_errors_explained"] = explained

    # Collected before any raise, so a report that says "it crashed" also says
    # what it rendered and how many names it recognised.
    crash = [e for e in unexpected if any(s in e.get("text", "") for s in _CRASH_SHAPES)]
    if unexpected or crash:
        detail = crash or unexpected
        journey.findings.append(
            "the /artifacts screen throws during hydration. Console, literally: "
            f"{json.dumps(detail, ensure_ascii=False)}. The consumer is "
            "`frontend/lib/verified-api.ts` (`getArtifactsVerified` promises an "
            "array) and `frontend/app/artifacts/page.tsx` (`raw.map(toArtifact)`), "
            "while `GET /api/artifacts` returns the envelope documented in "
            "`docs/CLOSURE_BACK.md` § CONTRATO PARA LA BANDA DEL FRONT. **The fix "
            "belongs to the front band**: this tool does not edit `frontend/**`. "
            "The gate stays red until the client reads `items`."
        )
        _fail(
            journey,
            "the /artifacts page did not render without a client-side error "
            f"(rows_rendered={rendered} of {len(items)}). Finding recorded; the "
            "fix is the front band's, see the contract section of the closure doc.",
        )

    if rendered == 0:
        # The page's own words, because the failure here is not always a console
        # error: `useResource` catches the rejected promise, so a `.map` over an
        # object on a response body becomes an **error card** and never reaches
        # the console at all `[M]`. The row count is the assertion that catches
        # it, and the page text is what makes the report actionable.
        tail = (browser.evaluate("document.body.innerText") or "")[-300:].replace("\n", " | ")
        journey.facts["page_text_tail"] = tail
        journey.findings.append(
            f"/api/artifacts listed {len(items)} artefact(s) and the page rendered "
            f"none of them. Page text tail: {tail!r}. Zero console errors were "
            "recorded, and that is correct rather than contradictory: the client's "
            "`.then((raw) => raw.map(...))` rejects, `useResource` catches the "
            "rejection and renders the error card, so the TypeError never reaches "
            "the console. **This is why the row-count assertion exists** — the "
            "console check alone would have passed. The consumer is "
            "`frontend/lib/verified-api.ts` and `frontend/app/artifacts/page.tsx`; "
            "the contract is `docs/CLOSURE_BACK.md` § CONTRATO PARA LA BANDA DEL "
            "FRONT; the fix is the front band's."
        )
        _fail(
            journey,
            f"0 of {len(items)} artefact(s) reached the screen, so an operator sees "
            f"'no artefacts yet' over a directory that has them. Page says: {tail[-160:]!r}",
        )

    journey.step(f"rendered {rendered} row(s) for {len(items)} item(s) from the endpoint")
    if rendered != len(items):
        journey.findings.append(
            f"the page rendered {rendered} row(s) for the {len(items)} item(s) "
            "/api/artifacts listed, so the number on screen does not count the set "
            "it names. Same consumer files as above."
        )
        _fail(
            journey,
            f"row count mismatch: {rendered} rendered vs {len(items)} listed",
        )

    journey.step("0 unexpected console errors, including no TypeError/RuntimeError/Uncaught")
    return journey


# ---------------------------------------------------------------------------
# Main.
# ---------------------------------------------------------------------------


def run(*, base: str | None, keep: bool, as_json: bool, only: tuple[str, ...] = ()) -> int:
    chrome = find_chrome()
    try:
        import websockets.sync.client  # noqa: F401
    except ImportError:
        print("[SKIP] python package `websockets` is not installed, so no browser "
              "journey was driven and nothing here was verified.")
        print("       uv pip install --python .venv/Scripts/python websockets   (797 KB, no dependencies)")
        return SKIP
    if chrome is None:
        print("[SKIP] no Chrome/Chromium found, so no browser journey was driven and "
              "nothing here was verified.")
        print("       Set MESH_CHROME=/path/to/chrome, or run `playwright install chromium`.")
        return SKIP

    root = Path(tempfile.mkdtemp(prefix="journeys-", dir=os.environ.get("TEMP") or None))
    server = None
    browser = None
    journeys: list[Journey] = []
    creds: dict = {}
    intake_dir = root / "intake"
    audit_path = root / ".silos" / "api-audit.jsonl"
    try:
        project = prepare_project(root)
        if base:
            base = base.rstrip("/")
        else:
            server, base, creds = start_server(root, project)
            intake_dir = creds["intake"]
            audit_path = root / ".silos" / "api-audit.jsonl"
            if not _wait_for_http(f"{base}/healthz"):
                tail = ""
                if server.stdout:
                    server.terminate()
                    try:
                        tail = (server.stdout.read() or "")[-1500:]
                    except Exception:  # noqa: BLE001
                        tail = ""
                print(f"[FAIL] the server never answered /healthz\n{tail}", file=sys.stderr)
                return FAIL
        if not creds:
            creds = {"user": os.environ.get("MESH_JOURNEY_USER", "journey_admin"),
                     "password": os.environ.get("MESH_JOURNEY_PASSWORD", "journey-passphrase-01")}

        browser = Browser(exe=chrome, port=_free_port(), profile=root / "profile")
        browser.start()

        all_journeys = (
            ("signin", lambda: journey_signin(browser, base, creds)),
            ("map_keyboard", lambda: journey_map_keyboard(browser, base, creds)),
            ("intake_yaml", lambda: journey_intake_yaml(browser, base, intake_dir, creds)),
            ("review_decision", lambda: journey_review_decision(browser, base, audit_path, creds)),
            ("artifacts_envelope", lambda: journey_artifacts_envelope(browser, base, creds)),
        )
        selected = [
            (name, runner) for name, runner in all_journeys
            if not only or name in only
        ]
        unknown = set(only) - {name for name, _ in all_journeys}
        if unknown:
            raise CdpError(
                f"no journey named {sorted(unknown)}; known: {[n for n, _ in all_journeys]}"
            )
        for name, runner in selected:
            try:
                journeys.append(runner())
            except (CdpError, AssertionError) as exc:
                # Named, not "unknown": a failure report that cannot say which
                # journey stopped is a report nobody can act on. The run stops at
                # the first failure because a later journey would be driving a
                # page whose state the previous one left mid-flight.
                failed = Journey(name)
                failed.failure = str(exc)
                # What the journey had already observed, carried out by `_fail`.
                failed.findings = list(getattr(exc, "findings", []))
                failed.facts = dict(getattr(exc, "facts", {}))
                journeys.append(failed)
                break

        if browser is not None:
            _flush_browser_log(browser)
    except CdpError as exc:
        journeys.append(Journey("setup"))
        journeys[-1].failure = str(exc)
    finally:
        if browser is not None:
            browser.close()
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover
                server.kill()
        if not keep:
            shutil.rmtree(root, ignore_errors=True)
        else:
            print(f"[journeys] kept the throwaway project at {root}")

    return _report(journeys, chrome, base or "", as_json=as_json)


def _flush_browser_log(browser: Browser) -> None:
    """Drain whatever the browser logged after the last journey, into `events`.

    A tail error (a React warning fired during teardown, a late request) would
    otherwise be lost. It is only informative: the per-journey assertions have
    already run by the time this is called.
    """
    try:
        browser.evaluate("1")
    except CdpError:
        pass


def _report(journeys: list[Journey], chrome: str, base: str, *, as_json: bool) -> int:
    total_steps = sum(len(j.steps) for j in journeys)
    errors = sum(len(j.facts.get("console_errors") or []) for j in journeys)
    failed = [j for j in journeys if j.failure is not None]
    findings = [f for j in journeys for f in j.findings]

    if as_json:
        print(json.dumps({
            "chrome": chrome,
            "base": base,
            "journeys": [j.as_dict() for j in journeys],
            "counts": {
                "journeys": len(journeys),
                "passed": len(journeys) - len(failed),
                "steps": total_steps,
                "console_errors": errors,
                "findings": len(findings),
            },
        }, indent=2))
        return FAIL if failed else PASS

    print(f"[journeys] chrome: {chrome}")
    print(f"[journeys] server: {base}\n")
    for journey in journeys:
        mark = "ok  " if journey.failure is None else "FAIL"
        print(f"  {mark} {journey.name:<18} {len(journey.steps)} step(s)")
        for step in journey.steps:
            print(f"         - {step}")
        for finding in journey.findings:
            print(f"         ! finding: {finding}")
        if journey.failure:
            print(f"         x {journey.failure}")
    print()
    print(f"[journeys] {len(journeys)} journey(s), {total_steps} step(s), "
          f"{errors} console error(s), {len(findings)} finding(s)")
    if failed:
        print(f"[journeys] {len(failed)} journey(s) FAILED", file=sys.stderr)
        return FAIL
    print("[journeys] OK — every journey completed, focus held where it was checked, "
          "the YAML on disk is byte-identical to what was typed, and no console said error")
    return PASS


def _yaml_literal() -> str:
    """The typed template, for the report and for the frozen test."""
    return YAML_TEMPLATE.format(marker="MESH-PROOF-<run>")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default=None,
                        help="URL of an already-running mesh_silos.serve:app (skips starting one)")
    parser.add_argument("--json", action="store_true", help="machine-readable summary")
    parser.add_argument("--keep", action="store_true",
                        help="keep the throwaway project (its path is printed)")
    parser.add_argument("--only", action="append", default=[], metavar="NAME",
                        help="run only the named journey(s); repeatable. The runner "
                             "stops at the first failure, so a single front-owned defect "
                             "would otherwise hide every journey after it.")
    parser.add_argument("--print-yaml", action="store_true",
                        help="print the YAML the intake journey types, and exit")
    args = parser.parse_args(argv)
    if args.print_yaml:
        print(_yaml_literal())
        return PASS
    return run(base=args.base, keep=args.keep, as_json=args.json, only=tuple(args.only))


if __name__ == "__main__":
    raise SystemExit(main())
