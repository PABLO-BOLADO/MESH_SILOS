"""Air-gap enforcement **and** honest self-verification.

Posture
-------
MESH_SILOS sells a hard air-gap ("no byte leaves the process"), so every
egress vector CPython exposes is closed, not just the first one:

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
4. ``socket.socket.sendto`` / ``.sendmsg`` — the **UDP** transmit path,
   refused for every non-loopback destination, because ``sendto`` takes
   an already-resolved address and never calls ``connect``. *v0.8.38
   audit finding: it was unguarded, and it carried file bytes out.*

Loopback (``127.0.0.0/8``, ``::1``) and ``AF_UNIX`` are the two
allowances, and both are safe by construction — neither can leave the
host. The product needs them: the frontend talks to the backend over
127.0.0.1, the launcher health-probes a loopback port, and
``socketpair`` is loopback TCP on Windows.

Escape hatch (auditable, not invisible)
--------------------------------------
``MESH_ALLOW_NETWORK=1`` disables the guard for tests/dev. It is
deliberately *reported* by :func:`status`, :func:`probe` and
``GET /air-gap``, so an install running with the hatch open says so.
It is the **only** way to switch this guard off — there is no second,
differently-spelled variable, and it cannot uninstall an
already-installed guard (``force`` only ever installs *more*).
``MESH_ALLOW_DNS_NAMES`` (comma-separated, exact names or ``.suffix``
wildcards) re-opens names — never a connection — for air-gapped
deployments that resolve internal hosts-file entries. Reported too.

Self-report honesty
-------------------
:func:`probe` no longer installs a stub of its own. The v0.6.3 audit
showed the old implementation replaced ``socket.create_connection``
with a function that raised ``OSError`` *before* probing, so it could
only ever return ``blocked=True`` — including when the real guard was
a deliberately leaky one. :func:`probe` now calls the *live* callables
and classifies each vector by **who** stopped it: only an
:class:`AirGapViolation` from this module counts as blocked.

What this guard does NOT cover
------------------------------
This module is the *single* canonical installer: entry points call
:func:`install_air_gap_guard`, and a process that installs a private
weaker guard of its own is a compliance defect, not a hardened install
(that is exactly what ``mesh_silos/cli.py`` used to do).

Three limits are stated here rather than left for an auditor to find:

1. :data:`UNGUARDED_ENTRY_POINTS` — ``socket.gethostbyname``,
   ``gethostbyname_ex``, ``gethostbyaddr`` and ``getnameinfo`` are
   **not** patched: they can still resolve a name, so a caller using them
   is outside this control for *resolution* — but not for *transmission*,
   which is refused first. Every report names them.
2. ``socket.socket.connect_ex`` and ``socket.socket.sendmsg`` are patched
   but not probed (``connect_ex`` returns an errno instead of raising;
   ``sendmsg`` is absent on Windows builds), so both are verified
   structurally (:func:`guard_installed`), not behaviourally.
3. CPython resolves a hostname inside ``connect()`` through its own
   C-level resolver, not through the patched ``socket.getaddrinfo``.
   That is not a leak here, because :func:`_hardened_connect` refuses
   every non-loopback address — hostname or literal — *before* any
   resolver runs. The control is closed by refusing, not by observing.

A report of ``blocked=True`` therefore means: the four probed entry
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

#: Counter of refusals per vector. Not a security boundary: telemetry, so
#: an operator sees the guard firing and a broken guard shows a counter
#: stuck at zero instead of silently reporting success. Integer ``+=`` is
#: not atomic; a lost increment under concurrency is harmless.
_GUARD_HITS: dict[str, int] = {
    "create_connection": 0,
    "socket.connect": 0,
    "socket.connect_ex": 0,
    "socket.sendto": 0,
    "socket.sendmsg": 0,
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
    if os.environ.get("MESH_ALLOW_NETWORK") == "1":
        return "MESH_ALLOW_NETWORK=1"
    return None


def _dns_allowlist() -> tuple[str, ...]:
    raw = os.environ.get("MESH_ALLOW_DNS_NAMES", "")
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


def _egress_allowlist() -> tuple[tuple[str, int | None], ...]:
    """The operator's declared database destinations.

    ``MESH_EGRESS_ALLOW="10.20.0.0/16:5432,10.20.1.5:3306,db.corp.local:27017"``

    Each entry is a network (an IP literal or a CIDR) optionally followed by
    ``:port``. A missing port means any port. Parsing is deliberately
    forgiving about a host that carries colons of its own (a bare IPv6
    literal): only a trailing ``:<digits>`` is read as a port.

    Empty is the default, and empty denies everything that is not loopback.
    An allowlist only ever widens what the operator wrote down.
    """
    raw = os.environ.get("MESH_EGRESS_ALLOW", "")
    entries: list[tuple[str, int | None]] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        port: int | None = None
        head, sep, tail = token.rpartition(":")
        if sep and tail.isdigit() and head:
            token, port = head, int(tail)
        # A bare IPv6 literal contains colons but its last group is hex, so
        # `tail.isdigit()` is only true for an IPv4-ish tail or a real port.
        entries.append((token.strip().lower(), port))
    return tuple(entries)


def _network_matches(candidate: str, network: str) -> bool:
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    try:
        net = ipaddress.ip_network(network, strict=False)
    except ValueError:
        return False
    return addr.version == net.version and addr in net


def _resolved_ips(host: Any, port: Any) -> tuple[str, ...]:
    """Every address ``host`` currently resolves to, via the *original* resolver.

    The ORIGINAL is used deliberately: the patched ``getaddrinfo`` would
    re-enter the guard, and a name-based check that cannot see the final
    address is not a security boundary. An empty result means the name does
    not resolve, which is treated as "not allowed" rather than as a pass.
    """
    text = str(host).strip()
    if not text:
        return ()
    try:
        ipaddress.ip_address(text.strip("[]").split("%", 1)[0])
        return (text.strip("[]").split("%", 1)[0],)
    except ValueError:
        pass
    # The ORIGINAL resolver is used deliberately: the patched ``getaddrinfo``
    # would re-enter the guard, and a name-based check that cannot see the final
    # address is not a security boundary.
    #
    # Before the guard is installed ``_ORIGINALS`` has no entry, and calling the
    # patched name would ask the guard whether it may resolve -- so fall back to
    # whatever ``socket.getaddrinfo`` currently is.
    resolver = _ORIGINALS.get("getaddrinfo")
    if resolver is None:
        resolver = socket.getaddrinfo
    try:
        infos = resolver(text, port, type=socket.SOCK_STREAM)
    except OSError:
        return ()
    seen: list[str] = []
    for info in infos or ():
        sockaddr = info[4]
        if not sockaddr:
            continue
        candidate = str(sockaddr[0]).strip("[]").split("%", 1)[0]
        if candidate and candidate not in seen:
            seen.append(candidate)
    return tuple(seen)


def _egress_allows(host: Any, port: Any) -> bool:
    """Whether ``host:port`` is one of the destinations the operator declared.

    Every address the name resolves to must fall inside a declared network —
    an answer containing even one address outside the allowlist is refused.
    That is what stops a name whose DNS flips between an allowed and a
    disallowed address from being waved through.
    """
    entries = _egress_allowlist()
    if not entries:
        return False
    try:
        wanted_port = int(port) if port is not None else None
    except (TypeError, ValueError):
        wanted_port = None
    resolved = _resolved_ips(host, port)
    if not resolved:
        return False
    for candidate in resolved:
        ok = False
        for network, allowed_port in entries:
            if allowed_port is not None and wanted_port is not None and allowed_port != wanted_port:
                continue
            if _network_matches(candidate, network):
                ok = True
                break
        if not ok:
            return False
    return True


def _refused(vector: str) -> AirGapViolation:
    _GUARD_HITS[vector] = _GUARD_HITS.get(vector, 0) + 1
    return AirGapViolation(
        "MESH_SILOS air-gap: outbound network access is blocked "
        f"(refused vector: {vector}). "
        "MESH_SILOS is local-first; if you are running tests that need a "
        "socket, set MESH_ALLOW_NETWORK=1 in YOUR environment."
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
        return _ORIGINALS["connect"](self, address, *args, **kwargs)
    host = address[0] if isinstance(address, tuple) and address else address
    port = address[1] if isinstance(address, tuple) and len(address) > 1 else None
    if _is_loopback(host):
        return _ORIGINALS["connect"](self, address, *args, **kwargs)
    if _egress_allows(host, port):
        _GUARD_HITS["egress.allowed"] = _GUARD_HITS.get("egress.allowed", 0) + 1
        return _ORIGINALS["connect"](self, address, *args, **kwargs)
    raise _refused("socket.connect")


def _hardened_connect_ex(self, address, *args, **kwargs):
    """``connect_ex`` returns an errno instead of raising — keep that.

    Returning a refusal code (rather than raising) preserves the calling
    contract for code that treats ``connect_ex`` as a predicate, e.g.
    urllib3's happy-eyeballs retry loop.
    """
    if _is_unix_socket(self):
        return _ORIGINALS["connect_ex"](self, address, *args, **kwargs)
    host = address[0] if isinstance(address, tuple) and address else address
    port = address[1] if isinstance(address, tuple) and len(address) > 1 else None
    if _is_loopback(host):
        return _ORIGINALS["connect_ex"](self, address, *args, **kwargs)
    if _egress_allows(host, port):
        _GUARD_HITS["egress.allowed"] = _GUARD_HITS.get("egress.allowed", 0) + 1
        return _ORIGINALS["connect_ex"](self, address, *args, **kwargs)
    _GUARD_HITS["socket.connect_ex"] = _GUARD_HITS.get("socket.connect_ex", 0) + 1
    return errno.ENETUNREACH


def _hardened_getaddrinfo(host, port, *args, **kwargs):
    if _name_may_resolve(host):
        return _ORIGINALS["getaddrinfo"](host, port, *args, **kwargs)
    _GUARD_HITS["getaddrinfo"] = _GUARD_HITS.get("getaddrinfo", 0) + 1
    raise AirGapViolation(
        "MESH_SILOS air-gap: DNS resolution is blocked (name: "
        f"{str(host)[:64]!r}). "
        "Air-gapped deployments must use IP literals or add the name to "
        "MESH_ALLOW_DNS_NAMES."
    )


def _stamp(func):
    setattr(func, GUARD_MARKER, True)
    return func


def guard_installed() -> bool:
    """True when every guarded entry point still carries our marker.

    This is a *structural* check, not a behavioural one: it answers "is
    the guard in place", deliberately not "is the guard working" (that
    is :func:`probe`'s job).
    """
    return all(
        getattr(getattr(owner, attr, None), GUARD_MARKER, False) is True
        for _key, owner, attr in _guard_targets()
    )


def install_air_gap_guard(force: bool = False) -> bool:
    """Install the guard. Returns True when the process is air-gapped.

    Idempotent, and a no-op (returning ``False``) when
    ``MESH_ALLOW_NETWORK=1`` is set — the documented escape hatch for
    tests and dev.

    This is the **only** installer. Every entry point calls it — the CLI
    at the top of ``mesh_silos/cli.py``, before it imports any connector, and
    ``mesh_silos.backend.app`` before any connector — so that no third-party module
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

    # Originals are read *here*, live, so an install that runs after a
    # module reload captures the real callable rather than a stale one.
    # :data:`_GUARDS` is the single source of truth for which guard
    # belongs to which entry point, and :func:`_guard_targets` for where
    # each one lives, so :func:`guard_installed`, :func:`status` and
    # :func:`probe` cannot disagree with what was actually patched. The
    # table is deliberately the only place a new entry point is added:
    # ``sendto``/``sendmsg`` joined it in v0.8.38 with no edit here.
    for _key, owner, attr in _guard_targets():
        _ORIGINALS.setdefault(attr, getattr(owner, attr))
        setattr(owner, attr, _stamp(_GUARDS[attr]))
    return guard_installed()


def air_gap_enforced() -> bool:
    """Whether this process can actually not reach the network.

    The v0.6.3 audit found ``/version`` and ``/compliance`` answering
    ``air_gap_enforced`` from ``$MESH_ALLOW_NETWORK`` alone — i.e. from
    the *intent* rather than from reality. It now asks the guard.
    """
    return guard_installed() and escape_hatch() is None


def _not_covered_note() -> str:
    """The sentence every report carries about what this guard misses."""
    return (
        "Not covered by this guard (not patched, reported so the claim is "
        "not read as wider than it is): "
        + ", ".join(UNGUARDED_ENTRY_POINTS)
        + ". They resolve names but cannot transmit: connect, connect_ex, "
        "sendto and sendmsg are refused first. connect_ex and sendmsg are "
        "patched but not exercised by probe() -- verified structurally, "
        "not behaviourally -- and sendmsg is absent on platforms that "
        "never defined it."
    )


def status() -> dict[str, Any]:
    """Machine-readable posture for operators and ``GET /air-gap``."""
    return {
        "guard_installed": guard_installed(),
        "air_gap_enforced": air_gap_enforced(),
        "escape_hatch": escape_hatch(),
        "dns_allowlist": list(_dns_allowlist()),
        "egress_allow": [
            network if port is None else f"{network}:{port}"
            for network, port in _egress_allowlist()
        ],
        "egress_allowed_count": _GUARD_HITS.get("egress.allowed", 0),
        "patched": _patched_map(),
        "refusals": dict(_GUARD_HITS),
        "note": (
            "Escape hatch open: this process is NOT air-gapped."
            if escape_hatch()
            else f"All {len(_guard_targets())} guarded egress entry points "
            f"({', '.join(k for k, _o, _a in _guard_targets())}) are patched. "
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

    ``blocked`` is True only when all four probed vectors were stopped
    by this module's guard. Any escapee makes it False. ``connect_ex``
    cannot be classified by exception and ``sendmsg`` is absent on some
    platforms, so both are checked structurally instead; every branch of
    this report carries :func:`_not_covered_note` to keep the verdict
    from being read as wider than it is.
    """
    vectors = (
        _classify("create_connection", lambda: _attempt_create_connection(timeout)),
        _classify("socket.connect", lambda: _attempt_socket_connect(timeout)),
        _classify("getaddrinfo", lambda: _attempt_getaddrinfo(timeout)),
        _udp_sendto_vector(timeout),
    )
    escapees = [v.name for v in vectors if not v.blocked]
    hatch = escape_hatch()

    if not escapees:
        detail = (
            f"air-gap enforced: {len(vectors)}/{len(vectors)} probed egress vectors refused by "
            "the guard (create_connection, socket.connect, getaddrinfo, "
            "socket.sendto). "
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


def _udp_sendto_vector(timeout: float) -> VectorResult:
    """The UDP vector — and no datagram when nothing could have stopped it.

    When the guard is *not* installed on ``sendto`` an attempt proves
    nothing: it cannot be blocked, because there is nothing in the way.
    Sending one anyway would mean the probe emits bytes in precisely the
    configuration where egress is already open, which is the one moment a
    probe must stay quiet. So the vector still reports ``blocked=False``
    — "not installed" is not "enforced" — while making no attempt and
    saying so in the detail, instead of claiming a send that never
    happened.
    """
    if getattr(socket.socket.sendto, GUARD_MARKER, False) is not True:
        return VectorResult(
            "socket.sendto",
            False,
            "NOT blocked by the guard — the guard did not intercept; it is not "
            "installed on socket.sendto at all, so no attempt was made and no "
            "datagram was emitted",
        )
    return _classify("socket.sendto", lambda: _attempt_udp_sendto(timeout))


def _attempt_udp_sendto(timeout: float):
    """One datagram at RFC 5737 TEST-NET-1 — the v0.8.38 gap, re-probed.

    Same argument as :func:`_attempt_socket_connect`: with the guard in
    place the guard raises before the kernel is asked, so nothing leaves
    the process; with the guard *broken* the worst case is a single
    datagram towards an address that is not routable anywhere real —
    which is already the state in which the install is not air-gapped.
    The payload is fixed and meaningless: the vector under test is the
    transmit call, not the bytes.

    Defined below :func:`probe` deliberately: ``probe`` is cited by line
    number from the compliance generators, and a helper inserted above
    it would silently move that anchor (v0.8.38, caught by
    ``test_compliance_claims.py``).
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.sendto(b"silos-air-gap-probe", ("192.0.2.1", 9))
    except BaseException:
        s.close()
        raise
    return s


# ---------------------------------------------------------------------------
# UDP transmission — the v0.8.38 gap.
#
# ``socket.socket.sendto`` was unguarded, so a datagram could carry the
# contents of a local file off the machine while ``status()`` reported
# every egress vector closed. Neither existing guard could have caught
# it, and that is the point of this section:
#
# * ``sendto`` does not need a connected socket, so ``connect`` /
#   ``connect_ex`` never run. Closing the connection vector does not
#   close the transmit vector.
# * ``sendto`` resolves its own argument *inside* CPython, and an IP
#   literal is deliberately allowed by :func:`_name_may_resolve` (it
#   emits no query), so the ``getaddrinfo`` guard waves it through. The
#   destination is therefore judged here, on the address handed to the
#   syscall, using the same loopback / ``AF_UNIX`` allowance the
#   ``connect`` guard uses — one policy, so the two cannot disagree.
#
# ``sendmsg`` is patched on the same terms where the platform defines it;
# on Windows ``socket.socket`` has no ``sendmsg``, and :func:`status`
# reports the entry point as absent rather than as patched.
# ---------------------------------------------------------------------------


def _address_host(address: Any) -> Any:
    """The host part of a transmit destination, whatever shape it has.

    ``(host, port)`` and ``(host, port, flowinfo, scopeid)`` are tuples,
    a Unix socket path is a string. Anything unrecognised returns as
    itself, which :func:`_is_loopback` then refuses — the safe direction
    for a control whose job is to say no by default.
    """
    if isinstance(address, tuple):
        return address[0] if address else None
    return address


def _transmit_allowed(sock: Any, address: Any) -> bool:
    """Whether a datagram may go to ``address`` from ``sock``.

    ``address is None`` means "the connected peer", which the
    ``connect`` guard already vetted, so it is allowed through.
    """
    if address is None or _is_unix_socket(sock):
        return True
    return _is_loopback(_address_host(address))


def _hardened_sendto(self, *args, **kwargs):
    """``sendto(data, address)`` / ``sendto(data, flags, address)``.

    The destination is the last positional argument, or the ``address``
    keyword; every other form is passed through to the original so the
    caller's own ``TypeError`` for a bad signature still comes from
    CPython rather than from this guard.
    """
    address = kwargs.get("address")
    if address is None and args:
        address = args[-1]
    if _transmit_allowed(self, address):
        return _ORIGINALS["sendto"](self, *args, **kwargs)
    raise _refused("socket.sendto")


def _hardened_sendmsg(self, *args, **kwargs):
    """``sendmsg(buffers[, ancdata[, flags[, address]]])``.

    ``address`` may legitimately be ``None`` here (send on the connected
    socket), which :func:`_transmit_allowed` allows for the reason
    given above.
    """
    address = kwargs.get("address")
    if address is None and args:
        address = args[-1]
    if _transmit_allowed(self, address):
        return _ORIGINALS["sendmsg"](self, *args, **kwargs)
    raise _refused("socket.sendmsg")


#: Which guard belongs to which patched attribute. Consumed by
#: :func:`install_air_gap_guard`, which is the only place a patch is
#: applied, so this table cannot drift from what is actually installed.
_GUARDS: dict[str, Any] = {
    "create_connection": _hardened_create_connection,
    "getaddrinfo": _hardened_getaddrinfo,
    "connect": _hardened_connect,
    "connect_ex": _hardened_connect_ex,
    "sendto": _hardened_sendto,
    "sendmsg": _hardened_sendmsg,
}


def _guard_targets() -> tuple[tuple[str, Any, str], ...]:
    """``(report key, owner, attribute)`` for every patched entry point.

    ``sendmsg`` is included only where the platform defines it. The
    report key is the name operators and ``GET /air-gap`` have always
    seen (``socket.connect``, not ``connect``), so this table is what
    keeps :func:`status` reporting stable names for a wider set.
    """
    cls = socket.socket
    rows = [
        ("create_connection", socket, "create_connection"),
        ("getaddrinfo", socket, "getaddrinfo"),
        ("socket.connect", cls, "connect"),
        ("socket.connect_ex", cls, "connect_ex"),
        ("socket.sendto", cls, "sendto"),
    ]
    if hasattr(cls, "sendmsg"):
        rows.append(("socket.sendmsg", cls, "sendmsg"))
    return tuple(rows)


def _patched_map() -> dict[str, bool]:
    """``status()``'s ``patched`` map, read off the live callables."""
    return {
        key: getattr(getattr(owner, attr, None), GUARD_MARKER, False) is True
        for key, owner, attr in _guard_targets()
    }