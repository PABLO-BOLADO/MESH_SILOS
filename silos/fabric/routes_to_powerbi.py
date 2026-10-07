"""Power BI exporter — the crosswalk as a Tabular model.

What Power BI actually consumes
--------------------------------
Power BI's model is a *Tabular* (Analysis Services / AS) model. That
model has one text serialisation people can actually generate: **TMDL**
(Tabular Model Definition Language), the format Power BI Desktop's
"TMDL view" (View ▸ TMDL view, introduced in the July 2024 release)
exposes and round-trips. It is plain text, it is diffable, and it is
what a repo should hold.

The older text serialisation is **TMSL** (`model.bim`), the JSON form
consumed by TOM (Tabular Object Model): Tabular Editor 2/3, and
PowerShell's ``Import-TOMDatabase``. SILOS emits both from the same
in-memory model, because both are real consumers and TMSL is trivially
machine-checkable.

What is deliberately *not* emitted
----------------------------------
``.pbit`` / ``.pbitemplate``. A Power BI template's ``DataModel`` part is
an Analysis Services backup (ABF) — a compressed binary blob, not a
document SILOS can write without embedding the whole AS engine. A
hand-rolled "template" would be a file Power BI Desktop rejects.
TMDL is the supported text path, so TMDL is what ships.

The model shape
---------------
A star schema whose fact table *is* the crosswalk:

- ``SilosCrosswalk`` — one row per promoted pair (MATCH and
  CANDIDATE_LIKELY), including the content-detected ctype and PII level
  of both sides.
- one dimension table per ``(silo, asset)`` the crosswalk touched,
  listing the promoted columns and what the profiler detected.
- one relationship per promoted cross-silo pair, on the two columns the
  crosswalk says are the same. Those relationships are the crosswalk,
  expressed in the vocabulary Power BI has for it.
- DAX measures: pair counts, silo coverage, evidence strength.

Because SILOS never moves data, the tables are *descriptions* backed by
CSV extracts this exporter writes next to the model
(``data/SilosCrosswalk.csv``, ``data/Dim_<silo>_<asset>.csv``). Those
CSVs are real rows derived from the crosswalk, so the model loads and
queries with no further work; an operator who wants live DirectQuery
swaps the M partition for their own connection.

Target: Power BI Desktop 2024-07 (TMDL view) or newer for the ``.tmdl``
folder; TMSL 1500+ for the ``.bim``.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable, Sequence

from ..core import CandidatePair
from ._crosswalk import (
    CROSSWALK_COLUMNS,
    RELATION_COLUMNS,
    Crosswalk,
    Relation,
    build_crosswalk,
    crosswalk_rows,
    quote_tmdl,
    relation_rows,
    slug,
)

__all__ = [
    "write_powerbi_model",
    "write_powerbi_tmdl",
    "write_powerbi_tmsl",
]

#: TMSL/TMDL ``dataType`` -> the M type that produces it. Used to build a
#: per-table ``Table.TransformColumnTypes`` step.
_M_TYPES: dict[str, str] = {
    "string": "type text",
    "int64": "Int64.Type",
    "double": "type number",
    "boolean": "type logical",
    "dateTime": "type datetime",
}

_DAX_TYPES: dict[str, str] = {
    "amount": "double",
    "numeric": "double",
    "datetime": "dateTime",
    "date": "dateTime",
    "boolean": "boolean",
    "integer": "int64",
}


def _dax_type(ctype: str | None) -> str:
    return _DAX_TYPES.get(ctype or "", "string")


def _write_csv(path: Path, header: Sequence[str], rows: Iterable[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(header))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def _m_csv_partition(table_file: str, columns: Sequence[tuple[str, str]]) -> str:
    """An M expression reading one of the exported CSV extracts.

    The path is relative to the model file, so the folder is portable:
    copying ``model/`` next to a silo keeps it working.

    ``Table.TransformColumnTypes`` is built from *this table's* columns.
    Hard-coding one table's columns here would make Power BI fail to
    load every other table with "column not found", which is the kind of
    bug that only shows up after the model is opened by hand.
    """
    type_map = ", ".join(
        f"{{{json.dumps(name)}, {_M_TYPES.get(dax_type, 'type text')}}}"
        for name, dax_type, _description in columns
    )
    return (
        "let\n"
        "    Source = Csv.Document(File.Contents(" + json.dumps(table_file) + "), "
        '[Delimiter = ",", Columns = any, Encoding = 65001, QuoteStyle = QuoteStyle.None]),\n'
        '    #"Promoted Headers" = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),\n'
        "    #\"Changed Type\" = Table.TransformColumnTypes(#\"Promoted Headers\", "
        f"{{{type_map}}})"
        "\nin\n"
        '    #"Changed Type"'
    )


def _table_block(name: str, columns: Sequence[tuple[str, str, str]],
                 description: str, csv_name: str) -> str:
    """Render one TMDL table block.

    Property syntax follows TMDL: ``name: value`` for scalars,
    ``/// <summary>`` doc comments, tab indentation.
    """
    lines: list[str] = []
    lines.append(f"table {quote_tmdl(name)}")
    lines.append("\t/// Description")
    lines.append(f"\t/// {description}")
    lines.append("\tdataCategory: Uncategorized")
    lines.append("")
    for col_name, dax_type, col_description in columns:
        lines.append(f"\tcolumn {quote_tmdl(col_name)}")
        lines.append("\t\t/// Description")
        lines.append(f"\t\t/// {col_description}")
        lines.append(f"\t\tdataType: {dax_type}")
        lines.append(f"\t\tsourceColumn: {quote_tmdl(col_name)}")
        lines.append("\t\tsummaryBy: none")
        lines.append("")
    lines.append(f"\tpartition {quote_tmdl(name)} = m")
    lines.append("\t\tmode: import")
    lines.append("\t\tsource =")
    for expr_line in _m_csv_partition(csv_name, columns).split("\n"):
        lines.append(f"\t\t\t{expr_line}" if expr_line.strip() else "")
    return "\n".join(lines)


def _measures_block() -> str:
    """DAX measures over the crosswalk fact table.

    These are the questions a steward actually asks of a crosswalk:
    how many pairs, how strong, which silo is the best connected hub.
    """
    return """\tmeasure 'Crosswalk Row Count' = COUNTROWS('SilosCrosswalk')
\t\tdisplayFolder: crosswalk
\t\tformatString: 0

\tmeasure 'Matched Pairs' =
\t\tCALCULATE(
\t\t\tCOUNTROWS('SilosCrosswalk'),
\t\t\t'SilosCrosswalk'[promotion] = "MATCH"
\t\t)
\t\tdisplayFolder: crosswalk
\t\tformatString: 0

\tmeasure 'Candidate Pairs' =
\t\tCALCULATE(
\t\t\tCOUNTROWS('SilosCrosswalk'),
\t\t\t'SilosCrosswalk'[promotion] = "CANDIDATE_LIKELY"
\t\t)
\t\tdisplayFolder: crosswalk
\t\tformatString: 0

\tmeasure 'Average Best Score' = AVERAGE('SilosCrosswalk'[best_score])
\t\tdisplayFolder: crosswalk
\t\tformatString: 0.00

\tmeasure 'Paired Columns' =
\t\tDISTINCTCOUNT('SilosCrosswalk'[pair_key])
\t\tdisplayFolder: crosswalk
\t\tformatString: 0

\tmeasure 'High PII Paired Columns' =
\t\tCALCULATE(
\t\t\tDISTINCTCOUNT('SilosCrosswalk'[pair_key]),
\t\t\t'SilosCrosswalk'[left_pii] = "high" || 'SilosCrosswalk'[right_pii] = "high"
\t\t)
\t\tdisplayFolder: compliance
\t\tformatString: 0"""


def _tmdl_relationship(rel: Relation, side: str, active: bool) -> str:
    """One TMDL relationship: crosswalk fact -> silo column catalogue.

    The join is on ``column_fqn`` (``silo/asset/column``), which is the
    catalogue's primary key. Joining the two *silo* tables on the pair's
    two column names instead — ``Dim_a.dni`` to ``Dim_b.contact_nif`` —
    would name columns that do not exist in those tables: a catalogue has
    one row per column, not one column per silo column. That
    relationship would fail to build in Power BI Desktop.

    Each catalogue is joined twice, once per side of the pair, because a
    pair names both ends. Power BI allows only one *active* relationship
    between two tables, so the left-side one is active and the right-side
    one inactive; both are filterable via ``USERELATIONSHIP``.
    """
    side_column = f"{side}_column_fqn"
    return "\n".join(
        [
            f"relationship {quote_tmdl(_relationship_name(rel, side))}",
            f"\tfromColumn: {quote_tmdl('SilosCrosswalk')}.{quote_tmdl(side_column)}",
            f"\ttoColumn: {quote_tmdl(_table_name(rel))}.{quote_tmdl('column_fqn')}",
            "\tfromCardinality: many",
            "\ttoCardinality: one",
            f"\t/// silos: the crosswalk's {side} column resolves to {rel.qualified}.",
            "\t/// Only MATCH pairs became relationships; CANDIDATE_LIKELY pairs",
            "\t/// stay in SilosCrosswalk, where a steward reviews the score.",
            "\tcrossFilteringBehavior: oneDirection",
            "\tjoinOnDateBehavior: automatic",
            f"\tisActive: {'true' if active else 'false'}",
        ]
    )


def _relationship_name(rel: Relation, side: str) -> str:
    return slug(f"rel_{rel.silo}_{rel.asset}_{side}")


def _table_name(rel: Relation) -> str:
    return f"Dim_{rel.name}"


def write_powerbi_tmdl(cw: Crosswalk, out_dir: Path) -> Path:
    """Write the TMDL model folder. Returns the folder path.

    Layout mirrors what Power BI Desktop's "Export .tmdl files" produces:
    ``model.tmdl`` + ``database.tmdl`` + ``tables/*.tmdl`` +
    ``relationships.tmdl``, with the CSV extracts under ``data/``.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = out_dir / "data"
    tables_dir = out_dir / "tables"
    data_dir.mkdir(parents=True, exist_ok=True)
    tables_dir.mkdir(parents=True, exist_ok=True)

    # -- data extracts (real rows, so the model actually loads) ---------
    _write_csv(
        data_dir / "SilosCrosswalk.csv",
        [c[0] for c in CROSSWALK_COLUMNS],
        crosswalk_rows(cw),
    )
    for rel in cw.relations:
        _write_csv(
            data_dir / f"Dim_{rel.name}.csv",
            [c[0] for c in RELATION_COLUMNS],
            relation_rows(rel),
        )

    # -- database.tmdl ---------------------------------------------------
    (out_dir / "database.tmdl").write_text(
        "\n".join(
            [
                "database Silos",
                "\tsourceQueryCulture: en-US",
                "\tdataAccessOptions",
                "\t\tlegacyRedirects",
                "\t\t\tenableErrorPropagation: true",
                "\tcompatibilityLevel: 1600",
                "",
            ]
        ),
        encoding="utf-8",
    )

    # -- tables/*.tmdl --------------------------------------------------
    (tables_dir / "SilosCrosswalk.tmdl").write_text(
        _table_block(
            "SilosCrosswalk",
            CROSSWALK_COLUMNS,
            "One row per promoted crosswalk pair, as decided by the silos "
            "master prompt §6 algorithm.",
            "data/SilosCrosswalk.csv",
        )
        + "\n",
        encoding="utf-8",
    )
    for rel in cw.relations:
        (tables_dir / f"{_table_name(rel)}.tmdl").write_text(
            _table_block(
                _table_name(rel),
                RELATION_COLUMNS,
                f"Columns of {rel.qualified} that the crosswalk promoted, with "
                "the content-detected ctype and PII level.",
                f"data/Dim_{rel.name}.csv",
            )
            + "\n",
            encoding="utf-8",
        )

    # -- relationships.tmdl ---------------------------------------------
    # Two per catalogue: one per side of a pair. Only catalogues a MATCH
    # pair actually reached get one; see Crosswalk.join_edges.
    rel_lines: list[str] = []
    joined_relations = {edge.left.table for edge in cw.join_edges} | {
        edge.right.table for edge in cw.join_edges
    }
    for rel in cw.relations:
        if rel.key not in joined_relations:
            continue
        rel_lines.append(_tmdl_relationship(rel, "left", active=True))
        rel_lines.append(_tmdl_relationship(rel, "right", active=False))
    (out_dir / "relationships.tmdl").write_text(
        "\n\n".join(rel_lines) + ("\n" if rel_lines else ""),
        encoding="utf-8",
    )

    # -- model.tmdl ------------------------------------------------------
    table_refs = ["\ttable SilosCrosswalk"] + [
        f"\ttable {_table_name(r)}" for r in cw.relations
    ]
    (out_dir / "model.tmdl").write_text(
        "\n".join(
            [
                "model Silos",
                "\tculture: en-US",
                "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
                "\tsourceQueryCulture: en-US",
                "\tdataAccessOptions",
                "\t\tlegacyRedirects",
                "\t\t\tenableErrorPropagation: true",
                "\t\t\treturnErrorValuesAsNull: true",
                "",
                *table_refs,
                "",
                _measures_block(),
                "",
            ]
        ),
        encoding="utf-8",
    )
    return out_dir


def _tmsl_table(name: str, columns: Sequence[tuple[str, str, str]],
                partition_ref: str, description: str) -> dict:
    """One TMSL table object (``model.bim`` form)."""
    return {
        "name": name,
        "description": description,
        "dataCategory": "Uncategorized",
        "columns": [
            {
                "name": col_name,
                "dataType": dax_type,
                "sourceColumn": col_name,
                "summaryBy": "none",
                "description": col_description,
            }
            for col_name, dax_type, col_description in columns
        ],
        "partitions": [
            {
                "name": name,
                "mode": "import",
                "source": {
                    "type": "m",
                    "expression": _m_csv_partition(partition_ref, columns),
                },
            }
        ],
    }


def write_powerbi_tmsl(cw: Crosswalk, out_path: Path) -> Path:
    """Write the equivalent TMSL ``model.bim``.

    JSON, so it is machine-checkable, and consumed by TOM: Tabular
    Editor 2/3 (``File ▸ Import ▸ model.bim``) and PowerShell
    ``Import-TOMDatabase``.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    tables = [
        _tmsl_table(
            "SilosCrosswalk",
            CROSSWALK_COLUMNS,
            "data/SilosCrosswalk.csv",
            "One row per promoted crosswalk pair.",
        )
    ]
    for rel in cw.relations:
        tables.append(
            _tmsl_table(
                f"Dim_{rel.name}",
                RELATION_COLUMNS,
                f"data/Dim_{rel.name}.csv",
                f"Promoted columns of {rel.qualified}.",
            )
        )

    relationships = []
    known = {t["name"] for t in tables}
    joined_relations = {edge.left.table for edge in cw.join_edges} | {
        edge.right.table for edge in cw.join_edges
    }
    for rel in cw.relations:
        table_name = _table_name(rel)
        if rel.key not in joined_relations or table_name not in known:
            continue
        for side, active in (("left", True), ("right", False)):
            relationships.append(
                {
                    "name": _relationship_name(rel, side),
                    "fromTable": "SilosCrosswalk",
                    "fromColumn": f"{side}_column_fqn",
                    "toTable": table_name,
                    "toColumn": "column_fqn",
                    "fromCardinality": -1,
                    "toCardinality": 1,
                    "crossFilteringBehavior": "OneDirection",
                    "joinOnDateBehavior": "Automatic",
                    "isActive": active,
                    "description": (
                        f"silos: the crosswalk {side} column resolves to {rel.qualified}."
                    ),
                }
            )

    model = {
        "name": "Silos",
        "culture": "en-US",
        "compatibilityLevel": 1600,
        "sourceQueryCulture": "en-US",
        "tables": tables,
        "relationships": relationships,
        "measures": [
            {
                "name": "Crosswalk Row Count",
                "expression": "COUNTROWS('SilosCrosswalk')",
                "formatString": "0",
                "displayFolder": "crosswalk",
            },
            {
                "name": "Matched Pairs",
                "expression": (
                    "CALCULATE(COUNTROWS('SilosCrosswalk'), "
                    "'SilosCrosswalk'[promotion] = \"MATCH\")"
                ),
                "formatString": "0",
                "displayFolder": "crosswalk",
            },
            {
                "name": "Candidate Pairs",
                "expression": (
                    "CALCULATE(COUNTROWS('SilosCrosswalk'), "
                    "'SilosCrosswalk'[promotion] = \"CANDIDATE_LIKELY\")"
                ),
                "formatString": "0",
                "displayFolder": "crosswalk",
            },
            {
                "name": "Average Best Score",
                "expression": "AVERAGE('SilosCrosswalk'[best_score])",
                "formatString": "0.00",
                "displayFolder": "crosswalk",
            },
            {
                "name": "Paired Columns",
                "expression": "DISTINCTCOUNT('SilosCrosswalk'[pair_key])",
                "formatString": "0",
                "displayFolder": "crosswalk",
            },
            {
                "name": "High PII Paired Columns",
                "expression": (
                    "CALCULATE(DISTINCTCOUNT('SilosCrosswalk'[pair_key]), "
                    "'SilosCrosswalk'[left_pii] = \"high\" || "
                    "'SilosCrosswalk'[right_pii] = \"high\")"
                ),
                "formatString": "0",
                "displayFolder": "compliance",
            },
        ],
    }
    out_path.write_text(json.dumps(model, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out_path


def write_powerbi_model(
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
) -> dict[str, Path]:
    """Build the whole Power BI deliverable. Returns the written paths.

    ``out_dir`` receives ``model/`` (the TMDL folder), ``model.bim``
    (TMSL) and ``data/`` (the CSV extracts the M partitions read).
    """
    out_dir = Path(out_dir)
    cw = build_crosswalk(pairs, include=include)
    tmdl_dir = write_powerbi_tmdl(cw, out_dir / "model")
    # The data extracts are written by write_powerbi_tmdl next to the
    # model folder so the M partitions resolve; expose them too.
    data_dir = tmdl_dir / "data"
    bim = write_powerbi_tmsl(cw, out_dir / "model.bim")
    return {
        "tmdl_dir": tmdl_dir,
        "tmdl_model": tmdl_dir / "model.tmdl",
        "tmdl_relationships": tmdl_dir / "relationships.tmdl",
        "tmdl_tables": tmdl_dir / "tables",
        "tmsl": bim,
        "data": data_dir,
    }