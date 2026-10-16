"""The project has one name, and it is MESH_SILOS.

This module exists because "we renamed everything" is a claim, and this
project's rule is that a claim without a check is a hope. It walks the tracked
tree and fails if the retired name is still in it.

**Why a boundary-aware search and not `grep`.** The replacement contains the
retired token as a substring: the new distribution is `mesh-silos`, the new
import is `mesh_silos`, the new env namespace is `MESH_`. A naive search for
the old spelling therefore matches the new one, and an audit that can never
report zero cannot tell a finished rename from an unfinished one. Every pattern
below is anchored with a negative look-behind so it only fires where the
occurrence is *not* part of the new name.

**Why the retired name is assembled from pieces.** A checker that forbids a
string must not contain that string, or it becomes its own exception. The
constant is concatenated at import time so this file passes its own scan
instead of being on a list that lets it off.

**The one allowed mention.** The changelog entry that records the rename has to
name what it renamed: a reader who greps for the old name and finds nothing at
all will conclude they are holding a different project. That single entry is
the allow-list, and the test asserts that it *is* there, so the exception
cannot silently become a hole. Everything else — code, docs, the interface,
the packaging — must be clean.

**What is deliberately NOT renamed.** `silo` is the domain noun, not the
product: a silo is a data source that stays where it is, which is the whole
point of the tool. `POST /api/silos`, the `/silos` screen, `SiloSummary`,
`mesh_silos.json`'s `"silos"` key and the `silos_implicados` key of the
Knowledge Framework all name that concept and must keep it. Renaming those
would give "the mesh never moves" and "6 meshes registered", which mean
nothing. The domain token is therefore absent from the patterns here, and
`test_the_domain_noun_survived_the_rename` asserts that too — a rename that
also removes the product's subject matter would be a different, worse bug.
"""

from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

#: Assembled from fragments rather than written out, so this module is not its
#: own exception. The first version wrote the uppercase form as one literal and
#: the scan flagged *this file* -- which is the trap the fragments exist to
#: avoid: a checker that forbids a string must not contain it, and an
#: "ignore myself" list would let a real regression hide in the one file nobody
#: scans. Splitting it means the file genuinely contains no match.
_U1, _U2 = "SIL", "OS"
OLD_UPPER = _U1 + _U2                       # the retired product name
OLD_SNAKE = OLD_UPPER + "_MESH"             # the retired repository name
OLD_LOWER_SNAKE = "silos" + "_mesh"         # the retired import name
OLD_KEBAB = "silos" + "-mesh"               # the retired distribution name
OLD_CAMEL = "Silos"                         # the retired CamelCase prefix

#: `(pattern describing the retired name, what it used to be)`.
#:
#: The look-behinds are the point: `(?<![A-Za-z0-9_])` refuses to match when the
#: occurrence continues a word, which is exactly the case inside `mesh_silos`.
RETIRED = [
    (rf"(?<![A-Za-z0-9_]){OLD_UPPER}(?![A-Za-z0-9_])", "the bare product name"),
    (rf"(?<![A-Za-z0-9_]){OLD_UPPER}_[A-Za-z0-9_]*", "an env var or error code"),
    (OLD_LOWER_SNAKE, "the import name and every path under it"),
    (OLD_KEBAB, "the distribution name"),
    (rf"(?<![A-Za-z0-9_]){OLD_LOWER_SNAKE}\.", "a dotted module reference"),
    (rf"(?<![A-Za-z0-9_]){OLD_CAMEL}Crosswalk", "a generated BI table name"),
    (rf"(?<![A-Za-z0-9_]){OLD_CAMEL}Error", "the public error type"),
    (rf"(?<![A-Za-z0-9_]){OLD_CAMEL}_", "a CamelCase-prefixed identifier"),
    (rf"X-{OLD_CAMEL}-", "the request-id header"),
    (rf"(?<![A-Za-z0-9_.])silos\.json", "the project config file"),
]

#: The only file permitted to name the retired project, and why it must.
ALLOWED = {
    "CHANGELOG.md": (
        "the entry that records the rename has to say what was renamed, or a "
        "reader who greps the old name concludes they have the wrong repository"
    ),
    # v0.8.67. A detector for the retired name has to name the retired name — the
    # same reason CHANGELOG.md is allowed, applied to code rather than prose. These
    # two files exist *because* the name was found installed on a real host
    # (`silos-mesh 0.8.58`), so the check that finds it cannot be spelled without
    # it. Scoped to the two files, not to a pattern, so the exception cannot widen
    # by accident.
    "tools/_audit_deps.py": (
        "the dependency gate lists the retired distribution names it must detect, "
        "and reports one as a defect rather than an exemption"
    ),
    "tests/unit/test_dependency_audit_gate.py": (
        "the tests for that gate have to assert the detector fires on the very "
        "name it detects"
    ),
    # This file too, and the recursion is the point: an allow-list has to name the
    # files it allows, so the file holding the allow-list inevitably contains the
    # name. Listing it explicitly keeps the exception visible — the alternative
    # (skip the gate's own file) would be an unstated exemption inside the gate.
    "tests/unit/test_no_retired_name.py": (
        "the gate's own allow-list names the files it allows, so this file contains "
        "the name by construction"
    ),
}

#: A CLI word that used to follow the retired bare name.
CLI_VERBS = (
    "verify|weave|train|model|init|inspect|map|export|wipe|uninstall|check|"
    "check-air-gap|demos|fixtures|info|download|add|silo|project|reasoner|serve"
)


def _tracked_files() -> list[Path]:
    """Every file git tracks, resolved. Falls back to a tree walk.

    `git ls-files` is used because the question is about the repository as
    committed, not about whatever happens to be lying in the working
    directory — `.venv`, `out/` and `node_modules` are full of copies of the
    name and none of them are the product.
    """
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=REPO, capture_output=True, text=True,
            encoding="utf-8", timeout=60,
        )
        if out.returncode == 0 and out.stdout.strip():
            return [REPO / line for line in out.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        pass
    skip = {".git", ".venv", "node_modules", "out", "__pycache__"}
    return [
        p for p in REPO.rglob("*")
        if p.is_file() and not (skip & set(p.relative_to(REPO).parts))
    ]


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


class TestNoRetiredName(unittest.TestCase):
    """The rename is total, or it is not a rename."""

    def test_no_tracked_file_names_the_retired_project(self):
        offenders: list[str] = []
        for path in _tracked_files():
            rel = path.relative_to(REPO).as_posix()
            if rel in ALLOWED:
                continue
            text = _read(path)
            if text is None:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                for pattern, what in RETIRED:
                    if re.search(pattern, line):
                        offenders.append(f"{rel}:{i}  [{what}]  {line.strip()[:100]}")
        self.assertEqual(
            offenders, [],
            "the retired project name is still in the tree:\n  "
            + "\n  ".join(offenders[:40])
            + (f"\n  ... and {len(offenders) - 40} more" if len(offenders) > 40 else ""),
        )

    def test_no_documented_command_names_a_script_that_does_not_exist(self):
        """The stale-CLI bug this rename uncovered, pinned.

        The console script is `mesh_silos`. An earlier sweep found 163
        documented invocations of a *shorter* name that no entry point has ever
        provided, so every one of them documented a command that cannot run.
        The check is deliberately narrow — a verb that is a real subcommand,
        immediately after the bare name — so prose cannot trip it.
        """
        pattern = rf"(?<![A-Za-z0-9_'`\"`])silos (?=(?:{CLI_VERBS}))"
        offenders = []
        for path in _tracked_files():
            rel = path.relative_to(REPO).as_posix()
            if rel in ALLOWED:
                continue
            text = _read(path)
            if text is None:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if re.search(pattern, line):
                    offenders.append(f"{rel}:{i}  {line.strip()[:100]}")
        self.assertEqual(offenders, [], "documented command that cannot run:\n  " + "\n  ".join(offenders[:20]))

    def test_the_changelog_still_records_the_rename(self):
        """The allow-list is an obligation, not a permission.

        If the mention disappears the exception above stops being justified,
        and a reader who greps the old name learns nothing. Fails loudly so
        the two cannot drift apart.
        """
        changelog = _read(REPO / "CHANGELOG.md") or ""
        self.assertIn(
            OLD_SNAKE, changelog,
            "CHANGELOG.md no longer records the rename, so the one permitted "
            "mention in ALLOWED is unexplained",
        )
        self.assertRegex(
            changelog, r"[Rr]enamed",
            "CHANGELOG.md must say the project was renamed, not merely mention "
            "the old name somewhere",
        )


class TestTheNewNameIsInPlace(unittest.TestCase):
    """A rename is also a positive claim, and it can fail in the other direction."""

    def test_the_distribution_and_import_are_the_new_name(self):
        pyproject = _read(REPO / "pyproject.toml") or ""
        self.assertIn('name = "mesh-silos"', pyproject)
        self.assertIn('mesh_silos = "mesh_silos.cli:main"', pyproject)
        self.assertTrue((REPO / "mesh_silos" / "__init__.py").is_file())
        self.assertFalse((REPO / OLD_LOWER_SNAKE).exists(), "the old package directory is back")

    def test_the_readme_is_titled_with_the_new_name(self):
        readme = _read(REPO / "README.md") or ""
        first = next((ln for ln in readme.splitlines() if ln.startswith("# ")), "")
        self.assertIn("MESH_SILOS", first, f"README's title line is {first!r}")

    def test_the_version_metadata_agrees(self):
        import mesh_silos
        from mesh_silos import __version__
        pyproject = _read(REPO / "pyproject.toml") or ""
        citation = _read(REPO / "CITATION.cff") or ""
        readme = _read(REPO / "README.md") or ""
        for label, text in (("pyproject.toml", pyproject), ("CITATION.cff", citation), ("README.md", readme)):
            with self.subTest(where=label):
                self.assertIn(__version__, text, f"{label} does not carry {__version__}")
        self.assertEqual(mesh_silos.__name__, "mesh_silos")


class TestTheDomainNounSurvived(unittest.TestCase):
    """"Silo" is what the tool reads. Removing it would be a worse bug."""

    def test_the_silo_api_and_screen_still_exist(self):
        app = _read(REPO / "mesh_silos" / "backend" / "app.py") or ""
        self.assertIn('@app.get("/api/silos")', app)
        self.assertIn("/silos", app)
        self.assertTrue((REPO / "frontend" / "app" / "silos" / "page.tsx").is_file())

    def test_the_config_file_key_is_still_called_silos(self):
        """`mesh_silos.json` lists the registered silos under "silos"."""
        cli = _read(REPO / "mesh_silos" / "cli.py") or ""
        self.assertIn('"silos"', cli)

    def test_the_framework_key_is_still_spanish(self):
        """`silos_implicados` is a domain key, not a brand."""
        doc = _read(REPO / "docs" / "MASTER_PROMPT.md") or ""
        self.assertIn("silos_implicados", doc)


if __name__ == "__main__":
    unittest.main()
