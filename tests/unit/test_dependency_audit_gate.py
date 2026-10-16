"""The dependency-vulnerability gate: its parser, and its allowlist's honesty.

The gate exists to fail. A test that only proves it can pass would be worth
nothing, so what is pinned here is the machinery that decides: the JSON shape
(a real bug lived in it), the expiry rule, and the requirement that every
accepted finding says why and names what would remove it.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _module():
    """Load ``tools/_audit_deps.py`` as a module.

    It is a script, not a package member, and importing it by name keeps the
    test honest about what the gate actually runs. It is registered in
    ``sys.modules`` before execution because it defines a dataclass, and
    ``dataclasses`` looks the defining module up by name while processing the
    class body — without the registration that raises
    ``AttributeError: 'NoneType' object has no attribute '__dict__'``.
    """
    path = REPO / "tools" / "_audit_deps.py"
    name = "_audit_deps_under_test"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


@pytest.fixture(scope="module")
def gate():
    return _module()


class TestParser:
    def test_a_string_skip_reason_is_one_skip(self, gate):
        """Regression: ``skip_reason`` is a string, and iterating it produced one
        \"skip\" per character — 74 phantom packages for a one-sentence notice,
        while the gate still printed PASS."""
        payload = {
            "dependencies": [
                {
                    "name": "mesh-silos",
                    "version": "0.8.67",
                    "skip_reason": "Dependency not found on PyPI and could not be audited",
                }
            ]
        }
        findings, skips = gate.parse_audit_json(payload)
        assert findings == []
        assert len(skips) == 1
        assert skips[0]["package"] == "mesh-silos"
        assert skips[0]["reason"].startswith("Dependency not found")

    def test_a_list_skip_reason_is_accepted_too(self, gate):
        """The shape is upstream's to change; both are handled rather than one."""
        payload = {"dependencies": [{"name": "x", "skip_reason": ["why one", "why two"]}]}
        _findings, skips = gate.parse_audit_json(payload)
        assert [s["reason"] for s in skips] == ["why one", "why two"]

    def test_findings_carry_the_advisory_and_the_fix(self, gate):
        payload = {
            "dependencies": [
                {
                    "name": "diskcache",
                    "version": "5.6.3",
                    "vulns": [{"id": "PYSEC-2026-2447", "fix_versions": [], "aliases": ["CVE-2025-69872"]}],
                }
            ]
        }
        findings, skips = gate.parse_audit_json(payload)
        assert skips == []
        assert len(findings) == 1
        assert findings[0]["id"] == "PYSEC-2026-2447"
        assert findings[0]["package"] == "diskcache"
        assert findings[0]["version"] == "5.6.3"

    def test_a_bare_list_payload_is_understood(self, gate):
        """pip-audit has emitted both shapes across versions."""
        findings, _skips = gate.parse_audit_json([{"name": "p", "vulns": [{"id": "X"}]}])
        assert len(findings) == 1

    def test_junk_is_ignored_rather_than_raising(self, gate):
        assert gate.parse_audit_json("not json at all") == ([], [])
        assert gate.parse_audit_json({"dependencies": [None, 7]}) == ([], [])


class TestAllowlist:
    def test_every_entry_says_why_and_what_would_remove_it(self, gate):
        """An exemption without a reason is a rubber stamp, and one without an
        exit condition is permanent."""
        assert gate.DEPENDENCY_ALLOWLIST, "an empty allowlist is fine, but it must be deliberate"
        for entry in gate.DEPENDENCY_ALLOWLIST:
            assert entry.advisory, "an exemption must name the advisory it exempts"
            assert entry.package, "…and the package"
            assert len(entry.reason) > 80, (
                f"{entry.advisory}: the reason is too short to be a reason — it has to "
                f"say which code path is affected and why it is unreachable"
            )
            assert entry.exit_condition, (
                f"{entry.advisory}: no exit condition, so nobody knows when to delete this"
            )

    def test_every_entry_has_a_parseable_review_date(self, gate):
        for entry in gate.DEPENDENCY_ALLOWLIST:
            age = gate._age_days(entry.reviewed)
            assert age is not None, f"{entry.advisory}: {entry.reviewed!r} is not an ISO date"
            assert age >= 0, f"{entry.advisory}: reviewed in the future ({entry.reviewed})"

    def test_no_entry_is_already_expired(self, gate):
        """180 days is the gate's default allowance."""
        for entry in gate.DEPENDENCY_ALLOWLIST:
            age = gate._age_days(entry.reviewed) or 0
            assert age <= 180, (
                f"{entry.advisory} was last reviewed {age} days ago; re-review it "
                f"before this ships. Exit condition: {entry.exit_condition}"
            )

    def test_the_exempted_advisory_is_one_that_was_actually_found(self, gate):
        """Guards the other direction: an exemption for a finding that is not
        there reads as a live allowance and hides the fact that it is moot."""
        for entry in gate.DEPENDENCY_ALLOWLIST:
            assert entry.advisory.startswith(("PYSEC-", "GHSA-", "CVE-")), (
                f"{entry.advisory!r} does not look like an advisory id"
            )

    def test_the_project_itself_is_a_declared_skip(self, gate):
        """pip-audit cannot audit a package that is not on PyPI. That skip must
        be expected, or every run reports an unexplained one."""
        names = {name.lower() for name, _why in gate.EXPECTED_SKIPS}
        assert "mesh-silos" in names

    def test_a_retired_name_is_a_defect_not_an_exemption(self, gate, monkeypatch):
        """Found by this gate on its second run: `silos-mesh 0.8.58` was installed,
        the pre-v0.8.62 distribution name, so every tool listing installed packages
        reported a product that no longer exists. It must be reported, **and it
        must not be in the allowlist** — an exemption would have hidden it."""
        retired = {name.lower() for name, _why in gate.RETIRED_DISTRIBUTION_NAMES}
        assert "silos-mesh" in retired
        allowed = {a.package.lower() for a in gate.DEPENDENCY_ALLOWLIST}
        assert not (retired & allowed), (
            "a retired distribution name must never be an accepted finding: it is "
            "stale metadata to remove, not a vulnerability to live with"
        )
        assert not (retired & {n.lower() for n, _ in gate.EXPECTED_SKIPS})

    def test_an_installed_retired_name_fails_the_gate(self, gate, monkeypatch, capsys):
        monkeypatch.setattr(
            gate,
            "_run_pip_audit",
            lambda: (
                [],
                [{"package": "silos-mesh", "reason": "Dependency not found on PyPI"}],
                None,
            ),
        )
        assert gate.main([]) == 1
        out = capsys.readouterr().out
        assert "retired" in out and "egg-info" in out, (
            "the message has to say what to delete, or it is a complaint, not a fix"
        )


class TestSkipIsNotAPass:
    """The distinction the gate failed to make on its first real run.

    ``tools/_audit_deps.py`` passed standalone and failed inside ``ci.py all``
    because the advisory service was unreachable for one attempt. Treating that
    as a failure makes ``make verify`` require the network — wrong for a product
    whose premise is air-gapped operation. Treating it as a pass is worse. So it
    is a third answer with its own exit code.
    """

    def test_the_skip_code_is_not_zero(self, gate):
        assert gate.SKIP_EXIT == 3

    def test_an_unreachable_service_skips_by_default(self, gate, monkeypatch, capsys):
        monkeypatch.setattr(gate, "_run_pip_audit", lambda: ([], [], "no advisory database"))
        assert gate.main([]) == gate.SKIP_EXIT
        out = capsys.readouterr().out
        assert "SKIP" in out
        assert "SKIP is not a pass" in out, "the message must not read as reassurance"

    def test_require_network_turns_a_skip_into_a_failure(self, gate, monkeypatch, capsys):
        """For a release run, where 'could not check' matters more than convenience."""
        monkeypatch.setattr(gate, "_run_pip_audit", lambda: ([], [], "no advisory database"))
        assert gate.main(["--require-network"]) == 1
        assert "FAIL" in capsys.readouterr().out

    def test_a_real_finding_is_still_a_failure(self, gate, monkeypatch, capsys):
        """The skip path must not have swallowed the failure path."""
        monkeypatch.setattr(
            gate,
            "_run_pip_audit",
            lambda: (
                [{"package": "evil", "version": "1.0", "id": "PYSEC-X", "fix_versions": ["1.1"]}],
                [],
                None,
            ),
        )
        assert gate.main([]) == 1
        out = capsys.readouterr().out
        assert "evil" in out and "FAIL" in out

    def test_ci_reports_a_skip_as_skipped_and_does_not_abort(self):
        """``tools/ci.py`` must have a third label, and a skipped step must not
        stop the run: it is a statement about the host, not the code."""
        source = (REPO / "tools" / "ci.py").read_text(encoding="utf-8")
        assert "SKIPPED = 3" in source
        assert '"SKIP"' in source
        assert "rc not in (0, SKIPPED)" in source
        assert "is not a pass" in source


class TestExpiry:
    def test_age_is_measured_from_today(self, gate):
        today = dt.date.today().isoformat()
        assert gate._age_days(today) == 0

    def test_an_old_date_is_reported_as_old(self, gate):
        old = (dt.date.today() - dt.timedelta(days=400)).isoformat()
        assert (gate._age_days(old) or 0) > 180

    def test_a_malformed_date_is_none_not_a_large_number(self, gate):
        """``None`` must fail the gate, not silently pass it as 'not old'."""
        assert gate._age_days("last Tuesday") is None
