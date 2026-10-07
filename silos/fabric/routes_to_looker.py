"""Looker exporter — the crosswalk as a LookML project.

What is generated
-----------------
A LookML project directory, in the layout Looker itself uses::

    looker/
      silos.project.lkml                    # project + model
      model/silos.model.lkml
      views/silos_crosswalk.view.lkml       # the crosswalk, long form
      views/<silo>_<asset>.view.lkml        # one per silo asset
      explores/silos_crosswalk.explore.lkml
      explores/<silo>_<asset>.explore.lkml
      connections/silos.connection.lkml

The crosswalk becomes:

- ``silos_crosswalk`` — the base view: one row per promoted pair with
  the content-detected ctype and PII level on both sides,
- one view per ``(silo, asset)`` the crosswalk touched, exposing the
  promoted columns as dimensions,
- a ``join_one`` from the crosswalk to each silo view on the
  ``(silo, asset, column)`` triple, once for the *left* side of a pair
  and once for the *right*, so one explore row carries both ends and the
  score that justified the link,
- one explore per silo view, joined back to the crosswalk, so a steward
  can ask which pairs a column appears in and how strong they are.

Why YAML, and why it parses
----------------------------
LookML is YAML-shaped but not YAML: ``{{ }}`` templates are not YAML, and
a bare ``yes`` is a YAML 1.1 boolean. Rather than hand-rolling text that
happens to look right, this module builds Python dicts and dumps them
with ``yaml.safe_dump``. Two consequences worth stating:

- every ``.lkml`` written here round-trips through ``yaml.safe_load``,
  which the unit tests assert, and
- Looker reads LookML after a YAML pre-pass, so a file ``safe_load``
  accepts is a file Looker can tokenise.

Booleans are emitted as ``true``/``false``. Looker has accepted those
since 6.x (``yes``/``no`` are still valid but deprecated).

Target: Looker >= 7.x.
"""

from __future__ import annotations

import csv as csv_mod
import json
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..core import CandidatePair
from ._crosswalk import (
    CROSSWALK_COLUMNS,
    NUMERIC_RELATION_COLUMNS,
    RELATION_COLUMNS,
    Crosswalk,
    Relation,
    build_crosswalk,
    crosswalk_rows,
    relation_rows,
    slug,
)

__all__ = ["build_lookml", "write_lookml_project", "CROSSWALK_VIEW", "view_name_for"]

#: Name of the crosswalk view/explore. A constant, not a slug of
#: ``SilosCrosswalk`` — every ``${silos_crosswalk.*}`` reference in the
#: joins has to match it exactly, and deriving it twice invites drift.
CROSSWALK_VIEW = "silos_crosswalk"

#: Looker dimension type for a content-detected ctype. Identifiers stay
#: ``string``: Looker renders ids as text and a numeric id silently eats
#: the leading zeros that ``nif_pt`` and ``iso_country`` depend on.
_LOOKER_TYPES: dict[str, str] = {
    "amount": "number",
    "numeric": "number",
    "datetime": "time",
    "date": "time",
    "boolean": "yesno",
}


def _looker_type(ctype: str | None) -> str:
    return _LOOKER_TYPES.get(ctype or "", "string")


def view_name_for(rel: Relation) -> str:
    return slug(f"{rel.silo}_{rel.asset}")


def _siloview_block(rel: Relation) -> dict[str, Any]:
    """A Looker view over one silo asset's promoted columns."""
    view_name = view_name_for(rel)
    dimensions: list[dict[str, Any]] = []

    # The columns the crosswalk promoted, one dimension each. The
    # `_value` half is the Looker convention that lets a dimension be
    # filtered (zebra-striped) independently of its rendered value.
    for col in rel.columns:
        key = slug(col.column)
        note = f"silos crosswalk: {col.promotion} on {rel.qualified}.{col.column}"
        if col.ctype:
            note += f" (ctype={col.ctype})"
        if col.pii:
            note += f" (pii={col.pii})"
        dimensions.append(
            {
                "name": key,
                "label": col.column,
                "description": note,
                "type": _looker_type(col.ctype),
                "hidden": False,
            }
        )
        dimensions.append(
            {
                "name": f"{key}_value",
                "label": f"{col.column} (value)",
                "description": f"Value-form of {col.column}, for conditional formatting.",
                "type": _looker_type(col.ctype),
                "hidden": True,
            }
        )

    # The per-relation metadata columns. ``silo``/``asset``/``column_name``
    # are what the crosswalk joins reference, so they must exist as
    # dimensions even though they are constant within the view.
    for name, label, description in RELATION_COLUMNS:
        dimensions.append(
            {
                "name": slug(name),
                "label": label,
                "description": description,
                "type": "number" if name in NUMERIC_RELATION_COLUMNS else "string",
                # The promoted-column dimensions above already show the
                # ctype/PII per row; these duplicates stay out of the
                # field list unless someone is building the relation table
                # as a standalone view.
                "hidden": name not in ("silo", "asset", "column_name"),
            }
        )

    return {
        "view": view_name,
        "label": rel.qualified,
        "description": (
            f"Columns of {rel.qualified} that the silos crosswalk promoted, with the "
            "content-detected ctype and PII level."
        ),
        "sql_table_name": rel.key,
        "dimensions": dimensions,
        "measures": [
            {
                "name": "crosswalk_column_count",
                "label": "Crosswalk Columns",
                "description": "Columns of this asset that reached the crosswalk.",
                "type": "count_distinct",
                "sql": "COUNT(DISTINCT ${column_name})",
            },
            {
                "name": "match_score_sum",
                "label": "Sum of Best Scores",
                "description": "Total crosswalk strength of this asset's columns.",
                "type": "sum",
                "sql": "${best_score}",
            },
        ],
    }


def _crosswalk_view(cw: Crosswalk) -> dict[str, Any]:
    dimensions: list[dict[str, Any]] = []
    for name, _dax, description in CROSSWALK_COLUMNS:
        key = slug(name)
        dimensions.append(
            {
                "name": key,
                "label": name,
                "description": description,
                "type": "number" if name == "best_score" else "string",
                # The _silo/_asset/_column keys are join plumbing, not
                # something a steward should drag onto a tile.
                "hidden": name.endswith(("_silo", "_asset", "_column")),
            }
        )
        dimensions.append(
            {
                "name": f"{key}_value",
                "label": f"{name} (value)",
                "description": f"Value-form of {name}, for conditional formatting.",
                "type": "number" if name == "best_score" else "string",
                "hidden": True,
            }
        )
    return {
        "view": CROSSWALK_VIEW,
        "label": "silos_crosswalk",
        "description": (
            "One row per promoted crosswalk pair, as decided by the silos master "
            "prompt §6 algorithm. Evidence is attached, not flattened away."
        ),
        "sql_table_name": CROSSWALK_VIEW,
        "dimensions": dimensions,
        "measures": [
            {
                "name": "paired_columns",
                "label": "Paired Columns",
                "description": "Distinct promoted column pairs.",
                "type": "count_distinct",
                "sql": "COUNT(DISTINCT ${pair_key})",
            },
            {
                "name": "match_count",
                "label": "MATCH Pairs",
                "description": "Pairs promoted to MATCH.",
                "type": "count",
                "sql": "COUNT(*) ${promotion} = 'MATCH'",
            },
            {
                "name": "average_best_score",
                "label": "Average Best Score",
                "description": "Mean of the strongest evidence score per pair.",
                "type": "average",
                "sql": "${best_score}",
            },
        ],
    }


def _crosswalk_explore(cw: Crosswalk) -> dict[str, Any]:
    """The crosswalk explore, joined to the silo views its MATCH pairs reach.

    Only relations that a MATCH pair actually joins get a join here. A
    CANDIDATE_LIKELY pair would join too, but it has not been confirmed
    — putting it in an explore silently filters every query built on
    that explore by an unreviewed assumption. Those pairs stay in the
    base view, where a steward sees the score and decides.

    Each joined view appears twice — once for the pair's left column and
    once for its right — because a pair names both ends, and a steward
    looking at a crosswalk row wants to see what it landed on as well as
    where it came from.
    """
    sides: dict[str, set[str]] = {}
    for edge in cw.join_edges:
        sides.setdefault(edge.left.table, set()).add("left")
        sides.setdefault(edge.right.table, set()).add("right")

    joins: list[dict[str, Any]] = []
    for rel in cw.relations:
        for side in sorted(sides.get(rel.key, ())):
            view_name = view_name_for(rel)
            joins.append(
                {
                    f"join_one_{side}": view_name,
                    "on": (
                        f"${{{CROSSWALK_VIEW}.{side}_silo}} = {view_name}.silo "
                        f"and ${{{CROSSWALK_VIEW}.{side}_asset}} = {view_name}.asset "
                        f"and ${{{CROSSWALK_VIEW}.{side}_column}} = {view_name}.column_name"
                    ),
                    "relationship": "many_to_one",
                    "sql_on": (
                        f"${{{CROSSWALK_VIEW}.{side}_column}} = {view_name}.column_name"
                    ),
                    "sql_foreign_key": f"${{{CROSSWALK_VIEW}.{side}_column}}",
                    "sql_conditions": (
                        f"${{{CROSSWALK_VIEW}.{side}_silo}} = {view_name}.silo "
                        f"and ${{{CROSSWALK_VIEW}.{side}_asset}} = {view_name}.asset"
                    ),
                }
            )
    return {
        "explore": CROSSWALK_VIEW,
        "label": "Silos Crosswalk",
        "description": (
            "The promoted crosswalk, joined to every silo view a MATCH pair "
            "reached — once per side of each pair. One row per pair, with both "
            "columns and the evidence behind the promotion."
        ),
        "joins": joins,
    }


def _silo_explore(rel: Relation) -> dict[str, Any]:
    """One silo view as an explore, joined back to the crosswalk."""
    view_name = view_name_for(rel)
    return {
        "explore": view_name,
        "label": rel.qualified,
        "description": (
            f"{rel.qualified} columns promoted by the silos crosswalk, joined back to "
            "the crosswalk for the score and evidence behind each pair."
        ),
        "joins": [
            {
                "join_one": CROSSWALK_VIEW,
                "on": (
                    f"${{{view_name}.silo}} = ${{{CROSSWALK_VIEW}.left_silo}} "
                    f"and ${{{view_name}.asset}} = ${{{CROSSWALK_VIEW}.left_asset}} "
                    f"and ${{{view_name}.column_name}} = ${{{CROSSWALK_VIEW}.left_column}}"
                ),
                "relationship": "one_to_many",
                "sql_on": (
                    f"${{{view_name}.column_name}} = ${{{CROSSWALK_VIEW}.left_column}}"
                ),
                "sql_foreign_key": f"${{{view_name}.column_name}}",
                "sql_conditions": (
                    f"${{{CROSSWALK_VIEW}.left_silo}} = ${{{view_name}.silo}} "
                    f"and ${{{CROSSWALK_VIEW}.left_asset}} = ${{{view_name}.asset}}"
                ),
            }
        ],
    }


def build_lookml(cw: Crosswalk) -> dict[str, dict[str, Any]]:
    """Return the LookML as ``{relative_filename: lkml_document}``.

    Each document is a plain dict, so the caller can dump it with
    ``yaml.safe_dump`` and tests can assert on it without touching disk.
    """
    views: dict[str, dict[str, Any]] = {
        f"views/{CROSSWALK_VIEW}.view.lkml": _crosswalk_view(cw),
    }
    explores: dict[str, dict[str, Any]] = {
        f"explores/{CROSSWALK_VIEW}.explore.lkml": _crosswalk_explore(cw),
    }
    for rel in cw.relations:
        view_name = view_name_for(rel)
        views[f"views/{view_name}.view.lkml"] = _siloview_block(rel)
        explores[f"explores/{view_name}.explore.lkml"] = _silo_explore(rel)

    model = {
        "model": "silos",
        "label": "Silos (master prompt §9)",
        "connection": "silos",
        "include": ["views/*.view.lkml", "explores/*.explore.lkml"],
        "explore": [CROSSWALK_VIEW] + [view_name_for(r) for r in cw.relations],
    }

    connection = {
        "connection": "silos",
        "label": "Silos silos (SQL)",
        # PLACEHOLDER. SILOS does not know where these tables live. The
        # manifest.json next to the project says so too.
        "dialect_name": "snowflake",
        "schema": "PUBLIC",
        "sql_table": [{"sql_table_name": CROSSWALK_VIEW, "connection_name": "silos"}]
        + [{"sql_table_name": rel.key, "connection_name": "silos"} for rel in cw.relations],
    }

    project = {
        "project": "silos_crosswalk",
        "label": "Silos crosswalk",
        "models": ["silos"],
    }

    return {
        "silos.project.lkml": project,
        "model/silos.model.lkml": model,
        "connections/silos.connection.lkml": connection,
        **views,
        **explores,
    }


def _dump(payload: Any) -> str:
    import yaml

    # A wide line budget so sql_on / sql_conditions are not folded
    # mid-expression. PyYAML still emits valid YAML either way, but long
    # single-line joins read far better in a diff.
    return yaml.safe_dump(
        payload,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=4096,
    )


def write_lookml_project(
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
) -> dict[str, Path]:
    """Build the LookML project under ``out_dir/looker``.

    Also writes the CSV extracts the views name via ``sql_table_name``,
    so an operator has real rows to point the connection at.
    """
    out_dir = Path(out_dir)
    looker_dir = out_dir / "looker"
    looker_dir.mkdir(parents=True, exist_ok=True)
    cw = build_crosswalk(pairs, include=include)

    with (looker_dir / f"{CROSSWALK_VIEW}.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv_mod.DictWriter(fh, fieldnames=[c[0] for c in CROSSWALK_COLUMNS])
        writer.writeheader()
        writer.writerows(crosswalk_rows(cw))
    for rel in cw.relations:
        with (looker_dir / f"{view_name_for(rel)}.csv").open(
            "w", encoding="utf-8", newline=""
        ) as fh:
            writer = csv_mod.DictWriter(fh, fieldnames=[c[0] for c in RELATION_COLUMNS])
            writer.writeheader()
            writer.writerows(relation_rows(rel))

    written: dict[str, Path] = {}
    for name, payload in build_lookml(cw).items():
        path = looker_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_dump(payload), encoding="utf-8")
        written[name] = path

    manifest = looker_dir / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "generator": "silos.fabric.routes_to_looker",
                "tool": "Looker >= 7.x (LookML)",
                "files": sorted(written),
                "dialect": "snowflake",
                "dialect_note": (
                    "PLACEHOLDER. SILOS does not know where these tables live; "
                    "change dialect_name/schema in connections/silos.connection.lkml."
                ),
                "sql_table_names": "silo/asset keys, e.g. 'customers_es/customers_es'",
                "crosswalk": cw.summary(),
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    written["manifest.json"] = manifest
    return written