"""Compute CSP hashes for the inline scripts Next emits in a static export.

## Why this exists (v0.6.5)

The backend ships ``script-src 'self'``. A Next.js ``output: export``
build inlines its hydration bootstrap in every HTML file, so the
browser blocked it and the application never hydrated: ``<main>``
stayed at framer-motion's initial ``opacity: 0`` and every route
rendered as a blank page. ``npm run build`` passes, so nothing caught
it — the page is only broken under the server's CSP.

A per-request nonce is the usual answer, but it is impossible here:
the HTML is generated at build time and served as a static file, so
there is no request in which to inject one.

What does work is the CSP ``sha256-...`` source expression, which
matches an inline script by its exact contents. This script extracts
every inline ``<script>`` from the built HTML, hashes each body, and
writes the list for the backend to serve.

Usage::

    python tools/csp_hashes.py --out-dir frontend/out \\
        --write mesh_silos/backend/csp_hashes.json

Run it after ``npm run build``. The backend picks the file up at
startup; without it, ``script-src 'self'`` stands and the UI is
visibly broken rather than silently insecure.

## The hashing itself lives in the package

``mesh_silos/security/csp.py`` owns the one implementation, because the
launcher now needs the same answer at startup — it refuses to serve an export
whose scripts the policy does not cover (``mesh_silos/launcher.py::
_csp_coverage_warning``). Two copies of a security control that can silently
disagree is the exact failure this whole mechanism exists to prevent, so this
file is a thin CLI over that module and nothing more.

Importing rather than re-implementing means the tool needs the package on the
path. ``scripts/build_ui.py`` invokes it with ``sys.executable``, the same
interpreter that runs the build, and CI installs the package before running
it, so that holds at both call sites. The explicit ``sys.path`` insert below
keeps it working from a bare source checkout as well, where ``sys.path[0]``
is ``tools/`` and the repository root would otherwise be missing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# `python tools/csp_hashes.py` puts `tools/` on sys.path, not the repository
# root, so the package is found only because it is installed. The insert makes
# the tool work from a source checkout that has not been installed, which is
# how a contributor first runs it.
_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from mesh_silos.security.csp import scan_export  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out-dir", type=Path, default=Path("frontend/out"))
    ap.add_argument("--write", type=Path, default=None,
                    help="write the hash list here (JSON)")
    ap.add_argument("--print", action="store_true")
    args = ap.parse_args()

    if not args.out_dir.exists():
        print(f"[csp] no build found at {args.out_dir}", flush=True)
        return 2

    result = scan_export(args.out_dir)
    print(f"[csp] scanned {result['html_files_scanned']} html file(s), "
          f"{result['inline_scripts_found']} inline script(s), "
          f"{len(result['unique_hashes'])} unique hash(es)")

    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"[csp] wrote {args.write}")

    if args.print or not args.write:
        for h in result["unique_hashes"]:
            print(f"  {h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
