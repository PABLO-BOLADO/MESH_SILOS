"""The secret scanner must catch a secret, and must not cry wolf.

Two directions, because a scanner can fail either way:

* **Miss** — it stops finding a credential and everyone assumes the tree is
  clean. The positive cases below are the shapes a real leak takes.
* **Cry wolf** — it flags placeholders and code, CI goes red for reasons nobody
  believes, and the gate gets deleted. The negative cases are the exact
  constructs already in this repository that must stay silent.

Every fake credential below is assembled from **parts** rather than written as
one literal. That is not decoration: this file sits inside the tree the scanner
scans, so a literal `AKIA…` here would be a finding against the repository, and
the only ways out would be to allowlist the whole file or to sprinkle opt-outs
over the very tests that exist to prove the detector works. Building the value
at run time keeps the file genuinely scan-clean, and leaves the opt-out
mechanism to be exercised by its own dedicated test.

`tools/` is not an importable package, so the module is loaded by path. That is
deliberate: it keeps the scanner runnable as a bare script (which is how CI and
the pre-commit hook call it) and still testable.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "_scan_secrets.py"


def _load_scanner():
    spec = importlib.util.spec_from_file_location("_scan_secrets", _TOOL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scanner = _load_scanner()

# Assembled, never literal — see the module docstring.
_FAKE_AWS = "AKIA" + "IOSFODNN7" + "EXAMPLE"
_FAKE_GITHUB = "ghp_" + "a" * 36
_FAKE_GOOGLE = "AIza" + "b" * 35
_FAKE_SLACK = "xoxb-" + "123456789012" + "-abcdefghijkl"
_FAKE_OPENAI = "sk-" + "c" * 40
_FAKE_PEM = "-----BEGIN RSA" + " PRIVATE KEY-----"
_FAKE_JWT = (
    "eyJhbGciOiJIUzI1NiJ9"
    + "."
    + "eyJzdWIiOiIxMjM0NTY3ODkwIn0"
    + "."
    + "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
)
_FAKE_PASSWORD = "hunter2" * 3


def _scan(tmp_path: Path, body: str) -> list[str]:
    target = tmp_path / "sample.py"
    target.write_text(body, encoding="utf-8")
    return scanner.scan_paths([target], tmp_path)


# --------------------------------------------------------------------------
# It must find a secret.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload, expected_kind",
    [
        (f'AWS_KEY = "{_FAKE_AWS}"', "AWS access key id"),
        (f'token = "{_FAKE_GITHUB}"', "GitHub token"),
        (f'k = "{_FAKE_GOOGLE}"', "Google API key"),
        (f'url = "https://hooks.slack.com/{_FAKE_SLACK}"', "Slack token"),
        (f'key = "{_FAKE_OPENAI}"', "OpenAI-style key"),
        (_FAKE_PEM, "private key block"),
        (f'auth = "{_FAKE_JWT}"', "JSON Web Token"),
    ],
)
def test_a_real_credential_shape_is_reported(tmp_path, payload, expected_kind):
    findings = _scan(tmp_path, payload + "\n")
    assert findings, f"the scanner missed {expected_kind}: {payload}"
    assert expected_kind in findings[0]


def test_a_password_literal_is_reported(tmp_path):
    findings = _scan(tmp_path, f'password = "{_FAKE_PASSWORD}"\n')
    assert findings and "credential" in findings[0]


# --------------------------------------------------------------------------
# It must not cry wolf.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        # Reading the value from the environment is the correct pattern.
        "secret = os.environ['SILOS_API_SECRET']",
        "api_key = os.environ.get('OPENAI_API_KEY')",
        # A short or empty literal is a name, not a credential.
        'password = ""',
        'token = "ok"',
        # Placeholder text is what documentation and examples contain.
        'password = "changeme-please-now"',
        'api_key = "your-api-key-here"',
        'secret = "<from the file>"',
        # The false positive this scanner actually produced: the sensitive name
        # appears inside a string literal that is being parsed, not assigned.
        'pw = [ln for ln in text.splitlines() if ln.startswith("password=")][0]',
    ],
)
def test_a_placeholder_or_an_env_read_is_not_reported(tmp_path, payload):
    assert _scan(tmp_path, payload + "\n") == []


def test_the_opt_out_needs_a_reason(tmp_path):
    """A bare marker must not silence the line — that is the whole safeguard."""
    line = f'password = "{_FAKE_PASSWORD}"'
    assert _scan(tmp_path, line + "  # allowlist-secret:\n"), (
        "a reason-less opt-out silenced a real finding"
    )
    assert _scan(tmp_path, line + "  # allowlist-secret: detector fixture\n") == []


# --------------------------------------------------------------------------
# It must pass on this repository.
# --------------------------------------------------------------------------


def test_the_repository_itself_is_clean():
    """The gate that matters: run the scanner exactly as CI does."""
    root = _TOOL.parent.parent
    paths = scanner._candidate_files(root, staged_only=False)
    assert paths, "the scanner found no files to scan — is git available?"
    assert scanner.scan_paths(paths, root) == []
