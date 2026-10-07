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
        --write backend/csp_hashes.json

Run it after ``npm run build``. The backend picks the file up at
startup; without it, ``script-src 'self'`` stands and the UI is
visibly broken rather than silently insecure.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
from pathlib import Path

# Matches a <script> element whose body is inline (no src attribute).
# Deliberately narrow: it requires no attributes at all between the tag
# name and the closing ">", so any external script is skipped.
_INLINE_SCRIPT_RE = re.compile(
    r"<script(?P<attrs>[^>]*?)>(?P<body>.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)


def _is_external(attrs: str) -> bool:
    return "src=" in attrs.lower()


def hashes_for_html(html: str) -> list[str]:
    out: list[str] = []
    for m in _INLINE_SCRIPT_RE.finditer(html):
        if _is_external(m.group("attrs")):
            continue
        body = m.group("body").encode("utf-8")
        digest = hashlib.sha256(body).digest()
        out.append("'sha256-"
                   + base64.b64encode(digest).decode("ascii") + "'")
    return out


def scan(out_dir: Path) -> dict:
    all_hashes: set[str] = set()
    files = 0
    inline_scripts = 0
    for page in sorted(out_dir.rglob("*.html")):
        files += 1
        html = page.read_text(encoding="utf-8", errors="replace")
        hs = hashes_for_html(html)
        inline_scripts += len(hs)
        all_hashes.update(hs)
    return {
        "html_files_scanned": files,
        "inline_scripts_found": inline_scripts,
        "unique_hashes": sorted(all_hashes),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=Path, default=Path("frontend/out"))
    ap.add_argument("--write", type=Path, default=None,
                    help="write the hash list here (JSON)")
    ap.add_argument("--print", action="store_true")
    args = ap.parse_args()

    if not args.out_dir.exists():
        print(f"[csp] no build found at {args.out_dir}", flush=True)
        return 2

    result = scan(args.out_dir)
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