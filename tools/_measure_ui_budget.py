"""Gate the frontend's per-route JavaScript weight.

The plan's §2.9 item 3 asked for "a per-route performance budget" and assumed
the 520 KB cytoscape chunk was a shared cost that should be route-split so it is
fetched only when the graph is shown. **Measured, that assumption is wrong**: the
chunk is referenced by exactly one HTML file, ``out/map/index.html``. Next's
per-route code splitting already does what the item asked for, and the honest
thing is to correct the plan rather than "fix" something that is not broken.

What the measurement *did* find is the number nobody had: **every route pulls
~835 KB of raw JavaScript before it is interactive**, and ``/map`` pulls 1 458 KB
because of the graph engine. That is the weight a user pays, and it had never
been measured — the plan was quoting the size of *one chunk* as if it were the
page's cost.

The budgeted number is the **gzipped** size, because that is what crosses the
wire. Both are reported; gating on the raw size would budget for a number no
user ever waits for.

Two assertions:

* **per route** — gzipped initial JS (unique chunks referenced by that route's
  HTML) against a ceiling;
* **no leak** — the heavy third-party chunk must stay confined to the routes
  that need it. This is the invariant that makes the first number hold, and it
  is the one a careless refactor breaks.

Run:  python tools/_measure_ui_budget.py
"""

from __future__ import annotations

import gzip
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EXPORT = REPO / "frontend" / "out"

#: Gzipped initial JS per route, in KB. Measured 2026-10-16 (14 routes): the
#: ordinary routes sit between 262 and 280 KB, ``/results`` at 303 KB, and
#: ``/map`` at 454 KB because it renders the graph. The ceiling is set above the
#: worst of each with ~5-10 % headroom, so a dependency pulled into the shared
#: layout fails the build rather than quietly costing every screen a quarter of
#: a megabyte.
_CEILING_KB = 320.0

#: The graph route is allowed more, because it renders a graph.
_CEILING_KB_BY_ROUTE = {"map": 500.0}

#: Chunks that must stay confined to the routes that need them, keyed by a
#: substring of the chunk's content, and the routes allowed to reference them.
#:
#: ``cytoscape`` is the whole graph engine: ~520 KB unminified-by-us. It is
#: referenced by exactly one HTML file today (measured), which is what makes the
#: ``/map`` route no more expensive than the others.
_CONFINED = {"cytoscape": {"map"}}

#: Chunk file names referenced by a route's HTML: ``<script src>`` and the
#: ``<link rel=preload as=script href>`` that Next emits for the same files.
_SCRIPT = re.compile(r'(?:src|href)="(/_next/static/[^"]+\.js)"')


def _routes() -> list[tuple[str, Path]]:
    """``(route, html path)`` for every exported page."""
    found: list[tuple[str, Path]] = []
    for html in sorted(EXPORT.rglob("index.html")):
        rel = html.relative_to(EXPORT).parent.as_posix()
        route = "/" if rel == "." else f"/{rel}"
        found.append((route, html))
    return found


def _chunk_bytes(html: Path) -> tuple[int, int, set[str]]:
    """``(raw, gzipped, chunk names)`` for the chunks one route's HTML loads."""
    refs = set(_SCRIPT.findall(html.read_text(encoding="utf-8")))
    raw = 0
    gzipped = 0
    names: set[str] = set()
    for ref in refs:
        path = EXPORT / ref.lstrip("/")
        if not path.is_file():
            continue
        data = path.read_bytes()
        raw += len(data)
        # mtime=0 so the same input always gzips to the same length: a budget
        # that moves with the clock is not a budget.
        gzipped += len(gzip.compress(data, compresslevel=9, mtime=0))
        names.add(path.name)
    return raw, gzipped, names


def _ceiling_for(route: str) -> float:
    return _CEILING_KB_BY_ROUTE.get(route.strip("/"), _CEILING_KB)


def main() -> int:
    if not EXPORT.is_dir():
        print(f"[ui-budget] SKIP: {EXPORT} does not exist; run `npm run build` first")
        return 0

    routes = _routes()
    if not routes:
        print(f"[ui-budget] FAIL: no exported HTML under {EXPORT}")
        return 1

    measured: list[tuple[str, int, int, set[str]]] = []
    for route, html in routes:
        raw, gzipped, names = _chunk_bytes(html)
        measured.append((route, raw, gzipped, names))

    print(f"[ui-budget] export       : {EXPORT}")
    print(f"[ui-budget] routes       : {len(measured)}")
    print()
    print(f"  {'route':<18} {'raw JS':>10} {'gzipped':>10} {'ceiling':>9}  verdict")
    failures: list[str] = []
    for route, raw, gzipped, _names in sorted(measured, key=lambda r: -r[2]):
        ceiling = _ceiling_for(route)
        kb = gzipped / 1024.0
        verdict = "ok" if kb <= ceiling else "OVER"
        if kb > ceiling:
            failures.append(route)
        print(f"  {route:<18} {raw / 1024.0:>9.1f}K {kb:>9.1f}K "
              f"{ceiling:>8.0f}K  {verdict}")

    # The confinement check: which routes reference a heavy chunk.
    print()
    leaks: list[str] = []
    for needle, allowed in _CONFINED.items():
        carriers: list[str] = []
        for name in sorted({n for _r, _raw, _gz, names in measured for n in names}):
            path = next(
                (p for p in (EXPORT / "_next" / "static" / "chunks").rglob(name)), None
            )
            if path is None or needle not in path.read_text(encoding="utf-8", errors="ignore"):
                continue
            carriers = sorted(r for r, _raw, _gz, names in measured if name in names)
            break
        leaked = [r for r in carriers if r.strip("/") not in allowed]
        status = "ok" if not leaked else "LEAKED"
        print(f"  {needle:<18} carried by {', '.join(carriers) or '(none)':<28} {status}")
        if leaked:
            leaks.append(f"{needle} -> {', '.join(leaked)}")

    print()
    if leaks:
        print(f"[ui-budget] FAIL: heavy chunk not confined: {'; '.join(leaks)}")
        return 1
    if failures:
        print(f"[ui-budget] FAIL: over the per-route gzipped ceiling on "
              f"{', '.join(failures)}")
        return 1
    heaviest = max(measured, key=lambda r: r[2])
    print(f"[ui-budget] PASS: heaviest route {heaviest[0]} at "
          f"{heaviest[2] / 1024.0:.1f} KB gzipped (ceiling {_ceiling_for(heaviest[0]):.0f})")
    print(json.dumps({
        "routes_gzip_kb": {r: round(gz / 1024.0, 1) for r, _raw, gz, _n in measured},
        "ceiling_kb": _CEILING_KB,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
