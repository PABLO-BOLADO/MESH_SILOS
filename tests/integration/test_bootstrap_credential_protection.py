"""The bootstrap credentials file says what protection it actually has.

Audit finding 2 (HIGH). ``bootstrap_admin`` wrote the generated admin
password to a file and logged::

    credentials written to <path> (mode 0600). Delete this file after ...

On Windows that sentence was false. ``os.chmod(path, 0o600)`` only
toggles the read-only attribute there; it does not remove group or other
access. Measured on this machine, before the fix: ``-rw-rw-rw-``
(0o666), i.e. world-readable, immediately after the chmod that the log
claimed had made it 0600.

That is the same defect class as a DPIA claiming a control that does not
exist, so the fix is to make the log true rather than to leave the
statement and hope:

* POSIX — ``chmod`` then ``stat``: the mode is the control, so the logged
  number is the number ``stat`` reports.
* Windows — the mode bits are not a control at all, so the DACL is set
  (inheritance removed; full control for this account, SYSTEM and
  Administrators only) and then **read back** before anything is claimed.
  The log says so in those words: that the ACL is the protection and that
  the ``0o666`` the file still reports is not one.

The invariant these tests hold is the honesty one: whatever the message
claims must match an independent measurement of the file. The Windows
checks deliberately re-read the DACL with their own ``icacls`` call rather
than calling the helper under test — a test that asks the code whether the
code is right proves nothing.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

import pytest

from mesh_silos.backend.auth import UserStore, bootstrap_admin

_BROAD = {"S-1-1-0", "S-1-5-11", "S-1-5-32-546", "S-1-5-32-545"}


@pytest.fixture
def bootstrap(tmp_path: Path, monkeypatch, capsys):
    """Run the real bootstrap and hand back (credentials file, stderr)."""
    monkeypatch.delenv("MESH_BOOTSTRAP_USER", raising=False)
    monkeypatch.delenv("MESH_BOOTSTRAP_PASSWORD", raising=False)
    cred = tmp_path / "bootstrap-credentials.txt"
    monkeypatch.setenv("MESH_BOOTSTRAP_PASSWORD_FILE", str(cred))
    store = UserStore(path=tmp_path / "auth.sqlite")
    assert bootstrap_admin(store) == "admin"
    captured = capsys.readouterr()
    return cred, captured.err


def _independent_dacl(path: Path) -> set[str]:
    """Principals granted access, measured without the code under test."""
    tmp = Path(tempfile.mkdtemp(prefix="mesh_silos-test-dacl-"))
    dump = tmp / "acl.txt"
    try:
        proc = subprocess.run(
            ["icacls", str(path), "/save", str(dump), "/c"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        assert proc.returncode == 0, f"icacls /save failed: {proc.stdout} {proc.stderr}"
        raw = dump.read_bytes()
        sddl = None
        for encoding in ("utf-16", "utf-8", "latin-1"):
            try:
                text = raw.decode(encoding)
            except UnicodeDecodeError:
                continue
            sddl = next((ln for ln in text.splitlines() if ln.startswith("D:")), None)
            if sddl:
                break
        assert sddl, f"no SDDL in {raw[:120]!r}"
        aliases = {"WD": "S-1-1-0", "AU": "S-1-5-11", "SY": "S-1-5-18",
                   "BA": "S-1-5-32-544", "BU": "S-1-5-32-546", "BG": "S-1-5-32-545"}
        names = re.findall(r"\(A;;[^;]*;[^;]*;[^;]*;([^)]*)\)", sddl)
        assert "P" in sddl[2:].split("(")[0], f"DACL is not protected: {sddl}"
        return {aliases.get(n, n) for n in names}
    finally:
        dump.unlink(missing_ok=True)
        tmp.rmdir()


@pytest.mark.skipif(os.name == "nt", reason=(
    "POSIX mode bits are not enforced on Windows: measured 0o666 before and "
    "after chmod(0o600). The Windows control is the DACL, asserted separately "
    "in test_windows_dacl_is_owner_only."))
def test_file_is_not_group_or_other_readable(bootstrap):
    cred, _err = bootstrap
    mode = stat.S_IMODE(cred.stat().st_mode)
    assert mode & 0o077 == 0, f"credentials file is group/other readable: {mode:04o}"
    assert mode == 0o600, f"expected 0600, got {mode:04o}"


@pytest.mark.skipif(os.name != "nt", reason="POSIX enforces the mode; this is the Windows control")
def test_windows_dacl_is_owner_only(bootstrap):
    cred, _err = bootstrap
    granted = _independent_dacl(cred)
    assert not (granted & _BROAD), f"credentials file is readable by a broad group: {granted}"


@pytest.mark.skipif(os.name != "nt", reason="POSIX enforces the mode; this is the Windows log")
def test_windows_log_does_not_claim_the_mode(bootstrap):
    cred, err = bootstrap
    assert "mode 0600" not in err, (
        f"the log claims mode 0600 on a platform that does not enforce it: {err!r}")
    assert "NOT RESTRICTED" not in err, f"the file could not be restricted: {err!r}"
    assert "NOT enforced on Windows" in err, (
        f"the log must say the mode is not the control here: {err!r}")
    granted = _independent_dacl(cred)
    if "owner-only NTFS ACL" in err:
        assert not (granted & _BROAD), f"claimed owner-only, measured {granted}"


@pytest.mark.skipif(os.name == "nt", reason="Windows reports an ACL; this is the POSIX message")
def test_posix_log_reports_the_measured_mode(bootstrap):
    cred, err = bootstrap
    mode = stat.S_IMODE(cred.stat().st_mode)
    assert f"{mode:04o}" in err, (
        f"the logged mode is not the measured one ({mode:04o}): {err!r}")
    assert "verified by stat" in err, f"the claim is not marked as measured: {err!r}"


def test_log_never_asserts_more_than_the_platform_gives(bootstrap):
    """Platform-independent: no message may claim a control that is absent.

    On Windows that rules out "mode 0600"; the sentence must either name
    the ACL it verified or say in those words that it could not restrict
    the file. Anything else is a claim this project cannot support.
    """
    cred, err = bootstrap
    assert cred.exists()
    if os.name == "nt":
        claims_acl = "owner-only NTFS ACL" in err
        honest = claims_acl or "NOT RESTRICTED" in err
        assert honest, f"the log neither verified an ACL nor admitted failure: {err!r}"
        if claims_acl:
            assert not _independent_dacl(cred) & _BROAD
    else:
        assert "mode 0600" in err and "NOT RESTRICTED" not in err


def test_the_password_is_still_never_logged(bootstrap):
    cred, err = bootstrap
    password = [
        line.split("=", 1)[1] for line in cred.read_text(encoding="utf-8").splitlines()
        if line.startswith("password=")
    ][0]
    assert password
    assert password not in err, "the generated password leaked into the log"


def test_restriction_helper_reports_a_real_measurement(bootstrap, tmp_path):
    """The report must describe the file it was handed, not a constant.

    A helper that returned one fixed sentence for every input would pass
    every message test above while proving nothing, so it is given a file
    that was deliberately left group/other readable and the report has to
    match what that file actually is.
    """
    from mesh_silos.backend.auth import _restrict_credentials_file

    probe = tmp_path / "probe.txt"
    probe.write_text("x", encoding="utf-8")
    os.chmod(probe, 0o644)
    report = _restrict_credentials_file(probe)
    assert report, "the helper returned nothing to log"
    if os.name != "nt":
        assert f"{stat.S_IMODE(probe.stat().st_mode):04o}" in report, report
        assert "NOT RESTRICTED" not in report, report
    else:
        granted = _independent_dacl(probe)
        assert not granted & _BROAD, f"probe kept a broad grant: {granted}"