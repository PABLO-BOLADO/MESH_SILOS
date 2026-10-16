#!/usr/bin/env python3
"""Build the Next.js UI and stage it so the wheel actually carries it.

Why this script exists
----------------------
``frontend/out/`` is a *build artefact*: ``frontend/.gitignore`` and the
repo ``.gitignore`` both exclude it, and ``MANIFEST.in`` runs
``prune frontend``. So on a fresh ``pip install silos`` the launcher finds
no UI, prints "API only", and the product has no interface at all — even
though the export is ~2.7 MB of plain HTML/CSS/JS that needs no Node.js
at runtime (every route is prerendered; ``next build`` reports them all as
``○ (Static)``).

The fix is to move that artefact *into the package* at build time::

    frontend/out/  --copy-->  mesh_silos/frontend/out/  --package-data-->  the wheel

``mesh_silos/launcher.py::_resolve_static_dir()`` already searches
``<silos>/frontend/out`` (it is the second entry in its candidate list),
so once the files are staged there, an installed wheel serves the UI with
no change to the launcher and no Node.js on the machine.

Usage::

    python scripts/build_ui.py              # npm run build, then stage
    python scripts/build_ui.py --stage-only # stage an existing frontend/out
    python scripts/build_ui.py --check      # release gate: is it staged?
    python scripts/build_ui.py --allow-install   # also run `npm ci` if needed

Run it **before** ``python -m build``; otherwise the wheel ships without a
UI and the launcher degrades to API-only.
"""

from __future__ import annotations

import argparse
import filecmp
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FRONTEND = REPO / "frontend"
SRC = FRONTEND / "out"
DEST = REPO / "mesh_silos" / "frontend" / "out"
ENTRYPOINT = "index.html"

#: Files that must exist for the staged copy to be a usable UI. A partial
#: export (a failed build that still wrote index.html) is worse than none,
#: because the launcher would mount it and serve a broken page.
REQUIRED = (
    "index.html",
    "login/index.html",
    "map/index.html",
    "_next/static",
)


def _fail(msg: str) -> int:
    print(f"ERROR: {msg}", file=sys.stderr)
    return 1


def _npm(*args: str) -> int:
    npm = shutil.which("npm")
    if npm is None:
        print(
            "ERROR: npm not found on PATH. Node.js 22+ is required to build the UI.",
            file=sys.stderr,
        )
        return 127
    print(f"\n$ npm {' '.join(args)}  (in {FRONTEND})", flush=True)
    return subprocess.call([npm, *args], cwd=str(FRONTEND))


def _describe(d: Path) -> str:
    files = [p for p in d.rglob("*") if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    return f"{len(files)} files, {total / 1024:.1f} KB"


def validate(d: Path) -> int:
    """Refuse to ship an export that cannot serve the UI."""
    if not d.is_dir():
        return _fail(f"{d} does not exist. Run `npm run build` in frontend/.")
    missing = [r for r in REQUIRED if not (d / r).exists()]
    if missing:
        return _fail(
            f"{d} is incomplete - missing: {', '.join(missing)}. "
            "The export did not finish; re-run `npm run build` in frontend/."
        )
    return 0


def _force_rmtree(path: Path) -> None:
    """Remove a tree, surviving Windows' refusal to delete some directories.

    v0.8.15: ``shutil.rmtree(DEST)`` raised ``PermissionError: [WinError 5]
    Acceso denegado`` on this checkout -- the exact command the README tells
    an operator to run. Two things combine: the tree sits under OneDrive,
    whose sync client holds transient handles, and Windows will not unlink a
    directory that anything has open. The failure was total: the staged UI
    stayed at its previous content and the wheel shipped whatever was
    already there, silently, after printing a traceback.

    So: try the clean path first, then clear the read-only bit, then delete
    file by file with the offending directory tolerated, and finally verify
    the tree is really gone rather than assuming ``rmtree`` succeeded.
    """
    import os
    import stat
    import time

    try:
        shutil.rmtree(path)
        return
    except (PermissionError, OSError):
        pass

    def _on_error(func, failed_path, _exc):
        try:
            os.chmod(failed_path, stat.S_IWRITE)
            func(failed_path)
        except OSError:
            pass

    # errors= is Python 3.12+; on_error= is the 3.11 spelling.
    try:
        shutil.rmtree(path, onexc=_on_error)
        return
    except TypeError:
        pass
    except (PermissionError, OSError):
        pass

    shutil.rmtree(path, ignore_errors=True, onerror=_on_error)

    # OneDrive can release a handle a moment after the delete is attempted.
    for _ in range(5):
        if not path.exists():
            return
        time.sleep(0.2)
        shutil.rmtree(path, ignore_errors=True, onerror=_on_error)

    if path.exists():
        raise RuntimeError(
            f"could not replace {path}: the directory is still present after "
            "several attempts. Close anything holding files under it (an "
            "editor, a running server, the OneDrive client) and re-run."
        )


def purge_package_tree() -> int:
    """Clear ``build/lib`` before staging, so nothing survives from a
    previous build.

    ``setuptools`` copies the package into ``build/lib`` and **does not
    remove files that are no longer in the source**. Next.js names its
    per-build directory after a fresh id every build, so every release
    leaves the previous export's chunks sitting in ``build/lib`` and the
    wheel ships a mixture of exports.

    Measured on a real build: the wheel carried **four** build-id
    directories where the export had one, and 129 UI files where the
    staged export had 112 -- 17 of them referenced by no page. The
    frontend gate, the CSP check and the leak scan all passed on it,
    because each of them asked a different question. What ships is not
    what was built, which is the one thing packaging must not get wrong.

    Only ``build/lib`` is removed: it is a generated staging area, it is
    in the repository's ``.gitignore`` (line 2), and setuptools rebuilds
    it from source. ``mesh_silos/frontend/out`` is untouched -- ``stage()``
    owns that one.
    """
    target = REPO / "build" / "lib"
    if not target.exists():
        return 0
    stale = sum(1 for _ in target.rglob("*") if _.is_file())
    _force_rmtree(target)
    print(f"[build-ui] purged {target.relative_to(REPO)} "
          f"({stale} file(s) left over from previous builds)")
    return 0


def stage() -> int:
    rc = validate(SRC)
    if rc:
        return rc
    rc = purge_package_tree()
    if rc:
        return rc
    if DEST.exists():
        _force_rmtree(DEST)
    DEST.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SRC, DEST)
    # Keep the staged copy out of git: it is generated output that would
    # otherwise show up as ~112 untracked files on every `git status`.
    # The repo .gitignore's `frontend/out/` rule is anchored to the root and
    # does not cover this path, so the exclusion is declared next to it.
    (DEST.parent / ".gitignore").write_text(
        "# Staged by scripts/build_ui.py from frontend/out/ for the wheel.\n"
        "# Generated output: never commit it.\n"
        "out/\n",
        encoding="utf-8",
    )
    print(f"[build-ui] staged {_describe(SRC)} -> {DEST.relative_to(REPO)}")
    rc = sync_csp_hashes()
    if rc:
        return rc
    return 0


def sync_csp_hashes() -> int:
    """Regenerate ``mesh_silos/backend/csp_hashes.json`` from the staged UI.

    The CSP allows Next.js's inline bootstrap by exact sha256
    (``mesh_silos/backend/app.py::_DEFAULT_CSP``), so the hashes have to describe the
    bytes that actually ship. Nothing kept them in step: running
    ``tools/_verify_csp.py`` against the current build reported all ten
    routes blocked, because the committed hashes described an older
    export.

    It cannot go in the CI gate, and the reason is the useful part. Next
   .js writes a fresh build-id directory on every build -- measured here,
    ``_7Gu2h-GEmBtkZBDGRf48`` then ``ItbBL9UqQDMqQtCxD6R8J`` for two
    builds of the same commit with nothing changed. The inline bootstrap
    embeds those paths, so the hashes change every build. A committed
    hash file therefore cannot match a fresh build, and checking it in CI
    turns every run red; that was tried and reverted.

    So the hash file is derived at packaging time, from the copy being
    staged, and the only invariant claimed is the one that actually
    holds: the policy ships with the UI it describes. Regenerating it
    dirties a tracked file, which is the honest cost -- the alternative is
    a file that is wrong every time someone rebuilds.
    """
    hashes = REPO / "mesh_silos" / "backend" / "csp_hashes.json"
    before = hashes.read_text(encoding="utf-8") if hashes.is_file() else ""
    rc = subprocess.call(
        [sys.executable, str(REPO / "tools" / "csp_hashes.py"),
         "--out-dir", str(DEST), "--write", str(hashes)],
        cwd=str(REPO),
    )
    if rc != 0:
        print("[build-ui] ERROR: could not regenerate mesh_silos/backend/csp_hashes.json",
              file=sys.stderr)
        return 1
    after = hashes.read_text(encoding="utf-8")
    print(f"[build-ui] CSP hashes {'unchanged' if before == after else 'regenerated'} "
          f"from the staged UI -> {hashes.relative_to(REPO)}")
    return 0


def check() -> int:
    """Release gate: is a complete, current export staged?"""
    if not DEST.is_dir():
        return _fail(
            f"{DEST.relative_to(REPO)} is missing - the wheel would ship with "
            "no UI. Run `python scripts/build_ui.py` before `python -m build`."
        )
    rc = validate(DEST)
    if rc:
        return rc
    if SRC.is_dir():
        cmp = filecmp.dircmp(str(SRC), str(DEST))
        drift = [n for n in cmp.left_only + cmp.diff_files]
        if drift:
            return _fail(
                f"staged UI is stale ({len(drift)} file(s) differ from "
                f"frontend/out, e.g. {drift[:3]}). Re-run "
                "`python scripts/build_ui.py`."
            )
    # v0.8.38: the export is only useful if the policy allows it. A plain
    # `next build` leaves `mesh_silos/backend/csp_hashes.json` describing the
    # *previous* export, and every inline script then gets blocked at
    # runtime -- a blank page, on all ten routes, with no error anywhere.
    #
    # Measured by doing exactly that: rebuild without re-staging, and
    # `tools/_verify_csp.py` reported `/, /login, /silos, /map, /results,
    # /review, /compliance, /audit, /artifacts, /observability` all
    # failing. Nothing warned. `--check` is where the answer belongs,
    # because it already tells the operator to re-stage, and re-staging
    # is what regenerates the hashes.
    if SRC.is_dir() and (REPO / "tools" / "_verify_csp.py").is_file():
        rc = subprocess.call(
            [sys.executable, str(REPO / "tools" / "_verify_csp.py")], cwd=str(REPO)
        )
        if rc != 0:
            return _fail(
                "the CSP does not cover this export -- every inline script "
                "would be blocked at runtime. Re-run "
                "`python scripts/build_ui.py`, which regenerates the hashes "
                "from the staged copy."
            )
    print(f"[build-ui] OK - staged UI is present, current and covered by the CSP ({_describe(DEST)})")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--stage-only",
        action="store_true",
        help="skip npm; stage an already-built frontend/out",
    )
    ap.add_argument(
        "--check",
        action="store_true",
        help="verify the staged export is present and current; do not build",
    )
    ap.add_argument(
        "--allow-install",
        action="store_true",
        help="run `npm ci` if frontend/node_modules is missing (needs network)",
    )
    args = ap.parse_args(argv)

    if args.check:
        return check()

    if not args.stage_only:
        node_modules = FRONTEND / "node_modules"
        if not node_modules.is_dir():
            if not args.allow_install:
                return _fail(
                    "frontend/node_modules is missing. Run "
                    "`cd frontend && npm ci --no-audit --no-fund` first, or "
                    "pass --allow-install to do it here."
                )
            if _npm("ci", "--no-audit", "--no-fund") != 0:
                return 1
        rc = _npm("run", "build")
        if rc != 0:
            return rc

    return stage()


if __name__ == "__main__":
    raise SystemExit(main())
