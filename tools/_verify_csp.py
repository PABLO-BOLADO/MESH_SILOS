"""Prove the CSP does not block the shipped frontend's inline scripts.

For every page the server serves, hash each inline ``<script>`` body and
assert the hash appears in the ``Content-Security-Policy`` header. A
hash the browser would reject is a blank page.

v0.6.5: the backend served ``script-src 'self'`` while a Next.js
``output: export`` build inlines its hydration bootstrap, so the
application never hydrated and every route rendered blank. ``npm run
build`` passed throughout — only running the server revealed it.

A per-request nonce cannot fix this: the HTML is produced at build
time and served as a static file. ``sha256-...`` source expressions
match an inline script by its contents, which survives static hosting.
Regenerate after every frontend build::

    python tools/csp_hashes.py --out-dir frontend/out \\
        --write mesh_silos/backend/csp_hashes.json
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

os.environ["MESH_ALLOW_NETWORK"] = "1"
os.environ["MESH_AUTH_DB"] = str(
    Path(tempfile.mkdtemp(prefix="csp-")) / "auth.sqlite")
os.environ["MESH_BOOTSTRAP_USER"] = "csp"
os.environ["MESH_BOOTSTRAP_PASSWORD"] = "csp-password-123"
os.environ["MESH_API_SECRET"] = "csp-secret"
os.environ["MESH_LLM_DISABLED"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from mesh_silos.backend.app import _CSP_SCRIPT_HASHES, app  # noqa: E402
from mesh_silos.launcher import _mount_static  # noqa: E402

_INLINE_RE = re.compile(
    r"<script(?P<attrs>[^>]*?)>(?P<body>.*?)</script>", re.DOTALL | re.I)

PAGES = ["/", "/login", "/silos", "/map", "/results", "/review",
         "/compliance", "/audit", "/artifacts", "/observability"]


def main() -> int:
    out = REPO / "frontend" / "out"
    if not (out / "index.html").exists():
        print("FAIL: frontend/out not built. Run `npm run build` first.")
        return 2

    print(f"hashes loaded into the CSP: {len(_CSP_SCRIPT_HASHES)}")
    if not _CSP_SCRIPT_HASHES:
        print("FAIL: no CSP hashes loaded. Run tools/csp_hashes.py.")
        return 1

    _mount_static(out)
    failures: list[str] = []

    with TestClient(app) as c:
        for path in PAGES:
            r = c.get(path)
            if r.status_code != 200:
                print(f"  [FAIL] {path:16s} HTTP {r.status_code}")
                failures.append(path)
                continue
            csp = r.headers.get("content-security-policy", "")
            in_csp = set(re.findall(r"'sha256-[A-Za-z0-9+/=]+'", csp))
            inline = [m for m in _INLINE_RE.finditer(r.text)
                      if "src=" not in m.group("attrs").lower()]
            missing = [
                "'sha256-" + base64.b64encode(hashlib.sha256(
                    m.group("body").encode("utf-8")).digest()).decode() + "'"
                for m in inline
                if "'sha256-" + base64.b64encode(hashlib.sha256(
                    m.group("body").encode("utf-8")).digest()).decode() + "'"
                not in in_csp
            ]
            ok = not missing
            if not ok:
                failures.append(path)
            print(f"  [{'OK ' if ok else 'FAIL'}] {path:16s} "
                  f"inline={len(inline):3d} csp_hashes={len(in_csp):3d} "
                  f"blocked={len(missing)}")

        src = re.search(r"script-src ([^;]+);",
                        c.get("/").headers.get("content-security-policy", ""))
        script_src = src.group(1) if src else ""
        print()
        print(f"script-src: {script_src.count(chr(39) + 'sha256-')} sha256 "
              f"hashes, unsafe-inline present: "
              f"{'unsafe-inline' in script_src}")
        if "unsafe-inline" in script_src:
            failures.append("script-src relaxed to unsafe-inline")
        if "'self'" not in script_src:
            failures.append("script-src lost 'self'")

    print()
    print("=" * 62)
    if failures:
        print("FAILURES: " + ", ".join(failures))
        print("Regenerate: python tools/csp_hashes.py --out-dir frontend/out "
              "--write mesh_silos/backend/csp_hashes.json")
        return 1
    print("EVERY INLINE SCRIPT IS UNBLOCKED AND THE POLICY STAYS STRICT")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())