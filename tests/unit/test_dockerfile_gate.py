"""The Dockerfile gate: does it actually fail on the defects it exists for?

A static gate on a file nobody executes is only worth having if it is *known* to
reject the exact mistake that shipped. So every test below feeds the checker a
small Dockerfile containing a real, historical defect — including the one that
broke the build for two releases — and requires it to be reported. The last test
runs the checkers against the real file.

The defects under test are not invented:

1. ``COPY backend/ ./backend/`` outlived the v0.8.65 move of that package into
   ``mesh_silos/backend/``, so every build died at that instruction.
2. ``RUN python scripts/build_ui.py --check`` before ``pip install`` imports
   ``fastapi.testclient`` and reports "CSP does not cover this export" instead of
   a missing dependency (the v0.8.48 defect).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _module():
    path = REPO / "tools" / "_verify_dockerfile.py"
    name = "_verify_dockerfile_under_test"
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


class TestCopySources:
    def test_the_historical_backend_copy_is_rejected(self, gate):
        """The defect that shipped: a directory that no longer exists."""
        text = "FROM python:3.11-slim\nCOPY mesh_silos/ ./mesh_silos/\nCOPY backend/ ./backend/\n"
        problems = gate.check_copy_sources(REPO, gate._instructions(text))
        assert any("backend" in p and "does not exist" in p for p in problems), problems

    def test_a_missing_file_source_is_rejected(self, gate):
        text = "FROM alpine\nCOPY pyproject.toml ./\nCOPY nope.toml ./\n"
        problems = gate.check_copy_sources(REPO, gate._instructions(text))
        assert any("nope.toml" in p for p in problems)

    def test_a_correct_dockerfile_has_no_copy_problems(self, gate):
        text = "FROM alpine\nCOPY pyproject.toml ./\nCOPY mesh_silos/ ./mesh_silos/\n"
        assert gate.check_copy_sources(REPO, gate._instructions(text)) == []

    def test_an_undefined_stage_is_rejected(self, gate):
        text = "FROM alpine AS builder\nFROM alpine\nCOPY --from=buiIder /x /y\n"
        problems = gate.check_copy_sources(REPO, gate._instructions(text))
        assert any("not defined earlier" in p for p in problems), problems

    def test_a_defined_stage_is_accepted(self, gate):
        text = "FROM alpine AS builder\nFROM alpine\nCOPY --from=builder /x /y\n"
        assert gate.check_copy_sources(REPO, gate._instructions(text)) == []

    def test_a_globs_that_matches_nothing_is_rejected(self, gate):
        text = "FROM alpine\nCOPY *.nothing ./\n"
        problems = gate.check_copy_sources(REPO, gate._instructions(text))
        assert any("matches nothing" in p for p in problems)


class TestOrdering:
    def test_build_ui_before_pip_install_is_rejected(self, gate):
        """The v0.8.48 defect, which reported the wrong cause."""
        text = (
            "FROM python:3.11-slim\n"
            "RUN python scripts/build_ui.py --check\n"
            "RUN pip install '.[all,dev]'\n"
        )
        problems = gate.check_ordering(gate._instructions(text))
        assert any("before the dependency install" in p for p in problems), problems

    def test_the_current_order_is_accepted(self, gate):
        text = (
            "FROM python:3.11-slim\n"
            "RUN pip install '.[all,dev]'\n"
            "RUN python scripts/build_ui.py --check\n"
        )
        assert gate.check_ordering(gate._instructions(text)) == []

    def test_a_continuation_line_is_read_as_one_instruction(self, gate):
        """``RUN pip install --upgrade pip && \\`` continues; a physical-line
        reader would conclude there is no install at all."""
        text = (
            "FROM python:3.11-slim\n"
            "RUN pip install --upgrade pip && \\\n    pip install '.[all,dev]'\n"
            "RUN python scripts/build_ui.py --check\n"
        )
        assert gate.check_ordering(gate._instructions(text)) == []

    def test_a_script_that_needs_deps_with_no_install_at_all_is_rejected(self, gate):
        text = "FROM python:3.11-slim\nRUN python scripts/run_tests.py\n"
        problems = gate.check_ordering(gate._instructions(text))
        assert any("no `pip install`" in p for p in problems)


class TestRuntime:
    def test_a_cmd_naming_a_missing_module_is_rejected(self, gate):
        text = 'FROM alpine\nCMD ["uvicorn", "mesh_silos.nowhere:app"]\n'
        problems = gate.check_runtime(REPO, gate._instructions(text))
        assert any("does not exist in the tree" in p for p in problems)

    def test_a_cmd_naming_a_module_without_the_attribute_is_rejected(self, gate):
        text = 'FROM alpine\nCOPY mesh_silos/ ./mesh_silos/\nCMD ["uvicorn", "mesh_silos.serve:not_an_app"]\n'
        problems = gate.check_runtime(REPO, gate._instructions(text))
        assert any("does not define" in p for p in problems)

    def test_a_cmd_with_no_module_at_all_is_rejected(self, gate):
        problems = gate.check_runtime(REPO, gate._instructions("FROM alpine\nCMD [\"sleep\", \"1\"]\n"))
        assert any("module:attribute" in p for p in problems)

    def test_a_missing_cmd_is_rejected(self, gate):
        problems = gate.check_runtime(REPO, gate._instructions("FROM alpine\nRUN true\n"))
        assert any("no CMD" in p for p in problems)

    def test_a_runtime_without_the_package_is_rejected(self, gate):
        text = 'FROM alpine\nCMD ["uvicorn", "mesh_silos.serve:app"]\n'
        problems = gate.check_runtime(REPO, gate._instructions(text))
        assert any("must be importable" in p for p in problems)

    def test_the_real_arrangement_is_accepted(self, gate):
        text = (
            "FROM alpine AS builder\n"
            "COPY mesh_silos/ ./mesh_silos/\n"
            "FROM alpine\n"
            "COPY --from=builder /usr/local/lib/site-packages /usr/local/lib/site-packages\n"
            'CMD ["uvicorn", "mesh_silos.serve:app", "--host", "0.0.0.0"]\n'
        )
        assert gate.check_runtime(REPO, gate._instructions(text)) == []


class TestComposeAgreement:
    def test_the_real_compose_file_serves_the_same_app(self, gate):
        assert gate.check_compose_agrees(REPO) == []


class TestTheRealFile:
    def test_the_shipped_dockerfile_passes_every_check(self, gate):
        """The whole point: the file in the repository, as it stands."""
        instructions = gate._instructions(gate.DOCKERFILE.read_text(encoding="utf-8"))
        problems = [
            *gate.check_copy_sources(REPO, instructions),
            *gate.check_ordering(instructions),
            *gate.check_runtime(REPO, instructions),
            *gate.check_compose_agrees(REPO),
        ]
        assert problems == [], problems

    def test_the_runtime_stage_can_serve_the_ui(self, gate):
        """The UI is package data (`mesh_silos/frontend/out/**`), so the runtime
        stage must get it from either site-packages or a copy of the package.
        An API-only image would be a silent regression."""
        text = gate.DOCKERFILE.read_text(encoding="utf-8")
        assert "site-packages" in text or "mesh_silos/frontend" in text

    def test_the_gate_reports_that_it_cannot_build(self, gate, capsys):
        """It must not imply the image was verified."""
        assert gate.main([]) == 0
        out = capsys.readouterr().out
        assert "never been built" in out
