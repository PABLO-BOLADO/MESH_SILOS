"""Air-gap enforcement **and** honest self-verification.

Posture
-------
SILOS sells a hard air-gap ("no byte leaves the process"), so all three
egress vectors CPython exposes are closed, not just the first one:

1. ``socket.create_connection`` — refused unconditionally.
2. ``socket.socket.connect`` / ``.connect_ex`` — refused for every
   non-loopback destination. *v0.6.3 audit finding F3: this vector was
   unguarded, so ``socket.socket().connect(...)`` exfiltrated happily
   while the self-report still said "blocked".*
3. ``socket.getaddrinfo`` — refused for every name that is not a loopback
   literal or an operator-allowlisted name. DNS is an exfiltration
   channel in its own right (the *name being looked up is data*), so
   resolution is closed rather than merely watched. "Allow then inspect"
   is not available: you cannot read a DNS answer without first emitting
   the query. See :func:`_name_may_resolve` for the exact allowance.

Loopback (``127.0.0.0/8``, ``::1``) and ``AF_UNIX`` are the two
allowances, and both are safe by construction — neither can leave the
host. The product needs them: the frontend talks to the backend over
127.0.0.1, the launcher health-probes a loopback port, and
``socketpair`` is loopback TCP on Windows.

Escape hatch (auditable, not invisible)
--------------------------------------
``SILOS_ALLOW_NETWORK=1`` disables the guard for tests/dev. It is
deliberately *reported* by :func:`status`, :func:`probe` and
``GET /air-gap``, so an install running with the hatch open says so.
It is the **only** way to switch this guard off — there is no second,
differently-spelled variable, and it cannot uninstall an
already-installed guard (:func:`install_air_gap_guard`'s ``force`` only
ever installs *more*).
``SILOS_ALLOW_DNS_NAMES`` (comma-separated, exact names or ``.suffix``
wildcards) re-opens specific names for air-gapped deployments that
resolve internal hosts-file entries; it is reported too. It re-opens
names only — it never re-opens a connection.

Self-report honesty
-------------------
:func:`probe` no longer installs a stub of its own. The v0.6.3 audit
showed that the old implementation replaced ``socket.create_connection``
with a function that raised ``OSError`` *before* probing, so it could
only ever return ``blocked=True`` — including when the real guard had
been replaced with a deliberately leaky one. :func:`probe` now calls the
*live* callables and classifies each vector by **who** stopped it: only
an :class:`AirGapViolation` raised by this module counts as "the control
worked". Any other outcome is reported as an escapee.

What this guard does NOT cover
------------------------------
This module is the *single* canonical installer: entry points call
:func:`install_air_gap_guard`, and a process that installs a private
weaker guard of its own is a compliance defect, not a hardened install
(that is exactly what ``silos/cli.py`` used to do).

Three limits are stated here rather than left for an auditor to find:

1. :data:`UNGUARDED_ENTRY_POINTS` — ``socket.gethostbyname``,
   ``gethostbyname_ex``, ``gethostbyaddr`` and ``getnameinfo`` are
   **not** patched. They can still resolve a name, so a caller using
   them directly is outside this control. Every report names them.
2. ``socket.socket.connect_ex`` is patched but is *not* one of the
   three vectors :func:`probe` exercises, because it signals refusal by
   returning an errno rather than raising. It is therefore verified
   structurally (:func:`guard_installed`), not behaviourally: a
   ``connect_ex``-only regression would not turn :func:`probe` red.
3. CPython resolves a hostname inside ``connect()`` through its own
   C-level resolver, not through the patched ``socket.getaddrinfo``.
   That is not a leak here, because :func:`_hardened_connect` refuses
   every non-loopback address — hostname or literal — *before* any
   resolver runs. The control is closed by refusing, not by observing.

A report of ``blocked=True`` therefore means: the four patched entry
points held against a live attempt. It does not mean "no other egress
path exists", and this module must never be cited as saying so.
"""

from __future__ import annotations

import errno
import ipaddress
import os
import socket
from dataclasses import dataclass
from typing import Any

__all__ = [
    "AirGapViolation",
    "AirGapReport",
    "VectorResult",
    "GUARD_MARKER",
    "UNGUARDED_ENTRY_POINTS",
    "install_air_gap_guard",
    "guard_installed",
    "air_gap_enforced",
    "escape_hatch",
    "status",
    "probe",
]

#: Attribute stamped on every callable this module installs. Used to tell
#: "our guard is in place" from "someone patched over us".
GUARD_MARKER = "_silos_air_gap_guard"

#: Loopback names that resolve without a query leaving the machine.
_LOCAL_NAMES = frozenset(
    {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", ""}
)

#: Socket entry points that resolve names or look one up, and that this
#: module does **not** patch. They are named here, in :func:`status` and in
#: :func:`probe` rather than left implicit: a "verified" air-gap has to be
#: readable as "the patched entry points held", never as "nothing else can
#: reach the network". See the module docstring for why each is out of
#: scope. Extending this module to patch them is a deliberate change to
#: the reported ``patched`` map, not a silent addition.
UNGUARDED_ENTRY_POINTS: tuple[str, ...] = (
    "socket.gethostbyname",
    "socket.gethostbyname_ex",
    "socket.gethostbyaddr",
    "socket.getnameinfo",
)

#: Counter of refusals per vector. Not a security boundary — it exists so
#: an operator can see the guard firing (and so a broken guard shows a
#: counter stuck at zero instead of silently reporting success). Integer
#: ``+=`` is not atomic, so a lost increment under concurrency is
#: possible and harmless: it is telemetry, not a decision input.
_GUARD_HITS: dict[str, int] = {
    "create_connection": 0,
    "socket.connect": 0,
    "socket.connect_ex": 0,
    "getaddrinfo": 0,
}

#: ``AF_UNIX`` is absent on some Windows builds; compare defensively
#: rather than assuming the attribute exists.
_AF_UNIX = getattr(socket, "AF_UNIX", None)

_ORIGINALS: dict[str, Any] = {}


class AirGapViolation(OSError):
    """Raised by every guard in this module.

    Subclasses :class:`OSError` deliberately: the existing ``except
    OSError`` handlers in the connectors, the CLI and third-party code
    keep working unchanged.
    """


# ---------------------------------------------------------------------------
# Installation.
# ---------------------------------------------------------------------------


def escape_hatch() -> str | None:
    """Name of the env var that opened the guard, or ``None``.

    Non-``None`` means this process is **not** air-gapped, and every
    report says so.
    """
    if os.environ.get("SILOS_ALLOW_NETWORK") == "1":
        return "SILOS_ALLOW_NETWORK=1"
    return None


def _dns_allowlist() -> tuple[str, ...]:
    raw = os.environ.get("SILOS_ALLOW_DNS_NAMES", "")
    return tuple(p.strip().lower().lstrip(".") for p in raw.split(",") if p.strip())


def _is_loopback(host: Any) -> bool:
    if host is None:
        return False
    text = str(host).strip()
    if not text:
        return False
    text = text.strip("[]")
    # Strip an IPv6 zone id ("fe80::1%eth0") before parsing.
    text = text.split("%", 1)[0]
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def _name_may_resolve(host: Any) -> bool:
    """Whether ``getaddrinfo`` is allowed to look ``host`` up.

    Allow: no host at all (service/port lookups, binds), an IP literal
    (parsing an address literal emits no query), loopback names, and
    operator-allowlisted names. Everything else is refused — a public or
    corporate DNS name is exactly the channel we are closing.
    """
    if host is None:
        return True
    text = str(host).strip().lower()
    if not text:
        return True
    if text in _LOCAL_NAMES or text.endswith(".localhost"):
        return True
    # An IP literal is parsed locally; no query is emitted.
    try:
        ipaddress.ip_address(text.strip("[]").split("%", 1)[0])
        return True
    except ValueError:
        pass
    bare = text.rstrip(".")
    for allowed in _dns_allowlist():
        if bare == allowed or bare.endswith("." + allowed):
            return True
    return False


def _refused(vector: str) -> AirGapViolation:
    _GUARD_HITS[vector] = _GUARD_HITS.get(vector, 0) + 1
    return AirGapViolation(
        "silos air-gap: outbound network access is blocked "
        f"(refused vector: {vector}). "
        "SILOS is local-first; if you are running tests that need a "
        "socket, set SILOS_ALLOW_NETWORK=1 in YOUR environment."
    )


def _hardened_create_connection(*args, **kwargs):
    raise _refused("create_connection")


def _is_unix_socket(sock) -> bool:
    """Whether this socket is ``AF_UNIX`` — local IPC, allowed through.

    ``AF_UNIX`` is not defined on every Windows build, hence the
    ``getattr`` at import time rather than an attribute access here.
    """
    return _AF_UNIX is not None and getattr(sock, "family", None) == _AF_UNIX


def _hardened_connect(self, address, *args, **kwargs):
    # AF_UNIX is local IPC (multiprocessing, auth.sqlite helpers); it
    # cannot leave the host and blocking it breaks the product.
    if _is_unix_socket(self):
        return _ORIGINALS["socket.connect"](self, address, *args, **kwargs)
    host = address[0] if isinstance(address, tuple) and address else address
    if _is_loopback(host):
        return _ORIGINALS["socket.connect"](self, address, *args, **kwargs)
    raise _refused("socket.connect")


def _hardened_connect_ex(self, address, *args, **kwargs):
    """``connect_ex`` returns an errno instead of raising — keep that.

    Returning a refusal code (rather than raising) preserves the calling
    contract for code that treats ``connect_ex`` as a predicate, e.g.
    urllib3's happy-eyeballs retry loop.
    """
    if _is_unix_socket(self):
        return _ORIGINALS["socket.connect_ex"](self, address, *args, **kwargs)
    host = address[0] if isinstance(address, tuple) and address else address
    if _is_loopback(host):
        return _ORIGINALS["socket.connect_ex"](self, address, *args, **kwargs)
    _GUARD_HITS["socket.connect_ex"] = _GUARD_HITS.get("socket.connect_ex", 0) + 1
    return errno.ENETUNREACH


def _hardened_getaddrinfo(host, port, *args, **kwargs):
    if _name_may_resolve(host):
        return _ORIGINALS["getaddrinfo"](host, port, *args, **kwargs)
    _GUARD_HITS["getaddrinfo"] = _GUARD_HITS.get("getaddrinfo", 0) + 1
    raise AirGapViolation(
        "silos air-gap: DNS resolution is blocked (name: "
        f"{str(host)[:64]!r}). "
        "Air-gapped deployments must use IP literals or add the name to "
        "SILOS_ALLOW_DNS_NAMES."
    )


def _stamp(func):
    setattr(func, GUARD_MARKER, True)
    return func


def guard_installed() -> bool:
    """True when every guarded entry point still carries our marker.

    This is a *structural* check, not a behavioural one: it answers "is
    the guard in place", and is deliberately not used as the answer to
    "is the guard working" (that is :func:`probe`'s job).
    """
    return (
        getattr(socket.create_connection, GUARD_MARKER, False) is True
        and getattr(socket.getaddrinfo, GUARD_MARKER, False) is True
        and getattr(socket.socket.connect, GUARD_MARKER, False) is True
        and getattr(socket.socket.connect_ex, GUARD_MARKER, False) is True
    )


def install_air_gap_guard(force: bool = False) -> bool:
    """Install the guard. Returns True when the process is air-gapped.

    Idempotent, and a no-op (returning ``False``) when
    ``SILOS_ALLOW_NETWORK=1`` is set — the documented escape hatch for
    tests and dev.

    This is the **only** installer. Every entry point calls it — the CLI
    at the top of ``silos/cli.py``, before it imports any connector, and
    ``backend.app`` before any connector — so that no third-party module
    can open a socket first. A process that patches a socket callable
    itself instead does not get a hardened install: it gets an install
    whose guard markers are absent, which :func:`guard_installed` and
    :func:`probe` both report as a failure. That was the v0.7.8 P0
    finding on the console-script path.
    """
    if escape_hatch() and not force:
        return False
    if guard_installed():
        return True

    _ORIGINALS.setdefault("create_connection", socket.create_connection)
    _ORIGINALS.setdefault("getaddrinfo", socket.getaddrinfo)
    _ORIGINALS.setdefault("socket.connect", socket.socket.connect)
    _ORIGINALS.setdefault("socket.connect_ex", socket.socket.connect_ex)

    socket.create_connection = _stamp(_hardened_create_connection)
    socket.getaddrinfo = _stamp(_hardened_getaddrinfo)
    socket.socket.connect = _stamp(_hardened_connect)
    socket.socket.connect_ex = _stamp(_hardened_connect_ex)
    return guard_installed()


def air_gap_enforced() -> bool:
    """Whether this process can actually not reach the network.

    The v0.6.3 audit found ``/version`` and ``/compliance`` answering
    ``air_gap_enforced`` from ``$SILOS_ALLOW_NETWORK`` alone — i.e. from
    the *intent* rather than from reality. It now asks the guard.
    """
    return guard_installed() and escape_hatch() is None


def _not_covered_note() -> str:
    """The sentence every report carries about what this guard misses."""
    return (
        "Not covered by this guard (not patched, reported so the claim is "
        "not read as wider than it is): "
        + ", ".join(UNGUARDED_ENTRY_POINTS)
        + ". socket.socket.connect_ex is patched but is not exercised by "
        "probe() -- verified structurally, not behaviourally."
    )


def status() -> dict[str, Any]:
    """Machine-readable posture for operators and ``GET /air-gap``."""
    return {
        "guard_installed": guard_installed(),
        "air_gap_enforced": air_gap_enforced(),
        "escape_hatch": escape_hatch(),
        "dns_allowlist": list(_dns_allowlist()),
        "patched": {
            "create_connection": getattr(socket.create_connection, GUARD_MARKER, False) is True,
            "getaddrinfo": getattr(socket.getaddrinfo, GUARD_MARKER, False) is True,
            "socket.connect": getattr(socket.socket.connect, GUARD_MARKER, False) is True,
            "socket.connect_ex": getattr(socket.socket.connect_ex, GUARD_MARKER, False) is True,
        },
        "refusals": dict(_GUARD_HITS),
        "note": (
            "Escape hatch open: this process is NOT air-gapped."
            if escape_hatch()
            else "All four guarded egress entry points (create_connection, "
            "socket.connect, connect_ex, getaddrinfo) are patched. "
            + _not_covered_note()
        ),
    }


# ---------------------------------------------------------------------------
# Self-report.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VectorResult:
    """Outcome of exercising one egress vector against the live guard."""

    name: str
    blocked: bool
    detail: str


@dataclass(frozen=True)
class AirGapReport:
    blocked: bool
    detail: str
    vectors: tuple[VectorResult, ...] = ()
    guard_installed: bool = True
    escape_hatch: str | None = None
    dns_allowlist: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """True only when the control actually held.

        v0.6.3: this used to be unconditionally True because the probe
        replaced the function under test with a raising stub.
        """
        return self.blocked

    @property
    def escapees(self) -> tuple[str, ...]:
        """Names of the vectors that got through."""
        return tuple(v.name for v in self.vectors if not v.blocked)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.blocked,
            "detail": self.detail,
            "guard_installed": self.guard_installed,
            "escape_hatch": self.escape_hatch,
            "dns_allowlist": list(self.dns_allowlist),
            "vectors": [
                {"name": v.name, "blocked": v.blocked, "detail": v.detail} for v in self.vectors
            ],
            "escapees": list(self.escapees),
        }


def _classify(name: str, attempt) -> VectorResult:
    """Run one real egress attempt and report who stopped it.

    Only an :class:`AirGapViolation` raised by this module proves the
    control worked. An unrelated ``OSError`` (NXDOMAIN, ENETUNREACH, a
    refused loopback port) means the guard did **not** intercept — the
    vector is reported as escaped, because a control that is absent is
    not a control, whatever the network happened to do.
    """
    try:
        leaked = attempt()
    except AirGapViolation as exc:
        return VectorResult(name, True, f"refused by the air-gap guard: {exc}")
    except OSError as exc:
        return VectorResult(
            name,
            False,
            f"NOT blocked by the guard — the guard did not intercept; the "
            f"operating system raised {type(exc).__name__}: {exc}",
        )
    except Exception as exc:  # noqa: BLE001 — a probe must not raise
        return VectorResult(name, False, f"NOT blocked by the guard — {type(exc).__name__}: {exc}")
    # No exception: something actually happened. Close it if it is a
    # socket so the probe does not leak an fd.
    closer = getattr(leaked, "close", None)
    if callable(closer):
        try:
            closer()
        except Exception:  # noqa: BLE001, S110 — best effort
            pass
    return VectorResult(name, False, "NOT blocked — the attempt succeeded (egress is open)")


def _attempt_create_connection(timeout: float):
    return socket.create_connection(("example.invalid", 443), timeout=timeout)


def _attempt_socket_connect(timeout: float):
    # 192.0.2.0/24 is RFC 5737 TEST-NET-1: reserved for documentation and
    # never globally routable. With the guard in place nothing leaves the
    # process; with the guard *broken* the worst case is one SYN towards
    # an address that cannot be routed anywhere real — which is already
    # the situation where the install is not air-gapped.
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(("192.0.2.1", 9))
    except BaseException:
        s.close()
        raise
    return s


def _attempt_getaddrinfo(timeout: float):
    return socket.getaddrinfo("example.invalid", 443)


def probe(timeout: float = 0.5) -> AirGapReport:
    """Exercise the **live** egress vectors and report what got through.

    Installs nothing and stubs nothing: the callables it exercises are
    the ones the process will actually use, which is what makes the
    report evidence rather than decoration.

    ``blocked`` is True only when all three probed vectors were stopped
    by this module's guard. Any escapee makes it False. Three of the four
    patched entry points are probed; ``connect_ex`` cannot be classified
    by exception and is checked structurally instead, so both branches of
    this report carry :func:`_not_covered_note` to keep the verdict from
    being read as wider than it is.
    """
    vectors = (
        _classify("create_connection", lambda: _attempt_create_connection(timeout)),
        _classify("socket.connect", lambda: _attempt_socket_connect(timeout)),
        _classify("getaddrinfo", lambda: _attempt_getaddrinfo(timeout)),
    )
    escapees = [v.name for v in vectors if not v.blocked]
    hatch = escape_hatch()

    if not escapees:
        detail = (
            f"air-gap enforced: {len(vectors)}/{len(vectors)} probed egress vectors refused by "
            "the guard (create_connection, socket.connect, getaddrinfo). "
            + _not_covered_note()
        )
    else:
        detail = (
            "air-gap NOT enforced: "
            + ", ".join(f"{v} — {next(x.detail for x in vectors if x.name == v)}" for v in escapees)
            + ". "
            + _not_covered_note()
        )
        if hatch:
            detail += f" (escape hatch {hatch} is set)"

    return AirGapReport(
        blocked=not escapees,
        detail=detail,
        vectors=vectors,
        guard_installed=guard_installed(),
        escape_hatch=hatch,
        dns_allowlist=_dns_allowlist(),
    )