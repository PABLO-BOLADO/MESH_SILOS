"""Backup and restore: the round trip, and the five ways it must refuse (K3).

A backup that has never been restored is a hypothesis. So the tests below do
the whole trip — archive, delete the state, put it back, compare every byte —
and then pin each refusal, because the safety of this feature is entirely in
what it declines to do:

* refuse a destination inside the project being archived;
* refuse a second archive in the same directory;
* refuse to restore an archive whose digests do not verify — **before**
  writing anything, since a half-restored tree is neither the old one nor the
  new one;
* refuse an entry path that escapes the target (``..``, absolute, drive
  letter), because an archive is a file that may have arrived on a USB stick;
* refuse to replace existing files without ``--overwrite`` on top of
  ``--yes``;
* refuse a profile cache written under a different at-rest key, and never
  carry that key (D-K3-01).

And the classification is pinned in both directions, because the policy's
whole value is that *every* row carries a reason — including the rows for the
files that do not travel.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mesh_silos import backup, cli

REPO = Path(__file__).resolve().parents[2]

#: A project with one of each kind of state: the registry, an unregenerable
#: artefact (the weave), the cache, the signed chain, the API's chain, an
#: operator decision file, a derived artefact, and a file no table knows.
FILES = {
    "mesh_silos.json": b'{"silos":[{"name":"bank","uri":"sqlite:bank.sqlite"}]}',
    "out/weave.json": b'{"pairs":[]}',
    "out/cache.sqlite": b"cached payload",
    "out/audit.jsonl": b"chain of custody",
    "out/pair_directions.json": b'{"pair":1}',
    "out/map.html": b"<html>derived</html>",
    "out/exports/federated.sql": b"CREATE VIEW x AS SELECT 1;",
    ".silos/api-audit.jsonl": b"api chain",
    ".silos/at-rest.key": b"the key",
    ".silos/bootstrap-credentials.txt": b"username=admin\npassword=x\n",
    "out/something_new.bin": b"nobody wrote a rule for this",
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    for rel, blob in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
    return root


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    return tmp_path / "archive"


#: Present in the fixture project but excluded from the archive by policy, so a
#: byte-for-byte round-trip comparison has to skip them.
NEVER_CARRIED_BY_POLICY = {".silos/at-rest.key", "out/map.html", "out/exports/federated.sql"}


def _plan_paths(root: Path) -> tuple[dict[str, str], dict[str, str]]:
    carried, left = backup.plan(root)
    return ({item.rel: item.reason for item in carried}, {item.rel: item.reason for item in left})


class TestTheClassificationSaysWhy:
    def test_every_row_carries_a_reason(self, project: Path):
        carried, left = _plan_paths(project)
        for rel, reason in {**carried, **left}.items():
            assert reason.strip(), f"{rel} is classified with no reason"

    def test_the_unregenerable_state_travels(self, project: Path):
        carried, _left = _plan_paths(project)
        for rel in (
            "mesh_silos.json",
            "out/weave.json",
            "out/cache.sqlite",
            "out/audit.jsonl",
            "out/pair_directions.json",
            ".silos/api-audit.jsonl",
            ".silos/bootstrap-credentials.txt",
        ):
            assert rel in carried, f"{rel} cannot be regenerated and must travel"

    def test_derived_artefacts_stay_behind_and_name_their_command(self, project: Path):
        _carried, left = _plan_paths(project)
        assert "out/map.html" in left and "map" in left["out/map.html"]
        assert "out/exports/federated.sql" in left and "export" in left["out/exports/federated.sql"]

    def test_the_at_rest_key_never_travels(self, project: Path):
        carried, left = _plan_paths(project)
        assert ".silos/at-rest.key" not in carried
        assert "D-K3-01" in left[".silos/at-rest.key"]

    def test_an_unclassified_file_is_carried_rather_than_dropped(self, project: Path):
        """The asymmetry the policy is built on: losing it is worse than copying it."""
        carried, _left = _plan_paths(project)
        assert carried["out/something_new.bin"] == backup.UNCLASSIFIED

    def test_outside_the_walk_every_exclusion_has_a_reason(self):
        for name, reason in backup.NOT_WALKED.items():
            assert name and reason.strip()


class TestCreateRefusesTheTwoThingsItMust:
    def test_a_destination_inside_the_project_is_refused(self, project: Path):
        with pytest.raises(backup.BackupError, match="inside the project"):
            backup.create(project, project / "archive", tool="test")

    def test_a_second_archive_in_the_same_directory_is_refused(self, project: Path, archive: Path):
        backup.create(project, archive, tool="test")
        with pytest.raises(backup.BackupError, match="already holds"):
            backup.create(project, archive, tool="test")

    def test_nothing_to_archive_is_refused_with_the_reason(self, tmp_path: Path):
        empty = tmp_path / "empty"
        empty.mkdir()
        with pytest.raises(backup.BackupError, match="nothing to archive"):
            backup.create(empty, tmp_path / "archive", tool="test")


class TestTheRoundTrip:
    def test_every_byte_comes_back(self, project: Path, archive: Path, tmp_path: Path):
        manifest = backup.create(project, archive, tool="test")
        assert manifest.key_included is False
        assert manifest.total_bytes == sum(item["size"] for item in manifest.entries)

        # Delete the state, exactly as `uninstall` would.
        for rel in [*FILES, "mesh_silos.json"]:
            target = project / rel
            if target.exists():
                target.unlink()

        _manifest, problems = backup.verify_archive(archive, target=project)
        assert problems == []

        summary = backup.apply(archive, project)
        assert summary["written"]
        for rel, blob in FILES.items():
            if rel in NEVER_CARRIED_BY_POLICY:
                continue  # never carried, by policy
            restored = (project / rel).read_bytes()
            if rel in backup.APPEND_ONLY_RELS:
                # Restored in place because the host had none, then appended to.
                assert restored.startswith(blob), f"{rel} lost the history it carried"
                continue
            assert restored == blob, f"{rel} came back changed"

    def test_the_manifest_digest_is_stable_and_content_derived(self, project: Path, archive: Path):
        first = backup.create(project, archive, tool="test")
        assert first.digest() == backup.read_manifest(archive).digest()
        assert len(first.digest()) == 64

    def test_the_manifest_records_what_it_did_not_carry(self, project: Path, archive: Path):
        manifest = backup.create(project, archive, tool="test")
        left = {item["path"]: item["reason"] for item in manifest.not_carried}
        assert left["out/map.html"]
        assert left[".silos/at-rest.key"]
        assert all(reason.strip() for reason in left.values())


class TestTheArchiveIsUntrustedInput:
    def test_a_tampered_payload_is_caught_before_anything_is_written(self, project: Path, archive: Path):
        backup.create(project, archive, tool="test")
        payload = archive / backup.STATE_DIR / "out" / "weave.json"
        # Same length on purpose: the digest has to be what catches it, not the
        # size check that happens to run first.
        blob = bytearray(payload.read_bytes())
        blob[0] ^= 0xFF
        payload.write_bytes(bytes(blob))

        target = project.parent / "restored"
        _manifest, problems = backup.verify_archive(archive, target=target)
        assert any("sha256" in p for p in problems), problems
        with pytest.raises(backup.BackupError, match="does not verify"):
            backup.apply(archive, target)
        assert not target.exists(), "a failed verify must not have created the target"

    def test_an_entry_that_escapes_the_target_is_refused(self, project: Path, archive: Path):
        backup.create(project, archive, tool="test")
        manifest_path = archive / backup.MANIFEST_NAME
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["entries"].append({"path": "../escape.txt", "size": 1, "sha256": "0" * 64, "reason": "x"})
        manifest_path.write_text(json.dumps(data), encoding="utf-8")

        _manifest, problems = backup.verify_archive(archive, target=project.parent / "restored")
        assert any("'..'" in p for p in problems), problems

    @pytest.mark.parametrize(
        "bad",
        ["/etc/passwd", "C:/Windows/System32/x", "out\\weave.json", "..", ""],
    )
    def test_each_path_hazard_is_named(self, bad: str):
        assert backup._path_problem(bad, None), f"{bad!r} passed as a safe entry path"

    def test_a_plain_relative_path_is_not_a_problem(self):
        assert backup._path_problem("out/weave.json", None) is None

    def test_an_unknown_format_is_refused_rather_than_guessed(self, project: Path, archive: Path):
        backup.create(project, archive, tool="test")
        manifest_path = archive / backup.MANIFEST_NAME
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["format"] = 99
        manifest_path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(backup.BackupError, match="format 99"):
            backup.read_manifest(archive)

    def test_a_directory_that_is_not_an_archive_is_refused(self, tmp_path: Path):
        with pytest.raises(backup.BackupError, match="not a mesh_silos archive"):
            backup.read_manifest(tmp_path)


class TestRestoreIsNeverSilentlyDestructive:
    def test_an_existing_destination_needs_overwrite_as_well_as_a_decision(
        self, project: Path, archive: Path, tmp_path: Path
    ):
        backup.create(project, archive, tool="test")
        target = tmp_path / "target"
        (target / "out").mkdir(parents=True)
        (target / "out" / "weave.json").write_bytes(b"the current work")

        with pytest.raises(backup.BackupError, match="refusing to overwrite"):
            backup.apply(archive, target)
        assert (target / "out" / "weave.json").read_bytes() == b"the current work"

        backup.apply(archive, target, overwrite=True)
        assert (target / "out" / "weave.json").read_bytes() == FILES["out/weave.json"]

    def test_an_existing_chain_of_custody_is_never_truncated(
        self, project: Path, archive: Path, tmp_path: Path
    ):
        """The rule ``SignedAuditLog`` states for itself, applied to restore.

        Appending is the whole design of the log; a restore that replaced it
        would be the one operation in this product that deletes signed
        decisions from the record -- and ``--overwrite`` must not be able to
        ask for that, because no operator means it.
        """
        backup.create(project, archive, tool="test")
        target = tmp_path / "target"
        (target / "out").mkdir(parents=True)
        existing = b'{"kind":"a decision this host already recorded"}\n'
        (target / "out" / "audit.jsonl").write_bytes(existing)

        summary = backup.apply(archive, target, overwrite=True)

        assert "out/audit.jsonl" not in summary["written"]
        assert [item["path"] for item in summary["kept"]] == ["out/audit.jsonl"]
        assert (target / "out" / "audit.jsonl").read_bytes() == existing
        # ... and the archive's copy is still there to look at.
        assert (archive / backup.STATE_DIR / "out" / "audit.jsonl").is_file()


class TestTheAtRestKey:
    """D-K3-01: the key is recorded by fingerprint and never carried."""

    def test_the_key_is_not_in_the_archive_but_its_fingerprint_is(
        self, project: Path, archive: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from mesh_silos.security import at_rest

        raw = bytes(range(32))
        monkeypatch.setenv(at_rest.KEY_ENV, base64.b64encode(raw).decode())
        at_rest.reset_cipher_cache()
        try:
            manifest = backup.create(project, archive, tool="test")
        finally:
            at_rest.reset_cipher_cache()

        assert manifest.key_included is False
        assert manifest.key_fingerprint == at_rest.key_fingerprint(raw)
        assert not (archive / backup.STATE_DIR / ".silos" / "at-rest.key").exists()
        assert raw.hex() not in (archive / backup.MANIFEST_NAME).read_text(encoding="utf-8")

    def test_a_cache_under_another_key_is_refused_not_restored_as_empty(
        self, project: Path, archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from mesh_silos.security import at_rest

        monkeypatch.setenv(at_rest.KEY_ENV, base64.b64encode(bytes(range(32))).decode())
        at_rest.reset_cipher_cache()
        try:
            backup.create(project, archive, tool="test")
        finally:
            at_rest.reset_cipher_cache()

        monkeypatch.setenv(at_rest.KEY_ENV, base64.b64encode(bytes(range(1, 33))).decode())
        at_rest.reset_cipher_cache()
        try:
            with pytest.raises(backup.BackupError, match="at-rest key"):
                backup.apply(archive, tmp_path / "restored")
            # ... and the operator's way out is to decline the cache, by name.
            summary = backup.apply(archive, tmp_path / "restored", skip=frozenset({backup.CACHE_REL}))
        finally:
            at_rest.reset_cipher_cache()
        assert backup.CACHE_REL not in summary["written"]
        assert "out/weave.json" in summary["written"]

    def test_no_key_anywhere_means_no_mismatch(self, project: Path, archive: Path):
        manifest = backup.create(project, archive, tool="test")
        assert manifest.key_fingerprint is None
        assert backup.key_mismatch(manifest) is None


def _run_cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    env["MESH_ALLOW_NETWORK"] = "1"
    env.pop("MESH_AT_REST_KEY", None)
    return subprocess.run(
        [sys.executable, "-m", "mesh_silos", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=300,
    )


def _wipe_carried_state(root: Path, *, keep: tuple[str, ...] = ()) -> None:
    """Remove every file an archive carries, exactly as ``uninstall`` would."""
    carried, _left = backup.plan(root)
    for item in carried:
        if item.rel not in keep:
            item.source.unlink()


class TestThroughTheCommandLine:
    """The round trip as an operator performs it, and the gates as they land."""

    def test_backup_list_writes_nothing(self, project: Path, tmp_path: Path):
        dest = tmp_path / "archive"
        done = _run_cli(["backup", "--project", str(project), "--list"], tmp_path)
        assert done.returncode == 0, done.stderr
        assert "would carry" in done.stdout
        assert "not inspected at all" in done.stdout
        assert not dest.exists()

    def test_backup_without_a_destination_says_so(self, project: Path, tmp_path: Path):
        done = _run_cli(["backup", "--project", str(project)], tmp_path)
        assert done.returncode == 2
        assert "destination directory is required" in done.stderr

    def test_the_round_trip_onto_a_clean_host(self, project: Path, archive: Path, tmp_path: Path):
        made = _run_cli(["backup", str(archive), "--project", str(project)], tmp_path)
        assert made.returncode == 0, made.stderr
        assert (archive / backup.MANIFEST_NAME).is_file()

        target = tmp_path / "restored"
        dry = _run_cli(["restore", str(archive), "--into", str(target), "--dry-run"], tmp_path)
        assert dry.returncode == 0, dry.stderr
        assert "dry run" in dry.stdout
        assert not target.exists(), "--dry-run created the target"

        refused = _run_cli(["restore", str(archive), "--into", str(target)], tmp_path)
        assert refused.returncode == 1
        assert not target.exists(), "a restore without --yes wrote something"

        done = _run_cli(["restore", str(archive), "--into", str(target), "--yes"], tmp_path)
        assert done.returncode == 0, done.stderr
        for rel, blob in FILES.items():
            if rel in NEVER_CARRIED_BY_POLICY:
                continue  # never carried, by policy
            restored = (target / rel).read_bytes()
            if rel in backup.APPEND_ONLY_RELS:
                # A chain of custody is appended to, never compared byte for byte:
                # the archive holds it as of the copy, and the restore adds its own
                # entry. What must hold is that no earlier history was lost.
                assert restored.startswith(blob), f"{rel} lost the history it carried"
                continue
            assert restored == blob, f"{rel} came back changed"

        # A second restore onto the same tree needs the second instruction.
        again = _run_cli(["restore", str(archive), "--into", str(target), "--yes"], tmp_path)
        assert again.returncode == 2
        assert "--overwrite" in again.stderr
        forced = _run_cli(
            ["restore", str(archive), "--into", str(target), "--yes", "--overwrite"], tmp_path
        )
        assert forced.returncode == 0, forced.stderr

    def test_both_events_land_in_the_chain_of_custody(self, project: Path, archive: Path, tmp_path: Path):
        assert _run_cli(["backup", str(archive), "--project", str(project)], tmp_path).returncode == 0
        chain = project / "out" / "audit.jsonl"
        assert "backup.created" in chain.read_text(encoding="utf-8"), \
            "the backup is a decision and belongs in the record"

        # Restore onto the host that already has its own chain, which is the case
        # the append-only rule exists for.
        _wipe_carried_state(project, keep=("out/audit.jsonl",))
        done = _run_cli(["restore", str(archive), "--into", str(project), "--yes"], tmp_path)
        assert done.returncode == 0, done.stderr
        assert "kept, not replaced" in done.stdout

        after = chain.read_text(encoding="utf-8")
        assert "backup.created" in after, "the restore truncated the host's own chain"
        assert "restore.applied" in after

    def test_backup_inside_the_project_is_refused_at_the_cli(self, project: Path, tmp_path: Path):
        done = _run_cli(["backup", str(project / "archive"), "--project", str(project)], tmp_path)
        assert done.returncode == 2
        assert "inside the project" in done.stderr


class TestTheCliHandlersInProcess:
    """The command bodies, called directly.

    The subprocess journeys above are the end-to-end proof. These call the
    handlers in process as well, because a subprocess's work is invisible to
    the coverage tracer and the CLI's command bodies are otherwise the least
    covered lines in the tree -- a gap that grows by itself every time a
    command is added.
    """

    @staticmethod
    def _backup_args(project: Path, dest: Path | None = None, want_list: bool = False):
        return argparse.Namespace(project=project, dest=dest, list=want_list)

    @staticmethod
    def _restore_args(src: Path, into: Path, **kw):
        base = {"dry_run": False, "yes": False, "overwrite": False, "skip_cache": False}
        base.update(kw)
        return argparse.Namespace(src=src, into=into, **base)

    def test_backup_list_then_a_real_archive(self, project: Path, archive: Path, capsys):
        assert cli.cmd_backup(self._backup_args(project, want_list=True)) == 0
        assert "would carry" in capsys.readouterr().out

        assert cli.cmd_backup(self._backup_args(project, archive)) == 0
        printed = capsys.readouterr().out
        assert "D-K3-01" in printed
        assert (archive / backup.MANIFEST_NAME).is_file()

    def test_backup_without_a_destination(self, project: Path, capsys):
        assert cli.cmd_backup(self._backup_args(project)) == 2
        assert "destination directory is required" in capsys.readouterr().err

    def test_backup_refusals_reach_the_operator(self, project: Path, tmp_path: Path, capsys):
        assert cli.cmd_backup(self._backup_args(project, project / "inside")) == 2
        assert "inside the project" in capsys.readouterr().err

    def test_backup_with_nothing_to_archive(self, tmp_path: Path, capsys):
        empty = tmp_path / "empty"
        empty.mkdir()
        assert cli.cmd_backup(self._backup_args(empty, tmp_path / "arch")) == 2
        assert "nothing to archive" in capsys.readouterr().err

    def test_restore_dry_run_then_the_two_gates(self, project: Path, archive: Path, tmp_path: Path, capsys):
        assert cli.cmd_backup(self._backup_args(project, archive)) == 0
        capsys.readouterr()
        target = tmp_path / "target"

        assert cli.cmd_restore(self._restore_args(archive, target, dry_run=True)) == 0
        assert "dry run" in capsys.readouterr().out
        assert not target.exists()

        assert cli.cmd_restore(self._restore_args(archive, target)) == 1
        assert "without --yes" in capsys.readouterr().err

        assert cli.cmd_restore(self._restore_args(archive, target, yes=True)) == 0
        assert (target / "out" / "weave.json").is_file()
        assert "wrote" in capsys.readouterr().out

        assert cli.cmd_restore(self._restore_args(archive, target, yes=True)) == 2
        assert "--overwrite" in capsys.readouterr().err

        assert cli.cmd_restore(self._restore_args(archive, target, yes=True, overwrite=True)) == 0
        assert "kept, not replaced" in capsys.readouterr().out

    def test_restore_of_something_that_is_not_an_archive(self, tmp_path: Path, capsys):
        assert cli.cmd_restore(self._restore_args(tmp_path, tmp_path / "t", yes=True)) == 2
        assert "not a mesh_silos archive" in capsys.readouterr().err

    def test_restore_of_a_damaged_archive(self, project: Path, archive: Path, tmp_path: Path, capsys):
        assert cli.cmd_backup(self._backup_args(project, archive)) == 0
        (archive / backup.STATE_DIR / "out" / "weave.json").write_bytes(b"a different length")
        capsys.readouterr()
        assert cli.cmd_restore(self._restore_args(archive, tmp_path / "t", yes=True)) == 2
        assert "refusing" in capsys.readouterr().err

    def test_restore_skip_cache_is_the_way_out_of_a_key_mismatch(
        self, project: Path, archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
    ):
        from mesh_silos.security import at_rest

        monkeypatch.setenv(at_rest.KEY_ENV, base64.b64encode(bytes(range(32))).decode())
        at_rest.reset_cipher_cache()
        try:
            assert cli.cmd_backup(self._backup_args(project, archive)) == 0
        finally:
            at_rest.reset_cipher_cache()

        monkeypatch.setenv(at_rest.KEY_ENV, base64.b64encode(bytes(range(1, 33))).decode())
        at_rest.reset_cipher_cache()
        try:
            capsys.readouterr()
            assert cli.cmd_restore(self._restore_args(archive, tmp_path / "t", yes=True)) == 2
            assert "--skip-cache" in capsys.readouterr().err
            assert cli.cmd_restore(
                self._restore_args(archive, tmp_path / "t2", yes=True, skip_cache=True)
            ) == 0
        finally:
            at_rest.reset_cipher_cache()
        printed = capsys.readouterr().out
        assert "skipped at your request" in printed
        assert not (tmp_path / "t2" / backup.CACHE_REL).exists()

    def test_an_audit_chain_that_cannot_be_opened_is_reported_not_swallowed(
        self, project: Path, archive: Path, monkeypatch: pytest.MonkeyPatch, capsys
    ):
        import mesh_silos.compliance.signed_audit_log as signed

        class Unopenable:
            def __init__(self, *_args, **_kwargs):
                raise RuntimeError("no key material")

        monkeypatch.setattr(signed, "SignedAuditLog", Unopenable)
        assert cli.cmd_backup(self._backup_args(project, archive)) == 0
        printed = capsys.readouterr().out
        assert "NOT recorded" in printed, "a missing signature must be said out loud"
        assert "no key material" in printed

    def test_a_project_with_neither_silos_nor_out(self, tmp_path: Path):
        root = tmp_path / "bare"
        root.mkdir()
        (root / "mesh_silos.json").write_bytes(b"{}")
        carried, left = _plan_paths(root)
        assert "mesh_silos.json" in carried
        assert "absent" in left[".silos"]
        assert "absent" in left["out"]

    def test_bytecode_and_nested_files_are_classified_too(self, tmp_path: Path):
        root = tmp_path / "p"
        for rel in (
            ".silos/__pycache__/x.pyc",
            ".silos/nested/inner.txt",
            "out/__pycache__/y.pyc",
            "out/fixtures/bank.sqlite",
            "out/sub/deep/thing.json",
        ):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
        carried, left = _plan_paths(root)
        assert left[".silos/__pycache__/x.pyc"] == "bytecode cache"
        assert left["out/__pycache__/y.pyc"] == "bytecode cache"
        assert left["out/fixtures/bank.sqlite"] == backup.OUT_SKIP_DIRS["fixtures"]
        assert carried[".silos/nested/inner.txt"] == backup.UNCLASSIFIED
        assert carried["out/sub/deep/thing.json"] == backup.UNCLASSIFIED

    def test_an_entry_missing_from_the_archive_is_reported(self, project: Path, archive: Path, tmp_path: Path):
        backup.create(project, archive, tool="test")
        (archive / backup.STATE_DIR / backup.CACHE_REL).unlink()
        _manifest, problems = backup.verify_archive(archive, target=tmp_path / "t")
        assert any("missing from" in p for p in problems), problems


class TestAManifestThatIsNotOne:
    @staticmethod
    def _write(tmp_path: Path, text: str) -> Path:
        directory = tmp_path / "a"
        directory.mkdir(exist_ok=True)
        (directory / backup.MANIFEST_NAME).write_text(text, encoding="utf-8")
        return directory

    def test_not_json(self, tmp_path: Path):
        with pytest.raises(backup.BackupError, match="not readable JSON"):
            backup.read_manifest(self._write(tmp_path, "{not json"))

    def test_a_list_instead_of_an_object(self, tmp_path: Path):
        with pytest.raises(backup.BackupError, match="not an object"):
            backup.read_manifest(self._write(tmp_path, "[]"))

    def test_no_entries_list(self, tmp_path: Path):
        with pytest.raises(backup.BackupError, match="no 'entries' list"):
            backup.read_manifest(self._write(tmp_path, json.dumps({"format": 1})))

    def test_an_entry_missing_a_field(self, tmp_path: Path):
        payload = json.dumps({"format": 1, "entries": [{"path": "x"}]})
        with pytest.raises(backup.BackupError, match="missing 'path'"):
            backup.read_manifest(self._write(tmp_path, payload))
