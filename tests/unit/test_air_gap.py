"""The air-gap control must be TRUE on *every* entry path, not just the backend.

v0.7.8 P0 compliance finding
---------------------------
``silos_mesh/security/air_gap.py`` was always the canonical guard, but
``silos_mesh/cli.py`` installed a **second, weaker** one of its own at the top
of the module — ``_hardened_create_connection``, patching only
``socket.create_connection`` and raising a bare ``OSError``. Because it
installed *first*, ``install_air_gap_guard()`` was never reached on the
console-script path. Measured consequences, before this fix:

* ``guard_installed()`` -> ``False``
* ``socket.create_connection.__qualname__`` -> ``silos_mesh.cli._hardened_create_connection``
* ``socket.getaddrinfo`` -> **unguarded** (a real DNS query was emitted;
  the probe saw ``gaierror`` from the OS, not from the guard)
* ``probe()`` -> ``blocked=False``, 3/3 vectors "NOT blocked by the guard"

The DPIA asserts that ``air_gap.py`` patches four entry points and that
``probe()`` validates it. That assertion was false on the CLI path.

What these tests pin
--------------------
* :class:`TestCliPathInstallsTheCanonicalGuard` — the console-script /
  ``python -m silos_mesh`` path installs the canonical guard and all four of
  its entry points, with no private duplicate left behind. Every check
  runs in a **subprocess** on purpose: the guard is process-global, so
  importing ``silos_mesh.cli`` into the pytest process would close egress for
  every other test in the suite.
* :class:`TestProbeCanFail` — the probe is a control that can go red.
  :func:`test_probe_test_detects_a_neutered_guard` is proved non-vacuous
  by running it with ``out/neuter_plugin.py``, which neuters the guard
  after fixture setup and makes the companion *positive* test fail.
* :class:`TestEscapeHatchIsTheOnlySwitch` — ``SILOS_ALLOW_NETWORK=1`` is
  the one documented, *reported* way out, and the retired
  ``Silos_ALLOW_NETWORK`` spelling is not a second, silent one.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from silos_mesh.security import air_gap
from silos_mesh.security.air_gap import (
    AirGapViolation,
    escape_hatch,
    guard_installed,
    install_air_gap_guard,
    probe,
)

ROOT = Path(__file__).resolve().parents[2]
CLI_SOURCE = ROOT / "silos_mesh" / "cli.py"

#: RFC 5737 TEST-NET-1 — reserved for documentation, never globally
#: routable, so even a *broken* guard cannot leak to a real host.
UNROUTABLE = ("192.0.2.1", 9)

#: Runs in a child process so a guard installed by ``import silos_mesh.cli``
#: cannot outlive the test.
_CHILD = r"""
import json, os, socket, sys

result = {}
try:
    import silos_mesh.cli
    from silos_mesh.security import air_gap
    from silos_mesh.security.air_gap import probe
    result["import_error"] = None
    result["guard_installed"] = air_gap.guard_installed()
    result["patched"] = air_gap.status()["patched"]
    result["quals"] = {
        "create_connection": socket.create_connection.__qualname__,
        "getaddrinfo": socket.getaddrinfo.__qualname__,
        "socket.connect": socket.socket.connect.__qualname__,
        "socket.connect_ex": socket.socket.connect_ex.__qualname__,
    }
    result["cli_private_stub"] = hasattr(silos_mesh.cli, "_hardened_create_connection")
    rep = probe()
    result["blocked"] = rep.blocked
    result["escapees"] = list(rep.escapees)
    result["detail"] = rep.detail
    result["enforced"] = air_gap.air_gap_enforced()
except Exception as exc:
    result["import_error"] = "%s: %s" % (type(exc).__name__, exc)

sys.stdout.write("__RESULT__" + json.dumps(result))
"""


def _child_env(**extra: str) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    for var in ("SILOS_ALLOW_NETWORK", "SILOS_ALLOW_DNS_NAMES"):
        env.pop(var, None)
    env.update(extra)
    return env


def _run_child(code: str, **env_extra: str) -> dict:
    cp = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        env=_child_env(**env_extra),
        timeout=180,
    )
    marker = "__RESULT__"
    assert marker in cp.stdout, f"child produced no result\nSTDOUT:\n{cp.stdout}\nSTDERR:\n{cp.stderr}"
    import json

    return json.loads(cp.stdout.split(marker, 1)[1])


@pytest.fixture
def guarded():
    """Install the real guard for one test, then put ``socket`` back.

    The guard is process-global by design, so every test restores the
    socket module exactly as it found it — otherwise the rest of the
    suite (which legitimately needs loopback sockets) breaks.
    """
    saved = {
        "create_connection": socket.create_connection,
        "getaddrinfo": socket.getaddrinfo,
        "connect": socket.socket.connect,
        "connect_ex": socket.socket.connect_ex,
        "sendto": socket.socket.sendto,
        "sendmsg": getattr(socket.socket, "sendmsg", None),
    }
    saved_allow = os.environ.get("SILOS_ALLOW_NETWORK")
    os.environ.pop("SILOS_ALLOW_NETWORK", None)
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
        if saved_allow is None:
            os.environ.pop("SILOS_ALLOW_NETWORK", None)
        else:
            os.environ["SILOS_ALLOW_NETWORK"] = saved_allow


class TestCliPathInstallsTheCanonicalGuard:
    """The P0 regression: ``import silos_mesh.cli`` shipped unguarded."""

    def test_import_silos_cli_installs_the_canonical_guard(self):
        r = _run_child(_CHILD)
        assert r["import_error"] is None, r["import_error"]
        assert r["guard_installed"] is True, (
            "the CLI must install the canonical guard, not a private one"
        )
        # v0.8.38: compared the set for *equality* with a five-entry list.
        # That is a Windows-only truth: `socket.socket.sendmsg` exists on
        # Linux and is patched there, so on ubuntu-latest the reported set
        # has six entries and the comparison failed on a correct guard.
        # The property is that every known entry point is patched and
        # nothing is claimed patched that is not -- both platform-agnostic.
        patched = r["patched"]
        expected = {
            "create_connection",
            "getaddrinfo",
            "socket.connect",
            "socket.connect_ex",
            "socket.sendto",
        }
        missing = sorted(k for k in expected if patched.get(k) is not True)
        assert not missing, (
            f"not every entry point is patched on the CLI path: "
            f"{missing}; got {patched}"
        )
        lying = sorted(k for k, v in patched.items() if v is not True)
        assert not lying, f"reported patched but not: {lying}"

    def test_cli_path_patches_all_four_entry_points_not_one(self):
        """The old duplicate guarded one callable out of four."""
        r = _run_child(_CHILD)
        assert r["quals"] == {
            "create_connection": "_hardened_create_connection",
            "getaddrinfo": "_hardened_getaddrinfo",
            "socket.connect": "_hardened_connect",
            "socket.connect_ex": "_hardened_connect_ex",
        }, f"a CLI-path entry point is still unguarded: {r['quals']}"
        assert not r["cli_private_stub"], (
            "silos_mesh.cli still defines its own _hardened_create_connection"
        )

    def test_probe_is_green_on_the_cli_path(self):
        """``probe()`` answered 0/3 on this path before the fix."""
        r = _run_child(_CHILD)
        assert r["blocked"] is True, r["detail"]
        assert r["escapees"] == []
        assert r["enforced"] is True

    def test_getaddrinfo_no_longer_leaks_a_dns_query_on_the_cli_path(self):
        """The measured leak: ``gaierror`` from the OS, not from the guard."""
        code = r"""
import json, socket, sys
out = {}
try:
    import silos_mesh.cli  # noqa: F401
    socket.getaddrinfo("example.invalid", 443)
except BaseException as exc:
    out["type"] = type(exc).__name__
    out["msg"] = str(exc)
sys.stdout.write("__RESULT__" + json.dumps(out))
"""
        r = _run_child(code)
        assert r["type"] == "AirGapViolation", (
            f"getaddrinfo was not intercepted by the guard: {r}"
        )
        assert "DNS resolution is blocked" in r["msg"]


class TestCliInstallOrder:
    """The guard has to land before anything that could open a socket."""

    def test_guard_call_precedes_the_heavy_imports_in_source(self):
        src = CLI_SOURCE.read_text(encoding="utf-8")
        install_at = src.index("_install_air_gap_guard()")
        for later in ("from .connectors import", "from .matching import", "from .viz import"):
            assert install_at < src.index(later), (
                f"{later} is imported before the air-gap guard is installed"
            )

    def test_cli_no_longer_patches_a_socket_callable_itself(self):
        """Static guard against the duplicate being reintroduced."""
        src = CLI_SOURCE.read_text(encoding="utf-8")
        for banned in ("socket.create_connection =", "socket.getaddrinfo =", "socket.socket.connect ="):
            assert banned not in src, (
                f"silos_mesh/cli.py re-defines the guard ({banned!r}); call "
                "silos_mesh.security.air_gap.install_air_gap_guard() instead"
            )

    def test_python_dash_m_entry_point_still_works_with_the_hatch_closed(self):
        for argv in (["-m", "silos_mesh", "--version"], ["-m", "silos_mesh", "--help"]):
            cp = subprocess.run(
                [sys.executable, *argv],
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                env=_child_env(),
                timeout=180,
            )
            assert cp.returncode == 0, f"{argv} failed: {cp.stderr}"
            assert cp.stdout.strip(), f"{argv} printed nothing"

    def test_python_dash_m_entry_point_still_works_with_the_hatch_open(self):
        """The escape hatch must stay usable where it is intended."""
        for argv in (["-m", "silos_mesh", "--version"], ["-m", "silos_mesh", "--help"]):
            cp = subprocess.run(
                [sys.executable, *argv],
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                env=_child_env(SILOS_ALLOW_NETWORK="1"),
                timeout=180,
            )
            assert cp.returncode == 0, f"{argv} failed with the hatch open: {cp.stderr}"


class TestProbeCanFail:
    """``probe()`` must be able to return ``blocked=False``."""

    def test_probe_passes_when_the_real_guard_is_installed(self, guarded):
        report = probe()
        assert report.blocked is True
        assert report.escapees == ()
        assert report.guard_installed is True

    def test_probe_test_detects_a_neutered_guard(self, guarded):
        """Break the guard and the report must go red.

        Non-vacuity is proved out-of-band: run with ``out/neuter_plugin.py``
        (which neuters the guard *after* fixture setup) and this file's
        companion ``test_probe_passes_when_the_real_guard_is_installed``
        fails. A probe that cannot go red is decoration, not evidence.
        """
        def leaky(*a, **kw):
            raise OSError("leaky stub: simulated bypass (not the guard)")

        socket.create_connection = leaky
        socket.getaddrinfo = leaky
        socket.socket.connect = leaky
        socket.socket.sendto = leaky

        report = probe()
        assert guard_installed() is False
        assert report.blocked is False
        assert set(report.escapees) == {
            "create_connection",
            "socket.connect",
            "getaddrinfo",
            "socket.sendto",
        }
        for vector in report.vectors:
            assert vector.blocked is False
            assert "did not intercept" in vector.detail, vector.detail

    def test_probe_detects_a_single_vector_reopened(self, guarded):
        """Partial failure must never be summarised as success."""
        socket.getaddrinfo = lambda *a, **kw: []
        report = probe()
        assert report.blocked is False
        assert report.escapees == ("getaddrinfo",)

    def test_probe_does_not_stub_what_it_measures(self, guarded):
        before = (
            socket.create_connection,
            socket.getaddrinfo,
            socket.socket.connect,
            socket.socket.connect_ex,
        )
        probe()
        assert (
            socket.create_connection,
            socket.getaddrinfo,
            socket.socket.connect,
            socket.socket.connect_ex,
        ) == before


class TestEscapeHatchIsTheOnlySwitch:
    """``SILOS_ALLOW_NETWORK=1`` is reported, and it is the only way out."""

    def test_hatch_is_reported_not_silent(self, guarded):
        """An already-installed guard plus an open hatch is *not* air-gapped.

        The hatch decides whether the guard is *installed*; it never
        uninstalls one. So with the guard in place the vectors still
        refuse, but the process must refuse to call itself air-gapped.
        """
        os.environ["SILOS_ALLOW_NETWORK"] = "1"
        assert escape_hatch() == "SILOS_ALLOW_NETWORK=1"
        assert guard_installed() is True
        assert air_gap.air_gap_enforced() is False, (
            "a process running with the hatch open is not air-gapped and must say so"
        )
        assert air_gap.status()["note"].startswith("Escape hatch open")

    def test_open_hatch_lets_the_cli_path_stay_unenforced_and_says_so(self):
        """End-to-end: with the hatch open the CLI installs nothing, loudly."""
        r = _run_child(_CHILD, SILOS_ALLOW_NETWORK="1")
        assert r["import_error"] is None, r["import_error"]
        assert r["guard_installed"] is False, (
            "SILOS_ALLOW_NETWORK=1 must actually skip installation"
        )
        assert r["blocked"] is False, "a process with the hatch open is not air-gapped"
        assert r["escapees"], "an unenforced guard must name what got through"
        assert r["enforced"] is False

    @pytest.mark.skipif(
        os.name == "nt",
        reason=(
            "Windows environment variables are case-insensitive, so the legacy "
            "'Silos_ALLOW_NETWORK' spelling cannot be told apart from "
            "'SILOS_ALLOW_NETWORK' there; see the POSIX test for the real check"
        ),
    )
    def test_legacy_mixed_case_spelling_is_not_a_second_hatch(self):
        """The retired CLI guard read ``Silos_ALLOW_NETWORK``.

        On POSIX that was a *different variable* from the canonical
        ``SILOS_ALLOW_NETWORK``, so the CLI had two spellings for one
        control and neither reported the other. It is gone; the only
        spelling that opens the guard is the canonical one.
        """
        os.environ.pop("SILOS_ALLOW_NETWORK", None)
        os.environ["Silos_ALLOW_NETWORK"] = "1"
        try:
            assert escape_hatch() is None
            assert install_air_gap_guard() is True
        finally:
            os.environ.pop("Silos_ALLOW_NETWORK", None)

    def test_guard_survives_a_stale_noncanonical_variable(self, guarded):
        """An operator's legacy export must not silently disarm the tool."""
        os.environ["Silos_DNS_ALLOWLIST"] = "example.com"
        try:
            assert air_gap.air_gap_enforced() is True
            assert guard_installed() is True
            with pytest.raises(AirGapViolation):
                socket.getaddrinfo("exfil.example", 443)
        finally:
            os.environ.pop("Silos_DNS_ALLOWLIST", None)


class TestReportsAreHonestAboutCoverage:
    """A report that overstates its coverage is the bug, not the gap."""

    def test_status_note_names_every_patched_entry_point(self, guarded):
        note = air_gap.status()["note"]
        for name in ("create_connection", "socket.connect", "connect_ex", "getaddrinfo"):
            assert name in note, note

    def test_reports_name_the_entry_points_this_guard_does_not_cover(self, guarded):
        note = air_gap.status()["note"]
        detail = probe().detail
        for unguarded in air_gap.UNGUARDED_ENTRY_POINTS:
            assert unguarded in note, f"{unguarded} is missing from status(): {note}"
            assert unguarded in detail, f"{unguarded} is missing from probe(): {detail}"

    def test_probe_says_connect_ex_is_structural_not_behavioural(self, guarded):
        """``connect_ex`` returns an errno, so the probe cannot classify it.

        Reporting it as covered-behaviourally would be the exact kind of
        claim this control exists to avoid, so the probe names it instead.
        """
        detail = probe().detail
        assert "connect_ex" in detail
        assert "not exercised by" in detail


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))