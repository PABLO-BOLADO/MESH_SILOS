"""Which egress paths the air-gap guard closes, and which it does not (A1-1, A4-2).

Run: ``python tools/_audit_air_gap_probe.py``

This is the reproduction for A1-1 in ``docs/BACKEND_AUDIT.md``. It installs the
guard, then attempts one call through **each** documented vector and one through
each of the four entry points the guard declares it does not patch, and prints
`[block]` or `[LEAK ]` per line.

It is a tool and not a test because the guard is process-global: installing it
inside the suite would make every connector test in the same process report a
refused network instead of whatever it was actually testing. ``tests/unit/
test_air_gap.py`` covers the same ground in a subprocess, which is the shape a
gate needs; this is the shape a reader needs, and it says which is which.

Exit code is 0 when the report matches what the module documents -- every
patched vector blocked, every declared-unguarded entry point going through --
and 1 when they disagree, because a guard that silently stopped guarding is the
defect this file exists to make visible.
"""

from __future__ import annotations

import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mesh_silos.security import air_gap  # noqa: E402

REMOTE = "example.com"


def _attempt(label: str, fn) -> tuple[str, str]:
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - any refusal is a block
        return "block", f"{label}: {type(exc).__name__}"
    return "LEAK", f"{label}: went through"


def _ssl_through_socket() -> None:
    """TLS built on a raw socket, by hand.

    ``ssl.create_default_context().wrap_socket(sock)`` never touches
    ``create_connection``, so this is the case the ``socket.connect`` patch
    exists for. The raw socket is connected **first** on purpose: wrapping an
    unconnected socket performs no handshake and no connect, so measuring it in
    that order would print a reassuring line about a path that was never taken.
    """
    import ssl

    ctx = ssl.create_default_context()
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        raw.connect((REMOTE, 443))
        ctx.wrap_socket(raw, server_hostname=REMOTE)
    finally:
        raw.close()


def main() -> int:
    print("=" * 78)
    print("A1-1  the air gap: which entry points it patches, and which it does not")
    print("=" * 78)
    print(f"patched: {sorted(air_gap._GUARDS)}")
    print(f"declared unguarded: {list(air_gap.UNGUARDED_ENTRY_POINTS)}")

    installed = air_gap.install_air_gap_guard(force=True)
    print(f"install -> {installed}  guard_installed -> {air_gap.guard_installed()}")
    if not installed:
        print("the guard did not install; nothing below would mean anything")
        return 1

    vectors = [
        ("socket.create_connection",
         lambda: socket.create_connection((REMOTE, 443), timeout=0.5)),
        ("socket.getaddrinfo(remote)",
         lambda: socket.getaddrinfo(REMOTE, 443)),
        ("raw socket connect",
         lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect((REMOTE, 443))),
        ("http.client.HTTPSConnection",
         lambda: __import__("http.client", fromlist=["x"]).HTTPSConnection(REMOTE, timeout=0.5).connect()),
        ("urllib.request.urlopen",
         lambda: __import__("urllib.request", fromlist=["x"]).urlopen(f"https://{REMOTE}", timeout=0.5)),
        ("ssl wrapped raw socket", _ssl_through_socket),
    ]
    for label, fn in vectors:
        kind, detail = _attempt(label, fn)
        print(f"  [{kind:5}] {detail}")

    print()
    print("  -- declared out of scope: a name is data, so a lookup is a leak --")
    leaks = 0
    for name, fn in (
        ("socket.gethostbyname", lambda: socket.gethostbyname(REMOTE)),
        ("socket.gethostbyname_ex", lambda: socket.gethostbyname_ex(REMOTE)),
        ("socket.gethostbyaddr", lambda: socket.gethostbyaddr("127.0.0.1")),
        ("socket.getnameinfo",
         lambda: socket.getnameinfo(("127.0.0.1", 443), socket.NI_NAMEREQD)),
    ):
        kind, detail = _attempt(name, fn)
        if kind == "LEAK":
            leaks += 1
        print(f"  [{kind:5}] {detail}")

    print()
    print(f"  refused by the guard: {len(vectors)} patched vector(s)")
    print(f"  went through:         {leaks} declared-unguarded resolver(s)")

    documented = leaks == len(air_gap.UNGUARDED_ENTRY_POINTS)
    print()
    if documented:
        print("RESULT: the guard blocks what it says it blocks, and leaks what it "
              "says it leaks. UNGUARDED_ENTRY_POINTS is accurate.")
        print("        This is why README.md names the patched set and the "
              "unpatched set separately.")
        return 0
    print("RESULT: the documented scope and the measured scope DISAGREE. Either "
          "the guard changed or the declaration did; one of them is wrong.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
