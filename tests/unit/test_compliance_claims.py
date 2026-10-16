"""The compliance bundle must not assert a control the code does not ship.

An audit found ``DPIA.md`` claiming AES-256-GCM encryption at rest and a
``mesh_silos wipe`` command — neither exists — while ``annex_iv.json`` in the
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
import ast
import json
import re
import tempfile
import unittest
from pathlib import Path

from mesh_silos.compliance.generators import (
    NOT_IMPLEMENTED,
    VERIFIED_CONTROLS,
    _control_register,
    write_compliance_bundle,
)
from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType


def _defined_names(source: str) -> set[str]:
    """Names ``source`` defines: functions, classes, assignments and args.

    Used to check that a ``path::symbol`` citation names something real.
    AST rather than a text search, so a mention inside a comment or a
    string literal does not count as a definition -- the same reasoning
    that makes ``test_no_cited_line_is_only_prose`` necessary for the
    line form.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
    return names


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
    from mesh_silos.cli import build_parser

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
            self.assertRegex(measure, r"(mesh_silos/|backend/|NOT IMPLEMENTED)")

    def test_no_block_asserts_a_missing_control_as_present(self):
        """Every block that mentions an absent control must deny it.

        A control from :data:`NOT_IMPLEMENTED` may be *discussed* — that is
        required, Art. 32 has to stay visible — but each block mentioning
        it has to carry either a negation ("required, not implemented",
        "no `mesh_silos wipe`") or a `file.py:NN` citation of something that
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
            r"outside MESH_SILOS|until )",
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
        that does not exist. Denied mentions ("there is no `mesh_silos wipe`")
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
                            line, r"(no `mesh_silos wipe`|not implemented|NOT IMPLEMENTED)",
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
    """Every ``file:line`` in the claim register must still resolve -- and
    must still resolve to the *thing the claim names*.

    A DPO reads ``air_gap.py:486`` and believes the sentence describes what
    is on line 486. Anchors rot the moment any file shifts: during v0.8.x
    they rotted three times -- removing the duplicate air-gap guard in
    ``mesh_silos/cli.py`` moved eight citations, reworking the ingest endpoint
    moved another, and a release gate then found seven citations pointing
    at a real, non-blank line that did **not** contain the symbol the
    claim named. A stale citation is worse than none, because it reads as
    verified.

    So the check is not "is the line in range and non-blank" -- that passed
    all seven. It is "does the line still hold this symbol", asserted
    against the literal table below. Regenerate it with
    ``python tools/_gen_citation_table.py``.
    """

    #: ``path``, ``path:123``, ``path:123-125`` and the line-independent
    #: ``path::symbol``. The last form exists because a line anchor rots the
    #: moment the file shifts, and the cure for that had become an
    #: append-only module -- see ``tools/_gen_citation_table.py``.
    _PAT = re.compile(
        r"`([\w./\\-]+\.(?:py|json|toml|md|ya?ml)|LICENSE)"
        r"(?:::(?P<symbol>[A-Za-z_]\w*)|:(?P<line>\d+)(?:-\d+)?)?`"
    )
    _ROOT = Path(__file__).resolve().parents[2]

    #: (control, path, line, symbol) -- the symbol must still be on that
    #: line. Generated by ``tools/_gen_citation_table.py``; hand-tuned
    #: tokens live in that file's MANUAL map with a reason.
    EXPECTED_CITATION_SYMBOLS = (
        ("air_gap", "mesh_silos/security/air_gap.py", 300, "install_air_gap_guard"),
        ("air_gap", "mesh_silos/security/air_gap.py", 486, "AirGapReport"),
        ("art9_blocking", "mesh_silos/cli.py", 933, "write_executive_summary_html"),
        ("art9_blocking", "mesh_silos/core.py", 116, "SPECIAL_PATTERNS"),
        ("art9_blocking", "mesh_silos/core.py", 431, "SPECIAL"),
        ("art9_blocking", "mesh_silos/profilers/pii.py", 36, "SPECIAL"),
        ("artefact_manifest", "mesh_silos/cli.py", 1356, "required"),
        ("artefact_manifest", "mesh_silos/cli.py", 1386, "write_checksum_manifest"),
        ("artefact_manifest", "mesh_silos/outputs/artefact_set.py", 141, "NOT_HASHED"),
        ("backend_rbac", "mesh_silos/backend/auth.py", 660, "ROLE_MATRIX"),
        ("backend_rbac", "mesh_silos/backend/auth.py", 91, "VALID_ROLES"),
        ("in_process_metrics", "mesh_silos/backend/observability.py", 104, "Metrics"),
        ("knowledge_framework", "mesh_silos/matching/workers/framework_worker.py", 122, "entidades_criticas"),
        ("knowledge_framework", "mesh_silos/matching/workers/framework_worker.py", 264, "FRAMEWORK_GUIDED"),
        ("knowledge_framework", "mesh_silos/matching/workers/framework_worker.py", 42, "FrameworkWorker"),
        ("knowledge_framework", "mesh_silos/matching/workers/pipeline.py", 54, "FrameworkWorker"),
        ("payroll_exclusion", "mesh_silos/core.py", 429, "EXCLUSION"),
        ("payroll_exclusion", "mesh_silos/core.py", 84, "EXCLUDED_PATTERNS"),
        ("payroll_exclusion", "mesh_silos/profilers/pii.py", 31, "PAYROLL"),
        ("promotion_rules", "mesh_silos/core.py", 193, "STRONG_EVIDENCE"),
        ("promotion_rules", "mesh_silos/core.py", 415, "promotion"),
        ("promotion_rules", "mesh_silos/core.py", 461, "_semantic_promotion"),
        ("rbac_on_cli", "mesh_silos/backend/auth.py", 91, "VALID_ROLES"),
        ("read_only_silos", "mesh_silos/connectors/base.py", 107, "Connector"),
        ("read_only_silos", "mesh_silos/connectors/base.py", 9, "ReadOnlyError"),
        ("read_only_silos", "mesh_silos/connectors/sqlalchemy_connector.py", 589, "ReadOnlyViolationError"),
        ("read_only_silos", "mesh_silos/connectors/sqlite_connector.py", 66, "mode=ro"),
        ("signed_audit_log", "mesh_silos/compliance/signed_audit_log.py", 128, "payload"),
        ("signed_audit_log", "mesh_silos/compliance/signed_audit_log.py", 61, "MESH_AUDIT_PRIVATE_KEY_PEM"),
    )

    #: Citations with no line number. A ``pyproject.toml`` / ``*.json`` /
    #: ``*.yml`` / ``*.md`` reference cannot be symbol-anchored, so it is
    #: listed here and asserted to *exist* rather than quietly skipped --
    #: a new one has to be added deliberately to this tuple.
    UNANCHORED_CITATIONS = (
        ("eupl_licence", "LICENSE"),
        ("eupl_licence", "pyproject.toml"),
        ("knowledge_framework", "data/intake/framework.yml"),
        ("signature_cache", "mesh_silos/profilers/cache.py"),
    )

    #: ``path::symbol`` citations -- line-independent, so they survive the
    #: module growing (which is what forced ``mesh_silos/backend/app.py`` to be
    #: append-only). Listed explicitly so the "no citation without a check"
    #: rule still holds: each must name a real *definition*, asserted by
    #: :meth:`test_every_symbol_citation_names_a_real_definition`.
    SYMBOL_CITATIONS = (
        ("knowledge_framework", "mesh_silos/backend/app.py", "save_intake"),
        # v0.8.67: this replaced a `:569` anchor that pointed at a **blank line**.
        # The control's own claim was fine; the anchor had rotted, and nothing
        # caught it because the wide scanner only follows citations that carry a
        # path, and this one was the bare shorthand `:569`. A symbol cannot rot.
        ("rbac_on_cli", "mesh_silos/backend/auth.py", "require_role"),
        # v0.8.67: encryption at rest is no longer "nothing is encrypted". The
        # profile cache — the one store holding verbatim column values — is
        # AES-256-GCM. The silo payloads themselves are still the storage
        # layer's job, and that half stays in NOT_IMPLEMENTED. These pin the two
        # symbols the claim names, so the distinction cannot decay into prose.
        ("encryption_at_rest", "mesh_silos/security/at_rest.py", "get_cipher"),
        ("profile_cache_encryption", "mesh_silos/security/at_rest.py", "AtRestCipher"),
        ("profile_cache_encryption", "mesh_silos/security/permissions.py", "restrict_file"),
    )

    @classmethod
    def _cited(cls) -> list[tuple[str, str, int | None, str | None]]:
        """(control, path, line, symbol) for every citation.

        ``line`` is None when the citation carries no line number;
        ``symbol`` is set only for the ``path::symbol`` form. Both are None
        for a bare path.

        Also matches the ``file:NN-MM`` range form, which the previous
        regex skipped entirely -- ``core.py:193-225`` was cited and never
        checked by anything.
        """
        out: list[tuple[str, str, int | None, str | None]] = []
        for reg in (VERIFIED_CONTROLS, NOT_IMPLEMENTED):
            for key, text in reg.items():
                for m in cls._PAT.finditer(text):
                    out.append((
                        key,
                        m.group(1),
                        int(m.group("line")) if m.group("line") else None,
                        m.group("symbol"),
                    ))
        return out

    def test_every_cited_file_exists(self):
        for key, rel, _line, _sym in self._cited():
            with self.subTest(control=key, path=rel):
                self.assertTrue(
                    (self._ROOT / rel).exists(),
                    msg=f"{key} cites {rel}, which does not exist",
                )

    def test_every_cited_line_is_real_and_non_blank(self):
        checked = 0
        for key, rel, line, _sym in self._cited():
            if line is None:
                continue
            checked += 1
            target = self._ROOT / rel
            if not target.exists():
                continue  # reported by the sibling test
            lines = target.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(
                line, len(lines),
                msg=f"{key} cites {rel}:{line}, but the file has {len(lines)} lines",
            )
            self.assertTrue(
                lines[line - 1].strip(),
                msg=f"{key} cites {rel}:{line}, which is a blank line",
            )
        self.assertGreater(checked, 20, "the register stopped citing anything")

    def test_every_line_citation_is_covered_by_the_symbol_table(self):
        """No citation may exist without a symbol to check it against.

        Without this, adding a claim with a new ``file:line`` would simply
        be absent from the table and pass vacuously -- the table would
        quietly stop covering the register.
        """
        covered = {(c, p, n) for c, p, n, _ in self.EXPECTED_CITATION_SYMBOLS}
        unanchored = {(c, p) for c, p in self.UNANCHORED_CITATIONS}
        symbolised = {(c, p) for c, p, _ in self.SYMBOL_CITATIONS}
        for key, rel, line, _sym in self._cited():
            with self.subTest(control=key, path=rel, line=line):
                if line is None:
                    self.assertIn(
                        (key, rel), unanchored | symbolised,
                        msg=f"{key} cites {rel} with no line number; add it to "
                            f"UNANCHORED_CITATIONS or SYMBOL_CITATIONS so the "
                            f"gap is deliberate",
                    )
                    continue
                self.assertIn(
                    (key, rel, line), covered,
                    msg=f"{key} cites {rel}:{line} with no expected symbol; run "
                        f"python tools/_gen_citation_table.py and commit the table",
                )

    def test_the_symbol_table_has_no_stale_rows(self):
        """A row for a citation that no longer exists is a false pass.

        Deleting a claim must not leave its anchor behind still asserting
        something.
        """
        live = {(c, p, n) for c, p, n, _ in self._cited() if n is not None}
        for control, rel, line, _sym in self.EXPECTED_CITATION_SYMBOLS:
            with self.subTest(control=control, path=rel, line=line):
                self.assertIn(
                    (control, rel, line), live,
                    msg=f"the table still expects {control} -> {rel}:{line}, but no "
                        f"such citation is in the register any more",
                )

    def test_every_symbol_citation_names_a_real_definition(self):
        """``path::symbol`` must name something the file actually defines.

        The line form proved "this token is on line N". This form proves
        "this file defines this name" -- and it cannot rot when the file
        grows, which is the property the append-only convention traded
        away. It is the stronger of the two checks, not the weaker.
        """
        live = {(c, p, s) for c, p, _line, s in self._cited() if s is not None}
        for control, rel, symbol in self.SYMBOL_CITATIONS:
            with self.subTest(control=control, path=rel, symbol=symbol):
                self.assertIn(
                    (control, rel, symbol), live,
                    msg=f"SYMBOL_CITATIONS expects {control} -> {rel}::{symbol}, "
                        f"but the register no longer cites it",
                )
                target = self._ROOT / rel
                self.assertTrue(target.exists(), f"{control} cites missing {rel}")
                self.assertIn(
                    symbol, _defined_names(target.read_text(encoding="utf-8")),
                    msg=f"{control} cites {rel}::{symbol}, but {rel} defines no "
                        f"such name",
                )

    def test_every_cited_line_still_contains_the_symbol_it_claims(self):
        """The check the release gate asked for.

        Every ``file:line`` in the register must still be sitting on the
        symbol the claim names. A line that drifted to a different,
        still-non-blank statement fails here -- which is precisely what the
        old range/non-blank assertion let through seven times.
        """
        for control, rel, line, symbol in self.EXPECTED_CITATION_SYMBOLS:
            with self.subTest(control=control, path=rel, line=line, symbol=symbol):
                target = self._ROOT / rel
                self.assertTrue(target.exists(), f"{control} cites missing {rel}")
                lines = target.read_text(encoding="utf-8").splitlines()
                self.assertLessEqual(
                    line, len(lines),
                    msg=f"{control} cites {rel}:{line}, but the file has {len(lines)} lines",
                )
                cited = lines[line - 1]
                self.assertRegex(
                    cited,
                    rf"\b{re.escape(symbol)}\b",
                    msg=f"{control} cites {rel}:{line} for {symbol!r}, but that line is "
                        f"{cited.strip()!r} -- it no longer holds the symbol the claim names",
                )

    def test_no_cited_line_is_only_prose(self):
        """An anchor inside a docstring names nothing.

        ``cli.py:538`` cited a docstring sentence for four releases: the
        line was real, non-blank, and evidence of nothing. Tokens that are
        legitimately documented contracts are listed here with the symbol
        the prose mandates.
        """
        documented_contracts = {
            ("read_only_silos", "mesh_silos/connectors/base.py", 50),
        }
        for control, rel, line, symbol in self.EXPECTED_CITATION_SYMBOLS:
            if (control, rel, line) in documented_contracts:
                continue
            with self.subTest(control=control, path=rel, line=line):
                source = (self._ROOT / rel).read_text(encoding="utf-8")
                try:
                    tree = ast.parse(source)
                except SyntaxError:  # pragma: no cover - non-Python citation
                    continue
                spans = []
                for node in ast.walk(tree):
                    if not isinstance(node, (ast.Module, ast.ClassDef,
                                              ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    body = getattr(node, "body", None)
                    if body and isinstance(body[0], ast.Expr) and isinstance(
                        body[0].value, ast.Constant
                    ) and isinstance(body[0].value.value, str):
                        spans.append((body[0].lineno,
                                      body[0].end_lineno or body[0].lineno))
                for start, end in spans:
                    self.assertFalse(
                        start <= line <= end,
                        msg=f"{control} cites {rel}:{line}, which is inside the "
                            f"docstring at lines {start}-{end}, not code",
                    )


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
        from mesh_silos.matching.workers.framework_worker import FrameworkWorker
        from mesh_silos.matching.workers.pipeline import DEFAULT_WORKERS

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
        from mesh_silos.connectors.base import SiloAsset
        from mesh_silos.core import CType, DistSignature, PII
        from mesh_silos.matching.workers.base import ColumnMeta
        from mesh_silos.matching.workers.framework_worker import FrameworkWorker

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
                    sample_values=samples,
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
        from mesh_silos.matching.workers.framework_worker import FrameworkWorker

        with tempfile.TemporaryDirectory() as td:
            worker = FrameworkWorker(framework_path=Path(td) / "absent.yml")
            self.assertFalse(worker.load_status().get("loaded"))


if __name__ == "__main__":
    unittest.main()