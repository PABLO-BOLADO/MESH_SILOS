"""Re-running into a directory that already holds a log must not lie.

``audit.jsonl`` is a chain of custody: ``signed_audit_log.py`` is
append-only and every entry is signed and chained, so a second
``mesh_silos verify`` into the same ``--out`` *adds* to the file rather than
replacing it. Measured before this file existed::

    run 1 -> 28 entries, compliance report says entries=28
    run 2 -> 56 entries, compliance report says entries=56
    run 3 -> 84 entries, compliance report says entries=84

Each of those runs promoted 28 pairs. The log was right; the report was
not, because ``SignedAuditLog.verify()`` counts the whole chain and
``readiness`` published that count bare, so a document titled after one
run carried a number that does not describe it.

Appending is kept -- truncating the log would delete signed decisions
from the chain of custody, which is the one thing this artefact may not
do. What is pinned here is that (a) the chain survives the rerun,
(b) tampering is still caught afterwards, (c) the first run's entries
are untouched and still attributable to it, and (d) the report says
which of those two numbers it is publishing.

One limit stated rather than hidden: a hash chain cannot detect a
truncation at a clean entry boundary, because the entries that remain
still form a valid chain. What is pinned below is that an *interior*
removal and a mid-entry cut are caught -- including across the run
boundary, which is the part a rerun could plausibly have weakened.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from mesh_silos.compliance import signed_audit_log as _sal
from mesh_silos.compliance.readiness import assess
from mesh_silos.compliance.signed_audit_log import SignedAuditLog, _iter_entries
from mesh_silos.outputs.real_artefacts import write_compliance_readiness_html

REPO_ROOT = Path(__file__).resolve().parents[2]

_N = 3  # entries per simulated run, kept small enough to read

#: Substring of the scope string readiness publishes beside the total.
_SCOPE_MARK = "cumulative across runs"


def _blocks(path: Path) -> list[tuple[str, str]]:
    return list(_iter_entries(Path(path).read_text(encoding="utf-8")))


def _records(path: Path) -> list[dict]:
    return [json.loads(json_part) for json_part, _sig in _blocks(path)]


def _chain_head(path: Path) -> str:
    """The chain hash after the last entry, using ``verify``'s recipe."""
    blocks = _blocks(path)
    if not blocks:
        return "0" * 64
    json_part, sig_hex = blocks[-1]
    return sha256((json_part + "\n" + sig_hex).encode("utf-8")).hexdigest()


def _prefix_text(path: Path, n: int) -> str:
    """The exact bytes of the first ``n`` entries, as a whole log file."""
    return "\n\n".join(
        f"{j}\n{s}" for j, s in _blocks(path)[:n]
    ) + "\n\n"


def _run_a(path: Path, tag: str) -> None:
    """One run's worth of appends -- ``_write_signed_audit``'s shape."""
    log = SignedAuditLog(path)
    for i in range(_N):
        log.append("promotion", {
            "left": f"a.t.c{i}",
            "right": f"b.t.d{i}",
            "promotion": "MATCH",
            "run": tag,
        })


def _run_verify(out: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "mesh_silos", "verify", "--out", str(out)],
        cwd=REPO_ROOT, env=dict(os.environ), capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(f"mesh_silos verify failed:\n{proc.stdout}\n{proc.stderr}")


def _evidence(html: str, control: str) -> str:
    match = re.search(
        rf"<code>{re.escape(control)}</code></td><td class=\"status\">[^<]*</td>"
        r"<td class=\"evidence\">([^<]*)</td>", html)
    if match is None:
        raise AssertionError(f"{control} row missing from the report")
    return match.group(1)


# ---------------------------------------------------------------------------
# 1. The log accumulates, and the chain that accumulates still verifies.
# ---------------------------------------------------------------------------


class TestRerunKeepsTheChainOfCustody(unittest.TestCase):

    def test_the_second_run_appends_rather_than_replacing(self) -> None:
        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            _run_a(path, "run-1")
            first = path.read_bytes()
            _run_a(path, "run-2")

            self.assertEqual(len(_blocks(path)), 2 * _N)
            self.assertTrue(
                path.read_bytes().startswith(first),
                "run 1's bytes are not a literal prefix of the file: the "
                "second run rewrote the chain instead of extending it",
            )

    def test_the_chain_verifies_across_a_rerun(self) -> None:
        """A chain that accumulates and a chain that truncates are not
        the same object; this one accumulates and must still verify."""
        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            _run_a(path, "run-1")
            self.assertEqual(SignedAuditLog(path).verify(), (True, _N))
            _run_a(path, "run-2")

            ok, n = SignedAuditLog(path).verify()
            self.assertTrue(ok, "the chain broke across the run boundary")
            self.assertEqual(n, 2 * _N)

    def test_verify_counts_entries_not_physical_lines(self) -> None:
        """``verify`` is documented to count entries. A signed entry is
        two physical lines, so reading the count as a line count is how
        a caller ends up reporting the wrong number twice over."""
        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            _run_a(path, "run-1")

            ok, n = SignedAuditLog(path).verify()
            self.assertTrue(ok)
            self.assertEqual(n, _N)
            self.assertGreater(
                len(path.read_text(encoding="utf-8").splitlines()), n,
                "the fixture no longer distinguishes entries from lines",
            )


# ---------------------------------------------------------------------------
# 2. The second run must not corrupt the first.
# ---------------------------------------------------------------------------


class TestTheFirstRunSurvivesTheSecond(unittest.TestCase):

    def test_the_first_run_still_verifies_standalone(self) -> None:
        """Run 1's entries are a valid chain on their own, so they stay
        attributable to run 1 rather than dissolving into run 2."""
        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            _run_a(path, "run-1")
            head = _prefix_text(path, _N)
            _run_a(path, "run-2")

            with TemporaryDirectory() as e:
                alone = Path(e) / "audit.jsonl"
                alone.write_text(head, encoding="utf-8")
                self.assertEqual(
                    SignedAuditLog(alone).verify(), (True, _N),
                    "run 1's own entries no longer verify on their own",
                )

    def test_the_head_written_here_is_the_real_prefix_of_the_file(self) -> None:
        """Guards the test above: if the prefix helper drifted from the
        file format, the standalone check would pass on a fiction."""
        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            _run_a(path, "run-1")
            _run_a(path, "run-2")

            self.assertTrue(path.read_text(encoding="utf-8").startswith(
                _prefix_text(path, _N)))

    def test_the_second_run_continues_the_first_runs_chain(self) -> None:
        """Attribution by continuity: run 2's first entry links to run
        1's head, so the runs cannot be reordered or swapped without
        breaking the chain."""
        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            _run_a(path, "run-1")
            head_after_run_1 = _chain_head(path)
            _run_a(path, "run-2")

            records = _records(path)
            self.assertEqual(records[_N]["prev"], head_after_run_1)

    def test_the_two_runs_are_separable_in_time(self) -> None:
        """Every entry is stamped, so an auditor can split the chain
        into runs without trusting the file order alone."""
        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            _run_a(path, "run-1")
            _run_a(path, "run-2")

            records = _records(path)
            run_1 = [r["ts"] for r in records[:_N]]
            run_2 = [r["ts"] for r in records[_N:]]
            self.assertLess(max(run_1), min(run_2))
            self.assertEqual(
                {r["payload"]["run"] for r in records[:_N]}, {"run-1"})
            self.assertEqual(
                {r["payload"]["run"] for r in records[_N:]}, {"run-2"})

    def test_every_entry_is_stamped_strictly_after_the_one_before(self) -> None:
        """The clock is not fine-grained enough to carry this property.

        Measured on this machine: 20 000 consecutive ``datetime.now()``
        calls produced **6** distinct values, and 2 on a busier run --
        the Windows wall clock ticks every ~2-16 ms, while signing one
        entry takes far less. Two entries routinely landed on the same
        stamp, so ``test_the_two_runs_are_separable_in_time`` failed on
        3.11 and 3.12 and passed on 3.13 and 3.14 within one sweep, and
        the boundary collision reproduced in 203 of 300 runs.

        An auditor who cannot order the chain by time has to trust
        something else to order it, which is what this log exists to
        avoid. So ``append`` clamps the stamp forward by the smallest
        representable step when the clock fails to advance.

        The clock is **frozen** here rather than raced. A first version
        asserted this against the real clock and passed with the clamp
        reverted, six times out of six, because the machine happened to
        be slow enough for the clock to advance between entries. A guard
        that only catches the defect when the machine is fast is a guard
        calibrated to luck.
        """
        frozen = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

        class _FrozenClock(datetime):
            @classmethod
            def now(cls, tz=None):  # noqa: ANN001 - mirrors datetime.now
                return frozen if tz is None else frozen.astimezone(tz)

        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            with mock.patch.object(_sal, "datetime", _FrozenClock):
                # Three log objects, as three processes would be: the
                # clamp has to survive reopening the file too.
                for label in ("run-1", "run-2", "run-3"):
                    log = SignedAuditLog(path)
                    for i in range(_N):
                        log.append("test.event", {"run": label, "i": i})
                stamps = [r["ts"] for r in _records(path)]

        self.assertEqual(len(stamps), 3 * _N)
        # Sanity: the frozen clock really took effect. Without this the
        # test would pass against unclamped code by accident rather than
        # by measurement. Asserted as "nothing moved off the frozen base
        # by more than a hair" rather than "all stamps are equal" --
        # the clamp means they are *meant* to differ.
        base = datetime.fromisoformat(stamps[0])
        drift = max(
            abs((datetime.fromisoformat(s) - base).total_seconds())
            for s in stamps
        )
        self.assertLess(
            drift, 1.0,
            "the frozen clock did not take effect; this test would pass "
            "against unclamped code by accident rather than by measurement",
        )
        for earlier, later in zip(stamps, stamps[1:]):
            self.assertLess(
                earlier, later,
                f"two entries share a timestamp: {earlier!r} then {later!r}",
            )
        # The clamp must be the smallest step, not a fudge factor: an
        # auditor reading these stamps should not see invented time.
        parsed = [datetime.fromisoformat(s) for s in stamps]
        for a, b in zip(parsed, parsed[1:]):
            self.assertEqual(b - a, timedelta(microseconds=1))

    def test_the_clamp_does_not_invent_time_when_the_clock_keeps_up(self) -> None:
        """A monotonic stamp must not drift away from the wall clock.

        The clamp only engages when ``now`` fails to advance. If it fired
        unconditionally the chain would acquire timestamps no clock ever
        produced, which for a custody record is a different kind of lie:
        the file would carry times that never happened. With the clock
        behaving, entries stay on real wall-clock time.
        """
        before = datetime.now(timezone.utc)
        with TemporaryDirectory() as d:
            path = Path(d) / "audit.jsonl"
            _run_a(path, "run-1")
            after = datetime.now(timezone.utc)
            # Read INSIDE the context: the first version of this test
            # stepped out and then read the file, and failed with
            # FileNotFoundError on a temporary directory that had already
            # been deleted -- a failure about cleanup wearing the costume
            # of a failure about timestamps.
            stamps = [datetime.fromisoformat(r["ts"]) for r in _records(path)]

        for stamp in stamps:
            self.assertGreaterEqual(stamp, before - timedelta(seconds=1))
            self.assertLessEqual(stamp, after + timedelta(seconds=1))


# ---------------------------------------------------------------------------
# 3. A change that must not make the log weaker.
# ---------------------------------------------------------------------------


class TestTamperingIsStillDetectedAfterARerun(unittest.TestCase):

    def _two_run_log(self, d: str) -> Path:
        path = Path(d) / "audit.jsonl"
        _run_a(path, "run-1")
        _run_a(path, "run-2")
        return path

    def _tampered_copy(self, src: Path, d: str, mutate) -> Path:
        blocks = _blocks(src)
        mutate(blocks)
        out = Path(d) / "tampered.jsonl"
        out.write_text(
            "\n\n".join(f"{j}\n{s}" for j, s in blocks) + "\n\n",
            encoding="utf-8")
        return out

    def test_the_clean_two_run_log_verifies(self) -> None:
        """The control: without this, every tamper case below would pass
        for the wrong reason (an already-broken fixture)."""
        with TemporaryDirectory() as d:
            ok, n = SignedAuditLog(self._two_run_log(d)).verify()
            self.assertEqual((ok, n), (True, 2 * _N))

    def test_one_flipped_byte_in_the_first_runs_entry_is_caught(self) -> None:
        with TemporaryDirectory() as d:
            path = self._two_run_log(d)

            def flip(blocks: list) -> None:
                json_part, sig_hex = blocks[0]
                blocks[0] = (
                    json_part.replace('"score"', '"score"', 1)
                    .replace("run-1", "run-9", 1), sig_hex)

            ok, _n = SignedAuditLog(
                self._tampered_copy(path, d, flip)).verify()
            self.assertFalse(ok, "a flipped byte in run 1 went undetected")

    def test_one_flipped_byte_in_the_second_runs_entry_is_caught(self) -> None:
        with TemporaryDirectory() as d:
            path = self._two_run_log(d)

            def flip(blocks: list) -> None:
                json_part, sig_hex = blocks[_N]
                blocks[_N] = (json_part.replace("run-2", "run-8", 1), sig_hex)

            ok, _n = SignedAuditLog(
                self._tampered_copy(path, d, flip)).verify()
            self.assertFalse(ok, "a flipped byte in run 2 went undetected")

    def test_removing_an_entry_across_the_run_boundary_is_caught(self) -> None:
        """The rerun case specifically: drop run 1's last entry and run
        2's entries no longer link to anything."""
        with TemporaryDirectory() as d:
            path = self._two_run_log(d)

            def drop(blocks: list) -> None:
                del blocks[_N - 1]

            ok, _n = SignedAuditLog(
                self._tampered_copy(path, d, drop)).verify()
            self.assertFalse(ok, "a deleted entry went undetected")

    def test_a_partial_record_at_the_tail_is_caught(self) -> None:
        """A crash mid-append leaves a JSON line with a signature under
        it. That block cannot be parsed, so the chain must fail rather
        than quietly skip it."""
        with TemporaryDirectory() as d:
            path = self._two_run_log(d)
            blocks = _blocks(path)
            json_part, sig_hex = blocks[-1]
            blocks[-1] = (json_part[: len(json_part) // 2], sig_hex)
            out = Path(d) / "partial.jsonl"
            out.write_text(
                "\n\n".join(f"{j}\n{s}" for j, s in blocks) + "\n\n",
                encoding="utf-8")

            ok, _n = SignedAuditLog(out).verify()
            self.assertFalse(ok, "a half-written record went undetected")

    def test_a_clean_prefix_still_verifies(self) -> None:
        """Documented behaviour, pinned rather than hidden: a prefix of a
        valid chain verifies on its own, so a *clean* truncation is not
        detectable by the chain. ``tools/_verify_audit_chain.py`` asserts
        the same. This is why the report labels the total as the chain's
        length instead of treating it as the run's output."""
        with TemporaryDirectory() as d:
            path = self._two_run_log(d)
            prefix = Path(d) / "prefix.jsonl"
            prefix.write_text(_prefix_text(path, _N + 1), encoding="utf-8")

            self.assertEqual(SignedAuditLog(prefix).verify(), (True, _N + 1))


# ---------------------------------------------------------------------------
# 4. The report has to say which of those numbers it is publishing.
# ---------------------------------------------------------------------------


class TestTheReportSaysWhatItCounts(unittest.TestCase):

    def _html(self, compliance: dict) -> str:
        with TemporaryDirectory() as d:
            out = Path(d) / "out"
            return write_compliance_readiness_html(
                out, compliance=compliance).read_text(encoding="utf-8")

    def test_the_total_is_published_with_its_scope(self) -> None:
        """``readiness`` receives the chain total from ``cli.py`` and
        cannot see the run's own delta, so it must label the number
        rather than let a reader assume it describes this run."""
        html = self._html(assess(
            [], excluded=1, reduced=1,
            audit_entries=56, audit_chain_intact=True,
        ).as_dict())

        for control in ("ens.integrity_chain", "rgpd.lawful_basis_traceable"):
            self.assertIn(
                _SCOPE_MARK, _evidence(html, control),
                f"{control} publishes the chain total without its scope")

    def test_the_runs_own_decision_count_ships_beside_the_total(self) -> None:
        html = self._html(assess(
            [], excluded=1, reduced=1,
            audit_entries=56, audit_chain_intact=True,
        ).as_dict())

        for control in ("ens.integrity_chain", "rgpd.lawful_basis_traceable"):
            self.assertIn("promoted_this_run=", _evidence(html, control))

    def test_the_report_explains_why_the_total_grows(self) -> None:
        data = assess([], audit_entries=56, audit_chain_intact=True).as_dict()
        self.assertIn("audit_entries", data["notes"])
        self.assertIn("56", data["notes"]["audit_entries"])

    def test_the_export_path_is_not_given_a_number_it_cannot_have(self) -> None:
        """``mesh_silos export`` has no signed log: it must report 0 and say
        the count is not measured here, never inherit a total."""
        data = assess([], audit_entries=0, audit_chain_intact=False).as_dict()
        chain = next(c for c in data["controls"]
                     if c["key"] == "ens.integrity_chain")
        self.assertFalse(chain["passed"])
        self.assertEqual(chain["evidence"]["entries"], 0)

    def test_a_total_that_does_not_describe_the_run_is_still_reachable(self) -> None:
        """Pins the limit honestly: this fix labels the number, it does
        not make the delta available. ``cli.py`` passes the chain total
        and is out of scope here, so on a rerun the report carries 56
        next to this run's own count -- which is why both are printed.
        If a future caller makes the delta reachable, this test is the
        place to notice and replace the labelling with the delta."""
        data = assess([], audit_entries=56, audit_chain_intact=True).as_dict()
        chain = next(c for c in data["controls"]
                     if c["key"] == "ens.integrity_chain")
        self.assertEqual(chain["evidence"]["entries"], 56)
        self.assertEqual(chain["evidence"]["promoted_this_run"], 0)


# ---------------------------------------------------------------------------
# 5. End to end: the real command, the real report.
# ---------------------------------------------------------------------------


class TestVerifyRerunEndToEnd(unittest.TestCase):
    """Three real ``mesh_silos verify`` runs into one directory, and two into
    separate ones. Slow enough to be worth skipping on every edit."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = TemporaryDirectory(prefix="mesh_silos-rerun-")
        base = Path(cls._tmp.name)
        cls.same = base / "same"
        cls.same.mkdir()
        cls.reports: list[str] = []
        for _ in range(3):
            _run_verify(cls.same)
            cls.reports.append(
                (cls.same / "compliance_readiness.html").read_text(
                    encoding="utf-8"))
        cls.log = cls.same / "audit.jsonl"
        cls.isolated = []
        for tag in ("x", "y"):
            d = base / tag
            d.mkdir()
            _run_verify(d)
            cls.isolated.append(d)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_the_log_holds_one_chain_across_the_three_runs(self) -> None:
        ok, n = SignedAuditLog(self.log).verify()
        self.assertTrue(ok, "the chain did not survive three runs")
        self.assertEqual(n, 3 * 28)

    def test_every_run_reports_the_true_total_and_its_own_count(self) -> None:
        for i, html in enumerate(self.reports, start=1):
            with self.subTest(run=i):
                self.assertIn(
                    f"entries={i * 28}", _evidence(html, "ens.integrity_chain"),
                    f"run {i} does not report the {i * 28} entries the log "
                    f"actually holds")
                self.assertIn("promoted_this_run=28", html)
                self.assertIn(_SCOPE_MARK, html)

    def test_no_run_claims_to_have_made_more_decisions_than_it_made(self) -> None:
        """The defect, stated as a property: this run promoted 28 pairs on
        every run, so no decision count in the report may rise with the
        chain length."""
        for i, html in enumerate(self.reports, start=1):
            with self.subTest(run=i):
                published = set(re.findall(
                    r"promoted_this_run=(\d+)", html))
                self.assertEqual(published, {"28"})

    def test_the_first_run_entries_are_still_verifiable_and_own(self) -> None:
        with TemporaryDirectory() as e:
            head = Path(e) / "run1.jsonl"
            head.write_text(_prefix_text(self.log, 28), encoding="utf-8")
            ok, n = SignedAuditLog(head).verify()
            self.assertEqual((ok, n), (True, 28))

            records = _records(self.log)
            self.assertEqual(
                records[28]["prev"], _chain_head(head),
                "run 2 does not link to run 1's head")

    def test_two_runs_into_different_dirs_still_agree(self) -> None:
        """Reproducibility must not be made worse by the rerun fix."""
        def decisions(out: Path) -> list[tuple]:
            return [(r["kind"], json.dumps(r["payload"], sort_keys=True))
                    for r in _records(out / "audit.jsonl")]

        a, b = self.isolated
        self.assertEqual(decisions(a), decisions(b))
        self.assertEqual(len(decisions(a)), 28)


class TestPinnedAnchorsDidNotMove(unittest.TestCase):
    """``generators.py`` cites ``signed_audit_log.py`` for ``append`` and
    for the key env var, and ``tests/unit/test_compliance_claims.py``
    asserts both against a generated symbol table.

    This test used to assert hard-coded line indices -- ``lines[60]`` and
    ``lines[99]`` -- and every change to that file broke it, including
    the monotonic-timestamp work in this same release. A guard that
    fires on unrelated edits trains people to ignore it. The principle
    the project already applies to the DPIA citations applies here:
    resolve the symbol, assert the line that holds it still holds it.
    """

    def test_the_cited_lines_still_hold_the_symbols_they_claim(self) -> None:
        lines = (REPO_ROOT / "mesh_silos" / "compliance" / "signed_audit_log.py"
                 ).read_text(encoding="utf-8").splitlines()

        def line_of(symbol: str) -> int:
            """1-based line of the definition, not the first mention.

            Stripped before matching: the first version of this helper
            tested ``line.startswith("def ")``, which is true for a
            module-level function and false for every method in the
            class -- so it found nothing and failed on a symbol that was
            sitting right there at line 128.
            """
            for i, raw in enumerate(lines, start=1):
                line = raw.strip()
                if line.startswith("def ") and symbol in line:
                    return i
                if symbol in line and "environ.get" in line:
                    return i
            self.fail(f"{symbol} is no longer in signed_audit_log.py")

        self.assertIn(
            "MESH_AUDIT_PRIVATE_KEY_PEM", lines[line_of("MESH_AUDIT_PRIVATE_KEY_PEM") - 1])
        self.assertIn(
            "def append", lines[line_of("append") - 1])

    def test_generators_cites_lines_that_exist(self) -> None:
        """The DPIA's ``file:line`` for the audit log must not dangle."""
        import re

        gen = (REPO_ROOT / "mesh_silos" / "compliance" / "generators.py"
               ).read_text(encoding="utf-8")
        target = (REPO_ROOT / "mesh_silos" / "compliance" / "signed_audit_log.py"
                  ).read_text(encoding="utf-8").splitlines()
        for m in re.finditer(r"signed_audit_log\.py:(\d+)", gen):
            n = int(m.group(1))
            self.assertTrue(
                1 <= n <= len(target),
                f"generators.py cites signed_audit_log.py:{n}, which has "
                f"{len(target)} lines",
            )
            self.assertTrue(
                target[n - 1].strip(),
                f"generators.py cites signed_audit_log.py:{n}, which is blank",
            )


if __name__ == "__main__":
    unittest.main()