"""Real artefact generators — Sprint 2 master prompt §9 deliverables.

These complement the basic CSV / Parquet / JSON crosswalk shipped in
0.1. The set covers everything the master prompt §9 lists:

* ``golden_records.csv``        — entities with multi-silo provenance
* ``translation_tables/{concept}.csv`` — enum / code mappings
* ``validation_rules.yaml``     — Great-Expectations-style expectations
* ``fk_candidates.csv``         — structural FK candidates
* ``temporal_windows.csv``      — propagation-lag histograms
* ``executive_summary.html``    — high-level report for stewards
* ``compliance_readiness.html`` — auditor-friendly compliance dashboard
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from typing import Any, Sequence

from ..core import CandidatePair, ColumnRef, EvidenceType


def _esc(value: Any) -> str:
    """HTML-escape a value pulled out of the readiness dict.

    Every string rendered here — control keys, ``why`` notes, evidence
    values, the run note — comes from data, and a compliance artefact
    that lets a control name inject markup is not an artefact a DPO can
    be asked to sign. This module's other writers build rows by
    interpolation; the readiness writer escapes because its inputs are
    the ones that carry free text.
    """
    return escape(str(value), quote=True)


def write_golden_records_csv(
    pairs: Sequence[CandidatePair],
    out_dir: Path,
) -> Path:
    """One row per promoted entity concept with multi-silo provenance.

    Each row is a **connected component** of the promoted pairs: every column
    reachable from another by a chain of promotions ends up in the same
    concept. This is a real union-find closure. The earlier version keyed on
    ``f"{left.column}|{right.column}"`` and its docstring called that a
    transitive closure, which it was not — ``a.email ~ b.email ~ c.email``
    landed in one bucket only because the *names* happened to line up, and a
    chain through differently named columns did not connect at all.

    The component key is the full column identity, ``schema`` included, so
    ``ventas.orders.id`` and ``staging.orders.id`` are two members and never
    fuse by sharing a bare name.

    The closure runs over ``MATCH`` and ``CANDIDATE_LIKELY`` — the same
    subset ``id_crosswalk.csv`` carries. It is deliberately *not* the
    soft-edge-aware model the BI exporters build (``fabric/route_model.py``):
    a golden record says "these columns are the same thing", and a
    ``CANDIDATE_LIKELY`` edge is a real, if weaker, assertion of exactly that.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "golden_records.csv"

    kept = [p for p in pairs if p.promotion in ("MATCH", "CANDIDATE_LIKELY")]

    parent: dict[tuple[str, str, str, str], tuple[str, str, str, str]] = {}

    def find(x: tuple[str, str, str, str]) -> tuple[str, str, str, str]:
        parent.setdefault(x, x)
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:  # path compression
            parent[x], x = root, parent[x]
        return root

    def union(a: tuple[str, str, str, str], b: tuple[str, str, str, str]) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    def key(ref: ColumnRef) -> tuple[str, str, str, str]:
        return (ref.silo, ref.schema, ref.asset, ref.column)

    for p in kept:
        union(key(p.left), key(p.right))

    members: dict[tuple[str, str, str, str], set[tuple[str, str, str, str]]] = defaultdict(set)
    for node in list(parent):
        members[find(node)].add(node)

    best: dict[tuple[str, str, str, str], tuple[str, float]] = {}
    for p in kept:
        root = find(key(p.left))
        promo, score = best.get(root, ("MATCH", 0.0))
        if p.best_score > score or root not in best:
            best[root] = (p.promotion, p.best_score)

    def render(node: tuple[str, str, str, str]) -> str:
        silo, schema, asset, column = node
        return ".".join(part for part in (silo, schema, asset, column) if part)

    rows = []
    for root, cols in members.items():
        promo, score = best.get(root, ("MATCH", 0.0))
        # The smallest member is the concept id: stable across runs, and
        # readable without a lookup table.
        concept_id = min(render(c) for c in cols)
        silos = sorted({silo for silo, _s, _a, _c in cols})
        rows.append(
            [
                concept_id,
                promo,
                f"{score:.3f}",
                len(cols),
                len(silos),
                "|".join(silos),
            ]
        )

    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "concept_id",
                "best_promotion",
                "best_score",
                "n_columns",
                "n_silos",
                "silos",
            ]
        )
        for row in sorted(rows):
            w.writerow(row)
    return out


def _write_group_explanation(path: Path, *, group: str, reason: str) -> Path:
    """Write the file that stops a produced-but-empty directory being mute.

    Rewritten on every run, not only when absent: it states a fact about the
    current version of the writer, and a stale explanation is the same defect as
    a stale comment — the fourth kind of claim this project has had to
    re-measure. It carries no timestamp, so it is byte-reproducible and the
    checksum manifest stays stable.
    """
    path.write_text(
        f"# {group}\n#\n# Written by mesh_silos. {reason}",
        encoding="utf-8",
    )
    return path


def write_translation_tables(
    pairs: Sequence[CandidatePair],
    out_dir: Path,
    *,
    sample_size: int = 1000,
    fetch_values=None,
) -> list[Path]:
    """Write one CSV per concept that has enum-shaped columns.

    If ``fetch_values`` is supplied (callable ``(silo, asset, column) -> Iterable``)
    we sample the values and emit a translation table. Otherwise we
    **explain the empty directory rather than leaving it mute**: a
    ``README.txt`` is written saying what would populate it.

    ### Why the explanation, and not a default provider

    BACK-B3 measured the obvious fix — wire a provider from the value sets the
    profile already holds (`DistSignature.sample_values`, ≤256 per column,
    in-process) and fill the directory by default — and declined it, on numbers:

    * it costs **1.5 %** of a 0.15 s weave (2 tables, 4 070 bytes, 2.2 ms), so
      cost was not the objection;
    * this writer has **no `CType` filter**: it groups every MATCH pair. On the
      synthetic bank that is **19 concepts**, every one of them an identifier
      (`nif_es`, `email`, `phone_e164`, `iban`, a person's name) — a default
      provider would ship NIFs, e-mail addresses and IBANs as an artefact `[M]`;
    * `export` — the documented path on the operator's *own* data — could not
      join in: `weave.json` carries no values (`candidates.json` has no
      `sample_values` key, measured), and serialising them there would be the
      same leak one file earlier. Wiring `verify` alone would make the two
      commands produce different contents, which is the drift
      :mod:`mesh_silos.outputs.artefact_set` exists to prevent.

    So the directory explains itself. `GROUP_EXPLANATION_NAME` is that file, and
    `GET /api/artifacts` does not count it as an artefact of the group — an
    explanation is not a delivery.
    """
    from .artefact_set import GROUP_EXPLANATION_NAME

    out_dir = Path(out_dir)
    translation_dir = out_dir / "translation_tables"
    translation_dir.mkdir(parents=True, exist_ok=True)
    _write_group_explanation(
        translation_dir / GROUP_EXPLANATION_NAME,
        group="translation_tables",
        reason=(
            "Per-concept code mappings (canonical,silo,observed).\n"
            "\n"
            "This directory is created by every run and is populated only when a\n"
            "caller supplies a `fetch_values` provider to\n"
            "`mesh_silos.outputs.real_artefacts.write_translation_tables`. No shipped\n"
            "command passes one: the two `cli.py` call sites pass nothing, so `verify`\n"
            "and `export` leave this directory empty on every project, and\n"
            "`GET /api/artifacts` reports the group as missing rather than claiming\n"
            "it produced something.\n"
            "\n"
            "There is no flag for it, and that is deliberate. Supplying a provider\n"
            "writes raw column values into a CSV, and this writer groups every MATCH\n"
            "pair without a type filter -- on the bundled bank that is 19 concepts,\n"
            "all of them identifiers (NIFs, e-mails, phone numbers, IBANs). Turning\n"
            "that on by default would put personal data in an artefact.\n"
            "\n"
            "WHY THIS FILE EXISTS: an empty directory cannot be told apart from a\n"
            "directory nobody looked at. This is the explanation, and the API does not\n"
            "count it as a translation table.\n"
        ),
    )
    written: list[Path] = []
    if fetch_values is None:
        return written

    # Group MATCHed columns by concept.
    by_concept: dict[str, list[ColumnRef]] = defaultdict(list)
    for p in pairs:
        if p.promotion != "MATCH":
            continue
        key = f"{p.left.column} ↔ {p.right.column}"
        by_concept[key].append(p.left)
        by_concept[key].append(p.right)

    for concept, refs in by_concept.items():
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", concept)[:64]
        path = translation_dir / f"{safe}.csv"
        # Build the crosswalk: for each canonical value, list the per-silo
        # observed values that map to it.
        canonical: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        # Naive identity mapping (no SLM in Sprint 0.2). Each silo
        # contributes its observed values as canonical keys.
        for ref in refs:
            try:
                values = list(fetch_values(ref.silo, ref.asset, ref.column).__iter__())[:sample_size]
            except Exception:
                continue
            for v in values:
                canonical[str(v)][ref.silo].add(str(v))
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["canonical", "silo", "observed"])
            for cval, per_silo in sorted(canonical.items()):
                for silo, observed in sorted(per_silo.items()):
                    w.writerow([cval, silo, "|".join(sorted(observed))])
        written.append(path)
    return written


def write_validation_rules_yaml(pairs: Sequence[CandidatePair], out_dir: Path) -> Path:
    """Great-Expectations-style YAML for the promoted crosswalk.

    The output is consumable by both Great Expectations and Soda Core.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "validation_rules.yaml"

    rules: list[dict] = []
    seen_keys: set[tuple[str, str, str]] = set()
    for p in pairs:
        if p.promotion != "MATCH":
            continue
        key = (p.left.silo, p.left.asset, p.left.column)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        rules.append(
            {
                "expectation_type": "expect_column_values_to_match_regex",
                "silo": p.left.silo,
                "asset": p.left.asset,
                "column": p.left.column,
                "regex": _regex_for(p.left.column),
                "rationale": (f"Matches {p.right.silo}.{p.right.asset}.{p.right.column} (score={p.best_score:.2f})."),
            }
        )
    payload = {
        "version": "0.1",
        "expectations": rules,
    }
    import yaml

    out.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return out


def _regex_for(column: str) -> str:
    """Best-effort regex for a column name. Real implementations profile values."""
    name = column.lower()
    if "email" in name:
        return r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    if "phone" in name or "tel" in name:
        return r"^\+[1-9]\d{6,14}$"
    if "nif" in name or "dni" in name:
        return r"^\d{8}[A-Z]$"
    if "iban" in name:
        return r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$"
    if "bic" in name:
        return r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$"
    return ".*"


def declared_keys_rows(assets: Sequence[Any]) -> list[list[str]]:
    """The primary and foreign keys the *sources themselves* declare.

    One row per key. Empty for a silo whose format has no constraints (CSV,
    JSON, Parquet, XLSX) and for one that was never asked — which is why the
    function is fed ``SiloAsset`` objects rather than file names: an asset
    carries :attr:`~mesh_silos.connectors.base.SiloAsset.has_declared_keys`, the
    flag that separates "no keys" from "no way to know".

    This is the counterpart to ``fk_candidates.csv``, and the two must not be
    confused. That file lists pairs the *profiler* thinks may be a foreign key;
    this one lists keys the *database* says are one. Where a source declares its
    constraints, this is a fact and the other is a hypothesis — and
    :func:`write_fk_candidates_csv` will say which of its rows is which when it
    is given these keys.
    """
    rows: list[list[str]] = []
    for asset in assets:
        silo = getattr(asset, "silo", "")
        schema = getattr(asset, "schema", "")
        name = getattr(asset, "name", "")
        kind = getattr(asset, "kind", "")
        primary = tuple(getattr(asset, "primary_key", ()) or ())
        if primary:
            rows.append(
                [silo, schema, name, kind, "primary", ", ".join(primary), "", "", ""]
            )
        for cols, ref_schema, ref_table, ref_cols in getattr(asset, "foreign_keys", ()) or ():
            rows.append(
                [
                    silo,
                    schema,
                    name,
                    kind,
                    "foreign",
                    ", ".join(cols),
                    ref_schema,
                    ref_table,
                    ", ".join(ref_cols),
                ]
            )
    return rows


DECLARED_KEY_COLUMNS = (
    "silo",
    "schema",
    "asset",
    "kind",
    "key_type",
    "columns",
    "ref_schema",
    "ref_table",
    "ref_columns",
)


def write_declared_key_rows(rows: Sequence[Sequence[str]], out_dir: Path) -> Path:
    """Write pre-computed declared-key rows as ``declared_keys.csv``.

    ``export`` runs without connections, so it reads the rows from the
    ``declared_keys.json`` sidecar :func:`write_declared_keys_json` left beside
    the run rather than re-deriving them. One writer for both paths, so the file
    a ``weave`` writes and the file an ``export`` writes are the same file.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "declared_keys.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(DECLARED_KEY_COLUMNS)
        w.writerows(rows)
    return out


def write_declared_keys_csv(assets: Sequence[Any], out_dir: Path) -> Path:
    """``declared_keys.csv`` — the constraints the sources state about themselves."""
    return write_declared_key_rows(declared_keys_rows(assets), out_dir)


def write_declared_keys_json(assets: Sequence[Any], path: Path) -> Path:
    """The same keys as JSON, as a sidecar for a run.

    Written next to ``weave.json`` so that a later ``export`` — which has the
    pairs but no connections — can still tell a *declared* foreign key from a
    profiled guess. Without this the export could only report hypotheses, which
    is what it did before.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "columns": list(DECLARED_KEY_COLUMNS),
        "rows": declared_keys_rows(assets),
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def declared_fk_set(declared_keys: dict | None) -> set[tuple[str, str, str, str, str, str]]:
    """Index a declared-keys payload for lookup while writing the candidates.

    The key is ``(silo, asset, column, ref_table, ref_column, ref_schema)``.
    Deliberately **not** including a referred *silo*: a foreign key names a
    table in this database, so it is an intra-silo fact by definition. A pair
    that spans two silos can never be "declared", however well it scores, and
    saying otherwise would dress a guess up as a constraint.
    """
    if not declared_keys:
        return set()
    index: set[tuple[str, str, str, str, str, str]] = set()
    columns = list(declared_keys.get("columns") or [])
    rows = declared_keys.get("rows") or []
    if not columns:
        return set()
    pos = {name: i for i, name in enumerate(columns)}
    for row in rows:
        if row[pos.get("key_type", 4)] != "foreign":
            continue
        silo = row[pos["silo"]]
        asset = row[pos["asset"]]
        ref_schema = row[pos.get("ref_schema", 6)]
        ref_table = row[pos.get("ref_table", 7)]
        local = [c.strip() for c in row[pos["columns"]].split(",") if c.strip()]
        referred = [c.strip() for c in row[pos["ref_columns"]].split(",") if c.strip()]
        for lc in local:
            for rc in referred:
                index.add((silo, asset, lc, ref_table, rc, ref_schema))
    return index


def write_fk_candidates_csv(
    pairs: Sequence[CandidatePair],
    out_dir: Path,
    *,
    declared_keys: dict | None = None,
) -> Path:
    """Structural foreign-key candidates.

    ``declared_keys is None`` reproduces the previous output **exactly** — same
    columns, same rows — so a caller that has no key information cannot
    accidentally relabel anything.

    When the declared keys of the run are passed, one column is added and each
    row is marked:

      * ``declared`` — this pair *is* a foreign key the source states. The
        database says so; the profiler merely agrees.
      * ``inferred`` — the profiler's hypothesis, which is every row before.

    Which of the two a reader is looking at changes what they should do with it,
    so the file has to say. A "declared" row can be deployed; an "inferred" row
    needs a human.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "fk_candidates.csv"
    declared = declared_fk_set(declared_keys)
    header = [
        "evidence_type",
        "score",
        "left_silo",
        "left_asset",
        "left_column",
        "right_silo",
        "right_asset",
        "right_column",
    ]
    if declared_keys is not None:
        header.append("declared")
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for p in pairs:
            types = {e.evidence_type for e in p.evidence}
            if EvidenceType.FK_STRUCTURAL not in types and EvidenceType.IDENTIFIER not in types:
                continue
            row = [
                "|".join(sorted(t.value for t in types)),
                f"{p.best_score:.3f}",
                p.left.silo,
                p.left.asset,
                p.left.column,
                p.right.silo,
                p.right.asset,
                p.right.column,
            ]
            if declared_keys is not None:
                # Same silo on both sides, or it cannot be a declared key.
                is_declared = p.left.silo == p.right.silo and (
                    p.left.silo,
                    p.left.asset,
                    p.left.column,
                    p.right.asset,
                    p.right.column,
                    p.right.schema,
                ) in declared
                row.append("declared" if is_declared else "inferred")
            w.writerow(row)
    return out



def write_temporal_windows_csv(pairs: Sequence[CandidatePair], out_dir: Path) -> Path:
    """Propagation-lag histograms for TEMPORAL evidence.

    Without actual date values we emit a histogram per matched date
    column, recorded as one row per (silo, asset, column, bucket).
    The orchestrator can fill the real bucket counts in 0.2 when the
    streaming profiler exposes them.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "temporal_windows.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["silo", "asset", "column", "earliest_seen", "latest_seen", "n_samples"])
        seen = set()
        for p in pairs:
            if EvidenceType.TEMPORAL not in {e.evidence_type for e in p.evidence}:
                continue
            for ref in (p.left, p.right):
                k = (ref.silo, ref.asset, ref.column)
                if k in seen:
                    continue
                seen.add(k)
                w.writerow([*k, "n/a", "n/a", "0"])
    return out


# ---------------------------------------------------------------------------
# HTML reports.
# ---------------------------------------------------------------------------


def write_executive_summary_html(
    pairs: Sequence[CandidatePair],
    out_dir: Path,
    *,
    title: str = "MESH_SILOS — Executive summary",
) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "executive_summary.html"

    by: Counter[str] = Counter(p.promotion for p in pairs)
    silos = sorted({ref.silo for p in pairs for ref in (p.left, p.right)})

    rows = []
    for p in sorted(pairs, key=lambda x: (-x.best_score, x.left.silo, x.right.silo))[:50]:
        rows.append(
            f"<tr><td>{p.left.silo}.{p.left.asset}.{p.left.column}</td>"
            f"<td>↔</td><td>{p.right.silo}.{p.right.asset}.{p.right.column}</td>"
            f"<td>{p.promotion}</td><td>{p.best_score:.2f}</td></tr>"
        )

    body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
  body {{ font-family: ui-sans-serif, system-ui, sans-serif; max-width: 1100px; margin: 24px auto; color: #1f1f1f; }}
  h1 {{ font-size: 22px; }}
  .meta {{ color: #666; font-size: 12px; margin-bottom: 16px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 12px; }}
  th, td {{ border-bottom: 1px solid #e6e6e6; padding: 6px 8px; text-align: left; }}
  th {{ background: #f8f9fa; font-weight: 600; }}
  .badge {{ display: inline-block; padding: 2px 6px; border-radius: 4px; font-weight: 600; font-size: 10px; }}
  .MATCH {{ background: #d1f4dd; color: #0a7d33; }}
  .CANDIDATE_LIKELY {{ background: #fff0c2; color: #946300; }}
  .NO {{ background: #f1f3f4; color: #5f6368; }}
  .EXCLUDED {{ background: #fce8e6; color: #b00020; }}
  .REDUCED {{ background: #e8e0f8; color: #5e35b1; }}
</style>
</head>
<body>
<h1>{title}</h1>
<div classp="meta">
  {len(pairs)} candidate pair(s) across {len(silos)} silo(s). Generated locally; nothing left this machine.
</div>
<h2>Promotion summary</h2>
<ul>
{"".join(f"<li><b>{k}</b>: {v}</li>" for k, v in sorted(by.items()))}
</ul>
<h2>Top 50 pairs by score</h2>
<table>
  <thead><tr><th>Left</th><th></th><th>Right</th><th>Promotion</th><th>Score</th></tr></thead>
  <tbody>
{"".join(rows)}
  </tbody>
</table>
</body>
</html>
"""
    out.write_text(body, encoding="utf-8")
    return out


def write_compliance_readiness_html(
    out_dir: Path,
    *,
    compliance: dict,
    title: str = "MESH_SILOS — Compliance readiness",
) -> Path:
    """Generate a static HTML report of the current compliance posture."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "compliance_readiness.html"

    # v0.7.6 — a framework whose controls were not assessed must not be
    # rendered as "0.0%". A reader cannot tell a failed control from a
    # control nobody measured, and on a compliance report that
    # distinction is the whole point. ``readiness`` supplies
    # ``assessed`` (framework -> bool) and ``not_assessed`` (the list of
    # controls it could not evaluate, with the reason for each).
    assessed = compliance.get("assessed") or {}
    unmeasured = compliance.get("not_assessed") or []
    reasons_by_framework: dict[str, list[str]] = {}
    for item in unmeasured:
        if isinstance(item, dict) and "key" in item:
            framework = str(item["key"]).split(".", 1)[0]
            why = item.get("why") or "not assessed"
            reasons_by_framework.setdefault(framework, []).append(why)

    framework_keys = {
        "RGPD": "rgpd",
        "LOPDGDD": "lopdgdd",
        "EU AI Act": "eu_ai_act",
        "ENS-media": "ens",
    }

    # ``readiness.as_dict()`` publishes ``ens_media_score``, not
    # ``ens_score`` — the framework key and the score key are not the same
    # string for ENS. This writer looked up ``ens_score``, found nothing,
    # and printed "not assessed" for ENS on every run: a control that *was*
    # measured (``ens.integrity_chain``, read from the signed audit log)
    # rendered as one nobody could measure. The score key is named
    # explicitly here, with the old spelling kept as a fallback.
    score_keys = {
        "rgpd": "rgpd_score",
        "lopdgdd": "lopdgdd_score",
        "eu_ai_act": "eu_ai_act_score",
        "ens": "ens_media_score",
    }

    # Per-control rows. ``readiness.as_dict()`` ships every control with its
    # own ``assessed`` flag and its ``why``; without them a control nobody
    # could measure is indistinguishable from one that genuinely failed,
    # and the explanatory note travels nowhere. Older callers that pass a
    # bare score dict leave this empty and fall back to the framework flags.
    control_rows = []
    stats: dict[str, dict[str, object]] = {}
    for control in compliance.get("controls") or []:
        if not isinstance(control, dict) or "key" not in control:
            continue
        key = str(control["key"])
        framework = key.split(".", 1)[0]
        is_assessed = bool(control.get("assessed", True))
        bucket = stats.setdefault(
            framework, {"total": 0, "assessed": 0, "skipped": []}
        )
        bucket["total"] = int(bucket["total"]) + 1
        if is_assessed:
            bucket["assessed"] = int(bucket["assessed"]) + 1
            status = "assessed — passed" if control.get("passed") else \
                     "assessed — failed"
        else:
            bucket["skipped"] = [*list(bucket["skipped"]), key]  # type: ignore[arg-type]
            status = "NOT ASSESSED — excluded from the score"

        evidence = control.get("evidence") or {}
        rendered_evidence = "; ".join(
            f"{_esc(k)}={_esc(v)}" for k, v in evidence.items()
        ) or "—"
        control_rows.append(
            f"<tr><td><code>{_esc(key)}</code></td>"
            f'<td class="status">{_esc(status)}</td>'
            f'<td class="evidence">{_esc(rendered_evidence)}</td>'
            f'<td class="why">{_esc(control.get("why") or "")}</td></tr>'
        )

    rows = []
    for name, score_key in framework_keys.items():
        score = compliance.get(score_keys.get(score_key, f"{score_key}_score"))
        if score is None:
            # Tolerate a dict that carries only the historical spelling.
            score = compliance.get(f"{score_key}_score")
        bucket = stats.get(score_key)
        # A framework counts as partly assessed when it has controls and at
        # least one of them was measured. Collapsing such a framework to
        # "not assessed" throws away a real measurement (``ens.
        # integrity_chain`` is read from the signed log); showing only the
        # percentage would overstate it. So: the number is shown *with* the
        # count of controls behind it, and the excluded ones are named.
        if bucket is not None:
            measured = int(bucket["assessed"])
            total = int(bucket["total"])
        else:
            measured = total = 0
        nothing_measured = (
            measured == 0 and (bucket is not None or not assessed.get(score_key, True))
        )
        if score is None or nothing_measured:
            reasons = reasons_by_framework.get(score_key, [])
            detail = ("; ".join(reasons) if reasons
                      else "no control in this framework could be assessed")
            rows.append(
                f"<tr><td>{name}</td><td>not assessed</td>"
                f'<td style="color:#6b7280;font-size:12px">{_esc(detail)}</td></tr>'
            )
            continue
        if bucket is not None:
            coverage = f"{measured} of {total} control(s) assessed"
            if measured < total:
                coverage += (
                    f'<br><span class="partial">PARTIAL — '
                    f'{_esc(", ".join(bucket["skipped"]))} not assessed, '
                    f"excluded from this score</span>"
                )
        else:
            coverage = ""
        rows.append(
            f"<tr><td>{name}</td><td>{score * 100:.1f}%</td>"
            f'<td class="bar">{coverage}'
            f'<div class="track"><span style="width: {score * 100:.1f}%"></span></div>'
            f"</td></tr>"
        )

    # Why the numbers move between commands. ``_readiness_for_pairs``
    # already writes this note into the dict (mesh_silos/cli.py) and
    # ``readiness.notes`` already spells out the pii_flags asymmetry; the
    # writer dropped both on the floor, so the same weave.json reported
    # 100% under ``mesh_silos verify`` and 60% under ``mesh_silos export`` with no
    # sentence anywhere explaining why. Render what the scorer said.
    scope_note = compliance.get("note")
    run_notes = compliance.get("notes") or {}

    how_to_read = """<h2>How to read this report</h2>
<ul>
  <li><b>assessed</b> — the control was measured against evidence from this run.
      It passes or fails, and it counts towards the score.</li>
  <li><b>NOT ASSESSED</b> — nobody could measure it on this run. The reason is
      printed in full below. Such a control is <b>excluded from the
      denominator</b> and is never counted as a pass.</li>
  <li>A percentage is a weighted pass ratio over the <em>assessed</em> controls
      only. A high score on a framework marked PARTIAL is therefore not a clean
      bill of health — read the coverage column.</li>
  <li>The two commands read different inputs. <code>mesh_silos verify</code> reads the
      live graph: column signatures and the signed audit log.
      <code>mesh_silos export</code> reads only the serialised <code>weave.json</code>,
      which carries neither, so every control that depends on them is reported
      unmet rather than assumed good. The same data can therefore produce two
      different scores; each is honest about what it could see.</li>
</ul>"""

    if scope_note:
        how_to_read += (
            f'<p class="scope"><b>Scope of this run:</b> {_esc(scope_note)}</p>'
        )

    notes_block = ""
    if isinstance(run_notes, dict) and run_notes:
        items = "".join(
            f"<li><b>{_esc(k)}</b>: {_esc(v)}</li>"
            for k, v in sorted(run_notes.items())
        )
        notes_block = f"<h2>Notes from the scoring run</h2><ul>{items}</ul>"

    controls_block = ""
    if control_rows:
        controls_block = f"""<h2>Controls — every one, with its status</h2>
<table>
  <thead><tr><th>Control</th><th>Status</th><th>Evidence</th><th>Why</th></tr></thead>
  <tbody>
{"".join(control_rows)}
  </tbody>
</table>"""

    body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
  body {{ font-family: ui-sans-serif, system-ui, sans-serif; max-width: 880px; margin: 24px auto; color: #1f1f1f; }}
  h1 {{ font-size: 22px; }}
  h2 {{ font-size: 16px; margin-top: 28px; }}
  ul {{ font-size: 13px; line-height: 1.5; }}
  .scope {{ background: #fff8e1; border-left: 3px solid #f0a500; padding: 8px 12px; font-size: 13px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 13px; margin-top: 8px; }}
  th, td {{ border-bottom: 1px solid #e6e6e6; padding: 8px; text-align: left; vertical-align: top; }}
  th {{ background: #f8f9fa; font-weight: 600; }}
  td.bar {{ width: 60%; font-size: 12px; color: #444; }}
  .partial {{ color: #8a5b00; font-weight: 600; }}
  .track {{ background: #f1f3f4; height: 8px; margin-top: 6px; }}
  .track span {{ display: block; height: 8px; background: #16a34a; }}
  td.status {{ font-size: 12px; white-space: nowrap; }}
  td.evidence {{ font-size: 11px; color: #555; }}
  td.why {{ font-size: 12px; color: #333; }}
</style>
</head>
<body>
<h1>{title}</h1>
<p>Designed for (not certified to) the four EU frameworks.</p>
{how_to_read}
<table>
  <thead><tr><th>Framework</th><th>Score</th><th class="bar">Controls assessed / coverage</th></tr></thead>
  <tbody>
{"".join(rows)}
  </tbody>
</table>
{notes_block}
{controls_block}
</body>
</html>
"""
    out.write_text(body, encoding="utf-8")
    return out
