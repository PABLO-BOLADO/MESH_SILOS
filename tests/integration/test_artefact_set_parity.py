"""`export` and `verify` must write the same artefact set.

This is the test whose absence let a false claim live from v0.7.1 to v0.8.66.

`cmd_export`'s docstring said: "*Running `export` then `inspect` gave you a
different artefact set than `verify`, which made the README's table a lie and
left an operator with no golden records and no compliance bundle. Both paths now
render the same set from the same source.*" The first half was true and the
second was not: `export` wrote ten artefacts and `verify` sixteen, and the
six-file gap was the compliance bundle — DPIA, DPA, EU AI Act Annex IV, ENS
readiness — plus the checksum manifest.

That gap mattered more than a missing file usually does, because `verify` is the
one command that ignores the operator's silos: it builds the bundled synthetic
bank and weaves that. So the only way to obtain a DPIA was to run it against a
fixture, and **no command produced one about the data the operator registered**.
For a GDPR product whose headline output is a DPIA, that is the difference
between a demo and the thing.

The two commands are run for real, as subprocesses, because the defect was in
what the commands *did* — a unit test over the shared helpers would have passed
throughout.

Depends on the bundled fixture and `pyarrow`; both are core requirements.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mesh_silos.outputs.artefact_set import (
    COMPLIANCE_DIRNAME,
    MANIFEST_NAME,
    NOT_HASHED,
    NOT_IN_MANIFEST,
    PRODUCED_BY_EVERY_PATH,
    VERIFY_ONLY,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The compliance bundle's own files. Asserted separately from the directory
#: entry, because `compliance/` existing with the documents missing would pass a
#: directory check while shipping nothing an auditor can read.
_COMPLIANCE_FILES = ("DPIA.md", "DPA.md", "annex_iv.md", "annex_iv.json", "ens_readiness.md")


def _run(args: list[str]) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        [sys.executable, "-m", "mesh_silos", *args],
        cwd=REPO_ROOT, env=dict(os.environ), capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"`mesh_silos {' '.join(args)}` exited {proc.returncode}\n"
            f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
        )
    return proc


def _names(directory: Path) -> set[str]:
    """Top-level entries, with directories marked by a trailing slash."""
    out: set[str] = set()
    for entry in directory.iterdir():
        out.add(f"{entry.name}/" if entry.is_dir() else entry.name)
    return out


class TestExportAndVerifyAgree(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.verify_out = root / "verify"
        cls.export_out = root / "export"

        # The controller and project name are passed so the run also proves the
        # flags reach the documents; see test_artefact_set.py for the marker
        # behaviour when they are not.
        _run([
            "verify", "--out-dir", str(cls.verify_out),
            "--controller", "ACME Bank SA", "--project-name", "Parity Run",
        ])
        _run([
            "export",
            "--from", str(cls.verify_out / "weave.json"),
            "--out-dir", str(cls.export_out),
            "--controller", "ACME Bank SA", "--project-name", "Parity Run",
        ])
        cls.verify_names = _names(cls.verify_out)
        cls.export_names = _names(cls.export_out)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_every_shared_artefact_exists_in_both(self):
        missing_verify = [n for n in PRODUCED_BY_EVERY_PATH if n not in self.verify_names]
        missing_export = [n for n in PRODUCED_BY_EVERY_PATH if n not in self.export_names]
        self.assertEqual(
            missing_verify, [],
            f"`verify` is missing shared artefacts {missing_verify}",
        )
        self.assertEqual(
            missing_export, [],
            f"`export` is missing shared artefacts {missing_export}. If the missing "
            f"one is `{MANIFEST_NAME}` or `{COMPLIANCE_DIRNAME}/`, the documented "
            f"normal workflow on real data has lost the compliance documents again.",
        )

    def test_export_is_not_missing_the_compliance_documents(self):
        # Named explicitly rather than left to the directory check above: this
        # is the defect, and a future edit that writes an empty `compliance/`
        # must not pass as a fix.
        for name in _COMPLIANCE_FILES:
            self.assertTrue(
                (self.export_out / COMPLIANCE_DIRNAME / name).is_file(),
                f"`export` did not write compliance/{name}",
            )

    def test_verify_is_a_superset_of_export(self):
        extra = self.export_names - self.verify_names
        self.assertEqual(extra, set(), f"`export` wrote artefacts `verify` did not: {extra}")

    def test_the_difference_is_exactly_what_is_documented(self):
        """The exclusion list must equal the truth, not approximate it.

        A hand-maintained exception list that drifts is how a real gap gets
        waved through as "documented", so the documented set and the observed
        set are compared as sets.
        """
        documented = {name for name, _reason in VERIFY_ONLY}
        observed = self.verify_names - self.export_names
        self.assertEqual(
            observed, documented,
            f"undocumented: {observed - documented}; "
            f"documented but not observed: {documented - observed}",
        )

    def test_the_exclusion_list_is_not_empty(self):
        """The documented set must stay non-empty.

        If `VERIFY_ONLY` ever became empty,
        `test_the_difference_is_exactly_what_is_documented` would still pass
        while the two commands had converged — which would mean `verify` had
        stopped writing the signed audit, not that the paths had unified.
        Asserted so the meaning of that equality cannot invert silently.
        """
        self.assertTrue(VERIFY_ONLY)

    def test_neither_manifest_hashes_a_timestamped_artefact(self):
        """The manifest must exclude what cannot reproduce.

        `cmd_export` hashed the compliance bundle in the first draft of this
        change, which made the manifest differ on every run — self-defeating,
        since proving the set is unchanged is the manifest's entire job. The
        rule now lives in the product code (`NOT_HASHED` / `NOT_IN_MANIFEST`)
        rather than only in `tests/unit/test_reproducibility.py`, which is where
        it was when a writer could not see it.
        """
        for label, out in (("verify", self.verify_out), ("export", self.export_out)):
            entries = [
                line.partition("  ")[2].strip()
                for line in (out / MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            for entry in entries:
                for forbidden in NOT_IN_MANIFEST:
                    self.assertFalse(
                        entry == forbidden or entry.startswith(forbidden),
                        f"the {label} manifest hashes {entry!r}, which embeds a "
                        f"generation timestamp: the manifest would differ on "
                        f"every run and certify nothing",
                    )

    def test_the_manifest_covers_every_reproducible_artefact_it_wrote(self):
        # The mirror of the assertion above: excluding the timestamped ones must
        # not become a reason to exclude the rest.
        for label, out in (("verify", self.verify_out), ("export", self.export_out)):
            entries = {
                line.partition("  ")[2].strip()
                for line in (out / MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
                if line.strip()
            }
            for name in PRODUCED_BY_EVERY_PATH:
                if name in {n for n, _ in NOT_HASHED} or name == MANIFEST_NAME:
                    continue
                if name.endswith("/"):
                    continue  # directory entries are optional per run
                if (out / name).exists():
                    self.assertIn(
                        name, entries,
                        f"the {label} manifest omits {name}, which it wrote and "
                        f"which is byte-reproducible",
                    )

    def test_the_compliance_documents_carry_the_supplied_identity(self):
        for label, out in (("verify", self.verify_out), ("export", self.export_out)):
            dpia = (out / COMPLIANCE_DIRNAME / "DPIA.md").read_text(encoding="utf-8")
            dpa = (out / COMPLIANCE_DIRNAME / "DPA.md").read_text(encoding="utf-8")
            self.assertIn("**Project**: Parity Run", dpia, f"{label} DPIA")
            self.assertIn("**Controller**: ACME Bank SA", dpa, f"{label} DPA")
            self.assertNotIn("__TODO__", dpia, f"{label} DPIA still shows a placeholder")
            self.assertNotIn("__TODO__", dpa, f"{label} DPA still shows a placeholder")

    def test_the_exported_dpia_counts_the_withheld_pairs(self):
        """The structural zero, checked on a real run.

        Both commands passed `promoted` to the generators, from which EXCLUDED
        and REDUCED are excluded by definition, so the DPIA's own control
        register reported "0 pair(s) excluded this run" no matter what happened.
        The synthetic bank has no payroll or Art. 9 columns, so the count is
        legitimately 0 here — what this asserts is that the *total* is the whole
        graph rather than the promoted subset, which is the observable
        difference on a fixture with no exclusions.
        """
        dpia = (self.export_out / COMPLIANCE_DIRNAME / "DPIA.md").read_text(encoding="utf-8")
        line = next(l for l in dpia.splitlines() if "Pairs assessed" in l)
        total = int(line.split("**Pairs assessed**:")[1].split("(")[0].strip())
        promoted = len([
            l for l in (self.export_out / "id_crosswalk.csv").read_text(encoding="utf-8").splitlines()
            if l.strip()
        ]) - 1  # minus the header
        self.assertGreater(
            total, promoted,
            "the DPIA assessed only the promoted pairs; it is being handed the "
            "subset again, and every EXCLUDED/REDUCED count it prints is a "
            "structural zero",
        )


if __name__ == "__main__":
    unittest.main()
