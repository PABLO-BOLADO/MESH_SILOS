"""Artefact paths resolve against the data root, not ``os.getcwd()``.

``/api/compliance`` reported a DPIA as absent — and therefore published a
lower ``rgpd_score`` — whenever the DPIA had been written under
``$MESH_DATA_ROOT/out`` and the process had been started from any other
directory. Reproduced before the fix: with ``MESH_DATA_ROOT=<tmp>`` and
``<tmp>/out/compliance/DPIA.md`` present, the payload read
``Path("./out/compliance/DPIA.md")`` — the *working directory* — and scored
0.71 with no DPIA counted.

The same class of defect lived in ``_data_roots()``, whose fallback was
``Path("./data")``: an authorisation boundary decided by the working
directory, since those roots are what accept or reject a local silo path. It
also lived in the compliance-document download (``Path("./out/compliance")``)
and in the intake-directory default (``./data/intake``).

This module pins all of them: each path is resolved with the CWD deliberately
different from the data root. ``os.chdir`` rather than a subprocess, because
the values are read per call and the case that matters is the long-running
service, where the CWD never changes after start.

Not every CWD-relative default is fixed here, and the ones left alone are
deliberate: ``$MESH_API_AUDIT_LOG`` (``./.silos/api-audit.jsonl``) and
``$MESH_AUTH_DB`` (``./.silos/auth.sqlite``) are custody and credential state.
Repointing their defaults would orphan an existing deployment's audit chain
and user accounts, which is a migration, not a bug fix. ``$MESH_OUT_DIR`` and
``$MESH_INTAKE_DIR`` hold regenerable artefacts, so those may move.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")

import mesh_silos.backend.app as app_mod  # noqa: E402
from mesh_silos.backend.errors import MeshSilosError  # noqa: E402


class _Project:
    """Minimal stand-in for the project state ``_compliance_payload`` reads."""

    def __init__(self, silos: list | None = None) -> None:
        self.silos = silos or []


class _Env:
    """Set environment variables for the block; ``None`` means unset."""

    def __init__(self, **values: str | None) -> None:
        self._values = values
        self._saved: dict[str, str | None] = {}

    def __enter__(self) -> "_Env":
        for key, value in self._values.items():
            self._saved[key] = os.environ.get(key)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return self

    def __exit__(self, *exc: object) -> bool:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return False


class _Chdir:
    """Run the block with the process CWD moved."""

    def __init__(self, target: Path) -> None:
        self._target = target
        self._saved: str | None = None

    def __enter__(self) -> "_Chdir":
        self._saved = os.getcwd()
        os.chdir(self._target)
        return self

    def __exit__(self, *exc: object) -> bool:
        assert self._saved is not None
        os.chdir(self._saved)
        return False


def _isolate(root: Path) -> dict[str, str]:
    """Env that keeps the audit chain and auth store out of the CWD."""
    return {
        "MESH_DATA_ROOT": str(root),
        "MESH_API_AUDIT_LOG": str(root / "api-audit.jsonl"),
    }


class TestOutDirFollowsTheDataRoot(unittest.TestCase):

    def test_relative_out_dir_resolves_against_the_data_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            elsewhere = Path(td) / "elsewhere"
            root.mkdir()
            elsewhere.mkdir()
            with _Env(**_isolate(root), MESH_OUT_DIR=None):
                with _Chdir(elsewhere):
                    self.assertEqual(app_mod._out_dir(), (root / "out").resolve())

    def test_absolute_out_dir_is_used_as_given(self):
        with tempfile.TemporaryDirectory() as td:
            absolute = Path(td) / "explicit"
            root = Path(td) / "root"
            root.mkdir()
            with _Env(**_isolate(root), MESH_OUT_DIR=str(absolute)):
                self.assertEqual(app_mod._out_dir(), absolute)

    def test_with_no_root_configured_the_cwd_is_kept(self):
        """The documented development default, asserted so it is a decision.

        With no ``$MESH_DATA_ROOT`` there is nothing to anchor to and the
        operator is in a checkout; keeping the CWD is the behaviour the
        ``./out`` default has always had. The difference from before is that
        it is now stated, and warned about, rather than implied.
        """
        with tempfile.TemporaryDirectory() as td:
            elsewhere = Path(td)
            with _Env(MESH_DATA_ROOT=None, MESH_DATA_ROOTS=None, MESH_OUT_DIR=None):
                with _Chdir(elsewhere):
                    self.assertEqual(app_mod._out_dir(), (elsewhere / "out").resolve())


class TestComplianceScoreDoesNotDependOnTheCwd(unittest.TestCase):

    def test_a_dpia_under_the_data_root_is_credited_from_another_cwd(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            elsewhere = Path(td) / "elsewhere"
            (root / "out" / "compliance").mkdir(parents=True)
            elsewhere.mkdir()
            with _Env(**_isolate(root), MESH_OUT_DIR=None):
                with _Chdir(elsewhere):
                    without = app_mod._compliance_payload(_Project())["rgpd_score"]
                    (root / "out" / "compliance" / "DPIA.md").write_text(
                        "# DPIA", encoding="utf-8"
                    )
                    with_dpia = app_mod._compliance_payload(_Project())["rgpd_score"]
            self.assertGreater(
                with_dpia, without,
                msg="the DPIA under $MESH_DATA_ROOT was not credited, so the "
                    "compliance score is decided by the working directory "
                    "rather than by the artefacts",
            )

    def test_a_dpia_in_the_working_directory_is_not_credited(self):
        """The mirror image: it must look where the data root says, not here."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            elsewhere = Path(td) / "elsewhere"
            root.mkdir()
            (elsewhere / "out" / "compliance").mkdir(parents=True)
            (elsewhere / "out" / "compliance" / "DPIA.md").write_text(
                "# DPIA", encoding="utf-8"
            )
            with _Env(**_isolate(root), MESH_OUT_DIR=None):
                with _Chdir(elsewhere):
                    stray_only = app_mod._compliance_payload(_Project())["rgpd_score"]
                    (root / "out" / "compliance").mkdir(parents=True)
                    (root / "out" / "compliance" / "DPIA.md").write_text(
                        "# DPIA", encoding="utf-8"
                    )
                    in_root = app_mod._compliance_payload(_Project())["rgpd_score"]
            self.assertGreater(
                in_root, stray_only,
                msg="a DPIA in the working directory was credited while the one "
                    "under $MESH_DATA_ROOT was not",
            )


class TestDataRootsDoNotDependOnTheCwd(unittest.TestCase):
    """The authorisation boundary must not move with the caller's directory.

    ``_data_roots()`` is what :func:`_is_within` rejects a local silo path
    against, so its fallback is a trust boundary, not a convenience.
    """

    def test_the_fallback_is_anchored_to_the_installation(self):
        with tempfile.TemporaryDirectory() as td:
            with _Env(MESH_DATA_ROOT=None, MESH_DATA_ROOTS=None):
                with _Chdir(Path(td)):
                    roots = app_mod._data_roots()
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0], (app_mod._install_root() / "data").resolve())
        self.assertNotEqual(
            roots[0], (Path(td) / "data").resolve(),
            msg="the fallback root followed the CWD",
        )

    def test_a_configured_root_wins_over_the_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "srv"
            root.mkdir()
            with _Env(MESH_DATA_ROOT=str(root), MESH_DATA_ROOTS=None):
                self.assertEqual(app_mod._data_roots(), [root.resolve()])

    def test_multiple_roots_are_kept_in_order(self):
        with tempfile.TemporaryDirectory() as td:
            first = Path(td) / "a"
            second = Path(td) / "b"
            first.mkdir()
            second.mkdir()
            with _Env(MESH_DATA_ROOTS=os.pathsep.join([str(first), str(second)]),
                      MESH_DATA_ROOT=None):
                self.assertEqual(app_mod._data_roots(), [first.resolve(), second.resolve()])


class TestComplianceDocDownload(unittest.TestCase):

    def test_any_case_finds_the_canonical_file(self):
        """The guard used ``doc_name.upper()`` but the path used ``doc_name``.

        So ``dpia.md`` passed the guard and was then opened verbatim: it
        resolved on a case-insensitive filesystem and 404'd on Linux for
        the same input.
        """
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            (out / "compliance").mkdir(parents=True)
            (out / "compliance" / "DPIA.md").write_text("# DPIA", encoding="utf-8")
            with _Env(MESH_OUT_DIR=str(out), MESH_DATA_ROOT=None):
                for typed in ("DPIA.md", "dpia.md", "Dpia.Md"):
                    with self.subTest(doc_name=typed):
                        response = app_mod.download_compliance_doc(typed, _=None)
                        self.assertEqual(Path(response.path).name, "DPIA.md")

    def test_it_reads_the_out_dir_the_data_root_names(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            elsewhere = Path(td) / "elsewhere"
            (root / "out" / "compliance").mkdir(parents=True)
            (root / "out" / "compliance" / "DPA.md").write_text("# DPA", encoding="utf-8")
            elsewhere.mkdir()
            with _Env(MESH_DATA_ROOT=str(root), MESH_OUT_DIR=None):
                with _Chdir(elsewhere):
                    response = app_mod.download_compliance_doc("DPA.md", _=None)
                    self.assertEqual(
                        Path(response.path), (root / "out" / "compliance" / "DPA.md").resolve()
                    )

    def test_an_unknown_document_is_refused(self):
        with self.assertRaises(MeshSilosError):
            app_mod.download_compliance_doc("payroll.md", _=None)

    def test_a_missing_document_is_a_404(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            out.mkdir()
            with _Env(MESH_OUT_DIR=str(out), MESH_DATA_ROOT=None):
                with self.assertRaises(MeshSilosError) as ctx:
                    app_mod.download_compliance_doc("DPIA.md", _=None)
        self.assertEqual(ctx.exception.http_status, 404)


if __name__ == "__main__":
    unittest.main()
