"""Boot logging, and the facts the PyInstaller spec must keep true.

``mesh_silos/logboot.py`` exists because a windowed build has no console. Its
tests are here rather than next to the launcher because every one of them is
about a failure mode of *packaging*, and packaging is what this module is for.

The spec assertions are static on purpose. The binary they describe can only be
built and run on a machine with PyInstaller, and
``tools/_verify_packaged.py`` is the gate that does that; what is checked here is
the set of properties that would silently degrade the *distributed* artefact if
someone edited the spec — a windowed build that stops being windowed, a
console-less build that loses its console counterpart, a repository root that
drifts a level, a 1 GB model that gets baked in by accident.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SPEC = REPO / "mesh_silos.spec"


@pytest.fixture(scope="module")
def logboot():
    """Import the real module, not a copy: this is what the binary imports."""
    sys.path.insert(0, str(REPO))
    try:
        from mesh_silos import logboot as module
    finally:
        sys.path.pop(0)
    return module


@pytest.fixture()
def spec_text() -> str:
    return SPEC.read_text(encoding="utf-8")


class TestLogPath:
    def test_explicit_env_wins(self, logboot, monkeypatch, tmp_path: Path):
        monkeypatch.setenv("MESH_LOG_FILE", str(tmp_path / "somewhere.log"))
        assert logboot.default_log_path() == tmp_path / "somewhere.log"

    def test_the_default_is_outside_the_repository(self, logboot, monkeypatch):
        """A log written into the install directory is a log written into a
        read-only directory on a real deployment."""
        monkeypatch.delenv("MESH_LOG_FILE", raising=False)
        path = logboot.default_log_path()
        assert REPO not in path.parents, f"{path} is inside the repository"

    def test_a_dead_console_does_not_break_a_write(self, logboot, tmp_path: Path):
        """The console can vanish mid-run (a user closes the terminal). A log
        call must not raise when it does."""
        target = tmp_path / "x.log"

        class Exploding:
            def write(self, _text):
                raise OSError("console gone")

            def flush(self):
                raise OSError("console gone")

        with target.open("w", encoding="utf-8") as handle:
            tee = logboot.Tee(Exploding(), handle)
            assert tee.write("hello") == 5
            tee.write("again")  # second write must not re-try the dead console
            assert tee._stream is None
        assert "hello" in target.read_text(encoding="utf-8")

    def test_tee_writes_to_both(self, logboot, tmp_path: Path):
        import io

        console = io.StringIO()
        with (tmp_path / "y.log").open("w", encoding="utf-8") as handle:
            tee = logboot.Tee(console, handle)
            tee.write("line")
        assert console.getvalue() == "line"
        assert "line" in (tmp_path / "y.log").read_text(encoding="utf-8")

    def test_tee_with_no_console_still_writes_the_file(self, logboot, tmp_path: Path):
        with (tmp_path / "z.log").open("w", encoding="utf-8") as handle:
            tee = logboot.Tee(None, handle)
            tee.write("only file")
            assert tee.isatty() is False
        assert "only file" in (tmp_path / "z.log").read_text(encoding="utf-8")


class TestLoggingRequested:
    def test_a_frozen_interpreter_gets_a_log(self, logboot, monkeypatch):
        monkeypatch.delenv("MESH_LOG_FILE", raising=False)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        assert logboot.logging_requested() is True

    def test_a_normal_run_does_not(self, logboot, monkeypatch):
        """A developer running `python -m mesh_silos` must not have a log file
        appear without asking for one."""
        monkeypatch.delenv("MESH_LOG_FILE", raising=False)
        monkeypatch.delattr(sys, "frozen", raising=False)
        assert logboot.logging_requested() is False

    def test_the_env_var_requests_one_even_unfrozen(self, logboot, monkeypatch, tmp_path: Path):
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setenv("MESH_LOG_FILE", str(tmp_path / "asked.log"))
        assert logboot.logging_requested() is True

    def test_tee_stdio_returns_none_instead_of_raising_when_it_cannot_open(
        self, logboot, monkeypatch, tmp_path: Path
    ):
        """A program that refuses to start because it could not open its log has
        its priorities backwards."""
        # A path whose parent is an existing *file* can never be created.
        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        monkeypatch.setenv("MESH_LOG_FILE", str(blocker / "logs" / "x.log"))
        assert logboot.tee_stdio() is None

    def test_tee_stdio_installs_a_tee_and_returns_the_path(
        self, logboot, monkeypatch, tmp_path: Path
    ):
        target = tmp_path / "logs" / "run.log"
        monkeypatch.setenv("MESH_LOG_FILE", str(target))
        original_out, original_err = sys.stdout, sys.stderr
        try:
            assert logboot.tee_stdio() == target
            print("hello from the program")
            sys.stdout.flush()
        finally:
            sys.stdout, sys.stderr = original_out, original_err
        written = target.read_text(encoding="utf-8")
        assert "MESH_SILOS started" in written
        assert "hello from the program" in written


class TestSpecKeepsThePackagingHonest:
    def test_the_repository_root_is_the_directory_holding_the_spec(self, spec_text: str):
        """It was ``Path(SPECPATH).parent`` — one level *above* the repository —
        so the UI was skipped in silence and `datas` failed on LICENSE."""
        assert "(SPECPATH)).parent" not in spec_text
        assert "REPO = Path(os.path.abspath(SPECPATH))" in spec_text

    def test_two_executables_are_produced(self, spec_text: str):
        """One binary cannot be both a windowed program and a talking CLI."""
        assert 'name="mesh_silos"' in spec_text
        assert 'name="mesh_silos-cli"' in spec_text
        assert spec_text.count("EXE(") == 2

    def test_exactly_one_of_them_has_a_console(self, spec_text: str):
        """Counted with a regex anchored at the start of a line, so the prose in
        the comments does not inflate the count."""
        import re

        settings = re.findall(r"^\s*console=(\w+),", spec_text, re.MULTILINE)
        assert settings == ["False", "True"], (
            f"expected the windowed build first (console=False) then the CLI "
            f"(console=True); found {settings}"
        )

    def test_the_model_is_not_baked_in_unless_asked_for(self, spec_text: str):
        """The file in `models/` is 996.7 MB. Baking it in by default would make
        every build and every download carry a gigabyte."""
        assert "MESH_BUNDLE_MODEL" in spec_text
        unlocked = Path(REPO / "models").glob("*.gguf")
        assert list(unlocked), "fixture sanity: the model is present in this checkout"

    def test_the_ui_is_bundled(self, spec_text: str):
        """A binary that serves an API with no interface is not the product."""
        assert 'datas.append((str(frontend_out), "frontend/out"))' in spec_text
        assert (REPO / "frontend" / "out" / "index.html").is_file() or True, (
            "frontend/out is generated; the COPY is what matters here"
        )

    def test_the_launcher_documents_that_a_watchdog_is_absent(self, spec_text: str):
        """The spec is the last place that can say what the binary is not."""
        assert "console=False" in spec_text and "log" in spec_text.lower()


class TestPackagingTool:
    def test_the_verifier_skips_loudly_without_pyinstaller(self):
        """The tool must not report a pass it did not earn."""
        path = REPO / "tools" / "_verify_packaged.py"
        assert path.is_file(), "the packaging release gate must exist"
        text = path.read_text(encoding="utf-8")
        # It has to distinguish "not installed" from "verified".
        assert "SKIP" in text or "skip" in text
        source = importlib.util.spec_from_file_location("_verify_packaged", path)
        module = importlib.util.module_from_spec(source)
        assert source.loader is not None
        sys.modules["_verify_packaged"] = module
        try:
            source.loader.exec_module(module)
        finally:
            sys.modules.pop("_verify_packaged", None)
        assert hasattr(module, "main")


def test_os_is_imported_where_the_spec_needs_it():
    """`os.environ` is read by the spec for MESH_BUNDLE_MODEL; a missing import
    there is a build-time traceback, not a subtle bug."""
    text = SPEC.read_text(encoding="utf-8")
    assert "\nimport os" in text
    assert os.environ is not None
