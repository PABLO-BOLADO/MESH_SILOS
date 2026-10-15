"""Data-quality exporters — the crosswalk as executable expectations.

Great Expectations and Soda Core, from one rule set
----------------------------------------------------
The rules below are derived from the same :mod:`mesh_silos.fabric._crosswalk`
model the BI exporters use, so the data-quality suite and the Tableau
datasource cannot describe different columns.

The rules, and where each one comes from:

``expect_column_values_to_be_unique``
    Only on columns the profiler detected as *identifiers*
    (:data:`mesh_silos.fabric._crosswalk.IDENTIFIER_CTYPES`) and on the
    crosswalk's own ``pair_key``. An identifier is unique by
    construction; asserting uniqueness on a ``name`` column would fail
    on real data for no reason.
``expect_column_values_to_not_be_null``
    On every promoted column. A promoted pair whose key is null is not a
    pair.
``expect_column_values_to_match_regex``
    Only where the profiler detected a ctype with fixed syntax
    (``nif_es``, ``email``, ``iban`` …). **Not** derived from the column
    name — the crosswalk has no idea what a column called ``id`` holds,
    and guessing from the name is how a suite starts failing on the
    tenth silo.
``expect_column_values_to_be_in_set``
    On the crosswalk's own ``promotion`` column only. This is the one
    place the domain *is* known, because MESH_SILOS defined it. The profiler
    does not emit an observed value-domain for ``enum`` columns, so no
    ``be_in_set`` is emitted for them; see the module docstring of
    :mod:`mesh_silos.fabric._crosswalk`.
``expect_compound_columns_to_be_unique``
    On the crosswalk's ``(left_silo, left_asset, left_column,
    right_silo, right_asset, right_column)`` tuple — the pair identity
    itself, which no single-column rule can express.

Outputs
-------
``<out>/great_expectations/expectations/<silo>__<asset>.json``
    one Great Expectations JSON suite per silo relation, plus
    ``mesh_silos_crosswalk.json`` for the crosswalk table itself.
``<out>/soda/checks.yaml``
    the equivalent rules as a Soda Core 3 ``checks for`` document.

What the suites are *against*
-----------------------------
The per-relation suites target the **operator's real silo table** — the
columns named are the promoted silo columns, by name, and the operator
points the run at their silo. The ``mesh_silos_crosswalk`` suite targets the
crosswalk export this repo writes. Those are two different tables and
the suites never mix their columns: a suite asserting both
``column_fqn`` (a crosswalk-export column) and ``dni`` (a silo column)
would ask the tool about a table that is neither.

Targets: Great Expectations 0.18 (JSON suite format: ``expectations[]``
with ``expectation_type`` + ``kwargs``) and Soda Core 3.x
(``soda scan -c checks.yaml``).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..core import CandidatePair
from ._crosswalk import (
    CROSSWALK_COLUMNS,
    Crosswalk,
    Relation,
    build_crosswalk,
    slug,
)

__all__ = [
    "write_great_expectations_suites",
    "write_soda_checks",
    "write_great_expectations",
    "write_soda",
    "write_data_quality_exports",
    "build_gx_suites",
    "build_soda_document",
]

#: GE JSON suite metadata version this exporter writes against.
GX_VERSION = "0.18.1"

#: The compound identity of one promoted pair.
PAIR_KEY_COLUMNS: tuple[str, ...] = (
    "left_silo",
    "left_asset",
    "left_column",
    "right_silo",
    "right_asset",
    "right_column",
)

#: Promotions MESH_SILOS itself defines. The only value domain the crosswalk
#: genuinely knows.
PROMOTION_DOMAIN: tuple[str, ...] = ("MATCH", "CANDIDATE_LIKELY")

#: Name of the crosswalk table in every artefact that uses a slug-safe
#: name (Soda data source, LookML view, OpenMetadata table). The
#: Power BI exporter uses the Power BI spelling, ``MeshSilosCrosswalk``,
#: because that is the name its measures reference.
CROSSWALK_SLUG = "mesh_silos_crosswalk"


def _expectation(kind: str, kwargs: dict[str, Any], note: str) -> dict[str, Any]:
    return {
        "expectation_type": kind,
        "kwargs": kwargs,
        "meta": {
            "notes": {
                "format": "markdown",
                "content": [{"text": note}],
            }
        },
    }


def _crosswalk_suite(cw: Crosswalk) -> dict[str, Any]:
    table = "mesh_silos_crosswalk"
    expectations: list[dict[str, Any]] = [
        _expectation(
            "expect_table_row_count_to_be_between",
            {"min_value": 1},
            "A crosswalk with no promoted pairs describes no silos. Empty means the "
            "matching algorithm found nothing, not that the rules were satisfied.",
        ),
        _expectation(
            "expect_column_values_to_be_unique",
            {"column": "pair_key"},
            "pair_key is silo.asset.column|silo.asset.column; two promoted pairs "
            "cannot describe the same column pair.",
        ),
        _expectation(
            "expect_compound_columns_to_be_unique",
            {"column_list": list(PAIR_KEY_COLUMNS)},
            "The pair identity itself, in the six columns that make it up. "
            "Stronger than pair_key alone: it survives a pair_key format change.",
        ),
        _expectation(
            "expect_column_values_to_be_in_set",
            {"column": "promotion", "value_set": list(PROMOTION_DOMAIN)},
            "Only MESH_SILOS itself may decide a promotion. This is the one value domain "
            "the crosswalk knows for certain.",
        ),
    ]
    for column, _dax, _desc in CROSSWALK_COLUMNS:
        expectations.append(
            _expectation(
                "expect_column_values_to_not_be_null",
                {"column": column},
                f"{column} is part of the pair identity or its evidence; a null here "
                "means the promotion was recorded without the fact it rests on.",
            )
        )
    expectations.append(
        _expectation(
            "expect_column_values_to_be_between",
            {"column": "best_score", "min_value": 0.0, "max_value": 100.0},
            "Evidence scores are unbounded in principle; anything outside 0..100 is a "
            "sign the crosswalk came from a different tool or a corrupted run.",
        )
    )
    return {
        "data_asset_type": None,
        "expectation_suite_name": f"{table}.expectations",
        "expectations": expectations,
        "meta": {
            "great_expectations_version": GX_VERSION,
            "notes": {
                "content": [
                    {
                        "text": (
                            f"Generated by silos from {len(cw.pairs)} promoted "
                            f"crosswalk pair(s). Rules, not observations: this suite "
                            "has never been run against data by silos."
                        )
                    }
                ]
            },
        },
    }


def _relation_suite(rel: Relation) -> dict[str, Any]:
    """A GE suite for one *real* silo table.

    The columns checked here are the promoted silo columns, by name. The
    catalogue metadata columns (column_fqn, best_score, pair_count ...)
    are not in a silo table — they describe the crosswalk export this
    repo writes, and they are checked by the crosswalk suite instead.
    A suite naming both would ask Great Expectations about a set of
    columns that cannot all be present.
    """
    table = rel.qualified
    expectations: list[dict[str, Any]] = [
        _expectation(
            "expect_table_row_count_to_be_between",
            {"min_value": 1},
            f"{rel.qualified} contributed columns to the crosswalk, so it has rows.",
        )
    ]
    for col in rel.columns:
        expectations.append(
            _expectation(
                "expect_column_values_to_not_be_null",
                {"column": col.column},
                f"{col.column} was promoted by the crosswalk ({col.promotion}); a null "
                "key value is not a promotable column.",
            )
        )
        if col.is_identifier:
            expectations.append(
                _expectation(
                    "expect_column_values_to_be_unique",
                    {"column": col.column},
                    f"The profiler detected {col.column} as {col.ctype} from its "
                    "content, and that type is an identifier: unique by construction.",
                )
            )
        regex = col.regex
        if regex:
            expectations.append(
                _expectation(
                    "expect_column_values_to_match_regex",
                    {"column": col.column, "regex": regex},
                    f"The profiler detected {col.column} as {col.ctype} from its "
                    "values, so the domain is fixed by the format, not guessed from "
                    "the column name.",
                )
            )
    return {
        "data_asset_type": None,
        "expectation_suite_name": f"{table}.expectations",
        "expectations": expectations,
        "meta": {
            "great_expectations_version": GX_VERSION,
            "notes": {
                "content": [
                    {
                        "text": (
                            f"Generated by silos from {len(rel.columns)} promoted "
                            f"column(s) of {rel.qualified}. Run this against the silo "
                            "itself, not against the crosswalk export."
                        )
                    }
                ]
            },
        },
    }


def build_gx_suites(cw: Crosswalk) -> dict[str, dict[str, Any]]:
    """Return ``{filename: gx_suite_document}`` for the whole crosswalk."""
    suites = {"mesh_silos_crosswalk.json": _crosswalk_suite(cw)}
    for rel in cw.relations:
        suites[f"{slug(f'{rel.silo}_{rel.asset}')}.json"] = _relation_suite(rel)
    return suites


# ---------------------------------------------------------------------------
# Soda Core 3 — SodaCL in YAML.
# ---------------------------------------------------------------------------

#: Every character that ends a SodaCL line. Soda is line-oriented, so a
#: line terminator is the only sequence that can terminate the construct a
#: name sits in — a ``#`` comment, a ``-`` dash comment, or a check line —
#: and start a new top-level check. ``\x85`` / ``U+2028`` / ``U+2029`` are
#: in the set because PyYAML decodes them inside a quoted scalar, so they
#: survive ``yaml.safe_load`` and reach Soda as line breaks too.
_SODACL_LINE_BREAKS = re.compile("[\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def _comment_text(value: str) -> str:
    """Render untrusted text so it cannot end a SodaCL line.

    The SodaCL counterpart of ``routes_to_sql._comment_text``, for the same
    reason. Quoting is what makes an identifier safe in *statement* position,
    and YAML's quoting is not a statement-position guarantee at all: the
    document is dumped from a dict, so ``yaml.safe_dump`` correctly escapes a
    newline and the YAML structure survives — but the *value* still contains
    it, and Soda reads the parsed string as SodaCL source. A column called
    ``col\\n  must be greater than 0`` therefore reached Soda as two lines: a
    column reference, then a check of the attacker's choosing, in a block
    MESH_SILOS generated. No YAML escape can prevent that, because nothing is wrong
    with the YAML.

    Every line break becomes a space; nothing else about the name changes, so
    the operator still reads the real column in the file. Note the trade-off
    this makes explicit: two distinct columns whose names differ only in a
    line break now render the same. Both entries are still emitted (the check
    list is a list of mappings, not one mapping), so nothing is silently
    dropped and Soda reports the duplicate check rather than MESH_SILOS hiding it.
    """
    return _SODACL_LINE_BREAKS.sub(" ", str(value))


def _soda_table_checks(cw_table: str, columns: Sequence[str],
                       promotion_column: str | None,
                       key_column: str | None, regexes: dict[str, str] | None = None,
                       unique_columns: Sequence[str] = (),
                       ranges: dict[str, tuple[float, float]] | None = None) -> list[Any]:
    """SodaCL checks for one table, as a nested ``list``.

    Every column reference is fully qualified (``<table>.<column>``),
    which stays unambiguous when several silo assets share one Soda data
    source. Each column appears in exactly one block: Soda rejects two
    check blocks for the same column as a conflict.

    The table and column names reach Soda as SodaCL text, so both go through
    :func:`_comment_text`; they are still the operator's real names, never a
    slug, because Soda has to resolve them against the real silo table.
    """
    checks: list[Any] = ["row_count > 0"]
    for column in columns:
        if column == promotion_column:
            # Handled below with its value-domain check. Emitting it here
            # too would give Soda two check blocks for one column.
            continue
        entry = ["must be not null"]
        if column == key_column:
            entry.append("must be unique")
        if column in unique_columns:
            entry.append("must be unique")
        if regexes and column in regexes:
            # SodaCL pattern literals are single-quoted and treat the
            # backslash literally, which is what the profiler's regexes
            # already assume (no double escaping needed here). The value is
            # one of CTYPE_REGEX's own constants, not customer data.
            entry.append(f"must match pattern '{regexes[column]}'")
        if ranges and column in ranges:
            low, high = ranges[column]
            entry.append(f"must be between {low} and {high}")
        checks.append(
            {
                f"{_comment_text(cw_table)}.{_comment_text(column)}": entry,
            }
        )
    if promotion_column:
        # Only the crosswalk table has a promotion column. A real silo
        # table does not, and asserting a domain on a column that is not
        # there is how a scan comes back red for the wrong reason.
        checks.append(
            {
                f"{_comment_text(cw_table)}.{_comment_text(promotion_column)}": [
                    "must be not null",
                    "must be in ['MATCH', 'CANDIDATE_LIKELY']",
                ]
            }
        )
    return checks


def build_soda_document(cw: Crosswalk) -> dict[str, Any]:
    """Build the SodaCL document as a dict, dumped by the caller.

    Layout: one ``checks for <datasource>`` key per silo (Soda's own
    unit of configuration), each holding a ``table <asset>`` block so
    ``row_count`` is scoped to one asset rather than to the whole silo.
    """
    doc: dict[str, Any] = {}

    # -- the crosswalk ---------------------------------------------------
    # Same constant the LookML view and the OpenMetadata table use, so
    # one crosswalk has one name across every artefact. Not
    # slug(cw.crosswalk_table): that would give "siloscrosswalk".
    cw_table = CROSSWALK_SLUG
    crosswalk_columns = [name for name, _t, _d in CROSSWALK_COLUMNS]
    doc[f"checks for {_comment_text(cw_table)}"] = [
        {
            f"table {cw_table}": _soda_table_checks(
                cw_table,
                crosswalk_columns,
                promotion_column="promotion",
                key_column="pair_key",
                # Evidence scores are unbounded in principle; anything
                # outside 0..100 means the crosswalk came from another
                # tool or a corrupted run.
                ranges={"best_score": (0, 100)},
            )
        }
    ]

    # -- one table block per silo asset, grouped by silo ------------------
    # These target the operator's REAL silo table, not the catalogue CSV
    # this repo writes. Only the promoted silo columns appear here: the
    # catalogue columns (column_fqn, best_score, pair_count ...) describe
    # the crosswalk export and are checked in the mesh_silos_crosswalk block
    # above. Listing both on one table would ask Soda for columns that
    # cannot both exist.
    for rel in cw.relations:
        datasource = slug(rel.silo)
        table = slug(rel.asset)
        regexes = {c.column: c.regex for c in rel.columns if c.regex}
        unique_columns = [c.column for c in rel.columns if c.is_identifier]
        block = {
            # slug() already folds a line break out of these two; running
            # them through _comment_text anyway keeps the rule at the
            # interpolation point instead of trusting the caller's slug.
            f"table {_comment_text(table)}": _soda_table_checks(
                table,
                [c.column for c in rel.columns],
                promotion_column=None,
                key_column=None,
                regexes=regexes,
                unique_columns=unique_columns,
            )
        }
        doc.setdefault(f"checks for {_comment_text(datasource)}", []).append(block)
    return doc


def write_great_expectations_suites(cw: Crosswalk, out_dir: Path) -> list[Path]:
    """Write one GE JSON suite per relation plus the crosswalk suite."""
    suite_dir = Path(out_dir) / "great_expectations" / "expectations"
    suite_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, suite in build_gx_suites(cw).items():
        path = suite_dir / name
        path.write_text(json.dumps(suite, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written


def write_soda_checks(cw: Crosswalk, out_dir: Path) -> Path:
    """Write ``soda/checks.yaml`` (SodaCL)."""
    import yaml

    soda_dir = Path(out_dir) / "soda"
    soda_dir.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump(
        build_soda_document(cw),
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=4096,
    )
    header = (
        "# Generated by silos (master prompt §9) from the promoted crosswalk.\n"
        "# Run with: soda scan -c checks.yaml -d <your_data_source>\n"
        "#\n"
        "# One rule is NOT here: GE's expect_compound_columns_to_be_unique over the\n"
        "# six pair-identity columns. SodaCL 3 has no multi-column uniqueness check,\n"
        "# and inventing one would produce a file soda rejects. Use pair_key, which\n"
        "# is unique-checked above and encodes the same six values.\n"
        "#\n"
    )
    path = soda_dir / "checks.yaml"
    path.write_text(header + body, encoding="utf-8")
    return path


def write_great_expectations(
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
) -> dict[str, Any]:
    """Build just the GE suites from a list of pairs.

    Registry entry point — matches the ``(pairs, out_dir, include=...)``
    shape every other exporter uses, so :mod:`mesh_silos.fabric.registry` can
    call them uniformly.
    """
    out_dir = Path(out_dir)
    cw = build_crosswalk(pairs, include=include)
    suites = write_great_expectations_suites(cw, out_dir)
    return {
        "suites": suites,
        "dir": out_dir / "great_expectations" / "expectations",
        "count": len(suites),
    }


def write_soda(
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
) -> dict[str, Any]:
    """Build just ``soda/checks.yaml`` from a list of pairs."""
    out_dir = Path(out_dir)
    cw = build_crosswalk(pairs, include=include)
    path = write_soda_checks(cw, out_dir)
    return {"checks": path, "dir": path.parent}


def write_data_quality_exports(
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
) -> dict[str, Any]:
    """Build the whole data-quality deliverable.

    Returns ``{"great_expectations": [...], "soda": Path, ...}`` — the GE
    list holds one Path per suite written.
    """
    out_dir = Path(out_dir)
    cw = build_crosswalk(pairs, include=include)
    gx = write_great_expectations_suites(cw, out_dir)
    soda = write_soda_checks(cw, out_dir)
    return {
        "great_expectations": gx,
        "soda": soda,
        "suites": len(gx),
        "crosswalk": cw.summary(),
    }