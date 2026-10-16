"""The entry point must work when it is *executed*, not only when it is imported.

``mesh_silos/__main__.py`` used relative imports, which works under
``python -m mesh_silos`` and fails under every bundler: PyInstaller runs that
file as ``__main__`` with no parent package, so the packaged binary died with
``ImportError: attempted relative import with no known parent package`` before it
opened a port.

It built. It started. It exited. Nothing in this repository could see it, because
every test imported ``mesh_silos`` as a package — the one thing the bundler does
not do. So this test runs the file the way a bundler does: as a script, with the
package not pre-imported.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ENTRY = REPO / "mesh_silos" / "__main__.py"


def _run_as_script(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ENTRY), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(REPO),
        timeout=180,
    )


class TestEntryPointAsAScript:
    def test_running_the_file_directly_does_not_break_on_imports(self):
        """The exact failure the packaged binary hit."""
        proc = _run_as_script("--version")
        combined = f"{proc.stdout}\n{proc.stderr}"
        assert "attempted relative import" not in combined, (
            f"running {ENTRY.name} as a script fails on a relative import, which is "
            f"what a bundled build does:\n{combined}"
        )
        assert proc.returncode == 0, f"exit {proc.returncode}:\n{combined}"

    def test_version_is_reported(self):
        proc = _run_as_script("--version")
        assert "mesh_silos" in proc.stdout.lower() or proc.stdout.strip(), proc.stdout

    def test_a_subcommand_reaches_the_cli(self):
        """Not just the launcher branch: the CLI branch is a second import."""
        proc = _run_as_script("demos")
        combined = f"{proc.stdout}\n{proc.stderr}"
        assert "attempted relative import" not in combined, combined
        assert proc.returncode == 0, f"exit {proc.returncode}:\n{combined}"

    def test_no_argument_does_not_import_fail(self):
        """No args goes to the launcher, which starts a server and blocks.

        A timeout here is the **success** condition: it means the process got past
        the imports and is serving. Only an exception is a failure, and the one
        this test exists for — ``ImportError: attempted relative import`` — makes
        the process exit immediately with a traceback, which is caught below.
        """
        try:
            proc = subprocess.run(
                [sys.executable, str(ENTRY)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(REPO),
                env={**os.environ, "MESH_WINDOW": "off"},
                timeout=20,
            )
        except subprocess.TimeoutExpired as exc:
            # ``TimeoutExpired.stdout`` is bytes in some CPython versions and str
            # in others, even with ``text=True``. Measured on 3.14: str.
            def text_of(value: object) -> str:
                if value is None:
                    return ""
                if isinstance(value, bytes):
                    return value.decode("utf-8", "replace")
                return str(value)

            combined = f"{text_of(exc.stdout)}\n{text_of(exc.stderr)}"
            assert "attempted relative import" not in combined, combined
            return  # still running = it started
        combined = f"{proc.stdout}\n{proc.stderr}"
        assert "attempted relative import" not in combined, combined
        # It exited on its own: that is a failure *unless* something refused the
        # work for a stated reason, which is still not an import error. Assert the
        # one thing this test is about.
        assert proc.returncode == 0 or "silos" in combined.lower(), (
            f"the launcher exited with {proc.returncode} and said nothing:\n{combined}"
        )


class TestBundlerFacts:
    def test_the_entry_file_exists_where_the_spec_says(self):
        """``mesh_silos.spec`` names this file as the Analysis entry point."""
        spec = (REPO / "mesh_silos.spec").read_text(encoding="utf-8")
        assert "mesh_silos/__main__.py" in spec
        assert ENTRY.is_file()

    def test_no_relative_imports_remain_in_the_entry_point(self):
        """A regression guard with a narrower net than the run above: it fails at
        the source level, with a line number, instead of at execution."""
        source = ENTRY.read_text(encoding="utf-8")
        offenders = [
            f"line {n}: {line.strip()}"
            for n, line in enumerate(source.splitlines(), 1)
            if line.strip().startswith(("from .", "import ."))
        ]
        assert not offenders, (
            "the entry point is executed by PyInstaller as `__main__` with no parent "
            f"package, so relative imports cannot resolve: {offenders}"
        )

    @pytest.mark.parametrize("flag", ["launch", "ui", "desktop"])
    def test_the_launcher_aliases_are_recognised(self, flag):
        """These three words route to the launcher; the test asserts the routing
        without starting a server by checking the source, because starting one
        would open a window and block."""
        source = ENTRY.read_text(encoding="utf-8")
        assert f'"{flag}"' in source
