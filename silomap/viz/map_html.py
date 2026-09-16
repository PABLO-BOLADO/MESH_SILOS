"""Self-contained interactive map of the evidence graph.

The brief asks for two things:

  * A *bundled* Cytoscape.js front-end in Sprint 5.
  * A *self-contained* HTML+SVG fallback usable today.

This module produces the fallback. It is intentionally minimal — a
single ``<svg>`` you can open with ``file://`` and that needs no
server, no CDN, no JavaScript. Every node is a (silo, asset, column)
triple; every edge is a promoted match.

The output is also accessible: nodes include ``<title>`` tooltips and
the legend is real HTML text, not an image.
"""

from __future__ import annotations

import html
import json
import math
from collections import defaultdict
from pathlib import Path

from ..core import CandidatePair


_PROMOTION_STYLE = {
    "MATCH":           {"color": "#0a7d33", "width": 3.0, "dash": ""},
    "CANDIDATE_LIKELY": {"color": "#c98700", "width": 1.8, "dash": "4 3"},
    "NO":              {"color": "#9aa0a6", "width": 0.6, "dash": "1 4"},
    "REDUCED":         {"color": "#5e35b1", "width": 1.4, "dash": "2 2"},
    "EXCLUDED":        {"color": "#b00020", "width": 2.4, "dash": "6 3"},
}


def write_map_html(
    pairs: list[CandidatePair],
    out_path: Path,
    *,
    title: str = "silomap — evidence map",
) -> Path:
    """Write a self-contained HTML+SVG file to ``out_path``."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # ---- 2. layout: silos on a circle, assets under each silo ----------
    silos = sorted({p.left.silo for p in pairs} | {p.right.silo for p in pairs})
    n_silos = max(1, len(silos))
    cx, cy, radius = 480, 360, 260
    silo_pos = {}
    for i, s in enumerate(silos):
        angle = (2 * math.pi * i / n_silos) - math.pi / 2
        silo_pos[s] = (cx + radius * math.cos(angle), cy + radius * math.sin(angle))

    # Group edges by (silo_a, silo_b) so we draw them between silo anchors.
    inter_silo_edges: dict[tuple[str, str], list[CandidatePair]] = defaultdict(list)
    for p in pairs:
        a, b = sorted([p.left.silo, p.right.silo])
        inter_silo_edges[(a, b)].append(p)

    svg_parts = [_svg_header(title)]

    # Legend
    svg_parts.append(_legend())

    # Silos
    for s, (x, y) in silo_pos.items():
        svg_parts.append(_silo_node(x, y, s))

    # Edges between silos (aggregate counts)
    for (a, b), ps in sorted(inter_silo_edges.items()):
        x1, y1 = silo_pos[a]
        x2, y2 = silo_pos[b]
        n = len(ps)
        match_n = sum(1 for p in ps if p.promotion() == "MATCH")
        color = "#0a7d33" if match_n else "#c98700"
        width = 1.0 + min(6.0, match_n)
        svg_parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{color}" stroke-width="{width:.1f}" opacity="0.7">'
            f"<title>{html.escape(a)} ↔ {html.escape(b)}: {match_n} MATCH / {n} total</title>"
            f"</line>"
        )

    # Per-column nodes laid out under each silo
    column_nodes = _build_column_nodes(pairs, silo_pos)
    for (silo, asset, col), (x, y) in column_nodes.items():
        svg_parts.append(_column_node(x, y, silo, asset, col))

    # Per-pair edges (MATCH only, to keep it readable)
    for p in pairs:
        if p.promotion() != "MATCH":
            continue
        n1 = (p.left.silo, p.left.asset, p.left.column)
        n2 = (p.right.silo, p.right.asset, p.right.column)
        if n1 not in column_nodes or n2 not in column_nodes:
            continue
        x1, y1 = column_nodes[n1]
        x2, y2 = column_nodes[n2]
        style = _PROMOTION_STYLE[p.promotion()]
        rationale = "; ".join(e.rationale for e in p.evidence[:2])
        svg_parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{style["color"]}" stroke-width="{style["width"]}" '
            f'stroke-dasharray="{style["dash"]}" opacity="0.85">'
            f"<title>{html.escape(rationale)}</title></line>"
        )

    svg_parts.append("</svg>")
    svg = "\n".join(svg_parts)

    # Build the final HTML
    summary = _summary(pairs)
    html_doc = _HTML_TEMPLATE.format(
        title=html.escape(title),
        summary=summary,
        svg=svg,
        silo_count=len(silos),
        pair_count=len(pairs),
    )

    out_path.write_text(html_doc, encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# Layout helpers.
# ---------------------------------------------------------------------------


def _build_column_nodes(
    pairs: list[CandidatePair],
    silo_pos: dict[str, tuple[float, float]],
) -> dict[tuple[str, str, str], tuple[float, float]]:
    """Lay columns out under their silo anchor in a small grid."""
    by_silo: dict[str, list[tuple[str, str]]] = defaultdict(list)
    seen: set[tuple[str, str, str]] = set()
    for p in pairs:
        for ref in (p.left, p.right):
            key = (ref.silo, ref.asset, ref.column)
            if key in seen:
                continue
            seen.add(key)
            by_silo[ref.silo].append((ref.asset, ref.column))

    out: dict[tuple[str, str, str], tuple[float, float]] = {}
    for silo, items in by_silo.items():
        sx, sy = silo_pos[silo]
        # Lay columns on a half-arc below the silo
        n = len(items)
        for i, (asset, col) in enumerate(items):
            if n == 1:
                dx, dy = 0, 80
            else:
                t = i / (n - 1)
                angle = -math.pi / 2 + (math.pi * 0.85) * (t - 0.5)
                dx = 70 * math.cos(angle)
                dy = 80 + 30 * math.sin(angle)
            out[(silo, asset, col)] = (sx + dx, sy + dy)
    return out


def _silo_node(x: float, y: float, silo: str) -> str:
    return (
        f'<g class="silo">'
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="34" fill="#0b3954" stroke="#fff" stroke-width="2"/>'
        f'<text x="{x:.1f}" y="{y + 5:.1f}" text-anchor="middle" fill="#fff" '
        f'font-family="Helvetica,Arial,sans-serif" font-weight="700" font-size="14">'
        f'{html.escape(silo)}</text>'
        f"</g>"
    )


def _column_node(x: float, y: float, silo: str, asset: str, col: str) -> str:
    label = f"{asset}.{col}"
    if len(label) > 22:
        label = label[:19] + "…"
    return (
        f'<g class="column">'
        f'<rect x="{x - 60:.1f}" y="{y - 12:.1f}" width="120" height="24" rx="4" '
        f'fill="#f1f6f9" stroke="#0b3954" stroke-width="1"/>'
        f'<text x="{x:.1f}" y="{y + 4:.1f}" text-anchor="middle" '
        f'font-family="Helvetica,Arial,sans-serif" font-size="11" fill="#0b3954">'
        f'{html.escape(label)}</text>'
        f"<title>{html.escape(silo)} / {html.escape(asset)} / {html.escape(col)}</title>"
        f"</g>"
    )


def _svg_header(title: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 720" '
        'preserveAspectRatio="xMidYMid meet" width="100%" height="720">'
        f'<title>{html.escape(title)}</title>'
        '<rect width="960" height="720" fill="#ffffff"/>'
    )


def _legend() -> str:
    items = []
    y = 24
    for label, color in [
        ("MATCH", "#0a7d33"),
        ("CANDIDATE_LIKELY", "#c98700"),
        ("REDUCED (Art. 9)", "#5e35b1"),
        ("EXCLUDED", "#b00020"),
    ]:
        items.append(
            f'<rect x="20" y="{y - 9}" width="14" height="14" fill="{color}"/>'
            f'<text x="40" y="{y + 2}" font-family="Helvetica,Arial,sans-serif" '
            f'font-size="12" fill="#222">{html.escape(label)}</text>'
        )
        y += 22
    return f'<g class="legend">{"".join(items)}</g>'


def _summary(pairs: list[CandidatePair]) -> str:
    by: dict[str, int] = defaultdict(int)
    for p in pairs:
        by[p.promotion()] += 1
    rows = "".join(
        f"<li><b>{k}</b>: {v}</li>" for k, v in sorted(by.items())
    )
    return f"<ul>{rows}</ul>" if rows else "<p><em>No pairs.</em></p>"


# ---------------------------------------------------------------------------
# HTML skeleton.
# ---------------------------------------------------------------------------


_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="generator" content="silomap 0.1.0">
<meta name="robots" content="noindex">
<style>
  html, body {{ margin: 0; padding: 0; background: #fafbfc; color: #1f1f1f; }}
  header {{
    padding: 16px 24px; border-bottom: 1px solid #e6e6e6;
    background: #0b3954; color: #fff;
  }}
  header h1 {{ margin: 0; font-size: 18px; font-family: Helvetica, Arial, sans-serif; }}
  header p {{ margin: 4px 0 0; opacity: 0.8; font-size: 12px; }}
  main {{ display: grid; grid-template-columns: 280px 1fr; }}
  aside {{ padding: 16px 20px; border-right: 1px solid #e6e6e6; font-size: 13px; }}
  aside ul {{ padding-left: 18px; }}
  section {{ padding: 12px; }}
  footer {{ padding: 12px 24px; border-top: 1px solid #e6e6e6; font-size: 11px; color: #666; }}
  svg {{ background: #fff; border: 1px solid #e6e6e6; border-radius: 4px; }}
</style>
</head>
<body>
<header>
  <h1>{title}</h1>
  <p>{pair_count} candidate pair(s) across {silo_count} silo(s). Generated locally; no data left this machine.</p>
</header>
<main>
  <aside>
    <h2 style="margin-top:0; font-size:14px;">Promotion summary</h2>
    {summary}
    <p style="margin-top:16px;">Promotion rules (MASTER_PROMPT §6): strong evidence ≥1 ⇒ MATCH; medium ≥2 ⇒ CANDIDATE_LIKELY; otherwise NO.</p>
  </aside>
  <section>
    {svg}
  </section>
</main>
<footer>
  silomap {version} — EUPL-1.2 — designed for RGPD / LOPDGDD / EU AI Act / ENS-media.
  See <code>docs/MASTER_PROMPT.md</code> for the rules this artefact was generated under.
</footer>
</body>
</html>
""".replace("{version}", "0.1.0")