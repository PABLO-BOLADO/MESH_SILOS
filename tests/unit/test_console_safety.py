"""The CLI must never exit non-zero because of a character it printed.

`mesh_silos inspect` exited 1 with no output on a default Windows console: the
line printed `rows≈`, the console was cp1252, and `UnicodeEncodeError`
killed the command. The user saw a traceback instead of an answer.

Two `≈` and two `≥` became ASCII, and `mesh_silos/cli.py` now reconfigures
stdout/stderr with `errors="replace"`. This test asserts the property
rather than the fix: every subcommand is run in a child process whose
stdout is a real cp1252 stream and whose output is decoded **strictly**,
so an unencodable byte fails here instead of becoming an exit code
nobody reads.

It also scans the source for characters cp1252 cannot encode, which is
the half that prevents recurrence: fixing the two literals without that
scan would leave the next `→` to land the same way.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CLI = REPO / "mesh_silos" / "cli.py"
LAUNCHER = REPO / "mesh_silos" / "launcher.py"


def console_safe(ch: str) -> bool:
    try:
        ch.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """Line numbers of module / class / function docstrings.

    A docstring is documentation, not console output: it reaches a user
    only through ``--help``, and ``TestCliSurvivesAnAsciiConsole`` runs
    ``--help`` in a real cp1252 child, so anything dangerous there is
    caught by execution rather than by a guess about argparse's
    formatting rules.
    """
    marked: set[int] = set()

    def take(node):
        body = getattr(node, "body", None)
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            marked.add(body[0].value.lineno)

    take(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            take(node)
    return marked


class TestNoConsoleUnsafeCharacters(unittest.TestCase):
    """The check that keeps the two literal fixes from being undone."""

    def test_cli_and_launcher_print_only_cp1252_safe_characters(self):
        offenders: list[str] = []
        for path in (CLI, LAUNCHER):
            if not path.exists():
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docstrings = _docstring_nodes(tree)
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                    continue
                if node.lineno in docstrings:
                    continue
                for ch in node.value:
                    if ord(ch) > 127 and not console_safe(ch):
                        offenders.append(f"{path.name}:{node.lineno} U+{ord(ch):04X} {ch!r}")
        self.assertEqual(
            offenders,
            [],
            "these literals cannot be printed on a default Windows console; "
            "use ASCII, or rely on the stdout guard in mesh_silos/cli.py:\n"
            + "\n".join(offenders),
        )

    def test_the_scan_detects_a_character_it_should_flag(self):
        """A guard that cannot fail is not a guard."""
        self.assertFalse(console_safe("≈"))
        self.assertFalse(console_safe("≥"))
        self.assertTrue(console_safe("~"))
        self.assertTrue(console_safe(">="))


class TestCliSurvivesAnAsciiConsole(unittest.TestCase):
    """Every subcommand that prints a table, run under a real cp1252 pipe."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_console_")
        cls.work = Path(cls._tmp.name)
        cls.project = cls.work / "proj"
        cls.project.mkdir()
        fixtures = cls.work / "fx"
        rc, _, _ = cls._run(["fixtures", "--out-dir", str(fixtures)], cls.project)
        cls.fixture_rc = rc
        cls.fixtures = sorted(fixtures.glob("*.sqlite"))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    @staticmethod
    def _run(args, cwd: Path):
        env = dict(os.environ)
        env["MESH_ALLOW_NETWORK"] = "1"
        env["MESH_API_SECRET"] = "dev-secret"
        env["PYTHONIOENCODING"] = "cp1252"
        env["PYTHONPATH"] = str(REPO)
        proc = subprocess.run(
            [sys.executable, "-m", "mesh_silos", *args],
            cwd=str(cwd),
            capture_output=True,
            env=env,
            timeout=900,
        )
        return proc.returncode, proc.stdout or b"", proc.stderr or b""

    def test_the_fixture_builds(self):
        self.assertEqual(self.fixture_rc, 0, "fixtures failed; the rest measures nothing")
        self.assertTrue(self.fixtures, "the fixture produced no sqlite silo")

    def test_every_subcommand_survives_cp1252(self):
        uri = f"sqlite:{self.fixtures[0]}"
        weave_out = str(self.project / "weave.json")
        cases = [
            ("init", ["init"]),
            ("silo add", ["silo", "add", "--name", "bank", uri]),
            ("inspect", ["inspect", uri]),
            ("weave", ["weave", "--out", weave_out]),
            ("verify", ["verify", "--out-dir", str(self.project / "v")]),
            ("map", ["map", "--from", weave_out, "--out", str(self.project / "m")]),
            (
                "export --emit all",
                ["export", "--from", weave_out, "--out-dir", str(self.project / "e"), "--emit", "all"],
            ),
            ("check-air-gap", ["check-air-gap"]),
            ("--version", ["--version"]),
            ("--help", ["--help"]),
        ]
        failures = []
        for label, args in cases:
            with self.subTest(command=label):
                rc, out, err = self._run(args, self.project)
                decoded = err.decode("cp1252", errors="replace")
                self.assertNotIn(
                    "UnicodeEncodeError",
                    decoded,
                    msg=f"`silos {label}` died printing a character the console cannot encode",
                )
                # Strict decode: an unencodable STDOUT byte is a failure
                # even when the exit code happens to be 0.
                try:
                    out.decode("cp1252", errors="strict")
                except UnicodeDecodeError as exc:
                    failures.append(f"{label}: {exc}")
                if rc != 0:
                    failures.append(f"{label}: exit {rc}")
        self.assertEqual(failures, [], "\n".join(failures))


if __name__ == "__main__":
    unittest.main()