"""The files that must never be tracked, checked by name (BACK-B5, A4 control 5).

## The gap this closes

`tests/unit/test_secret_scanner.py::test_the_repository_itself_is_clean` scans
tracked files for credential *shapes* — an AWS key id, a GitHub token, a password
literal. That is the right check and it passes. It does not cover this class:

* ``.silos/api-audit.jsonl`` — the API's signed decision chain. It is a record,
  not a credential, so no shape detector will ever flag it, and committing it
  publishes every reviewer decision this installation ever recorded.
* ``.silos/at-rest.key`` — 32 random bytes. Text, no shape, no detector, and it
  decrypts every artefact the product writes.
* ``.silos/bootstrap-credentials.txt`` — the first-boot admin password, written
  precisely so an operator can read it once and delete it.
* ``.silos/auth.sqlite`` — the user table, including password hashes.

``.gitignore`` already hides ``.silos/`` (line 44). A ``.gitignore`` is a
*convention*, though: ``git add -f`` ignores it, a ``git mv`` out of the
directory leaves the file, and a contributor who copies a data root into the tree
can stage it from a machine where their local ignore rules differ. This test is
the check, by name, against what git actually reports.

## Why names and not a scan

Because the whole point is that these files are *unremarkable*. An assertion over
the names is the only form that cannot be defeated by a file that looks like
anything else.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

#: Substrings that make a tracked path a leak, whatever it contains.
FORBIDDEN_FRAGMENTS = (
    ".silos/",
    "at-rest.key",
    "bootstrap-credentials.txt",
    "api-audit.jsonl",
    "auth.sqlite",
)

#: Files the product writes under ``$MESH_DATA_ROOT`` / ``$MESH_OUT_DIR`` that an
#: operator could copy into the tree by accident. Each is an artefact, not a
#: credential, so the scanner is silent about all of them.
FORBIDDEN_NAMES = (
    "at-rest.key",
    "bootstrap-credentials.txt",
)


def _tracked() -> list[str]:
    proc = subprocess.run(
        ["git", "ls-files"], cwd=str(REPO),
        capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, proc.stderr
    return [line for line in proc.stdout.splitlines() if line.strip()]


@pytest.fixture(scope="module")
def tracked() -> list[str]:
    files = _tracked()
    assert files, "git reported no tracked files — is this a checkout?"
    return files


class TestNothingTheProductWritesIsTracked:
    def test_no_tracked_path_is_under_dot_silos(self, tracked):
        offenders = [p for p in tracked if p.startswith(".silos/") or "/.silos/" in p]
        assert offenders == [], (
            "files under .silos/ are tracked. That directory holds the signed "
            "decision chain, the at-rest key, the auth database and the "
            f"bootstrap password. Offenders: {offenders[:10]}"
        )

    def test_no_tracked_path_names_a_key_or_a_credential(self, tracked):
        offenders = [
            p for p in tracked
            if any(fragment in p.replace("\\", "/") for fragment in FORBIDDEN_FRAGMENTS)
        ]
        assert offenders == [], (
            f"a file that must never be tracked is tracked: {offenders[:10]}"
        )

    def test_no_tracked_file_is_named_like_a_private_key(self, tracked):
        """``*.key`` and ``*.pem`` are not always secrets, so this is a listing.

        It fails on the *product's* own key names only. A test that failed on
        every `.pem` would be turned off the first time somebody added a test
        fixture, and a gate that gets turned off protects nothing.
        """
        suspicious = [
            p for p in tracked
            if p.replace("\\", "/").endswith((".key", ".pem"))
        ]
        offenders = [
            p for p in suspicious
            if any(name in Path(p).name for name in FORBIDDEN_NAMES)
        ]
        assert offenders == [], offenders


class TestTheIgnoreRuleActuallySaysSo:
    def test_gitignore_carries_the_silos_directory(self):
        """The rule and the test must say the same thing.

        `.gitignore` is what stops the accident; this test is what stops the
        ignore rule being deleted in a tidy-up.
        """
        text = (REPO / ".gitignore").read_text(encoding="utf-8")
        lines = {line.strip() for line in text.splitlines()}
        assert ".silos/" in lines or ".silos" in lines, (
            ".silos/ is no longer in .gitignore. That directory holds the signed "
            "audit chain, the at-rest key and the auth database."
        )

    def test_the_generated_key_name_is_one_the_gate_would_catch(self):
        """The coupling, measured — and the premise it corrects.

        My first version of this test asserted the key defaults to
        ``.silos/at-rest.key``. It does not:
        ``mesh_silos/security/at_rest.py::default_key_path`` takes the directory
        as an argument and ``$MESH_KEYS_DIR`` **has no default**, so there is no
        key at all until an operator configures one. That is a stronger position
        than the one I assumed, and it means the name — not a directory — is the
        thing to guard: wherever the operator points ``$MESH_KEYS_DIR``, the file
        is called ``at-rest.key``, and
        :data:`FORBIDDEN_FRAGMENTS` refuses that name anywhere in the tree.

        Asserted rather than described so that renaming the constant cannot
        quietly move the key outside what this module forbids.
        """
        from mesh_silos.security import at_rest

        assert at_rest.KEY_FILENAME == "at-rest.key", (
            f"the generated key file is now named {at_rest.KEY_FILENAME!r}; add "
            "that name to FORBIDDEN_FRAGMENTS or the gate stops covering it"
        )
        assert at_rest.KEY_FILENAME in FORBIDDEN_FRAGMENTS

    def test_no_key_directory_is_assumed_by_default(self):
        """No key configured means no key file, not a key in the repo.

        The absence is the safe default and it is easy to lose: a future change
        that defaulted the directory to the working directory would write a
        decryption key into whatever the operator ran the command from.

        ``at_rest`` reads the three sources in order and answers ``(None,
        "none", reason)`` when none is set — it does **not** invent a path.
        """
        import os

        from mesh_silos.security import at_rest

        saved = {
            name: os.environ.pop(name, None)
            for name in (at_rest.KEY_ENV, at_rest.KEY_FILE_ENV, at_rest.KEYS_DIR_ENV)
        }
        try:
            key, source, detail = at_rest._key_from_env()  # noqa: SLF001 - the resolver itself
        finally:
            for name, value in saved.items():
                if value is not None:
                    os.environ[name] = value
        assert key is None, f"a key was produced with no configuration: {source}"
        assert source == "none", (source, detail)
