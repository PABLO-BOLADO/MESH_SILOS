"""The browser-journey tool's contract, pinned without a browser (K4).

The journeys themselves need a browser and are opt-in; this module is what
keeps the opt-in honest. Each assertion below is a way the tool could quietly
stop verifying anything:

* **A skip is not a pass.** No browser ⇒ exit ``3`` and the literal ``[SKIP]``.
  Returning ``0`` for "I could not check" would make the gate certify a run that
  never happened — the failure mode ``tools/ci.py`` documents for the
  live-engines step.
* **It is not in `ci.py all`.** A machine without a browser must not turn the
  default gate red; the other half is that it must not turn it green by
  skipping in silence either. It is a named step, like ``live``, that has to be
  asked for.
* **The YAML the tool says it types is the YAML it types.** The intake
  acceptance is a byte-for-byte comparison against disk, so the fixture is part
  of the claim. ``--print-yaml`` exists so this test reads the real value
  instead of a copy that could drift.
* **It drives the program, not the dev server**, and it needs no container
  runtime — the rule ``test_no_container_runtime_required.py`` enforces tree-wide.
"""

from __future__ import annotations

import ast
import builtins
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "_browser_journeys.py"


def _script_module(path: Path, name: str):
    """Import a ``tools/_*.py`` script as a module.

    ``dataclasses`` resolves annotations through ``sys.modules[cls.__module__]``,
    so the module has to be registered *before* it executes; loading it without
    that registration fails with ``'NoneType' object has no attribute '__dict__'``
    `[M]`.
    """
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
def tool():
    return _script_module(TOOL, "_browser_journeys_under_test")


@pytest.fixture(scope="module")
def ci():
    return _script_module(REPO / "tools" / "ci.py", "_ci_under_test")


class TestItDrivesTheProgramNotTheDevServer:
    def test_it_starts_uvicorn_on_the_serve_entry_point(self):
        source = TOOL.read_text(encoding="utf-8")
        assert "mesh_silos.serve:app" in source, (
            "the journeys must drive the ASGI app that ships, not a dev server"
        )

    def test_it_never_invokes_a_package_manager_or_a_dev_server(self):
        """Asserted on what it *executes*, not on the prose.

        The docstring names `npm run dev` precisely to say it is not used, so a
        substring search would fail on the sentence that documents the rule.
        """
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        offenders: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.List):
                continue
            for elt in node.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    if re.fullmatch(r"npm|npx|yarn|pnpm|next", elt.value):
                        offenders.append(elt.value)
        assert offenders == [], f"a product journey must not run {offenders}"

    def test_the_browser_is_found_by_the_existing_rule(self, tool):
        """One discovery order, not two: `_smoke_ui.py` already owns it."""
        source = TOOL.read_text(encoding="utf-8")
        assert "_smoke_ui" in source, (
            "the browser discovery must be reused from tools/_smoke_ui.py, or the two "
            "tools can disagree about which binary is the product's browser"
        )
        assert callable(tool.find_chrome)


class TestASkipIsNotAPass:
    def test_exit_codes_are_the_documented_ones(self, tool):
        assert (tool.PASS, tool.FAIL, tool.SKIP) == (0, 1, 3)

    def test_ci_reads_three_as_skip(self, ci, tool):
        assert ci.SKIPPED == tool.SKIP

    def test_the_browser_step_is_a_step_but_not_in_all(self, ci):
        assert "browser" in ci.STEPS, "the journeys must be reachable by name"
        assert "browser" not in ci.ALL_STEPS, (
            "a machine without a browser must not turn `ci.py all` red — and must not "
            "turn it green by skipping silently either"
        )
        assert "live" not in ci.ALL_STEPS

    def test_without_a_browser_the_real_code_path_returns_three(self, tool, monkeypatch, capsys):
        """The decision point is ``find_chrome``, so make it answer ``None``.

        Asserting on the source text instead would pass on a tool that printed
        ``[SKIP]`` and then returned ``0``.
        """
        monkeypatch.setattr(tool, "find_chrome", lambda: None)
        rc = tool.run(base=None, keep=False, as_json=False)
        printed = capsys.readouterr().out
        assert rc == tool.SKIP
        assert "[SKIP]" in printed, "an unrun check must say so in the literal marker"

    def test_without_websockets_the_real_code_path_also_skips(self, tool, monkeypatch, capsys):
        """The other skip, and the one a slim install hits."""
        monkeypatch.setattr(tool, "find_chrome", lambda: "/nonexistent/chrome")
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "websockets.sync.client" or name.startswith("websockets"):
                raise ImportError("no websockets")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        rc = tool.run(base=None, keep=False, as_json=False)
        printed = capsys.readouterr().out
        assert rc == tool.SKIP
        assert "[SKIP]" in printed
        assert "websockets" in printed, "the skip must name what is missing"

    def test_the_makefile_target_tolerates_the_skip_code(self):
        makefile = (REPO / "Makefile").read_text(encoding="utf-8")
        block = makefile.split("e2e-browser:", 1)[1].split("\n\n", 1)[0]
        assert block.lstrip().startswith("-@"), (
            "make must not abort on exit 3; the leading '-' is what expresses that"
        )

    def test_the_tool_is_not_run_by_make_verify(self):
        makefile = (REPO / "Makefile").read_text(encoding="utf-8")
        verify = makefile.split("\nverify:", 1)[1].split("\n\n", 1)[0]
        assert "browser" not in verify


class TestTheYamlFixtureIsTheRealOne:
    def test_print_yaml_matches_the_template_the_journey_types(self, tool):
        done = subprocess.run(
            [sys.executable, str(TOOL), "--print-yaml"],
            cwd=str(REPO), capture_output=True, text=True, timeout=120,
        )
        assert done.returncode == 0, done.stderr
        printed = done.stdout.rstrip("\n")
        assert printed == tool._yaml_literal().rstrip("\n")
        assert "empresa:" in printed
        assert "entidades_criticas:" in printed
        assert "MESH-PROOF-" in printed
        assert "{marker}" not in printed, "--print-yaml must render the placeholder"

    def test_the_journey_compares_bytes_not_truthiness(self):
        source = TOOL.read_text(encoding="utf-8")
        assert "on_disk == typed" in source, (
            "the acceptance is an exact comparison; a truthiness check would pass on a "
            "file that merely exists"
        )

    def test_the_marker_varies_per_run(self):
        source = TOOL.read_text(encoding="utf-8")
        assert "time.time()" in source, "a stale file from an earlier run must not satisfy it"


class TestConsoleErrorsAreRealErrors:
    def test_all_three_sources_are_subscribed(self):
        """Each domain carries a different class of error.

        A CSP violation arrives on ``Log``, not on the console; unhandled throws
        arrive on ``Runtime``; and neither is visible without ``Page``.
        """
        source = TOOL.read_text(encoding="utf-8")
        assert 'for domain in ("Page", "Runtime", "Log")' in source, (
            "all three CDP domains must be enabled before the first navigation"
        )

    def test_an_allowlist_reports_what_it_allows(self):
        source = TOOL.read_text(encoding="utf-8")
        assert "console_errors_explained" in source, (
            "allowed entries must be returned and reported, not dropped: an allowlist "
            "that hides what it allows is how a gate stops meaning anything"
        )

    def test_the_only_allowlisted_entry_names_its_reason(self):
        source = TOOL.read_text(encoding="utf-8")
        assert 'allow=(("log:network", "401"),)' in source
        assert "data-source-provider.tsx" in source, "the allowance must cite the code it explains"


class TestNoContainerRuntimeAndNoHeavyDependency:
    def test_no_executed_call_names_a_container_runtime(self):
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        offenders: list[int] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.List):
                continue
            names = [
                elt.value for elt in node.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            ]
            if any(re.fullmatch(r"docker|podman|nerdctl|containerd", name) for name in names):
                offenders.append(node.lineno)
        assert offenders == []

    def test_the_driver_choice_is_recorded_with_its_numbers(self):
        source = TOOL.read_text(encoding="utf-8")
        assert "106.7 MB" in source, "the playwright measurement belongs in the record"
        assert "797 KB" in source, "the websockets measurement belongs in the record"
        assert "playwright" in source and "websockets" in source

    def test_it_declares_what_it_does_not_prove(self):
        source = TOOL.read_text(encoding="utf-8")
        assert "does NOT prove" in source, (
            "a browser test that claims coverage it does not have is the failure this "
            "module's own docstring warns about"
        )

    def test_the_viewport_is_a_desktop_one(self):
        """The headless default is 800x600, and controls then fall below the fold."""
        source = TOOL.read_text(encoding="utf-8")
        assert "Emulation.setDeviceMetricsOverride" in source
        assert '"height": 900' in source
