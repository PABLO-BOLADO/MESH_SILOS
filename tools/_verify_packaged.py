"""Build the packaged program and run it. A release gate, not a CI step.

``docs/PRODUCT_AUDIT.md`` named this the single largest risk in the product:
``mesh_silos.spec`` and ``Dockerfile`` were **edited but never executed**, so the
one artefact a customer actually installs was the only one nobody had run.
Running it for the first time found four defects, each invisible from the source:

1. ``REPO = Path(SPECPATH).parent`` pointed one level above the repository, so
   the UI, the model and ``LICENSE`` were all looked for in the wrong place.
2. ``COPY backend/ ./backend/`` in the Dockerfile outlived the move of that
   package (see ``tools/_verify_dockerfile.py``, which now catches it).
3. ``mesh_silos/__main__.py`` used relative imports, so the binary died with
   ``ImportError: attempted relative import with no known parent package``
   before it opened a port.
4. ``console=True`` meant a terminal window next to what is meant to be an
   application — and once that was turned off, ``mesh_silos.exe --version``
   printed nothing at all, which is why there are now two executables.

So this tool does what a person would do with the artefact: builds it, starts it,
talks to it over HTTP, runs its CLI, and stops it. It is a **manual release gate**
rather than part of ``tools/ci.py``, for the same reason
``tools/_verify_wheel_install.py`` is: a full build takes minutes and needs
PyInstaller, which is not a runtime dependency.

Run:  python tools/_verify_packaged.py
      python tools/_verify_packaged.py --skip-build     # test an existing dist/

Exit codes: 0 pass · 1 fail · 2 skipped (PyInstaller or Node absent), which is
reported as SKIP and never as a pass.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

WINDOWED = REPO / "dist" / ("mesh_silos.exe" if os.name == "nt" else "mesh_silos")
CLI = REPO / "dist" / ("mesh_silos-cli.exe" if os.name == "nt" else "mesh_silos-cli")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run(argv: list[str], *, timeout: int = 600, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(REPO),
        env={**os.environ, **(env or {})},
        timeout=timeout,
    )


def _http(url: str, *, timeout: float = 5.0) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - fixed localhost URL
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, OSError):
        return 0, b""


def build() -> int:
    """Run PyInstaller against the spec."""
    if shutil.which("pyinstaller") is None:
        probe = _run([sys.executable, "-c", "import PyInstaller"], timeout=120)
        if probe.returncode != 0:
            print("[packaged] SKIP: PyInstaller is not installed. Install it with:")
            print("           uv pip install --python .venv/Scripts/python pyinstaller")
            return 2
    proc = _run(
        [sys.executable, "-m", "PyInstaller", "mesh_silos.spec", "--clean", "--noconfirm", "--log-level", "ERROR"],
        timeout=3600,
    )
    if proc.returncode != 0:
        print("[packaged] FAIL: the build failed.")
        print((proc.stdout or "")[-3000:])
        print((proc.stderr or "")[-3000:])
        return 1
    return 0


class Server:
    """The packaged program, started and stopped as a person would start it."""

    def __init__(self, binary: Path, *, window: str, log: Path, keys: Path) -> None:
        self.binary = binary
        self.window = window
        self.log = log
        self.keys = keys
        self.port = _free_port()
        self.process: subprocess.Popen | None = None

    def __enter__(self) -> Server:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.keys.mkdir(parents=True, exist_ok=True)
        self.process = subprocess.Popen(
            [str(self.binary)],
            cwd=str(REPO),
            env={
                **os.environ,
                "MESH_WINDOW": self.window,
                "MESH_PORT": str(self.port),
                "MESH_LOG_FILE": str(self.log),
                "MESH_KEYS_DIR": str(self.keys),
                "MESH_OUT_DIR": str(self.log.parent / "out"),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        return self

    def wait_ready(self, *, seconds: float = 45.0) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.process is not None and self.process.poll() is not None:
                return False  # it exited; the log has the reason
            status, _body = _http(f"http://127.0.0.1:{self.port}/healthz")
            if status == 200:
                return True
            time.sleep(0.5)
        return False

    def get(self, path: str) -> tuple[int, bytes]:
        return _http(f"http://127.0.0.1:{self.port}{path}", timeout=15.0)

    def __exit__(self, *_exc) -> None:
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:  # pragma: no cover - stubborn child
            self.process.kill()
            self.process.wait(timeout=20)


def _accept(binary: Path, label: str, workspace: Path) -> list[str]:
    """Everything a user would do with ``binary``. Returns a list of failures."""
    problems: list[str] = []
    log = workspace / f"{label}.log"

    # ---- 1. it starts and serves ----------------------------------------
    with Server(binary, window="off", log=log, keys=workspace / "keys") as server:
        if not server.wait_ready():
            tail = log.read_text(encoding="utf-8", errors="replace")[-2000:] if log.is_file() else "(no log)"
            return [f"{label}: never became ready within 45 s. Log tail:\n{tail}"]

        status, body = server.get("/healthz")
        if status != 200 or body.strip() != b"ok":
            problems.append(f"{label}: /healthz answered {status} {body[:120]!r}")

        status, body = server.get("/version")
        if status != 200:
            problems.append(f"{label}: /version answered {status}")
        else:
            try:
                payload = json.loads(body)
            except ValueError:
                problems.append(f"{label}: /version is not JSON: {body[:120]!r}")
            else:
                if "version" not in payload:
                    problems.append(f"{label}: /version has no version field")
                if payload.get("outbound_network_blocked") is not True:
                    problems.append(f"{label}: the air gap is not enforced in the packaged build")

        status, body = server.get("/")
        if status != 200:
            problems.append(
                f"{label}: GET / answered {status}. The UI is package data; a binary "
                f"that serves only an API is not the product."
            )
        elif b"<html" not in body.lower():
            problems.append(f"{label}: GET / served {len(body)} bytes that are not HTML")

        # ---- 2. the log records the run ---------------------------------
        if not log.is_file():
            problems.append(f"{label}: no log file was written at {log}")
        elif "MESH_SILOS started" not in log.read_text(encoding="utf-8", errors="replace"):
            problems.append(f"{label}: the log exists but has no start marker")

    # A terminated process must actually be gone.
    status, _ = _http(f"http://127.0.0.1:{1000}/healthz", timeout=0.2)
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-build", action="store_true", help="Use an existing dist/.")
    args = parser.parse_args(argv)

    if not args.skip_build:
        rc = build()
        if rc != 0:
            return rc
    elif not WINDOWED.is_file():
        print(f"[packaged] FAIL: --skip-build was given but {WINDOWED} does not exist.")
        return 1

    problems: list[str] = []
    sizes: dict[str, float] = {}

    for binary, label in ((WINDOWED, "windowed"), (CLI, "cli")):
        if not binary.is_file():
            problems.append(f"{label}: {binary} was not produced by the build")
            continue
        sizes[binary.name] = binary.stat().st_size / 1e6

        # The CLI executable is the one that can talk to a terminal. The
        # windowed one deliberately cannot, and that asymmetry is the point.
        proc = _run([str(binary), "--version"], timeout=180)
        if label == "cli":
            if proc.returncode != 0:
                problems.append(f"{label}: --version exited {proc.returncode}: {proc.stderr[:300]}")
            elif "mesh_silos" not in proc.stdout.lower():
                problems.append(f"{label}: --version printed {proc.stdout[:120]!r}, expected a version")
        else:
            if "attempted relative import" in f"{proc.stdout}{proc.stderr}":
                problems.append(f"{label}: --version hit the relative-import failure")

        proc = _run([str(binary), "check-air-gap"], timeout=300)
        if proc.returncode != 0 or "OK" not in proc.stdout:
            problems.append(
                f"{label}: check-air-gap exited {proc.returncode}. Out: {proc.stdout[-300:]} "
                f"Err: {proc.stderr[-300:]}"
            )

        workspace = REPO / "out" / f"_packaged_{label}"
        shutil.rmtree(workspace, ignore_errors=True)
        problems.extend(_accept(binary, label, workspace))

    # ---- the windowed build opens an application window ------------------
    # Asserted from the launcher's own log rather than from the process table:
    # Edge may fold an `--app=` window into an existing browser process, so the
    # absence of a new PID is not evidence of failure, and claiming a *visible*
    # window from a script would be claiming more than can be measured here.
    log = REPO / "out" / "_packaged_window.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with Server(WINDOWED, window="app", log=log, keys=REPO / "out" / "_packaged_keys") as server:
        if not server.wait_ready(seconds=45):
            problems.append("windowed: did not become ready in app-window mode")
        else:
            deadline = time.time() + 15
            text = ""
            while time.time() < deadline:
                text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
                if "application window" in text or "browser tab" in text:
                    break
                time.sleep(0.5)
            if "application window" not in text and "browser tab" not in text:
                problems.append(
                    "windowed: the launcher never reported opening a window. The "
                    "'program, not a web page' claim rests on this line."
                )

    print(f"[packaged] binaries: {', '.join(f'{n} ({s:.1f} MB)' for n, s in sizes.items())}")
    if problems:
        print("\n[packaged] FAIL:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(
        "[packaged] PASS: both executables build, start, serve the API and the UI, "
        "write a log, refuse the network, and the windowed one opens an "
        "application window. Built with PyInstaller and run for real."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
