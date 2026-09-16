"""Resilience primitives for silo connectors.

Three small utilities, pure stdlib, no async, no network:

* :func:`with_timeout` — run a blocking function with a wall-clock
  deadline on a daemon thread.
* :func:`with_retry` — retry on a configurable exception set with
  exponential back-off.
* :func:`validate_columns` — assert that every requested column is
  present in the asset's schema (raises :class:`SchemaError` with
  the missing columns listed).

These are intentionally tiny — SILOS connectors must work
air-gap-safe and not depend on ``tenacity`` or ``requests``.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Iterable, TypeVar

T = TypeVar("T")


class SchemaError(ValueError):
    """The connector couldn't find the requested columns."""


class TimeoutError_(TimeoutError):
    """Raised by :func:`with_timeout` when the deadline is missed."""


def with_timeout(fn: Callable[[], T], *, seconds: float, label: str = "") -> T:
    """Run ``fn`` on a daemon thread; raise :class:`TimeoutError_` after ``seconds``.

    The worker thread is marked daemon so a stuck call doesn't block
    process exit. On timeout we join briefly (up to 0.1 s) and let the
    thread leak — Python can't kill a thread cleanly. The caller is
    expected to abort.
    """
    result: dict[str, object] = {}
    error: dict[str, BaseException] = {}

    def _target():
        try:
            result["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 — propagate verbatim
            error["exc"] = exc

    th = threading.Thread(target=_target, name=f"silos-{label or 'worker'}",
                          daemon=True)
    th.start()
    th.join(seconds)
    if th.is_alive():
        raise TimeoutError_(f"{label or 'call'} exceeded {seconds}s deadline")
    if "exc" in error:
        raise error["exc"]
    return result["value"]  # type: ignore[return-value]


def with_retry(fn: Callable[[], T], *, max_attempts: int = 3,
               base_delay: float = 0.2,
               retry_on: tuple[type[BaseException], ...] = (OSError, IOError)) -> T:
    """Run ``fn`` with exponential back-off on the listed exceptions.

    The delay doubles each attempt; the total wall budget is roughly
    ``base_delay * (2 ** (max_attempts - 1))``. The default
    ``retry_on`` covers the failure modes that benefit from a retry
    (transient I/O errors); structured-data errors (Pydantic
    ValidationError, KeyError) are NOT retried — those won't fix
    themselves.
    """
    last_exc: BaseException | None = None
    delay = base_delay
    for attempt in range(max_attempts):
        try:
            return fn()
        except retry_on as e:
            last_exc = e
            if attempt == max_attempts - 1:
                break
            time.sleep(delay)
            delay *= 2
    assert last_exc is not None
    raise last_exc


def validate_columns(asset_name: str, available: Iterable[str],
                      requested: Iterable[str]) -> None:
    """Raise :class:`SchemaError` if any ``requested`` column is missing.

    Centralises the ``"Column X not in asset Y"`` check every connector
    would otherwise reimplement (and bug-fix in three different ways).
    """
    available_set = set(available)
    missing = [c for c in requested if c not in available_set]
    if missing:
        raise SchemaError(
            f"asset {asset_name!r} is missing column(s): {missing!r}; "
            f"available: {sorted(available_set)}"
        )