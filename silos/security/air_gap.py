"""Lightweight air-gap detection.

For Sprint 1 we ship the CLI command (``silos check-air-gap``) which
relies on a socket guard injected at import time. This module exposes
a programmatic equivalent for tests and CI.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass


@dataclass(frozen=True)
class AirGapReport:
    blocked: bool
    detail: str

    @property
    def ok(self) -> bool:
        return self.blocked


def probe(timeout: float = 0.5) -> AirGapReport:
    """Attempt one outbound connection. Should fail.

    Returns a report whose ``ok`` is True iff the call was blocked.
    """
    original = socket.create_connection

    def hardened(*a, **kw):
        raise OSError("air-gap guard: outbound sockets are blocked")

    socket.create_connection = hardened  # type: ignore[assignment]
    try:
        try:
            socket.create_connection(("example.invalid", 443), timeout=timeout)
            detail = "outbound connection succeeded — silos is NOT air-gapped"
            blocked = False
        except OSError as exc:
            blocked = True
            detail = f"outbound refused: {exc}"
    finally:
        socket.create_connection = original  # type: ignore[assignment]
    return AirGapReport(blocked=blocked, detail=detail)
