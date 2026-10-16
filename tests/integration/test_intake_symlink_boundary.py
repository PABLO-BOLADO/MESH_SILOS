"""``POST /api/intake/save`` cannot be redirected by a symlink.

Audit finding 1 (HIGH). The endpoint resolved the destination and then
wrote it with ``Path.write_text``, which follows a symlink at the final
component. The path that was checked and the file the bytes landed in
could be two different files. Measured on this machine, before the fix::

    symlink: <root>/intake/framework.yml -> <outside>/victim.txt
    POST /api/intake/save          -> 200
    <outside>/victim.txt           -> 'version: 1\ncontrols: []\n'

so any principal holding the ``POST /intake/save`` role could write
anywhere the process could write, using a link somebody else had planted.

What is asserted here:

* the planted final-component symlink is refused and the file it pointed
  at is byte-for-byte unchanged (:func:`test_planted_symlink_is_refused`);
* the same holds when the escaping component is a **parent directory**
  inside the root (:func:`test_symlinked_parent_directory_is_refused`) —
  exercised through the guard rather than the endpoint, because the
  endpoint's destination name is fixed at ``<intake dir>/framework.yml``
  and so has no subdirectory component; the guard is what a future
  caller-supplied name would go through, and it is the same guard;
* a normal save still works and leaves no temporary file behind
  (:func:`test_normal_save_still_writes`) — a boundary that refuses
  everything is not a boundary.

Not claimed: this does not defend against an attacker who can replace the
intake *directory itself* between the resolution and the open (that needs
write access to the parent of the operator's configured directory), and it
does not test POSIX ``O_NOFOLLOW``, which is not used — see the
mechanism note in ``mesh_silos/backend/app.py:_write_no_follow``.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
os.environ.setdefault("MESH_API_SECRET", "intake-symlink-boundary-secret")
os.environ.setdefault("MESH_CSRF_DISABLE", "1")
os.environ.setdefault("MESH_LLM_DISABLED", "1")
os.environ.setdefault("MESH_RATE_LIMIT_DISABLE", "1")
os.environ.setdefault("MESH_AUTH_RATELIMIT_DISABLE", "1")

from fastapi.testclient import TestClient  # noqa: E402

import mesh_silos.backend.app as app_mod  # noqa: E402
from mesh_silos.backend.errors import MeshSilosError  # noqa: E402

#: ``steward`` is allowed ``POST /intake/save``; so is ``engineer``. The
#: point of the boundary is that *no* allowed role gets a write outside
#: the intake directory, so the account is seeded at the broadest role.
_USER = "intake-symlink-auditor"
_PASSWORD = "intake-symlink-auditor-passphrase"
_YAML = "empresa:\n  nombre: Symlink probe\n"
_SENTINEL = "ORIGINAL-CONTENT-NOT-YOURS\n"


def _symlink_or_skip(link: Path, target: Path, *, directory: bool = False) -> None:
    """Create ``link -> target``, or skip with the reason.

    Never skipped silently: on a Windows host without Developer Mode or
    the SeCreateSymbolicLink privilege ``os.symlink`` raises, and a test
    that quietly passes without creating the attack is worse than no test.
    """
    if link.is_symlink() or link.exists():
        return
    try:
        os.symlink(target, link, target_is_directory=directory)
    except (OSError, NotImplementedError, AttributeError) as exc:
        pytest.skip(f"os.symlink unavailable on this host ({sys.platform}): {exc}")


@pytest.fixture
def sandbox(tmp_path: Path):
    """A data root, an intake directory inside it, and a victim outside."""
    root = tmp_path / "data"
    intake = root / "intake"
    outside = tmp_path / "outside"
    for d in (intake, outside):
        d.mkdir(parents=True)
    victim = outside / "victim.txt"
    victim.write_text(_SENTINEL, encoding="utf-8")
    return root, intake, victim


@pytest.fixture
def client(monkeypatch):
    store = app_mod._user_store
    if _USER not in {u["username"] for u in store.list_users()}:
        store.create_user(_USER, _PASSWORD, "steward")
    with TestClient(app_mod.app) as c:
        r = c.post("/api/auth/token", json={"username": _USER, "password": _PASSWORD})
        assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
        c.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
        yield c


def test_planted_symlink_is_refused(client, sandbox, monkeypatch):
    """The measured exploit: the destination is a link out of the root."""
    root, intake, victim = sandbox
    monkeypatch.setattr(app_mod, "_INTAKE_DIR", intake)
    _symlink_or_skip(intake / "framework.yml", victim)

    r = client.post("/api/intake/save", json={"framework_yaml": _YAML})

    assert r.status_code == 400, f"symlink was followed: {r.status_code} {r.text}"
    assert r.json().get("code") == "MESH_E001"
    assert victim.read_text(encoding="utf-8") == _SENTINEL, (
        "the payload escaped through the symlink")
    assert os.path.islink(intake / "framework.yml"), (
        "the refusal still consumed the planted symlink")


def test_symlinked_parent_directory_is_refused(sandbox):
    """A symlinked *directory* inside the root is the same escape.

    Exercised on the guard, not the endpoint: the endpoint's destination
    name is fixed (``<intake dir>/framework.yml``), so it has no
    subdirectory to be redirected through. The guard is what decides every
    write this endpoint makes, and it is the guard that has to hold.
    """
    root, intake, victim = sandbox
    decoy = root / "decoy"
    decoy.mkdir()
    (decoy / "framework.yml").write_text("decoy\n", encoding="utf-8")
    link = intake / "planted"
    _symlink_or_skip(link, decoy, directory=True)

    with pytest.raises(MeshSilosError) as excinfo:
        app_mod._refuse_symlink_target(link / "framework.yml", intake.resolve())

    assert excinfo.value.code == "MESH_E001"
    assert (decoy / "framework.yml").read_text(encoding="utf-8") == "decoy\n"


def test_in_root_destination_is_accepted_by_the_guard(sandbox):
    """The control: the guard must not refuse a legitimate in-root path."""
    _root, intake, _victim = sandbox
    target = intake / "framework.yml"
    app_mod._refuse_symlink_target(target, intake.resolve())
    assert not target.exists(), "the guard must check, not write"


def test_normal_save_still_writes(client, sandbox, monkeypatch):
    """An ordinary save works, and leaves no temporary file behind."""
    _root, intake, _victim = sandbox
    monkeypatch.setattr(app_mod, "_INTAKE_DIR", intake)

    r = client.post("/api/intake/save", json={"framework_yaml": _YAML})

    assert r.status_code == 200, r.text
    assert (intake / "framework.yml").read_text(encoding="utf-8") == _YAML
    leftovers = [p.name for p in intake.iterdir() if p.name != "framework.yml"]
    assert leftovers == [], f"temporary files left behind: {leftovers}"


def test_relative_target_cannot_climb_out_of_the_intake_dir(client, sandbox, monkeypatch):
    """A ``..`` component in the destination is refused too, not just a link.

    ``Path.resolve`` collapses it, so this is the same guard; it is here
    because it is the cheapest way to prove the guard is consulted at all
    when no symlink is involved.
    """
    _root, intake, victim = sandbox
    monkeypatch.setattr(app_mod, "_INTAKE_DIR", intake)

    with pytest.raises(MeshSilosError):
        app_mod._refuse_symlink_target(
            intake / ".." / "outside" / "victim.txt", intake.resolve()
        )
    assert victim.read_text(encoding="utf-8") == _SENTINEL


def test_the_write_never_opens_the_destination_name(monkeypatch, tmp_path):
    """The mechanism, asserted: no write goes to the destination name itself.

    ``_write_no_follow`` writes a fresh ``O_CREAT|O_EXCL`` sibling and
    renames it over the destination, so the destination is never opened for
    writing. That is what makes the check and the write unable to
    disagree. A symlink planted on the destination name is therefore
    replaced rather than followed, even when the guard is bypassed.
    """
    target_dir = Path(tempfile.mkdtemp(prefix="mesh_silos-nofollow-"))
    victim = target_dir / "victim.txt"
    victim.write_text(_SENTINEL, encoding="utf-8")
    target = target_dir / "framework.yml"
    os.symlink(victim, target)

    app_mod._write_no_follow(target, _YAML)

    assert victim.read_text(encoding="utf-8") == _SENTINEL, "the rename followed the link"
    assert os.path.islink(target) is False
    assert target.read_text(encoding="utf-8") == _YAML