"""Regression tests for the v0.6.1 production bug fixes.

Every test here corresponds to a bug that shipped and made the
product unusable or unsafe. They are deliberately written to fail if
the bug is reintroduced.

Bugs covered:

1. The API registered zero connectors, so ``POST /silos`` rejected
   every URI ("Known: []"). The package now self-registers.
2. ``GET /healthz/deep`` raised ``NameError`` on every call.
3. Path validation rejected every absolute Windows path as "traversal".
4. ``bootstrap_admin`` printed the live admin password to stderr.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

pytest.importorskip("fastapi", reason="fastapi not installed")


# ---------------------------------------------------------------------------
# Bug 1: connectors were never registered.
# ---------------------------------------------------------------------------


class TestConnectorRegistration:
    def test_importing_the_package_registers_schemes(self):
        """A fresh interpreter must see a populated registry.

        This is the exact regression: the API process imported only
        ``mesh_silos.connectors`` and got an empty registry, so no silo could
        ever be registered.
        """
        import mesh_silos.connectors as pkg
        schemes = pkg.registered_schemes()
        assert schemes, (
            "importing mesh_silos.connectors must register the shipped "
            "connectors; got an empty registry")
        for expected in ("csv", "sqlite", "json", "parquet", "xlsx"):
            assert expected in schemes, (
                f"{expected!r} missing from registered schemes: {schemes}")

    def test_open_silo_works_without_manual_imports(self):
        """open_silo must work as the sole entry point.

        The old error message literally said "Did you forget to import
        mesh_silos.connectors?" — but importing it was not enough.
        """
        import mesh_silos.connectors as pkg
        assert "open_silo" in dir(pkg)
        # The registry is populated purely by the package import above;
        # nothing in this test imports a connector module by hand.
        assert len(pkg.registered_schemes()) >= 5

    def test_unavailable_modules_are_reported_not_fatal(self):
        import mesh_silos.connectors as pkg
        # sqlalchemy may legitimately be absent; that must be reported
        # as data, not raise on import.
        unavailable = pkg.unavailable_schemes()
        assert isinstance(unavailable, dict)
        for mod, err in unavailable.items():
            assert mod and err, "unavailable entry missing a reason"


# ---------------------------------------------------------------------------
# Bug 2: /healthz/deep raised NameError.
# ---------------------------------------------------------------------------


class TestDeepHealthcheck:
    def test_healthcheck_deep_does_not_raise(self):
        """The endpoint used to raise on every single call."""
        from mesh_silos.backend.observability import healthcheck_deep
        report = healthcheck_deep()
        assert isinstance(report, dict)

    def test_healthcheck_deep_reports_useful_sections(self):
        from mesh_silos import __version__
        from mesh_silos.backend.observability import healthcheck_deep
        report = healthcheck_deep()
        assert report["version"] == __version__
        assert "checks" in report, report.keys()
        checks = report["checks"]
        for section in ("connectors", "llm", "air_gap", "out_dir", "auth"):
            assert section in checks, f"missing health section {section!r}"

    def test_healthcheck_deep_explains_llm_absence(self):
        """An operator must learn *why* the LLM is missing and what to do."""
        from mesh_silos.backend.observability import healthcheck_deep
        llm = healthcheck_deep()["checks"]["llm"]
        assert llm["ok"] is True, "LLM is optional; its absence is not unhealthy"
        if not llm["available"]:
            assert llm["reason"], "no reason given for the missing LLM"
            assert llm["hint"], "no remediation hint for the missing LLM"

    def test_healthcheck_deep_flags_unpinned_secret(self):
        """An unset API secret invalidates all tokens on restart."""
        from mesh_silos.backend.observability import healthcheck_deep
        auth = healthcheck_deep()["checks"]["auth"]
        assert "secret_pinned" in auth
        if not auth["secret_pinned"]:
            assert auth["note"], "unpinned secret must come with guidance"


# ---------------------------------------------------------------------------
# Bug 3: absolute Windows paths rejected as traversal.
# ---------------------------------------------------------------------------


class TestUriPathValidation:
    def _validate(self, uri: str, root: Path | None = None):
        from mesh_silos.backend.app import _validate_uri
        return _validate_uri(uri, root=root)

    def test_dotdot_traversal_is_blocked(self, tmp_path: Path):
        root = tmp_path / "data"
        root.mkdir()
        with pytest.raises(Exception) as exc:
            self._validate("csv:../../etc/passwd", root=root)
        assert "MESH_E001" in str(exc.value) or "outside" in str(exc.value).lower()

    def test_absolute_path_inside_root_is_accepted(self, tmp_path: Path):
        """v0.6.1: absolute paths inside a root must work.

        On Windows the old code joined the absolute path onto the root
        as ``Path(root) / "C:\\..."``; pathlib drops the left operand
        for a drive-qualified path, so the candidate escaped and every
        absolute Windows silo path was rejected.
        """
        root = tmp_path / "data"
        root.mkdir()
        target = root / "bank.sqlite"
        target.write_bytes(b"")
        scheme, resolved = self._validate(f"sqlite:{target}", root=root)
        assert scheme == "sqlite"
        assert Path(resolved) == target.resolve()

    def test_absolute_path_outside_root_is_still_blocked(self, tmp_path: Path):
        root = tmp_path / "data"
        root.mkdir()
        outside = tmp_path / "secret.sqlite"
        outside.write_bytes(b"")
        with pytest.raises(Exception):
            self._validate(f"sqlite:{outside}", root=root)

    def test_sibling_prefix_is_not_mistaken_for_containment(self, tmp_path: Path):
        """``data-secret`` must not count as inside ``data``."""
        root = tmp_path / "data"
        root.mkdir()
        sibling = tmp_path / "data-secret"
        sibling.mkdir()
        evil = sibling / "x.csv"
        evil.write_text("a,b\n1,2\n", encoding="utf-8")
        with pytest.raises(Exception):
            self._validate(f"csv:{evil}", root=root)

    def test_relative_path_resolves_under_root(self, tmp_path: Path):
        root = tmp_path / "data"
        root.mkdir()
        (root / "x.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        _scheme, resolved = self._validate("csv:x.csv", root=root)
        assert Path(resolved) == (root / "x.csv").resolve()

    def test_multiple_data_roots_are_honoured(self, tmp_path: Path):
        """Silos on a network share plus a local dir must both work."""
        a = tmp_path / "root_a"
        b = tmp_path / "root_b"
        a.mkdir()
        b.mkdir()
        (a / "one.csv").write_text("a\n1\n", encoding="utf-8")
        (b / "two.csv").write_text("a\n1\n", encoding="utf-8")

        old = os.environ.get("MESH_DATA_ROOTS")
        os.environ["MESH_DATA_ROOTS"] = os.pathsep.join([str(a), str(b)])
        try:
            import mesh_silos.backend.app as app_mod
            importlib.reload(app_mod)
            _s1, r1 = app_mod._validate_uri(f"csv:{a / 'one.csv'}")
            _s2, r2 = app_mod._validate_uri(f"csv:{b / 'two.csv'}")
            assert Path(r1).name == "one.csv"
            assert Path(r2).name == "two.csv"
        finally:
            if old is None:
                os.environ.pop("MESH_DATA_ROOTS", None)
            else:
                os.environ["MESH_DATA_ROOTS"] = old
            import mesh_silos.backend.app as app_mod
            importlib.reload(app_mod)


# ---------------------------------------------------------------------------
# Bug 4: bootstrap printed the password.
# ---------------------------------------------------------------------------


class TestBootstrapCredentialHandling:
    def test_password_is_never_printed(self, tmp_path: Path, capsys):
        from mesh_silos.backend.auth import UserStore, bootstrap_admin

        store = UserStore(path=tmp_path / "auth.sqlite")
        old_user = os.environ.pop("MESH_BOOTSTRAP_USER", None)
        old_pw = os.environ.pop("MESH_BOOTSTRAP_PASSWORD", None)
        cred_file = tmp_path / "creds.txt"
        old_file = os.environ.get("MESH_BOOTSTRAP_PASSWORD_FILE")
        os.environ["MESH_BOOTSTRAP_PASSWORD_FILE"] = str(cred_file)
        try:
            bootstrap_admin(store)
            captured = capsys.readouterr()
            combined = captured.out + captured.err
            assert cred_file.exists(), "credentials file was not written"
            secret = cred_file.read_text(encoding="utf-8")
            pw = [ln for ln in secret.splitlines()
                  if ln.startswith("password=")][0].split("=", 1)[1]
            assert pw, "no password written"
            # The whole point: the secret must not appear in any stream.
            assert pw not in combined, (
                "the generated password leaked into stdout/stderr")
            # And it must actually work.
            assert store.authenticate("admin", pw)
        finally:
            if old_user is not None:
                os.environ["MESH_BOOTSTRAP_USER"] = old_user
            if old_pw is not None:
                os.environ["MESH_BOOTSTRAP_PASSWORD"] = old_pw
            if old_file is not None:
                os.environ["MESH_BOOTSTRAP_PASSWORD_FILE"] = old_file
            else:
                os.environ.pop("MESH_BOOTSTRAP_PASSWORD_FILE", None)

    def test_explicit_bootstrap_env_is_used(self, tmp_path: Path):
        from mesh_silos.backend.auth import UserStore, bootstrap_admin

        store = UserStore(path=tmp_path / "auth2.sqlite")
        old = {k: os.environ.get(k) for k in
               ("MESH_BOOTSTRAP_USER", "MESH_BOOTSTRAP_PASSWORD")}
        os.environ["MESH_BOOTSTRAP_USER"] = "explicit-admin"
        os.environ["MESH_BOOTSTRAP_PASSWORD"] = "explicit-pass-123"
        try:
            bootstrap_admin(store)
            assert store.authenticate("explicit-admin", "explicit-pass-123")
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_a_failed_explicit_bootstrap_is_not_swallowed(self, tmp_path: Path):
        """A configured bootstrap that does not take must say so.

        ``bootstrap_admin`` used to wrap ``create_user`` in a bare
        ``except Exception: return None``. Setting ``$MESH_BOOTSTRAP_USER`` /
        ``_PASSWORD`` with a password below the 12-char floor therefore created
        no admin and reported nothing — the operator was left believing the seed
        had run because they had configured it. Only the already-exists case may
        stay a quiet no-op (idempotency); every other failure has to surface.
        """
        from mesh_silos.backend.auth import UserStore, bootstrap_admin
        from mesh_silos.backend.errors import MeshSilosError

        store = UserStore(path=tmp_path / "auth3.sqlite")
        old = {k: os.environ.get(k) for k in
               ("MESH_BOOTSTRAP_USER", "MESH_BOOTSTRAP_PASSWORD")}
        try:
            # A weak password is a real failure, not an idempotent no-op.
            os.environ["MESH_BOOTSTRAP_USER"] = "weak-admin"
            os.environ["MESH_BOOTSTRAP_PASSWORD"] = "short"
            with pytest.raises(MeshSilosError):
                bootstrap_admin(store)
            assert not any(
                r["username"] == "weak-admin" for r in store.list_users()
            ), "a refused bootstrap still created the account"

            # Re-running for a user that already exists stays a quiet None.
            store.create_user("quiet-admin", "quiet-pass-123456", "steward")
            os.environ["MESH_BOOTSTRAP_USER"] = "quiet-admin"
            os.environ["MESH_BOOTSTRAP_PASSWORD"] = "quiet-pass-123456"
            assert bootstrap_admin(store) is None
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))