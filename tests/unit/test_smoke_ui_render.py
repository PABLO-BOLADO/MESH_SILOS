"""The smoke tool's render step must not depend on the machine's code page.

Found by running the tool, not by reading it `[M]`: `subprocess.run(..., text=True)`
decodes with the console's code page, which is cp1252 on a Windows runner. The
exported interface contains characters outside cp1252, so the reader thread died
with ``UnicodeDecodeError`` and — this is the part worth pinning — ``render``
still returned normally, with ``stdout`` set to ``None``. The caller then failed
on ``None.split()`` and the operator was shown an ``AttributeError`` that reads
like a missing DOM: a decode bug wearing the costume of a rendering bug.

The three assertions below are the three ways that can come back:

* the call declares its codec, so a later refactor cannot inherit the console's;
* the declared codec survives the byte that killed cp1252;
* ``stdout`` is never ``None``, whatever the subprocess layer decides to hand
  back, so the caller's ``.split()`` cannot be the thing that reports the fault.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "_smoke_ui.py"

#: The byte from the real failure. ``0x90`` is undefined in cp1252 and a
#: continuation byte in UTF-8, so it is the one byte that distinguishes the two
#: codecs rather than merely prefering one.
OFFENDING_BYTES = b"<p>before \x90 after</p>"


def _tool_module():
    spec = importlib.util.spec_from_file_location("_smoke_ui_under_test", TOOL)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["_smoke_ui_under_test"] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop("_smoke_ui_under_test", None)
    return module


@pytest.fixture(scope="module")
def tool():
    return _tool_module()


def _render_kwargs() -> dict[str, object]:
    """The literal keyword arguments ``render`` gives ``subprocess.run``."""
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != "render":
            continue
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            func = sub.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name != "run":
                continue
            return {kw.arg: ast.literal_eval(kw.value) for kw in sub.keywords if kw.arg}
    raise AssertionError("render() no longer calls subprocess.run")


class TestTheCodecIsDeclared:
    def test_render_states_its_encoding(self):
        kwargs = _render_kwargs()
        assert kwargs.get("encoding") == "utf-8", (
            "text=True without an explicit encoding decodes with the console's "
            "code page, which is what broke this tool"
        )

    def test_render_replaces_undecodable_bytes_instead_of_raising(self):
        kwargs = _render_kwargs()
        assert kwargs.get("errors") == "replace", (
            "an undecodable byte must degrade one character, not kill the reader "
            "thread and leave stdout None"
        )


class TestTheDeclaredCodecSurvivesTheByteThatBrokeIt:
    def test_the_old_default_cannot_decode_it(self):
        """Premise: the byte really does defeat cp1252. Otherwise this file is theatre."""
        with pytest.raises(UnicodeDecodeError):
            OFFENDING_BYTES.decode("cp1252", "strict")

    def test_the_declared_codec_does(self):
        kwargs = _render_kwargs()
        decoded = OFFENDING_BYTES.decode(kwargs["encoding"], kwargs["errors"])
        assert "before" in decoded and "after" in decoded


class TestStdoutIsNeverNone:
    def test_a_none_stdout_arrives_as_an_empty_string(self, tool, monkeypatch):
        class _Result:
            stdout = None
            stderr = None

        monkeypatch.setattr(tool.subprocess, "run", lambda *a, **k: _Result())
        dom, log = tool.render("chrome", "http://127.0.0.1:1/")
        assert (dom, log) == ("", "")

    def test_the_caller_can_split_what_it_gets(self, tool, monkeypatch):
        class _Result:
            stdout = None
            stderr = None

        monkeypatch.setattr(tool.subprocess, "run", lambda *a, **k: _Result())
        dom, _log = tool.render("chrome", "http://127.0.0.1:1/")
        assert " ".join(dom.split()) == ""
