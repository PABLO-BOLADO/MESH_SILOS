"""The compliance bundle must not assert a control the code does not ship.

An audit found ``DPIA.md`` claiming AES-256-GCM encryption at rest and a
``silos wipe`` command — neither exists — while ``annex_iv.json`` in the
same directory said "planned Sprint 0.2". A DPO reading the bundle had no
way to know which document to believe.

This module is the mechanical guard against that regression. The shape is
an allow-list: :data:`generators.VERIFIED_CONTROLS` is the only set of
controls any of these documents may state as implemented, and every entry
carries the file:line that backs it.

Four rules are enforced over a freshly generated bundle:

1. every control the documents claim as implemented is in the allow-list;
2. no control from ``NOT_IMPLEMENTED`` is stated in the present tense —
   it must always travel with its "required, not implemented" marking;
3. no control outside the registry is claimed at all;
4. every ``silos <subcommand>`` mentioned in the prose is a real
   subcommand of the CLI.
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import unittest
from pathlib import Path

from silos.compliance.generators import (
    NOT_IMPLEMENTED,
    VERIFIED_CONTROLS,
    _control_register,
    write_compliance_bundle,
)
from silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType


def _pair(promo: str) -> CandidatePair:
    evs = {
        "MATCH": (Evidence("identifier_worker_v1", 1.0, "content match", EvidenceType.IDENTIFIER),),
        "CANDIDATE_LIKELY": (
            Evidence("distribution_worker_v1", 0.6, "shape match", EvidenceType.DISTRIBUTION),
            Evidence("pattern_worker_v1", 0.5, "name match", EvidenceType.PATTERN),
        ),
        "EXCLUDED": (Evidence("payroll_guard", 1.0, "payroll hit", EvidenceType.EXCLUSION),),
    }.get(promo, ())
    return CandidatePair(
        left=ColumnRef(silo="a", asset="t", column="x"),
        right=ColumnRef(silo="b", asset="t", column="x"),
        evidence=evs,
    )


class _ProjectStub:
    name = "claims-test"
    audit_entries: list = []


def _blocks(text: str) -> list[tuple[int, str]]:
    """(line_no, block) pairs, where a block is a paragraph or table row.

    Claims are asserted at paragraph level, not line level: prose wraps,
    and a denial that fell onto the next physical line must not read as an
    unbacked claim.
    """
    out: list[tuple[int, str]] = []
    buf: list[str] = []
    start = 1
    for i, raw in enumerate(text.splitlines(), 1):
        if raw.strip() == "" or raw.startswith("#") or raw.startswith("---"):
            if buf:
                out.append((start, " ".join(buf)))
                buf = []
            continue
        if not buf:
            start = i
        buf.append(raw.strip())
    if buf:
        out.append((start, " ".join(buf)))
    return out


def _cli_commands() -> set[str]:
    """The real subcommand names, read from the argparse tree itself."""
    from silos.cli import build_parser

    names: set[str] = set()
    for action in build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            names |= set(action.choices.keys())
    return names


class TestClaimRegistry(unittest.TestCase):
    """The registry itself has to be well-formed."""

    def test_no_control_is_both_verified_and_missing(self):
        self.assertEqual(set(VERIFIED_CONTROLS) & set(NOT_IMPLEMENTED), set())

    def test_every_verified_control_cites_local_evidence(self):
        """Each allow-listed control must point at a file that still exists.

        A claim whose evidence has been deleted is an unsupported claim, so
        the citation is resolved against the working tree: a rename breaks
        this test rather than quietly invalidating the document.
        """
        repo = Path(__file__).resolve().parents[2]
        pattern = re.compile(r"`([\w./\-]+\.(?:py|json|toml|md|ya?ml)|LICENSE)(?::(\d+))?")
        for key, ev in VERIFIED_CONTROLS.items():
            with self.subTest(control=key):
                cited = pattern.findall(ev)
                self.assertTrue(cited, f"{key} cites no resolvable file evidence")
                for rel, line in cited:
                    target = repo / rel
                    self.assertTrue(target.is_file(), f"{key} cites missing {rel}")
                    if line:
                        n_lines = len(target.read_text(encoding="utf-8").splitlines())
                        self.assertLessEqual(
                            int(line), n_lines,
                            f"{key} cites {rel}:{line} but the file has {n_lines} lines",
                        )

    def test_every_missing_control_names_its_regulatory_basis(self):
        for key, why in NOT_IMPLEMENTED.items():
            with self.subTest(control=key):
                self.assertIn("not implemented", why.lower())
                self.assertRegex(why, r"(RGPD|Art\.|Article|LOPDGDD)")

    def test_register_covers_both_sides(self):
        reg = _control_register()
        self.assertEqual(set(reg), set(VERIFIED_CONTROLS) | set(NOT_IMPLEMENTED))
        for key, item in reg.items():
            self.assertIn(item["status"], ("implemented", "not_implemented"))


class TestBundleDoesNotLie(unittest.TestCase):
    """Generated bundle vs. the allow-list."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        out = Path(cls._tmp.name)
        pairs = [_pair("MATCH"), _pair("CANDIDATE_LIKELY"), _pair("EXCLUDED")]
        cls.paths = write_compliance_bundle(_ProjectStub(), pairs, out)
        cls.docs = {p.name: p.read_text(encoding="utf-8") for p in cls.paths}
        cls.json = json.loads((out / "annex_iv.json").read_text(encoding="utf-8"))
        cls.all_md = "\n".join(cls.docs.values())

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    # -- 1. the allow-list ---------------------------------------------

    def test_json_claims_are_all_in_the_allow_list(self):
        reg = self.json["control_register"]
        implemented = {k for k, v in reg.items() if v["status"] == "implemented"}
        self.assertEqual(implemented, set(VERIFIED_CONTROLS))

    def test_json_missing_controls_are_marked(self):
        sec7 = next(s for s in self.json["annex_iv"] if s["id"] == 7)
        marked = {item["control"] for item in sec7["not_implemented"]}
        self.assertEqual(marked, set(NOT_IMPLEMENTED))
        for item in sec7["not_implemented"]:
            self.assertIn("NOT IMPLEMENTED", item["basis"].upper())

    def test_every_measure_in_annex_iv_cites_something_real(self):
        sec7 = next(s for s in self.json["annex_iv"] if s["id"] == 7)
        for measure in sec7["measures"]:
            self.assertRegex(measure, r"(silos/|backend/|NOT IMPLEMENTED)")

    def test_no_block_asserts_a_missing_control_as_present(self):
        """Every block that mentions an absent control must deny it.

        A control from :data:`NOT_IMPLEMENTED` may be *discussed* — that is
        required, Art. 32 has to stay visible — but each block mentioning
        it has to carry either a negation ("required, not implemented",
        "no `silos wipe`") or a `file.py:NN` citation of something that
        genuinely exists. A bare present-tense mention of AES-256 or a
        wipe command is exactly the defect this test exists to catch.
        """
        subjects = {
            "encryption_at_rest": ("aes-256", "encrypted at rest", "at rest", "encrypt"),
            "secure_erasure": ("wipe", "shred", "secure erasure", "erasure"),
            "rbac_on_cli": ("rbac", "role-based", "access control"),
            "knowledge_framework": ("knowledge framework", "framework.yml"),
            "pseudonymisation": ("pseudonymi",),
        }
        denial = re.compile(
            r"(not implemented|no `silos|no silos|NOT ASSESSED|NOT ENFORCED|"
            r"BROKEN CHAIN|required|never|cannot|\bnot\b|"
            r"outside SILOS|until )",
            re.IGNORECASE,
        )
        citation = re.compile(r"`[\w./\-]+\.(?:py|json|toml|md|ya?ml)(?::\d+)?`")

        for name, text in self.docs.items():
            for line_no, block in _blocks(text):
                flat = block.replace("*", "").lower()
                for key, words in subjects.items():
                    if not any(w in flat for w in words):
                        continue
                    if denial.search(block) or citation.search(block):
                        continue
                    self.fail(
                        f"{name}:{line_no} mentions {key} with neither a denial "
                        f"nor a citation: {block.strip()!r}"
                    )

    # -- 2. not-implemented controls stay not-implemented ---------------

    def test_at_rest_encryption_is_never_asserted(self):
        self.assertNotIn("encrypted at rest with AES-256-GCM", self.all_md)
        dpia = self.docs["DPIA.md"]
        self.assertIn("encryption_at_rest", dpia)
        line = next(x for x in dpia.splitlines() if "encryption_at_rest" in x)
        self.assertIn("not implemented", line.lower())

    def test_dpia_keeps_art32_requirement_visible(self):
        """The requirement must not disappear along with the false claim."""
        dpia = self.docs["DPIA.md"]
        self.assertIn("Art. 32", dpia)
        self.assertIn("required, not implemented", dpia)

    # -- 3. no reference to a command that does not exist ---------------

    def test_every_mentioned_silos_command_exists(self):
        """A bundle that tells an operator to run a command that does not
        exist is the same defect class as a bundle that claims a control
        that does not exist. Denied mentions ("there is no `silos wipe`")
        are allowed; offered ones are checked against the argparse tree.
        """
        commands = _cli_commands()
        offered = []
        for name, text in self.docs.items():
            for line in text.splitlines():
                if re.search(r"(no|not|never|does not)\b", line, re.IGNORECASE):
                    continue  # the line denies the command; see test below
                for cmd in re.findall(
                    r"(?:python -m |`{1,2})silos ([a-z][a-z-]*)", line
                ):
                    if cmd not in commands:
                        offered.append(f"{name}: {cmd!r} in {line.strip()!r}")
        self.assertEqual(offered, [], f"bundle offers non-existent commands: {offered}")

    def test_no_wipe_command_is_offered(self):
        for name, text in self.docs.items():
            with self.subTest(doc=name):
                for line in text.splitlines():
                    if "wipe" in line:
                        self.assertRegex(
                            line, r"(no `silos wipe`|not implemented|NOT IMPLEMENTED)",
                            f"{name} mentions wipe without denying it: {line!r}",
                        )

    # -- 4. the bundle must not contradict itself ----------------------

    def test_annex_and_dpia_agree_on_the_register(self):
        dpia = self.docs["DPIA.md"]
        for key in set(VERIFIED_CONTROLS) | set(NOT_IMPLEMENTED):
            with self.subTest(control=key):
                self.assertIn(f"`{key}`", dpia)

    def test_ens_report_scores_only_measurable_dimensions(self):
        ens = self.docs["ens_readiness.md"]
        flat = ens.lower().replace("**", "")
        self.assertIn("not a ccn certification", flat)
        self.assertRegex(ens, r"assessed dimension")
        # No dimension may be reported as an unconditional pass.
        for phrase in ("Air-gap | enforced", "Signed audit trail | yes"):
            self.assertNotIn(phrase, ens)


class TestCitationAnchors(unittest.TestCase):
    """Every ``file:line`` in the claim register must still resolve.

    A DPO reads ``air_gap.py:486`` and believes the sentence describes
    what is on line 486. Anchors rot the moment any file shifts -- during
    v0.8.x they rotted twice: removing the duplicate air-gap guard in
    ``silos/cli.py`` moved eight citations, and reworking the ingest
    endpoint moved another. A stale citation is worse than none, because
    it reads as verified.
    """

    _PAT = re.compile(r"`([\w./\\-]+\.(?:py|json|toml|md|ya?ml))(?::(\d+))?`")
    _ROOT = Path(__file__).resolve().parents[2]

    def test_every_cited_file_exists(self):
        for registry in (VERIFIED_CONTROLS, NOT_IMPLEMENTED):
            for key, text in registry.items():
                for match in self._PAT.finditer(text):
                    target = self._ROOT / match.group(1)
                    self.assertTrue(
                        target.exists(),
                        msg=f"{key} cites {match.group(1)}, which does not exist",
                    )

    def test_every_cited_line_is_real_and_non_blank(self):
        checked = 0
        for registry in (VERIFIED_CONTROLS, NOT_IMPLEMENTED):
            for key, text in registry.items():
                for match in self._PAT.finditer(text):
                    rel, raw_line = match.group(1), match.group(2)
                    if not raw_line:
                        continue
                    checked += 1
                    target = self._ROOT / rel
                    if not target.exists():
                        continue  # reported by the sibling test
                    lines = target.read_text(encoding="utf-8").splitlines()
                    n = int(raw_line)
                    self.assertLessEqual(
                        n, len(lines),
                        msg=f"{key} cites {rel}:{n}, but the file has only {len(lines)} lines",
                    )
                    self.assertTrue(
                        lines[n - 1].strip(),
                        msg=f"{key} cites {rel}:{n}, which is a blank line",
                    )
        self.assertGreater(checked, 20, "the register stopped citing anything")


class TestKnowledgeFrameworkClaim(unittest.TestCase):
    """The DPIA used to say *nothing reads* ``framework.yml``. That was false.

    v0.8.0 added ``FrameworkWorker``, which does read it and does emit
    ``FRAMEWORK_GUIDED``. The DPIA kept claiming otherwise until v0.8.7,
    which is precisely the failure mode this project exists to avoid: the
    document a DPO signs must not describe an older version of the code.

    These tests assert the claim against the CODE, so moving the control
    back to ``NOT_IMPLEMENTED`` (or unwiring the worker) breaks a test
    rather than silently shipping a false statement.
    """

    def test_control_is_registered_as_implemented_not_as_missing(self):
        self.assertIn("knowledge_framework", VERIFIED_CONTROLS)
        self.assertNotIn("knowledge_framework", NOT_IMPLEMENTED)

    def test_framework_worker_is_in_the_default_worker_set(self):
        from silos.matching.workers.framework_worker import FrameworkWorker
        from silos.matching.workers.pipeline import DEFAULT_WORKERS

        self.assertIn(
            FrameworkWorker,
            DEFAULT_WORKERS,
            msg="the DPIA claims FrameworkWorker is wired; it is not in DEFAULT_WORKERS",
        )

    def test_the_claim_names_a_precondition_rather_than_overstating(self):
        claim = VERIFIED_CONTROLS["knowledge_framework"]
        self.assertIn("data/intake/framework.yml", claim)
        self.assertRegex(claim, r"[Pp]recondition")
        # It must not read as an unconditional classification input.
        self.assertNotIn("determines no classification", claim)

    def test_the_worker_actually_reads_a_framework_file(self):
        """Execute the path the claim describes, end to end."""
        from silos.connectors.base import SiloAsset
        from silos.core import CType, DistSignature, PII
        from silos.matching.workers.base import ColumnMeta
        from silos.matching.workers.framework_worker import FrameworkWorker

        with tempfile.TemporaryDirectory() as td:
            fw = Path(td) / "framework.yml"
            fw.write_text(
                "empresa:\n"
                "  nombre: Banco Aurora\n"
                "entidades_criticas:\n"
                "  cliente:\n"
                "    identificadores_esperados: [dni, cif]\n",
                encoding="utf-8",
            )
            worker = FrameworkWorker(framework_path=fw)
            self.assertTrue(worker.load_status().get("loaded"))

            def meta(col: str, samples: tuple[str, ...]) -> ColumnMeta:
                asset = SiloAsset(silo="crm", name="customers", kind="table", columns=(col,))
                sig = DistSignature(
                    n=len(samples),
                    n_null=0,
                    n_uniq_estimate=len(set(samples)),
                    lang=None,
                    pii=PII.NONE,
                    ctype=CType.NIF_ES,
                    sample_redacted=samples,
                )
                return ColumnMeta(asset=asset, column=col, header=col, signature=sig)

            left = meta("dni", ("11111111X", "22222222X"))
            right = meta("cif", ("11111111X", "33333333X"))
            kinds = {e.evidence_type for e in worker.evidence(left, right)}
            self.assertIn(
                EvidenceType.FRAMEWORK_GUIDED,
                kinds,
                msg="the DPIA claims this worker emits FRAMEWORK_GUIDED; it emitted nothing",
            )

    def test_no_worker_emits_when_there_is_no_framework_file(self):
        """The other half of the claim: context, not a decision."""
        from silos.matching.workers.framework_worker import FrameworkWorker

        with tempfile.TemporaryDirectory() as td:
            worker = FrameworkWorker(framework_path=Path(td) / "absent.yml")
            self.assertFalse(worker.load_status().get("loaded"))


if __name__ == "__main__":
    unittest.main()