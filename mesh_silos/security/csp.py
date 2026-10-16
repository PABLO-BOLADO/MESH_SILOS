"""CSP source expressions for a Next.js static export.

## Why this exists

The backend ships `script-src 'self'`. A Next.js `output: export` build inlines
its hydration bootstrap into every HTML file, so the browser blocks it and the
application never hydrates: `<main>` stays at its initial state and **every
route renders "Checking your session…" indefinitely**. Nothing logs an error on
the server — the only signal is a CSP violation in the browser console.

A per-request nonce is the usual answer and it is impossible here: the HTML is
generated at build time and served as a static file, so there is no request in
which to inject one. What works is the CSP `sha256-…` source expression, which
matches an inline script by the exact bytes of its body.

## The one definition of "inline script hash"

This module is the single implementation. It is used by

* `tools/csp_hashes.py` — the build-time CLI that writes
  `mesh_silos/backend/csp_hashes.json` (called by `scripts/build_ui.py`);
* `mesh_silos/launcher.py` — the startup check that refuses to serve a UI whose
  inline scripts the policy does not cover. See
  `mesh_silos/launcher.py::_csp_coverage_warning`.

It was in `tools/` alone until the startup check needed it, and copying the
regex would have meant two definitions of a security control that can silently
disagree — which is precisely the failure mode this file exists to prevent.

Deliberately dependency-free: stdlib only, no FastAPI, no third-party import.
The launcher imports it while the app is being constructed, and the build tool
imports it before the package may be installed at all.
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

#: Matches a `<script>` element; the attrs group tells us whether it is inline.
_INLINE_SCRIPT_RE = re.compile(
    r"<script(?P<attrs>[^>]*?)>(?P<body>.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)

#: A well-formed `sha256-` source expression. Anything that does not match is
#: never echoed into a security header — see `mesh_silos/backend/app.py` note.
SHA256_EXPRESSION_RE = re.compile(r"'sha256-[A-Za-z0-9+/]{43}={0,2}'")


def is_external(attrs: str) -> bool:
    """True when the tag has a ``src=`` — an external script needs no hash."""
    return "src=" in attrs.lower()


def hashes_for_html(html: str) -> list[str]:
    """Every inline ``<script>`` body's CSP source expression, in document order.

    A script with a ``src`` attribute is skipped: the browser fetches it under
    ``script-src 'self'`` and a hash would never be consulted.
    """
    out: list[str] = []
    for match in _INLINE_SCRIPT_RE.finditer(html):
        if is_external(match.group("attrs")):
            continue
        digest = hashlib.sha256(match.group("body").encode("utf-8")).digest()
        out.append("'sha256-" + base64.b64encode(digest).decode("ascii") + "'")
    return out


def scan_export(export_dir: Path | str) -> dict:
    """Hash every inline script in an export.

    Returns ``{"html_files_scanned": int, "inline_scripts_found": int,
    "unique_hashes": list[str]}`` — the same shape `mesh_silos/backend/csp_hashes.json`
    has, so the two are directly comparable.

    Non-UTF-8 bytes are replaced rather than raising: a build that produces one
    odd HTML file should still be measurable, and a replacement character
    changes the hash in a way that surfaces as a mismatch rather than a crash.
    """
    directory = Path(export_dir)
    all_hashes: set[str] = set()
    files = 0
    inline_scripts = 0
    for page in sorted(directory.rglob("*.html")):
        files += 1
        html = page.read_text(encoding="utf-8", errors="replace")
        found = hashes_for_html(html)
        inline_scripts += len(found)
        all_hashes.update(found)
    return {
        "html_files_scanned": files,
        "inline_scripts_found": inline_scripts,
        "unique_hashes": sorted(all_hashes),
    }


def uncovered_hashes(export_dir: Path | str, policy_hashes: list[str]) -> list[str]:
    """Inline-script hashes present in ``export_dir`` but absent from the policy.

    A non-empty result means the browser will block that script, which for
    Next's hydration bootstrap means the interface never becomes interactive.
    Ordered for a stable error message.
    """
    present = set(scan_export(export_dir)["unique_hashes"])
    return sorted(present - set(policy_hashes))
