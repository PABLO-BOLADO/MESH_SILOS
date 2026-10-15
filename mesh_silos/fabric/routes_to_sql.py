"""Route → SQL. Turns a route model into executable warehouse SQL.

The artefact is one view per identifier concept::

    mesh_silos_email AS
        SELECT l."email" AS "email__customers_es",
               r1."email" AS "email__customers_pt",
               ...
        FROM <anchor table> AS l
        LEFT JOIN <other table>  AS r1 ON l."email" = r1."email"
        LEFT JOIN <other table>  AS r2 ON l."email" = r2."email"

The anchor is the best-connected column of the concept (see
``route_model._make_concept``) and the joins are ``LEFT`` so the view
never drops a customer that only one silo knows about — a crosswalk
that loses rows on federation is worse than one that leaves NULLs.

Dialect differences that actually matter are in :data:`DIALECTS`, not
guessed at the call site:

===================  ==========================  =====================
dialect              materialised view          identifier limit
===================  ==========================  =====================
``postgresql``       ``CREATE MATERIALIZED      63 bytes
                     VIEW``
``duckdb``           ``CREATE MATERIALIZED      255 bytes
                     VIEW``
``sqlite``           *no such statement* —      1000 bytes
                     falls back to ``CREATE
                     TABLE AS``
===================  ==========================  =====================

The SQLite fallback is not a silent degradation: the emitted file
carries a comment on every statement saying it materialised as a table
and how to drop it, because ``DROP MATERIALIZED VIEW`` would fail on
the next refresh.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from ..core import CandidatePair
from .identifiers import quote_identifier, quote_qualified, slugify
from .route_model import RouteConcept, RouteModel, build_route_model

__all__ = [
    "DIALECTS",
    "SqlDialect",
    "build_route_model_sql",
    "build_view_sql",
    "get_dialect",
    "register_dialect",
    "view_name",
    "write_sql_bundle",
]


@dataclass(frozen=True)
class SqlDialect:
    """One target SQL engine.

    Immutable and frozen: a dialect is a fact about the target engine,
    not a tunable. ``register_dialect`` is the supported way to add one.
    """

    name: str
    #: Character that delimits a quoted identifier. ANSI SQL, PostgreSQL,
    #: SQLite and DuckDB all use ``"``; MySQL-family dialects use a
    #: backtick, which is why it is data and not a constant.
    quote_char: str = '"'
    #: Bytes an identifier may occupy. PostgreSQL truncates at 63 which
    #: would silently merge two customer columns, so the exporters refuse
    #: longer names instead of letting the engine truncate.
    max_identifier_length: int = 63
    #: Whether the engine has a materialised-view statement at all.
    supports_materialized_view: bool = True
    #: Statement that refreshes a materialised view, ``{name}``-templated.
    refresh_statement: str | None = None

    def quote(self, name: str, *, kind: str = "identifier") -> str:
        return quote_identifier(
            name, quote=self.quote_char, kind=kind, max_length=self.max_identifier_length
        )

    def quote_relation(self, parts: Sequence[str]) -> str:
        return quote_qualified(parts, quote=self.quote_char, max_length=self.max_identifier_length)

    def render_create(
        self,
        relation: str,
        body: str,
        *,
        materialized: bool,
    ) -> str:
        """Return the ``CREATE`` statement for ``relation``.

        ``relation`` arrives already quoted — it may carry a schema.
        """
        if not materialized:
            return f"CREATE VIEW IF NOT EXISTS {relation} AS\n{body};"
        if self.supports_materialized_view:
            return f"CREATE MATERIALIZED VIEW IF NOT EXISTS {relation} AS\n{body};"
        return f"CREATE TABLE {relation} AS\n{body};"

    def render_drop(self, relation: str) -> str:
        """How to remove the object again — refresh-safe."""
        if self.supports_materialized_view:
            return f"DROP MATERIALIZED VIEW IF EXISTS {relation};"
        return f"DROP TABLE IF EXISTS {relation};"

    def render_refresh(self, relation: str) -> str | None:
        if self.refresh_statement is None:
            return None
        return self.refresh_statement.format(name=relation)


POSTGRESQL = SqlDialect(
    name="postgresql",
    max_identifier_length=63,
    supports_materialized_view=True,
    refresh_statement="REFRESH MATERIALIZED VIEW {name};",
)

DUCKDB = SqlDialect(
    name="duckdb",
    max_identifier_length=255,
    supports_materialized_view=True,
    refresh_statement="REFRESH MATERIALIZED VIEW {name};",
)

SQLITE = SqlDialect(
    name="sqlite",
    max_identifier_length=1000,
    supports_materialized_view=False,
    refresh_statement=None,
)

#: Dialect registry. Adding an engine is one ``SqlDialect(...)`` plus one
#: ``DIALECTS[...] = ...`` line — no exporter changes.
DIALECTS: dict[str, SqlDialect] = {
    "postgresql": POSTGRESQL,
    "duckdb": DUCKDB,
    "sqlite": SQLITE,
}


def register_dialect(dialect: SqlDialect, *, replace: bool = False) -> SqlDialect:
    """Add ``dialect`` to the registry. First-class, no exporter edits."""
    if dialect.name in DIALECTS and not replace:
        raise ValueError(
            f"dialect {dialect.name!r} is already registered; pass replace=True to override"
        )
    DIALECTS[dialect.name] = dialect
    return dialect


def get_dialect(name: str | SqlDialect) -> SqlDialect:
    if isinstance(name, SqlDialect):
        return name
    try:
        return DIALECTS[name.lower()]
    except KeyError:
        raise ValueError(
            f"unknown SQL dialect {name!r}; known dialects: {sorted(DIALECTS)}"
        ) from None


# ---------------------------------------------------------------------------
# Relation naming.
# ---------------------------------------------------------------------------

#: Physical placement of each silo. The crosswalk records the asset name
#: as the engine saw it (``accounts.parquet`` for a Parquet file, the
#: table name for SQLite); where that object actually *lives* in the
#: warehouse is deployment knowledge MESH_SILOS does not have. The default is
#: the asset name alone, unquoted-qualified, and the operator overrides it
#: with ``--source-map``.
def default_sources(model: RouteModel) -> dict[str, list[str]]:
    sources: dict[str, list[str]] = {}
    for ref in model.columns:
        sources.setdefault(ref.silo, [ref.asset])
    return sources


def _relation(ref_silo: str, ref_asset: str, sources: dict[str, list[str]] | None) -> list[str]:
    if sources and ref_silo in sources:
        return list(sources[ref_silo])
    return [ref_asset]


def view_name(concept: RouteConcept, *, view_prefix: str = "mesh_silos") -> str:
    """The unquoted name of the relation ``concept`` renders to.

    Exposed because callers (and tests) need to *query* the view the
    exporter just wrote; guessing the name from the anchor column would
    break the moment two concepts slugify to the same string.
    """
    return f"{view_prefix}_{concept.key}"


def _column_alias(silo: str, column: str) -> str:
    """Output column name: readable, and unique per (silo, column)."""
    return f"{slugify(silo, fallback='silo')}__{slugify(column, fallback='col')}"


def _comment_text(value: str) -> str:
    """Render untrusted text so it cannot end a ``--`` comment.

    Quoting protects an identifier in *statement* position, but a comment
    is not a quoting context: a newline inside a customer's column name
    terminates the comment and everything after it on the next line is
    parsed as SQL. A column called ``email\\nDROP TABLE t; --`` therefore
    put a live ``DROP TABLE`` into the generated file — reproducible with
    ``sqlite3.Connection.executescript`` on the comment block alone, no
    naive ``;`` splitting required. Newlines and carriage returns become a
    space; nothing else about the name changes.
    """
    return str(value).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


# ---------------------------------------------------------------------------
# Statement generation.
# ---------------------------------------------------------------------------


def build_view_sql(
    concept: RouteConcept,
    *,
    dialect: str | SqlDialect = "postgresql",
    sources: dict[str, list[str]] | None = None,
    materialized: bool = False,
    view_prefix: str = "mesh_silos",
) -> str:
    """One executable statement for ``concept``.

    The alias of each column is ``<silo>__<column>`` so the operator can
    tell which silo a value came from without reading the join; the
    identifiers themselves are quoted through the dialect, never
    concatenated.
    """
    d = get_dialect(dialect)
    if len(concept.columns) < 2:
        raise ValueError(
            f"concept {concept.key!r} has {len(concept.columns)} column(s); "
            "a route needs at least two to join"
        )

    anchor = concept.anchor
    anchor_rel = d.quote_relation(_relation(anchor.silo, anchor.asset, sources))
    anchor_alias = "l"
    anchor_col = d.quote(anchor.column, kind="column")

    selects = [
        f"    {anchor_alias}.{anchor_col} AS "
        f"{d.quote(_column_alias(anchor.silo, anchor.column), kind='column alias')}"
    ]
    joins: list[str] = []
    for i, ref in enumerate(concept.followers, start=1):
        alias = f"r{i}"
        rel = d.quote_relation(_relation(ref.silo, ref.asset, sources))
        col = d.quote(ref.column, kind="column")
        out = d.quote(_column_alias(ref.silo, ref.column), kind="column alias")
        selects.append(f"    {alias}.{col} AS {out}")
        joins.append(f"LEFT JOIN {rel} AS {alias} ON {anchor_alias}.{anchor_col} = {alias}.{col}")

    body = "SELECT\n" + ",\n".join(selects) + f"\nFROM {anchor_rel} AS {anchor_alias}"
    if joins:
        body += "\n" + "\n".join(joins)

    relation = d.quote(view_name(concept, view_prefix=view_prefix), kind="relation")
    return d.render_create(relation, body, materialized=materialized)


def _referenced_relations(model: RouteModel) -> set[tuple[str, str]]:
    """Every ``(silo, asset)`` pair the emitted views actually read.

    The header has to list these, because it is the map a deployment
    engineer reads to know which physical tables to create. Deriving it
    from the concepts keeps it in step with the FROM and JOIN clauses by
    construction, instead of by coincidence.

    v0.8.19: it previously iterated the silos and guessed the asset from
    the silo name, so without a ``--source-map`` it documented relations
    the statements never touch.
    """
    pairs: set[tuple[str, str]] = set()
    for concept in model.concepts:
        anchor = concept.anchor
        pairs.add((anchor.silo, anchor.asset))
        for ref in concept.followers:
            pairs.add((ref.silo, ref.asset))
    return pairs


def _header(model: RouteModel, d: SqlDialect, *, materialized: bool, sources) -> list[str]:
    lines = [
        "-- Generated by silos — route SQL. Do not edit by hand.",
        f"-- Dialect: {d.name}. Promoted pairs only: "
        f"{model.n_edges} edge(s) over {len(model.concepts)} concept(s).",
        f"-- {model.skipped} non-promoted pair(s) were excluded from every join.",
        "--",
        "-- Physical placement comes from the source map; where an object",
        "-- actually lives is deployment knowledge MESH_SILOS does not have.",
    ]
    # v0.8.19: this iterated silos and called ``_relation(silo, silo, ...)``,
    # i.e. it assumed each silo's asset name equals the silo's name. The
    # FROM and JOIN clauses above use the real ``(silo, asset)`` pairs, so
    # without a ``--source-map`` the header documented five of six
    # relations that the file does not read. The generated SQL then failed
    # against a real database: ``no such table: main.accounts.parquet``.
    # The header is the part a deployment engineer trusts when wiring the
    # physical tables, so it must name what the statements actually use.
    #
    # Enumerated from the concepts, not from ``model.columns``: a column
    # can appear in the model without any view reading its relation.
    for ref_silo, ref_asset in sorted(_referenced_relations(model)):
        parts = _relation(ref_silo, ref_asset, sources)
        lines.append(f"--   {_comment_text(ref_silo)} -> {d.quote_relation(parts)}")
    lines.append("--")
    if materialized and not d.supports_materialized_view:
        # The wording deliberately avoids the literal statement name: a
        # reader (and a test) grepping this file for "CREATE MATERIALIZED
        # VIEW" must not find one on a dialect that cannot run it.
        lines.append(
            f"-- {d.name} has no materialised-view statement; each concept below "
            "materialises as a table."
        )
    lines.append("-- Values are joined by equality. If two silos store the same")
    lines.append("-- key in different formats, normalise in the source view first.")
    return lines


def _concept_comment(concept: RouteConcept) -> list[str]:
    flag = (
        ""
        if concept.promotion == "MATCH"
        else "  [CANDIDATE_LIKELY — review before depending on it]"
    )
    lines = [
        f"-- concept: {_comment_text(concept.key)}{flag}",
        f"--   {_comment_text(concept.label())}",
        f"--   promotion={concept.promotion} score={concept.best_score:.3f} "
        f"edges={len(concept.edges)}",
    ]
    for e in concept.edges:
        lines.append(
            f"--   evidence[{e.promotion} {e.score:.3f}]: "
            f"{_comment_text(e.left.silo)}.{_comment_text(e.left.asset)}."
            f"{_comment_text(e.left.column)} <-> "
            f"{_comment_text(e.right.silo)}.{_comment_text(e.right.asset)}."
            f"{_comment_text(e.right.column)} :: {e.evidence_summary}"
        )
    if concept.promotion != "MATCH":
        lines.append(
            "--   built from CANDIDATE_LIKELY evidence only: the values may "
            "disagree."
        )
    return lines


def build_route_model_sql(
    model: RouteModel,
    *,
    dialect: str | SqlDialect = "postgresql",
    sources: dict[str, list[str]] | None = None,
    materialized: bool = False,
    view_prefix: str = "mesh_silos",
    held_back_comment: bool = True,
) -> str:
    """One ``.sql`` file containing every concept of ``model``."""
    d = get_dialect(dialect)
    out: list[str] = _header(model, d, materialized=materialized, sources=sources)

    if held_back_comment and model.held_back:
        out.append("--")
        out.append("-- Candidate pairs deliberately NOT joined: they reach across")
        out.append("-- a concept boundary, and a soft edge must not merge two")
        out.append("-- strong concepts.")
        for e in model.held_back:
            out.append(
                f"--   held back: {_comment_text(e.left.silo)}.{_comment_text(e.left.asset)}."
                f"{_comment_text(e.left.column)} <-> "
                f"{_comment_text(e.right.silo)}.{_comment_text(e.right.asset)}."
                f"{_comment_text(e.right.column)} "
                f"({e.score:.3f} {e.evidence_summary})"
            )

    for concept in model.concepts:
        out.append("--")
        out.extend(_concept_comment(concept))
        out.append(
            build_view_sql(
                concept,
                dialect=d,
                sources=sources,
                materialized=materialized,
                view_prefix=view_prefix,
            )
        )

    if materialized:
        out.append("--")
        out.append("-- Refresh / replace:")
        for concept in model.concepts:
            relation = d.quote(view_name(concept, view_prefix=view_prefix), kind="relation")
            refresh = d.render_refresh(relation)
            if refresh:
                out.append(f"--   {refresh}")
            else:
                out.append(f"--   {d.render_drop(relation)}")
                # The replacement hint is a multi-line statement; every
                # one of its lines has to carry the comment prefix or the
                # body (``<same SELECT>;``) lands in the file as live SQL
                # and the "generated, do not edit" bundle no longer runs.
                for line in d.render_create(
                    relation, "<same SELECT>", materialized=True
                ).splitlines():
                    out.append(f"--   {line}" if line.strip() else "--")
    return "\n".join(out) + "\n"


def write_sql_bundle(
    pairs: Sequence[CandidatePair],
    out_dir: Path,
    *,
    dialect: str | SqlDialect = "postgresql",
    sources: dict[str, list[str]] | None = None,
    materialized: bool = False,
    view_prefix: str = "mesh_silos",
    filename: str | None = None,
) -> Path:
    """Write ``federated_<dialect>.sql`` under ``out_dir``."""
    d = get_dialect(dialect)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    model = build_route_model(pairs)
    sql = build_route_model_sql(
        model,
        dialect=d,
        sources=sources,
        materialized=materialized,
        view_prefix=view_prefix,
    )
    name = filename or f"federated_{d.name}.sql"
    out = out_dir / name
    out.write_text(sql, encoding="utf-8")
    return out