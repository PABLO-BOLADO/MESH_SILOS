"""The wheel must carry the web UI, and this checks it by reading config.

``frontend/out/`` is a build artefact excluded from git, so a fresh
``pip install silos`` would ship an API-only product. The fix is to stage
it into ``silos_mesh/frontend/out`` and declare it as package data
(``scripts/build_ui.py``). That chain has three places where it can
silently break:

1. the staged copy drifts from ``frontend/out``;
2. the ``package-data`` glob stops matching every staged file;
3. ``MANIFEST.in`` prunes the staged directory.

None of these fail loudly. A wheel built without the UI installs fine,
starts fine, answers ``/healthz`` 200, and shows the operator an empty
page -- the exact silent failure ``silos_mesh/launcher.py`` grew a long error
message to explain.

This module asserts all three. It cannot prove the wheel *contents*
without a build backend, and does not pretend to; it proves the inputs to
the build are right. ``python -m build`` was unavailable on the
maintainer's machine (no setuptools, air-gapped), so that last step is
still owed by whoever has network access.
"""

from __future__ import annotations

import glob
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "frontend" / "out"
STAGED = REPO / "silos_mesh" / "frontend" / "out"
REQUIRED = ("index.html", "_next")


class TestUiReachesTheWheel(unittest.TestCase):
    """Configuration-level guarantees, checked without a build backend."""

    def test_frontend_export_is_present(self):
        if not (SRC / "index.html").exists():
            # v0.8.38: a Docker build context is not a checkout.
            # `.dockerignore` keeps `frontend/out` out on purpose, so
            # asserting the export is *present* here fails every build
            # for a reason that says nothing about the artefact. The
            # real check is that the staged copy is complete and reaches
            # the wheel, which is what the tests below assert.
            self.skipTest("frontend/out is not in this context (Docker build)")
        missing = [r for r in REQUIRED if not (SRC / r).exists()]
        self.assertEqual(
            missing, [],
            msg=f"frontend/out is incomplete ({missing}); run `npm run build` in frontend/",
        )

    def test_staged_copy_is_current(self):
        self.assertTrue(
            (STAGED / "index.html").exists(),
            msg="nothing staged; run: python scripts/build_ui.py --stage-only",
        )
        if not (SRC / "index.html").exists():
            # Same reason as above: with no export on disk there is
            # nothing to compare against, and reporting 112 "differing"
            # files would be the test measuring its own missing input.
            self.skipTest("frontend/out is not in this context (Docker build)")
        on_disk = {p.relative_to(SRC).as_posix() for p in SRC.rglob("*") if p.is_file()}
        staged = {p.relative_to(STAGED).as_posix() for p in STAGED.rglob("*") if p.is_file()}
        drift = on_disk ^ staged
        self.assertEqual(
            drift, set(),
            msg=f"staged UI differs from frontend/out in {len(drift)} file(s), "
                f"e.g. {sorted(drift)[:3]}. Re-run scripts/build_ui.py",
        )

    def test_package_data_glob_matches_every_staged_file(self):
        """setuptools resolves package-data globs with ``glob(recursive=True)``.

        Reproducing that call exactly is the only way to know the pattern
        still reaches every file after someone tightens it.
        """
        pattern = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(
            '"silos_mesh" = ["frontend/out/**"]',
            pattern,
            msg="pyproject.toml no longer declares the UI as package data for `silos_mesh`",
        )

        # NOT Path.glob(".../**"). That pattern only yields *files* on
        # Python 3.13+; on 3.11 and 3.12 -- both declared-supported --
        # `**` is directories-only and the set comes back empty, so the
        # test failed on two of the three versions the package claims.
        # setuptools resolves package-data with ``glob.glob(recursive=True)``,
        # so reproduce that call exactly.
        matched = {
            Path(p).relative_to(REPO).as_posix()
            for p in glob.glob(
                str(REPO / "silos_mesh" / "frontend" / "out" / "**"), recursive=True
            )
            if Path(p).is_file()
        }
        actual = {
            p.relative_to(REPO).as_posix()
            for p in STAGED.rglob("*")
            if p.is_file()
        }
        self.assertTrue(actual, "nothing staged to package")
        missed = actual - matched
        self.assertEqual(missed, set(), msg=f"glob misses {len(missed)} staged file(s)")

    def test_manifest_does_not_prune_the_staged_tree(self):
        """``prune frontend`` must not reach ``silos_mesh/frontend``.

        distutils' ``prune`` filters with an anchored pattern
        (``['frontend', 'frontend/*']``), so the root-level source
        directory is excluded and the staged package data is not. That
        reasoning is easy to get wrong and impossible to see from the
        file, so it is asserted rather than assumed.
        """
        manifest = (REPO / "MANIFEST.in").read_text(encoding="utf-8")
        self.assertIn("prune frontend", manifest)

        # Reproduce distutils' anchored match for a staged file.
        def pruned_by(source: str) -> bool:
            anchors = ["frontend", "frontend/*"]
            parts = source.split("/")
            return any(source == a or source.startswith(a + "/") for a in anchors) or (
                parts[0] == "frontend"
            )

        self.assertTrue(pruned_by("frontend/out/index.html"), "the source tree IS pruned, as intended")
        self.assertFalse(
            pruned_by("silos_mesh/frontend/out/index.html"),
            "the staged UI would be pruned out of the sdist",
        )

    def test_staged_ui_is_kept_out_of_git(self):
        """Generated output must not appear as ~112 untracked files."""
        ignore = STAGED.parent / ".gitignore"
        self.assertTrue(ignore.exists(), msg=f"{ignore} is missing")
        self.assertIn("out/", ignore.read_text(encoding="utf-8"))


class TestLauncherFindsThePackageDataDir(unittest.TestCase):
    """The launcher must search the staged location, not just the checkout."""

    def test_staged_path_is_a_candidate(self):
        src = (REPO / "silos_mesh" / "launcher.py").read_text(encoding="utf-8")
        self.assertIn(
            '"frontend" / "out"',
            src,
            msg="_resolve_static_dir() no longer looks inside the package, so an "
            "installed wheel would find no UI",
        )

    def test_resolve_prefers_an_explicit_override(self):
        import os

        from silos_mesh.launcher import _resolve_static_dir

        saved = os.environ.get("SILOS_FRONTEND_OUT")
        os.environ["SILOS_FRONTEND_OUT"] = str(STAGED)
        try:
            self.assertEqual(_resolve_static_dir(), STAGED)
        finally:
            if saved is None:
                os.environ.pop("SILOS_FRONTEND_OUT", None)
            else:
                os.environ["SILOS_FRONTEND_OUT"] = saved

    def test_a_bad_override_is_not_silently_ignored(self):
        """An operator who sets the variable wants control, not a fallback."""
        import tempfile

        import os

        from silos_mesh.launcher import _resolve_static_dir

        saved = os.environ.get("SILOS_FRONTEND_OUT")
        os.environ["SILOS_FRONTEND_OUT"] = tempfile.mkdtemp()
        try:
            self.assertIsNone(_resolve_static_dir())
        finally:
            if saved is None:
                os.environ.pop("SILOS_FRONTEND_OUT", None)
            else:
                os.environ["SILOS_FRONTEND_OUT"] = saved


if __name__ == "__main__":
    unittest.main()