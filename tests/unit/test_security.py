"""Unit tests for the air-gap guard and its self-report.

v0.6.3 audit finding F3 rewrote this file. The old version asserted
only ``probe().ok``, which passed for the wrong reason: the probe
installed its own ``create_connection`` stub that raised ``OSError``
*before* probing, so it returned ``blocked=True`` even when the real
guard had been replaced by a deliberately leaky one. An auditor can
therefore not use it as evidence.

The tests below are written so the control has to actually work:

* :class:`TestGuardBlocksEveryVector` — each of the three egress
  vectors, against the live guard.
* :class:`TestProbeCanFail` — the old tautology, reproduced and
  inverted: break the guard on purpose and assert ``probe()`` says so.
* :class:`TestEscapeHatch` — ``SILOS_ALLOW_NETWORK=1`` is an explicit,
  *reported* opt-out, not an invisible one.
"""

from __future__ import annotations

import os
import socket

import pytest

from silos_mesh.security import air_gap
from silos_mesh.security.air_gap import (
    AirGapViolation,
    air_gap_enforced,
    escape_hatch,
    guard_installed,
    install_air_gap_guard,
    probe,
)

#: RFC 5737 TEST-NET-1 — reserved for documentation, never globally
#: routable. Used so that a *broken* guard cannot leak to a real host.
UNROUTABLE = ("192.0.2.1", 9)


@pytest.fixture
def guarded():
    """Install the real guard for one test, then put the socket module back.

    The guard is process-global by design, so every test restores
    ``socket`` exactly as it found it — otherwise the rest of the suite
    (which legitimately needs loopback sockets) would break.
    """
    saved = {
        "create_connection": socket.create_connection,
        "getaddrinfo": socket.getaddrinfo,
        "connect": socket.socket.connect,
        "connect_ex": socket.socket.connect_ex,
        "sendto": socket.socket.sendto,
        "sendmsg": getattr(socket.socket, "sendmsg", None),
    }
    saved_allow_net = os.environ.get("SILOS_ALLOW_NETWORK")
    saved_dns = os.environ.get("SILOS_ALLOW_DNS_NAMES")
    os.environ.pop("SILOS_ALLOW_NETWORK", None)
    os.environ.pop("SILOS_ALLOW_DNS_NAMES", None)

    assert install_air_gap_guard(force=True) is True
    assert guard_installed() is True
    try:
        yield
    finally:
        socket.create_connection = saved["create_connection"]
        socket.getaddrinfo = saved["getaddrinfo"]
        socket.socket.connect = saved["connect"]
        socket.socket.connect_ex = saved["connect_ex"]
        socket.socket.sendto = saved["sendto"]
        if saved["sendmsg"] is not None:
            socket.socket.sendmsg = saved["sendmsg"]
        if saved_allow_net is None:
            os.environ.pop("SILOS_ALLOW_NETWORK", None)
        else:
            os.environ["SILOS_ALLOW_NETWORK"] = saved_allow_net
        if saved_dns is None:
            os.environ.pop("SILOS_ALLOW_DNS_NAMES", None)
        else:
            os.environ["SILOS_ALLOW_DNS_NAMES"] = saved_dns


class TestGuardBlocksEveryVector:
    """The v0.6.3 bypass was ``socket.socket().connect()``; DNS leaked too."""

    def test_create_connection_is_refused(self, guarded):
        with pytest.raises(AirGapViolation):
            socket.create_connection(("example.invalid", 443), timeout=0.5)

    def test_raw_socket_connect_is_refused(self, guarded):
        """The audit's ``*** BYPASS ***``: unguarded before this fix."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            with pytest.raises(AirGapViolation):
                s.connect(UNROUTABLE)

    def test_raw_socket_connect_ex_is_refused(self, guarded):
        """``connect_ex`` returns an errno instead of raising; keep that."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            assert s.connect_ex(UNROUTABLE) != 0

    def test_getaddrinfo_is_refused(self, guarded):
        """DNS resolution was open — a name is data, so it leaks too."""
        with pytest.raises(AirGapViolation):
            socket.getaddrinfo("example.invalid", 443)

    def test_violation_is_an_oserror(self, guarded):
        """Existing ``except OSError`` handlers must keep working."""
        with pytest.raises(OSError):
            socket.create_connection(("example.invalid", 443), timeout=0.5)

    def test_loopback_still_works(self, guarded):
        """Closing egress must not close the product's own loopback path.

        The frontend talks to the backend on 127.0.0.1 and the launcher
        health-probes a loopback port, so this allowance is load-bearing.
        """
        assert socket.getaddrinfo("localhost", 0)
        assert socket.getaddrinfo("127.0.0.1", 0)

        # The guard must not touch a loopback connect. Whatever the OS
        # answers (refused on Linux, dropped by the Windows firewall) is
        # proof the refusal came from the network stack and not from us —
        # the opposite of the non-loopback case above, which raises our
        # error before any syscall.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            try:
                s.connect(("127.0.0.1", 9))
            except AirGapViolation:
                pytest.fail("the air-gap guard must not block loopback")
            except OSError:
                pass

    def test_ip_literal_needs_no_dns(self, guarded):
        """Parsing an address literal emits no query, so it stays allowed."""
        assert socket.getaddrinfo("192.0.2.1", 443)


class TestProbeCanFail:
    """``probe()`` must be able to return ``blocked=False``."""

    def test_probe_passes_when_the_guard_is_real(self, guarded):
        report = probe()
        assert report.blocked is True
        assert report.ok is True
        assert report.escapees == ()
        assert {v.name for v in report.vectors} == {
            "create_connection",
            "socket.connect",
            "getaddrinfo",
            "socket.sendto",
        }

    def test_probe_installs_no_stub_of_its_own(self, guarded):
        """Regression guard for the tautology itself.

        The old probe replaced ``socket.create_connection`` for the
        duration of the call. A probe that rewrites the thing it
        measures cannot measure it.
        """
        before = (
            socket.create_connection,
            socket.getaddrinfo,
            socket.socket.connect,
        )
        probe()
        assert (
            socket.create_connection,
            socket.getaddrinfo,
            socket.socket.connect,
        ) == before

    def test_probe_detects_a_deliberately_leaky_guard(self, guarded):
        """THE regression test: break the guard and the report must lie.

        This is exactly what the auditor did — overwrite the patched
        callable with one that fails the hard way the guard did not
        cause. The old implementation answered ``blocked=True``.
        """
        def leaky_create_connection(*a, **kw):
            raise OSError("leaky stub: simulated bypass (not the guard)")

        def leaky_connect(self, address, *a, **kw):
            raise OSError("leaky stub: simulated bypass (not the guard)")

        def leaky_getaddrinfo(host, *a, **kw):
            raise OSError("leaky stub: simulated bypass (not the guard)")

        def leaky_sendto(self, *a, **kw):
            raise OSError("leaky stub: simulated bypass (not the guard)")

        socket.create_connection = leaky_create_connection
        socket.getaddrinfo = leaky_getaddrinfo
        socket.socket.connect = leaky_connect
        socket.socket.sendto = leaky_sendto

        report = probe()

        assert guard_installed() is False, "marker should be gone once patched over"
        assert report.blocked is False, "probe must not certify a broken guard"
        assert report.ok is False
        assert set(report.escapees) == {
            "create_connection",
            "socket.connect",
            "getaddrinfo",
            "socket.sendto",
        }
        assert "NOT enforced" in report.detail
        for vector in report.vectors:
            assert vector.blocked is False
            assert "did not intercept" in vector.detail, vector.detail

    def test_probe_detects_a_single_vector_reopened(self, guarded):
        """Partial failure must not be summarised as success."""
        socket.getaddrinfo = lambda *a, **kw: []
        report = probe()
        assert report.blocked is False
        assert report.escapees == ("getaddrinfo",)
        assert [v.blocked for v in report.vectors if v.name == "getaddrinfo"] == [False]

    def test_probe_reports_an_open_escape_hatch(self, guarded):
        """An install running with the hatch open must not claim isolation."""
        os.environ["SILOS_ALLOW_NETWORK"] = "1"
        assert install_air_gap_guard() is False  # no-op: hatch is set
        assert escape_hatch() == "SILOS_ALLOW_NETWORK=1"
        assert air_gap_enforced() is False
        assert guard_installed() is True  # guard still installed…
        # …but ``air_gap_enforced`` (what /version publishes) must be False,
        # because an intentionally-open process is not air-gapped.


class TestGuardWithNoHatchCannotInstall:
    def test_install_is_skipped_without_force(self):
        saved = os.environ.get("SILOS_ALLOW_NETWORK")
        os.environ["SILOS_ALLOW_NETWORK"] = "1"
        try:
            assert install_air_gap_guard() is False
        finally:
            if saved is None:
                os.environ.pop("SILOS_ALLOW_NETWORK", None)
            else:
                os.environ["SILOS_ALLOW_NETWORK"] = saved

    def test_dns_allowlist_is_narrow_and_reported(self, guarded):
        """``SILOS_ALLOW_DNS_NAMES`` re-opens exactly the named hosts.

        An air-gapped deployment still resolves internal hosts-file
        entries; without this the only options are renaming everything to
        an IP literal or turning the guard off entirely.
        """
        os.environ["SILOS_ALLOW_DNS_NAMES"] = "db.internal, .svc.cluster.local"
        assert air_gap._dns_allowlist() == ("db.internal", "svc.cluster.local")

        # Allowed: the guard must not intercept (the name simply does not
        # exist here, so the resolver answers NXDOMAIN instead).
        with pytest.raises(OSError) as allowed:
            socket.getaddrinfo("db.internal", 5432)
        assert not isinstance(allowed.value, AirGapViolation)

        with pytest.raises(OSError) as allowed_suffix:
            socket.getaddrinfo("ledger.svc.cluster.local", 443)
        assert not isinstance(allowed_suffix.value, AirGapViolation)

        # Not allowlisted: still refused.
        with pytest.raises(AirGapViolation):
            socket.getaddrinfo("exfil.example", 443)


class TestStatusIsReported:
    def test_status_exposes_posture_not_intent(self, guarded):
        st = air_gap.status()
        assert st["guard_installed"] is True
        assert st["air_gap_enforced"] is True
        assert st["escape_hatch"] is None
        # v0.8.38: this asserted the reported set is *exactly* five entries,
        # which is a Windows-only truth -- `socket.socket.sendmsg` exists on
        # Linux and is patched there too, so the honest set is six and CI
        # on ubuntu-latest went red on it. The property is "every entry
        # point the guard knows about is patched, and nothing is reported
        # patched that is not". That holds on either platform and is
        # strictly stronger against a *missing* patch than a set
        # comparison, which a sixth key would satisfy by accident.
        patched = st["patched"]
        expected = {
            "create_connection",
            "getaddrinfo",
            "socket.connect",
            "socket.connect_ex",
            "socket.sendto",
        }
        missing = sorted(k for k in expected if patched.get(k) is not True)
        assert not missing, f"entry points reported as NOT patched: {missing}; got {patched}"
        lying = sorted(k for k, v in patched.items() if v is not True)
        assert not lying, f"reported as patched but not: {lying}"

    def test_status_reports_each_refusal(self, guarded):
        before = air_gap.status()["refusals"]["create_connection"]
        with pytest.raises(AirGapViolation):
            socket.create_connection(("example.invalid", 443), timeout=0.5)
        assert air_gap.status()["refusals"]["create_connection"] == before + 1

    def test_report_serialises_for_the_endpoint(self, guarded):
        payload = probe().to_dict()
        assert payload["ok"] is True
        assert payload["escapees"] == []
        assert len(payload["vectors"]) == 4
        assert set(payload) == {
            "ok",
            "detail",
            "guard_installed",
            "escape_hatch",
            "dns_allowlist",
            "vectors",
            "escapees",
        }


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))