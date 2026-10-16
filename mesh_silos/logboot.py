"""Boot-time logging, importable without pulling in the application.

A packaged build has no console, so anything the program prints has nowhere to
go. Discarding it would leave a failed start with no evidence at all — the first
thing anyone diagnosing one needs, and the reason a broken binary can look like
a binary that did nothing.

This module is deliberately tiny and dependency-free (``os``, ``sys``, ``time``,
``pathlib``) because it is imported by the entry point *before* it decides
whether the run is the launcher or the CLI. Importing ``mesh_silos.launcher``
there would drag uvicorn into ``mesh_silos --version``.

Two facts it exists to record:

* **A windowed build's CLI output is invisible.** ``console=False`` detaches the
  process from the terminal, so ``mesh_silos.exe --version`` printed nothing —
  measured. Hence the second executable in ``mesh_silos.spec``: the same product,
  built with a console, for scripts and terminals.
* **``sys.frozen`` is the trigger, not "is this packaged".** Anything that sets
  it (PyInstaller, cx_Freeze, a self-extracting wrapper) gets the log, and a
  normal ``python -m mesh_silos`` run does not, so the log cannot surprise a
  developer. ``$MESH_LOG_FILE`` overrides the path for both.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

__all__ = ["Tee", "default_log_path", "logging_requested", "tee_stdio"]


def default_log_path() -> Path:
    """Where a windowless build writes its output, per platform convention.

    ``$MESH_LOG_FILE`` wins. Otherwise ``%LOCALAPPDATA%`` on Windows and
    ``$XDG_STATE_HOME`` (falling back to ``~/.local/state``) elsewhere — the
    directories whose whole purpose is per-user, non-roaming application state.
    """
    explicit = os.environ.get("MESH_LOG_FILE")
    if explicit:
        return Path(explicit)
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
    return base / "MESH_SILOS" / "logs" / "mesh_silos.log"


class Tee:
    """A text stream that writes to a console (if there is one) and a file.

    ``self._stream`` is set to ``None`` the first time a write to it fails, so a
    console that has gone away degrades to file-only instead of raising inside a
    log call — the one place an exception must never happen.
    """

    def __init__(self, stream, handle) -> None:
        self._stream = stream
        self._handle = handle

    def write(self, text: str) -> int:
        if self._stream is not None:
            try:
                self._stream.write(text)
            except Exception:  # noqa: BLE001 - a dead console is not fatal
                self._stream = None
        self._handle.write(text)
        self._handle.flush()
        return len(text)

    def flush(self) -> None:
        self._handle.flush()
        if self._stream is not None:
            try:
                self._stream.flush()
            except Exception:  # noqa: BLE001
                self._stream = None

    def isatty(self) -> bool:
        getter = getattr(self._stream, "isatty", None)
        return bool(getter is not None and getter())

    def close(self) -> None:
        self.flush()


def logging_requested() -> bool:
    """Whether this run should also write to a log file."""
    return bool(getattr(sys, "frozen", False) or os.environ.get("MESH_LOG_FILE"))


def tee_stdio() -> Path | None:
    """Send stdout/stderr to a log file as well as the console, if any.

    Returns the path, or ``None`` when the file could not be opened — in which
    case the process keeps running and says so on screen rather than dying at
    startup over a logging failure. A program that will not start because it
    could not open its log has its priorities backwards.
    """
    target = default_log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle = target.open("a", encoding="utf-8", buffering=1)
    except OSError as exc:
        print(f"[silos] could not open a log file at {target} ({exc}); continuing.", file=sys.stderr)
        return None
    handle.write(f"\n=== MESH_SILOS started {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
    # ``__stdout__`` rather than ``stdout``: if this is called twice, or after
    # something else replaced it, the original stream is still the right console
    # to write to, and chaining a Tee inside a Tee would duplicate every line.
    sys.stdout = Tee(getattr(sys, "__stdout__", None), handle)
    sys.stderr = Tee(getattr(sys, "__stderr__", None), handle)
    return target
