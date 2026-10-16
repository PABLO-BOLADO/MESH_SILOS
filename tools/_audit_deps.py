"""Dependency-vulnerability gate.

The one standard gate this project did not have. Every other check here is
built in-house and tailored; this one is deliberately **not** — it runs
``pip-audit`` against the installed environment and against the project's own
declared requirements, and it fails on anything not in the allowlist below.

Two design choices worth stating, because they are what make this usable rather
than ignored:

* **A finding fails the gate; an *allowlisted* finding does not, but it must
  carry a reason and a review date.** An allowlist with no expiry becomes a
  permanent exemption nobody revisits, which is how a dependency gate turns into
  a rubber stamp. ``--max-age-days`` (default 180) fails the gate when an entry
  has not been reviewed in that long, so the exemption expires *by itself*.
* **"I could not reach the advisory database" is a failure, not a pass.** Offline
  is a legitimate state for this product — it is an air-gapped tool — but a gate
  that silently passes when it cannot check is worse than no gate, because it
  reports safety it did not verify. The message says which of the two happened.

Known, accepted findings live in ``DEPENDENCY_ALLOWLIST`` with their reasoning.
Nothing here is hidden: ``--verbose`` prints every finding, allowed or not.

Exit codes: 0 pass · 1 fail · **3 cannot check** (no advisory database reachable).

``3`` is an exit code of its own rather than a failure, and that is a decision
taken after this tool failed inside ``tools/ci.py all`` while passing on its own —
because the advisory service was unreachable for one attempt. A gate that makes
``make verify`` unusable offline is the wrong gate for a product whose whole
premise is air-gapped operation. So "I could not check" is reported as **SKIP**,
loudly, in a way ``tools/ci.py`` distinguishes from PASS — and it is never
reported as safety. Pass ``--require-network`` to turn it back into a failure for
a release run, where the distinction matters more than the convenience.

Run:  python tools/_audit_deps.py [--verbose] [--max-age-days 180]
                                     [--require-network]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


@dataclass(frozen=True)
class Accepted:
    """One vulnerability this project has looked at and decided to live with."""

    #: ``pip-audit``'s advisory id, e.g. ``PYSEC-2026-2447``.
    advisory: str
    package: str
    #: Why it is acceptable *here*. Must be specific: which code path, which
    #: extra, whether the vulnerable function is reachable at all.
    reason: str
    #: ISO date of the last human review. The gate fails when this is older than
    #: ``--max-age-days``.
    reviewed: str
    #: What would remove the exemption, so the next reviewer has a next step.
    exit_condition: str


#: Reviewed exceptions. Each one is a claim that the advisory does not affect
#: this product; the gate exists to force that claim to be re-made periodically.
DEPENDENCY_ALLOWLIST: tuple[Accepted, ...] = (
    Accepted(
        advisory="PYSEC-2026-2447",
        package="diskcache",
        reason=(
            "Transitive dependency of `llama-cpp-python` (the optional [llm] extra), "
            "which uses it for its own on-disk cache. The advisory (CVE-2025-69872) "
            "is that diskcache pickles by default, so **write access to its cache "
            "directory means arbitrary code execution** in the process that "
            "loads it. It cannot reach this product: `diskcache` appears nowhere "
            "in `mesh_silos/` or `tools/` (checked by name, not assumed), the only "
            "loader is the optional GGUF engine, and the default run is rules-only. "
            "The product's own cache is `mesh_silos/profilers/cache.py` — a SQLite "
            "database with JSON payloads, AES-256-GCM encrypted, no pickle anywhere. "
            "Residual risk if [llm] is installed: the attacker would need write "
            "access to the engine's cache directory, i.e. already-local access."
        ),
        reviewed="2026-10-16",
        exit_condition=(
            "Upstream releases a fixed diskcache, or llama-cpp-python drops the "
            "dependency; either one removes this line. Re-check the advisory: it "
            "listed no fix version when this was written."
        ),
    ),
)

#: Packets that cannot be audited because they are not on PyPI. The project
#: itself is one; a private fork would be another. Listing them keeps the
#: "every skip is deliberate" rule true.
EXPECTED_SKIPS: tuple[tuple[str, str], ...] = (
    ("mesh-silos", "this project; it is being audited, not installed from PyPI"),
)

#: Names this project used to be distributed under. Finding one **installed** is a
#: defect, not an exemption: it means stale metadata from a rename is still on the
#: host, and the tooling that reads installed distributions will keep seeing a
#: package that no longer exists. `silos-mesh` (pre-v0.8.62) was found exactly
#: this way — as an unexplained skip that the first version of this gate silently
#: tolerated. A retired name is reported with its own message and never added to
#: :data:`EXPECTED_SKIPS`.
RETIRED_DISTRIBUTION_NAMES: tuple[tuple[str, str], ...] = (
    ("silos-mesh", "renamed to `mesh-silos` in v0.8.62"),
    ("silos", "renamed to `mesh-silos` in v0.8.62"),
)

#: Exit code for "the advisory database was unreachable, so nothing was checked".
#: Deliberately not zero: `tools/ci.py` reports it as SKIP rather than PASS.
SKIP_EXIT = 3


def parse_audit_json(payload: object) -> tuple[list[dict], list[dict]]:
    """``(findings, skips)`` from pip-audit's JSON payload.

    Extracted from the subprocess call so it can be tested without network.

    ``skip_reason`` is a **string** in pip-audit's JSON, not a list. The first
    version of this code iterated it, so the gate counted 74 "skipped packages"
    that were really 74 characters of one sentence and saw only one package.
    It still printed PASS, which is exactly how a gate that is blind looks
    identical to one that is not — hence the regression test next to it.
    """
    if isinstance(payload, dict):
        dependencies = payload.get("dependencies", [])
    elif isinstance(payload, list):
        dependencies = payload
    else:  # pragma: no cover - defensive
        dependencies = []

    findings: list[dict] = []
    skips: list[dict] = []
    for dep in dependencies:
        if not isinstance(dep, dict):  # pragma: no cover - defensive
            continue
        name = dep.get("name", "?")
        for vuln in dep.get("vulns") or []:
            if isinstance(vuln, dict):
                findings.append({"package": name, "version": dep.get("version", "?"), **vuln})
        reason = dep.get("skip_reason")
        if isinstance(reason, str) and reason:
            skips.append({"package": name, "reason": reason})
        elif isinstance(reason, list):
            skips.extend({"package": name, "reason": str(r)} for r in reason)
    return findings, skips


def _run_pip_audit() -> tuple[list[dict], list[dict], str | None]:
    """Return ``(findings, skips, error)``.

    ``error`` is set — and is a failure — when pip-audit itself could not do its
    job, which is a different answer from "no findings".
    """
    if shutil.which(sys.executable) is None:  # pragma: no cover - defensive
        return [], [], f"{sys.executable} is not executable"
    try:
        proc = subprocess.run(
            [
                sys.executable, "-m", "pip_audit",
                "--progress-spinner", "off",
                "--format", "json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(REPO),
            timeout=900,
        )
    except FileNotFoundError:
        return [], [], (
            "pip-audit is not installed. Install it with:\n"
            "    uv pip install --python .venv/Scripts/python pip-audit\n"
            "(or `uv pip install -e \".[security]\"`, which declares it)"
        )
    except subprocess.TimeoutExpired:
        return [], [], "pip-audit timed out after 900 s; the advisory service may be unreachable"

    # Exit code 1 with parsable JSON means "findings", not "broken".
    stdout = proc.stdout.strip()
    if not stdout:
        return [], [], (
            f"pip-audit produced no output (exit {proc.returncode}).\n"
            f"stderr: {proc.stderr.strip()[:500]}"
        )
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        return [], [], (
            "could not parse pip-audit's JSON — this usually means it could not "
            f"reach the advisory database. Not treated as a pass.\n"
            f"stderr: {proc.stderr.strip()[:500]}"
        )

    return (*parse_audit_json(payload), None)


def _age_days(date_text: str) -> int | None:
    try:
        reviewed = dt.date.fromisoformat(date_text)
    except ValueError:
        return None
    return (dt.date.today() - reviewed).days


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verbose", action="store_true", help="Print every finding, allowed or not.")
    parser.add_argument(
        "--max-age-days",
        type=int,
        default=180,
        help="Fail when an allowlist entry has not been reviewed in this long.",
    )
    parser.add_argument(
        "--require-network",
        action="store_true",
        help=(
            "Treat 'could not reach the advisory database' as a failure (exit 1) "
            "instead of a skip (exit 3). Use this in a release run."
        ),
    )
    args = parser.parse_args(argv)

    findings, skips, error = _run_pip_audit()
    if error:
        if args.require_network:
            print(f"[deps] FAIL: {error}")
            return 1
        print(f"[deps] SKIP: {error}")
        print(
            "[deps] SKIP is not a pass. The dependency tree was NOT checked against "
            "advisories. Re-run with network, or with --require-network to fail here."
        )
        return SKIP_EXIT

    allowed = {(a.advisory, a.package.lower()) for a in DEPENDENCY_ALLOWLIST}
    problems: list[str] = []

    # Review dates expire by themselves. An unparseable date is a failure, not a
    # fresh one: ``(None or 0) > 180`` is False, so a typo would have disabled
    # this entire rule while the gate still reported PASS.
    for entry in DEPENDENCY_ALLOWLIST:
        age = _age_days(entry.reviewed)
        if age is None:
            problems.append(
                f"allowlist entry {entry.advisory} ({entry.package}) has an "
                f"unreadable review date {entry.reviewed!r}. The expiry cannot be "
                f"enforced, and an exemption that cannot expire is permanent."
            )
        elif age > args.max_age_days:
            problems.append(
                f"allowlist entry {entry.advisory} ({entry.package}) was last reviewed "
                f"{entry.reviewed}, more than {args.max_age_days} days ago. Re-review it: "
                f"exit condition was — {entry.exit_condition}"
            )

    unused = [
        a for a in DEPENDENCY_ALLOWLIST
        if (a.advisory, a.package.lower()) not in {(f["id"], f["package"].lower()) for f in findings}
    ]
    for entry in unused:
        problems.append(
            f"allowlist entry {entry.advisory} ({entry.package}) no longer appears in "
            f"the audit. Delete the exemption: a stale allowance reads as a live one."
        )

    for finding in findings:
        key = (finding.get("id"), finding["package"].lower())
        if key in allowed:
            if args.verbose:
                print(f"[deps] allowed: {finding['package']} {finding['version']} {finding['id']}")
            continue
        fix = ", ".join(finding.get("fix_versions") or []) or "no fix published"
        problems.append(
            f"{finding['package']} {finding['version']} is affected by {finding['id']} "
            f"(fix: {fix}). Upgrade it, or add a reviewed entry to "
            f"DEPENDENCY_ALLOWLIST in this file with the reason it cannot reach us."
        )

    known_skips = {name.lower() for name, _why in EXPECTED_SKIPS}
    retired = {name.lower(): why for name, why in RETIRED_DISTRIBUTION_NAMES}
    for skip in skips:
        package = skip["package"].lower()
        if package in retired:
            problems.append(
                f"{skip['package']} is installed and it is a **retired** distribution "
                f"name ({retired[package]}). Remove the stale metadata — it makes every "
                f"tool that lists installed packages report a product that no longer "
                f"exists. On an editable install: delete the `*_mesh.egg-info` or "
                f"`silos*.egg-info` directory and reinstall."
            )
        elif package not in known_skips:
            problems.append(
                f"{skip['package']} was skipped by pip-audit ({skip['reason']}) and is not "
                f"in EXPECTED_SKIPS. An unexplained skip hides a vulnerability behind it."
            )

    print(
        f"[deps] audited with pip-audit: {len(findings)} known finding(s) in "
        f"{len({f['package'] for f in findings})} package(s), "
        f"{len(DEPENDENCY_ALLOWLIST)} accepted with a reason, "
        f"{len(skips)} skipped."
    )
    if problems:
        print("\n[deps] FAIL:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("[deps] PASS: every finding is either absent or explicitly accepted with a reason.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
