"""Looker exporter — the crosswalk as a real LookML project.

What is generated
-----------------
A LookML project directory, in the layout Looker itself uses::

    looker/
      silos.project.lkml                    # the project
      model/silos.model.lkml
      views/mesh_silos_crosswalk.view.lkml       # the crosswalk, long form
      views/<silo>_<asset>.view.lkml        # one per silo asset
      explores/mesh_silos_crosswalk.explore.lkml
      explores/<silo>_<asset>.explore.lkml
      connections/silos.connection.lkml
      mesh_silos_crosswalk.csv                    # the extracts the views name
      <silo>_<asset>.csv

The crosswalk becomes:

- ``mesh_silos_crosswalk`` — the base view: one row per promoted pair with
  the content-detected ctype and PII level on both sides,
- one view per ``(silo, asset)`` the crosswalk touched, exposing the
  promoted columns as dimensions,
- a join from the crosswalk to each silo view on the
  ``(silo, asset, column)`` triple, once for the *left* side of a pair
  and once for the *right*, so one explore row carries both ends and the
  score that justified the link,
- one explore per silo view, joined back to the crosswalk, so a steward
  can ask which pairs a column appears in and how strong they are.

LookML is not YAML
------------------
The previous revision of this module wrote the files with
``yaml.safe_dump`` and asserted, in its own docstring, that "Looker reads
LookML after a YAML pre-pass". That was false. LookML is a
brace-delimited DSL with its own lexer; a ``.lkml`` file is *never*
read as YAML. The old output —

    dimensions:
      - name: mesh_silos_customer_id

— was not loadable by Looker at all, so the project's claim that the
Looker export "works" was not true.

This module now emits LookML directly::

    view: mesh_silos_crm_customer {
      label: "crm.customer"
      sql_table_name: "crm/customer" ;;
      dimension: mesh_silos_customer_id {
        label: "customer id"
        type: string
        sql: "customer id" ;;
      }
      measure: crosswalk_column_count {
        type: count_distinct
        sql: ${column_name} ;;
      }
    }

    explore: mesh_silos_crm_customer {
      join_one_to_many: mesh_silos_crosswalk {
        sql_on: ${mesh_silos_crosswalk.left_column} = mesh_silos_crm_customer.column_name ;;
        relationship: one_to_many
        sql_join_where: ${mesh_silos_crosswalk.left_silo} = mesh_silos_crm_customer.silo ;;
      }
    }

What changed and what did not
-----------------------------
Only the *serialisation* changed. Which columns become dimensions, which
become measures, and which relations get a join are exactly the
projection the module computed before — those functions
(:func:`_silo_dimensions`, :func:`_crosswalk_dimensions`,
:func:`_crosswalk_explore`, :func:`_silo_explore`) still decide the same
things from the same crosswalk. Two consequences of the DSL that did
force small structural changes, both of which preserve the meaning:

* a ``sql_on`` join can only express the *column* equality, so the
  ``(silo, asset)`` equality moved to ``sql_join_where``; Looker ANDs
  the two, which is what the old ``on:`` expression said;
* the long-form join type (``join_one_to_many``) is emitted instead of
  the ``join_one`` shorthand, because the shorthand in
  :func:`_silo_explore` contradicted that function's own
  ``relationship: one_to_many``.

Two things had to be dropped because LookML has no parameter for them:
``sql_foreign_key`` (there is no such LookML join parameter) and the
model's bare ``explore:`` list (a LookML parameter is either
``name: value`` or ``name { ... }``, never a bare ``name: value`` that
names an object; the ``explores/*.explore.lkml`` files carry them).

Identifier safety
-----------------
Every dimension, view and explore *name* goes through
:func:`mesh_silos.fabric._crosswalk.slug` and is made unique with
:func:`mesh_silos.fabric.identifiers.unique_slug` — two customer columns can
slug to the same string, and a duplicated dimension name is a LookML
error, not a warning. Every *value* that carries customer data (a
column name, a silo or asset label, a description) goes through
:func:`_lkml_string`, which quotes and escapes it. LookML is
brace-delimited, so a literal ``{`` or ``}`` in a value would open or
close a block; ``{{`` additionally opens a Liquid template. There is no
LookML escape for a brace, so braces are folded to parentheses — the
same trade :func:`mesh_silos.fabric.identifiers.xml_comment` makes for ``--``
in Tableau. No raw customer string reaches the file unescaped.

What is *not* claimed
---------------------
Nothing here has been loaded by a Looker instance: MESH_SILOS is air-gapped
and Looker is not available in its test environment. The unit tests
assert the *structure* of the output — balanced blocks, ``;;``
terminators, a ``sql_table_name`` on every view, well-formed ``join:``
clauses — which is a necessary condition for Looker to parse a file, not
evidence that it will. See ``tests/unit/test_fabric_looker.py``.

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
from .identifiers import unique_slug

__all__ = ["build_lookml", "write_lookml_project", "CROSSWALK_VIEW", "view_name_for"]

#: Name of the crosswalk view/explore. A constant, not a slug of
#: ``MeshSilosCrosswalk`` — every ``${mesh_silos_crosswalk.*}`` reference in the
#: joins has to match it exactly, and deriving it twice invites drift.
CROSSWALK_VIEW = "mesh_silos_crosswalk"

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

#: LookML join type for each ``relationship``. Emitted in the long form
#: (``join_one_to_many``) rather than the ``join_one`` shorthand, so the
#: parameter says which direction it points and the shorthand cannot
#: contradict ``relationship``.
_JOIN_TYPES: dict[str, str] = {
    "many_to_one": "join_many_to_one",
    "one_to_many": "join_one_to_many",
    "one_to_one": "join_one_to_one",
    "many_to_many": "join_many_to_many",
}

#: Emitted at the top of every generated file. LookML comments start
#: with ``#``, and a file that says it is generated is one an operator
#: will not hand-edit and then wonder why the next export lost it.
_HEADER = (
    "# Generated by mesh_silos.fabric.routes_to_looker. Do not edit by hand: "
    "re-run the exporter.\n"
)


def _looker_type(ctype: str | None) -> str:
    return _LOOKER_TYPES.get(ctype or "", "string")


def _lkml_string(text: object) -> str:
    """Quote ``text`` as a LookML string literal.

    Three separate hazards, and no single escape covers them:

    - a ``"`` ends the literal — escaped as ``\\"``;
    - a ``\\`` is the escape character itself, so it is doubled first;
    - ``{`` / ``}`` delimit blocks and ``{{`` opens a Liquid template.
      LookML defines no escape for a literal brace, so braces are folded
      to parentheses. Silo, asset and column names are customer data, so
      they really can carry one.

    Newlines are folded to spaces for the same reason LookML statements
    are single-line: a raw newline inside a quoted value would end the
    statement and the rest of the name would be read as LookML source.
    """
    out = str(text).replace("\x00", "")
    out = out.replace("{", "(").replace("}", ")")
    out = out.replace("\\", "\\\\").replace('"', '\\"')
    for ch in ("\r", "\n", "\t"):
        out = out.replace(ch, " ")
    return f'"{out}"'


def view_name_for(rel: Relation) -> str:
    return slug(f"{rel.silo}_{rel.asset}")


# ---------------------------------------------------------------------------
# The projection — unchanged from the previous revision, except that each
# dimension/measure now carries the LookML ``sql`` it serialises to.
# ---------------------------------------------------------------------------


def _silo_dimensions(rel: Relation) -> list[dict[str, Any]]:
    """Dimensions for one silo asset's promoted columns and metadata."""
    dimensions: list[dict[str, Any]] = []
    taken: set[str] = set()

    # The columns the crosswalk promoted, one dimension each. The
    # `_value` half is the Looker convention that lets a dimension be
    # filtered (zebra-striped) independently of its rendered value.
    for col in rel.columns:
        key = unique_slug(slug(col.column), taken)
        taken.add(key)
        value_key = unique_slug(f"{key}_value", taken)
        taken.add(value_key)

        note = f"mesh_silos crosswalk: {col.promotion} on {rel.qualified}.{col.column}"
        if col.ctype:
            note += f" (ctype={col.ctype})"
        if col.pii:
            note += f" (pii={col.pii})"
        # `sql:` is the customer's column name verbatim, quoted: the
        # dimension is named after a slug of it, but the warehouse (or
        # the CSV extract) still calls it whatever it calls it.
        dimensions.append(
            {
                "name": key,
                "label": col.column,
                "description": note,
                "type": _looker_type(col.ctype),
                "hidden": False,
                "sql": _lkml_string(col.column),
            }
        )
        dimensions.append(
            {
                "name": value_key,
                "label": f"{col.column} (value)",
                "description": f"Value-form of {col.column}, for conditional formatting.",
                "type": _looker_type(col.ctype),
                "hidden": True,
                "sql": "${" + key + "}",
            }
        )

    # The per-relation metadata columns. ``silo``/``asset``/``column_name``
    # are what the crosswalk joins reference, so they must exist as
    # dimensions even though they are constant within the view.
    for name, label, description in RELATION_COLUMNS:
        key = unique_slug(slug(name), taken)
        taken.add(key)
        dimensions.append(
            {
                "name": key,
                "label": label,
                "description": description,
                "type": "number" if name in NUMERIC_RELATION_COLUMNS else "string",
                # The promoted-column dimensions above already show the
                # ctype/PII per row; these duplicates stay out of the
                # field list unless someone is building the relation table
                # as a standalone view.
                "hidden": name not in ("silo", "asset", "column_name"),
                # RELATION_COLUMNS are generator-chosen identifiers that
                # are already safe to emit bare.
                "sql": name,
            }
        )
    return dimensions


def _siloview_block(rel: Relation) -> dict[str, Any]:
    """A Looker view over one silo asset's promoted columns."""
    return {
        "view": view_name_for(rel),
        "label": rel.qualified,
        "description": (
            f"Columns of {rel.qualified} that the mesh_silos crosswalk promoted, with the "
            "content-detected ctype and PII level."
        ),
        # PLACEHOLDER: the (silo, asset) key, quoted. MESH_SILOS does not know
        # where these tables live; the manifest next to the project says
        # so too.
        "sql_table_name": _lkml_string(rel.key),
        "dimensions": _silo_dimensions(rel),
        "measures": [
            {
                "name": "crosswalk_column_count",
                "label": "Crosswalk Columns",
                "description": "Columns of this asset that reached the crosswalk.",
                "type": "count_distinct",
                # LookML's count_distinct takes the *field*, not the
                # aggregate: `sql: ${column_name}`, not
                # `COUNT(DISTINCT ${column_name})`, which it would wrap
                # a second time.
                "sql": "${column_name}",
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


def _crosswalk_dimensions() -> list[dict[str, Any]]:
    dimensions: list[dict[str, Any]] = []
    taken: set[str] = set()
    for name, _dax, description in CROSSWALK_COLUMNS:
        key = unique_slug(slug(name), taken)
        taken.add(key)
        value_key = unique_slug(f"{key}_value", taken)
        taken.add(value_key)
        dimensions.append(
            {
                "name": key,
                "label": name,
                "description": description,
                "type": "number" if name == "best_score" else "string",
                # The _silo/_asset/_column keys are join plumbing, not
                # something a steward should drag onto a tile.
                "hidden": name.endswith(("_silo", "_asset", "_column")),
                # The crosswalk CSV header is this name verbatim.
                "sql": name,
            }
        )
        dimensions.append(
            {
                "name": value_key,
                "label": f"{name} (value)",
                "description": f"Value-form of {name}, for conditional formatting.",
                "type": "number" if name == "best_score" else "string",
                "hidden": True,
                "sql": "${" + key + "}",
            }
        )
    return dimensions


def _crosswalk_view(cw: Crosswalk) -> dict[str, Any]:
    return {
        "view": CROSSWALK_VIEW,
        "label": CROSSWALK_VIEW,
        "description": (
            "One row per promoted crosswalk pair, as decided by the silos master "
            "prompt §6 algorithm. Evidence is attached, not flattened away."
        ),
        "sql_table_name": CROSSWALK_VIEW,
        "dimensions": _crosswalk_dimensions(),
        "measures": [
            {
                "name": "paired_columns",
                "label": "Paired Columns",
                "description": "Distinct promoted column pairs.",
                "type": "count_distinct",
                "sql": "${pair_key}",
            },
            {
                # `type: count` with a `filters` clause. The old
                # `sql: COUNT(*) ${promotion} = 'MATCH'` was a SQL
                # fragment smuggled into a `sql:` parameter; LookML
                # spells a conditional count this way.
                "name": "match_count",
                "label": "MATCH Pairs",
                "description": "Pairs promoted to MATCH.",
                "type": "count",
                "filters": (("promotion", "MATCH"),),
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
    where it came from. A repeated join needs a distinct name, hence the
    ``<view>_left`` / ``<view>_right`` alias on the join parameter.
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
                    "type": "many_to_one",
                    "view": view_name,
                    "alias": f"{view_name}_{side}",
                    "sql_on": (
                        f"${{{CROSSWALK_VIEW}.{side}_column}} = {view_name}.column_name"
                    ),
                    "relationship": "many_to_one",
                    "sql_join_where": (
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
            f"{rel.qualified} columns promoted by the mesh_silos crosswalk, joined back to "
            "the crosswalk for the score and evidence behind each pair."
        ),
        "joins": [
            {
                # From *this* view (the explore) to the crosswalk, one
                # silo column can carry many crosswalk pairs.
                "type": "one_to_many",
                "view": CROSSWALK_VIEW,
                "alias": CROSSWALK_VIEW,
                "sql_on": (
                    f"${{{view_name}.column_name}} = ${{{CROSSWALK_VIEW}.left_column}}"
                ),
                "relationship": "one_to_many",
                "sql_join_where": (
                    f"${{{CROSSWALK_VIEW}.left_silo}} = ${{{view_name}.silo}} "
                    f"and ${{{CROSSWALK_VIEW}.left_asset}} = ${{{view_name}.asset}}"
                ),
            }
        ],
    }


# ---------------------------------------------------------------------------
# The serialisation — LookML text, brace-delimited.
# ---------------------------------------------------------------------------


def _indent(lines: Sequence[str], level: int) -> list[str]:
    pad = "  " * level
    return [(pad + line) if line else "" for line in lines]


def _terminate(body: list[str]) -> list[str]:
    """End the last *parameter* of a block with ``;;``.

    LookML does not require semicolons on every statement but does
    require the last one in a block to be terminated, so a block whose
    last parameter is ``type: string`` would otherwise be ambiguous.

    Only this block's own parameters are touched. The backwards walk
    counts nested blocks so that a body ending in ``sql_table: ... { … }``
    still terminates the parameter *before* them rather than the
    ``connection_name:`` line inside one.
    """
    depth = 0
    for index in range(len(body) - 1, -1, -1):
        line = body[index].rstrip()
        if line == "}":
            depth += 1
            continue
        if line.endswith("{"):
            # Backwards, a block header is where we leave a nested block.
            depth -= 1
            continue
        if depth > 0 or not line:
            continue
        if line.endswith(";;"):
            return body
        body[index] = line + " ;;"
        return body
    return body


def _block(name: str, body: Sequence[str]) -> list[str]:
    return [f"{name} {{", *_indent(_terminate(list(body)), 1), "}"]


def _meta_lines(spec: dict[str, Any]) -> list[str]:
    lines = []
    if spec.get("label"):
        lines.append(f"label: {_lkml_string(spec['label'])}")
    if spec.get("description"):
        lines.append(f"description: {_lkml_string(spec['description'])}")
    return lines


def _render_dimension(dim: dict[str, Any]) -> list[str]:
    body = [
        f"label: {_lkml_string(dim['label'])}",
        f"description: {_lkml_string(dim['description'])}",
        f"type: {dim['type']}",
    ]
    # `hidden: no` is the default; emitting it would only add noise.
    if dim.get("hidden"):
        body.append("hidden: yes")
    body.append(f"sql: {dim['sql']} ;;")
    return _terminate(body)


def _render_measure(measure: dict[str, Any]) -> list[str]:
    body = [
        f"label: {_lkml_string(measure['label'])}",
        f"description: {_lkml_string(measure['description'])}",
        f"type: {measure['type']}",
    ]
    filters = measure.get("filters")
    if filters:
        inner = ", ".join(f"{slug(d)}: {_lkml_string(v)}" for d, v in filters)
        body.append(f"filters: [{inner}]")
    if measure.get("sql"):
        body.append(f"sql: {measure['sql']} ;;")
    return _terminate(body)


def _render_join(join: dict[str, Any]) -> list[str]:
    body = [
        f"sql_on: {join['sql_on']} ;;",
        f"relationship: {join['relationship']}",
    ]
    if join.get("sql_join_where"):
        body.append(f"sql_join_where: {join['sql_join_where']} ;;")
    view, alias = join["view"], join["alias"]
    join_type = _JOIN_TYPES[join["type"]]
    # `as <alias>` only earns its place when the join needs a distinct
    # name; a join to one view once is already unambiguous.
    if alias == view:
        name = f"{join_type}: {view}"
    else:
        name = f"{join_type}: {view} as {alias}"
    return _block(name, body)


def _render_view(spec: dict[str, Any]) -> list[str]:
    body = [*_meta_lines(spec), f"sql_table_name: {spec['sql_table_name']} ;;"]
    for dim in spec["dimensions"]:
        body += ["", *_block(f"dimension: {dim['name']}", _render_dimension(dim))]
    for measure in spec["measures"]:
        body += ["", *_block(f"measure: {measure['name']}", _render_measure(measure))]
    return _block(f"view: {spec['view']}", body)


def _render_explore(spec: dict[str, Any]) -> list[str]:
    body = _meta_lines(spec)
    for join in spec["joins"]:
        body += ["", *_render_join(join)]
    return _block(f"explore: {spec['explore']}", body)


def _render_model(rel_names: Sequence[str]) -> list[str]:
    includes = ", ".join(_lkml_string(p) for p in ("views/*.view.lkml",
                                                   "explores/*.explore.lkml"))
    body = [
        f"label: {_lkml_string('Silos (master prompt §9)')}",
        "connection: silos",
        f"include: [{includes}]",
    ]
    # The explores are NOT listed here. A LookML parameter is either
    # `name: value` or `name { ... }`; a bare `explore: mesh_silos_crosswalk`
    # names an object where Looker expects a value. The
    # `explores/*.explore.lkml` include above is what brings them in.
    return _block("model: silos", body)


def _render_project(rel_names: Sequence[str]) -> list[str]:
    # A project file's parameters are development-workflow settings
    # (which git branch it deploys from, which other projects it depends
    # on). MESH_SILOS knows none of those, and inventing them would assert
    # something about the operator's Looker deployment. The model it
    # points at is named in model/silos.model.lkml.
    return [
        "# Silos crosswalk. The model lives in model/silos.model.lkml.",
        "# No parameters are emitted here: a project file configures the",
        "# deployment workflow, and MESH_SILOS cannot know it.",
        "project: mesh_silos_crosswalk {",
        "}",
    ]


def _render_connection(cw: Crosswalk) -> list[str]:
    body = [
        f"label: {_lkml_string('Silos silos (SQL)')}",
        # PLACEHOLDER. MESH_SILOS does not know where these tables live. The
        # manifest.json next to the project says so too.
        f"dialect_name: {_lkml_string('snowflake')}",
        f"schema: {_lkml_string('PUBLIC')}",
        *_block(f"sql_table: {_lkml_string(CROSSWALK_VIEW)}",
                ["connection_name: silos"]),
    ]
    for rel in cw.relations:
        body += _block(f"sql_table: {_lkml_string(rel.key)}",
                       ["connection_name: silos"])
    return _block("connection: silos", body)


def _document(lines: Sequence[str]) -> str:
    return _HEADER + "\n".join(lines) + "\n"


def build_lookml(cw: Crosswalk) -> dict[str, str]:
    """Return the LookML as ``{relative_filename: lkml_source}``.

    Each value is finished LookML text, ready to write: the file is the
    artefact, so there is no intermediate structure a caller could
    re-serialise the wrong way. Use :func:`_lkml_string` — never
    ``yaml.safe_dump`` — to build values that carry customer data.
    """
    rel_names = [view_name_for(r) for r in cw.relations]
    documents: dict[str, str] = {
        "silos.project.lkml": _document(_render_project(rel_names)),
        "model/silos.model.lkml": _document(_render_model(rel_names)),
        "connections/silos.connection.lkml": _document(_render_connection(cw)),
        f"views/{CROSSWALK_VIEW}.view.lkml": _document(
            _render_view(_crosswalk_view(cw))
        ),
        f"explores/{CROSSWALK_VIEW}.explore.lkml": _document(
            _render_explore(_crosswalk_explore(cw))
        ),
    }
    for rel, name in zip(cw.relations, rel_names):
        documents[f"views/{name}.view.lkml"] = _document(
            _render_view(_siloview_block(rel))
        )
        documents[f"explores/{name}.explore.lkml"] = _document(
            _render_explore(_silo_explore(rel))
        )
    return documents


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
    for name, source in build_lookml(cw).items():
        path = looker_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        written[name] = path

    manifest = looker_dir / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "generator": "mesh_silos.fabric.routes_to_looker",
                "tool": "Looker >= 7.x (LookML)",
                "grammar": (
                    "LookML — a brace-delimited DSL. MESH_SILOS does not YAML-dump "
                    ".lkml files; a LookML file is never read as YAML."
                ),
                "files": sorted(written),
                "dialect": "snowflake",
                "dialect_note": (
                    "PLACEHOLDER. MESH_SILOS does not know where these tables live; "
                    "change dialect_name/schema in connections/silos.connection.lkml."
                ),
                "sql_table_names": (
                    "quoted 'silo/asset' keys, e.g. \"customers_es/customers_es\"; "
                    "replace with the real table in sql_table_name"
                ),
                "crosswalk": cw.summary(),
                # Stated plainly, because the alternative is a green test
                # suite implying a tool nobody here can run.
                "verified": [
                    "each .lkml parses as LookML block structure: braces balance, "
                    "every block's last statement ends with ;;, every view declares "
                    "sql_table_name, every join declares sql_on and a relationship",
                ],
                "not_verified": [
                    "no Looker instance exists in silos' air-gapped environment, so "
                    "nothing here has been loaded, validated or rendered by Looker",
                ],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    written["manifest.json"] = manifest
    return written