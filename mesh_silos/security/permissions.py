"""Restrict a file to its owner, and report what is *actually* in force.

This module holds the one implementation. It used to live in
:mod:`mesh_silos.backend.auth` as ``_restrict_credentials_file`` and was
about to be needed a second time, by the key file that
:mod:`mesh_silos.security.at_rest` writes. A second copy of a security
control is how a control comes to disagree with itself, so the logic moved
here and ``auth.py`` now delegates.

The rule the whole module exists to enforce: **assert a measured outcome,
never an intended one.** On Windows ``os.chmod`` only toggles the read-only
attribute — measured before and after ``chmod(0o600)``: the file still
reports ``0o666`` and is readable by every account that can reach its
directory. The old code logged a fixed ``(mode 0600)`` and so claimed a
control the platform never provided. Anything that cannot be read back is
reported as unverified rather than as restricted, because "I could not
check" and "nobody can read this" are different answers.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

__all__ = ["WINDOWS_EXTRA_SIDS", "windows_dacl", "windows_owner_sid", "restrict_file"]

#: Windows principals a restricted file is allowed to name besides its
#: owner: LocalSystem (so the host can still administer the file) and the
#: Administrators group (who can read any file anyway by privilege, so
#: granting them adds no exposure).
WINDOWS_EXTRA_SIDS: tuple[str, ...] = ("S-1-5-18", "S-1-5-32-544")

#: SDDL spells the well-known principals as two-letter aliases rather than
#: the numeric SIDs ``icacls`` was given. Both forms mean the same
#: principal, so the read-back is normalised before it is compared — an
#: un-normalised comparison reports a false "NOT RESTRICTED" on a file
#: that is in fact correctly restricted (measured: SDDL came back as
#: ``(A;;FA;;;BA)(A;;FA;;;SY)(A;;FA;;;S-1-5-21-...)``).
_SDDL_ALIASES = {
    "WD": "S-1-1-0",       # Everyone
    "AU": "S-1-5-11",      # Authenticated Users
    "AN": "S-1-5-12",      # Anonymous
    "SY": "S-1-5-18",      # LocalSystem
    "BA": "S-1-5-32-544",  # Administrators
    "BU": "S-1-5-32-546",  # Users
    "BG": "S-1-5-32-545",  # Guests
}


def windows_owner_sid() -> str | None:
    """The running account's SID, or ``None`` if it cannot be determined.

    ``whoami /user`` prints a locale-dependent header (measured: Spanish on
    the machine this was written on) but a SID has fixed syntax, so the
    SID is found by pattern rather than by reading a translated label.
    """
    try:
        proc = subprocess.run(
            ["whoami", "/user"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    sids = re.findall(r"S-1-\d+(?:-\d+)+", proc.stdout)
    return sids[0] if sids else None


def windows_dacl(path: Path) -> tuple[set[str], bool] | None:
    """``(principals allowed, dacl is protected)`` for ``path``, or ``None``.

    Read back through ``icacls /save`` because that emits **SDDL** — SID
    strings and SDDL keywords only — which stays parseable on a host whose
    Windows is not English, unlike the plain listing (also measured here:
    that one answers in Spanish). ``None`` means the DACL could not be read
    at all, which is *not* the same answer as "nobody can read it", so
    callers must treat it as unverified.
    """
    tmp = Path(tempfile.mkdtemp(prefix="mesh_silos-dacl-"))
    dump = tmp / "acl.txt"
    try:
        proc = subprocess.run(
            ["icacls", str(path), "/save", str(dump), "/c"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        if proc.returncode != 0 or not dump.exists():
            return None
        raw = dump.read_bytes()
        sddl = None
        for encoding in ("utf-16", "utf-8", "latin-1"):
            try:
                text = raw.decode(encoding)
            except UnicodeDecodeError:
                continue
            sddl = next(
                (ln.strip() for ln in text.splitlines() if ln.strip().startswith("D:")), None
            )
            if sddl is not None:
                break
        if sddl is None:
            return None
        allowed = {
            _SDDL_ALIASES.get(name, name)
            for name in re.findall(r"\(A;;[^;]*;[^;]*;[^;]*;([^)]*)\)", sddl)
        }
        protected = "P" in sddl[2:].split("(")[0]
        return allowed, protected
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        try:
            dump.unlink(missing_ok=True)
            tmp.rmdir()
        except OSError:
            pass


def restrict_file(path: Path) -> str:
    """Restrict ``path`` as far as this platform can and describe what is in force.

    The returned sentence is what the caller logs, so it must state a
    *measured* outcome. The previous implementation logged a fixed
    ``(mode 0600)`` while on Windows the file came out ``-rw-rw-rw-``
    (0o666) and world-readable: ``os.chmod`` only toggles the read-only
    attribute there, so the log asserted a control the platform never
    provided. Measured on Windows, both before and after ``chmod(0o600)``:
    ``0o666``.

    POSIX — ``chmod`` then ``stat``: the mode is the control, so the mode
    is what gets reported, and a chmod that did not take is reported as
    such.

    Windows — the mode bits are not enforceable, so the control is the
    file's DACL: inheritance removed and full control granted only to this
    account, SYSTEM and Administrators. It is applied with ``icacls``
    rather than ``ctypes``: on the machine this was written on,
    ``GetNamedSecurityInfoW`` terminates the interpreter (exit
    ``0xC0000409``), so a ctypes implementation could not have been
    verified there at all. The result is read back through the same tool
    (:func:`windows_dacl`) before anything is claimed.

    The window between creating the file and restricting it cannot be
    closed: ``os.open`` cannot carry a DACL. It is one syscall wide.
    """
    path = Path(path)
    mode = stat.S_IMODE(path.stat().st_mode)
    if os.name != "nt":
        os.chmod(path, 0o600)
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            return f"NOT RESTRICTED - chmod(0o600) left the mode at {mode:04o}"
        return f"mode {mode:04o}, verified by stat: no group/other access"

    owner = windows_owner_sid()
    if owner is None:
        return (
            f"NOT RESTRICTED - this account's SID could not be determined, so no "
            f"ACL was applied; the file is readable by every account that can reach "
            f"its directory (mode bits are not enforced on Windows and report {mode:04o})"
        )
    expected = {owner, *WINDOWS_EXTRA_SIDS}
    command = ["icacls", str(path), "/inheritance:r"]
    for sid in sorted(expected):
        command += ["/grant:r", f"*{sid}:(F)"]
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30,
        )
        applied = proc.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        return f"NOT RESTRICTED - icacls could not be run ({exc})"
    read_back = windows_dacl(path) if applied else None
    if read_back is None:
        return (
            f"NOT RESTRICTED - the ACL could not be read back to confirm it, so no "
            f"claim is made about who can read this file (mode bits are not enforced "
            f"on Windows and report {mode:04o})"
        )
    allowed, protected = read_back
    if not protected or allowed - expected:
        return (
            f"NOT RESTRICTED - the DACL still grants {sorted(allowed - expected)} "
            f"with inheritance {'active' if not protected else 'removed'}"
        )
    return (
        f"owner-only NTFS ACL, verified by reading the DACL back: "
        f"{sorted(allowed)}, inheritance removed. POSIX mode bits are NOT enforced "
        f"on Windows - this file still reports {mode:04o} and that number is not a "
        f"protection"
    )
