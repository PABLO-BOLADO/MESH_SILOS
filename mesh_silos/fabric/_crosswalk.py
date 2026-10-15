"""Shared crosswalk view model for the consumption exporters.

Nothing in this module writes a file. Every exporter in
:mod:`mesh_silos.fabric` — Power BI, Tableau, Looker, OpenMetadata, and the
data-quality exporters — needs the same three facts derived from the
promoted crosswalk:

1. which ``(silo, asset)`` relations exist and which columns they expose,
2. what the schema profiler *detected* from the values of each column
   (its ``ctype`` and PII level),
3. which column pairs were promoted, and on what score.

Deriving them once is what keeps the exporters honest with each other.
Power BI and Tableau cannot disagree about which columns exist, because
neither one re-derives the answer — both ask this module.

The ctype comes from the evidence ``extras``, i.e. from what the
profiler found in the *content*, not from the column name. A column
named ``id`` that profiles as ``id_strong`` gets the identifier rules; a
column named ``nif`` that profiles as ``free_text`` gets none. This is
the same contract the rest of MESH_SILOS holds (master prompt §6), and it is
why these exporters do not fall back to name-based heuristics the way
:func:`mesh_silos.outputs.real_artefacts._regex_for` does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from ..core import CandidatePair

#: Promotions that count as "the crosswalk said yes". Same subset the CLI
#: writes into ``id_crosswalk.csv``.
PROMOTED: tuple[str, ...] = ("MATCH", "CANDIDATE_LIKELY")

#: Regex per detected ``CType``. Only types whose *syntax* is fixed by a
#: standard get an entry — an ``enum`` does not, because the crosswalk
#: does not carry the observed domain (see ``expect_column_values_to_be_in_set``
#: in the data-quality exporter, which is used only where we do know the
#: domain: the crosswalk's own ``promotion`` column).
#:
#: These are deliberately written to match :mod:`mesh_silos.profilers.schema`
#: so a column that the profiler accepted will also pass its own
#: expectation.
CTYPE_REGEX: dict[str, str] = {
    "email": r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    "phone_e164": r"^\+[1-9]\d{6,14}$",
    "nif_es": r"^\d{8}[A-Z]$",
    "nif_pt": r"^\d{9}$",
    "cif_es": r"^[A-Z]\d{7}[A-Z0-9]$",
    "iban": r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$",
    "bic": r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$",
    "ein": r"^\d{2}-\d{7}$",
    "iso_country": r"^[A-Z]{2}$",
    "iso_currency": r"^[A-Z]{3}$",
}

#: CTypes that carry an identifier, i.e. are unique *by construction*.
#: Uniqueness is asserted on these and on nothing else.
IDENTIFIER_CTYPES: frozenset[str] = frozenset(
    {"id_strong", "email", "phone_e164", "nif_es", "nif_pt", "cif_es", "iban", "bic", "ein"}
)


# ---------------------------------------------------------------------------
# Naming helpers — every exporter needs a stable identifier per table and
# per column, and they all have different rules (DAX forbids spaces and
# leading digits, LookML forbids dashes, Tableau allows almost anything).
# ---------------------------------------------------------------------------

_SLUG_RE = re.compile(r"[^0-9a-zA-Z]+")


def slug(text: str, fallback: str = "x") -> str:
    """Collapse ``text`` to ``[A-Za-z0-9_]``, lowercase, no leading digit.

    Every exporter funnels its identifiers through here so that "the
    Power BI table for crm_export" and "the Looker view for crm_export"
    are the same string. An empty result becomes ``fallback`` rather
    than an empty identifier, which is a syntax error in every one of
    the three tools.
    """
    out = _SLUG_RE.sub("_", str(text)).strip("_").lower()
    out = re.sub(r"_+", "_", out)
    if not out:
        return fallback
    if out[0].isdigit():
        out = f"c_{out}"
    return out


def quote_tmdl(text: str) -> str:
    """Quote a TMDL string property value.

    TMDL accepts a bare identifier for a value with no spaces and no
    punctuation; anything else must be double quoted. Silo and asset
    names are user data ("Clientes ES", "ventas_2024 (q1)") so this
    cannot be skipped.
    """
    if text and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text):
        return text
    escaped = str(text).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def xml_attr(text: str) -> str:
    """Escape a value for use inside a Tableau XML attribute."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("\r", " ").replace("\n", " ")
    )


def xml_comment(text: str) -> str:
    """Escape a value for use inside an XML *comment*.

    :func:`xml_text` handles ``&`` / ``<`` / ``>``, but XML comments carry
    one rule it cannot express: ``--`` may not appear anywhere inside a
    comment, because it terminates it. An asset name is customer data, so
    an asset called ``crm--export`` would close the comment early and make
    the whole workbook unparseable -- Tableau would then refuse to open it.
    Runs of hyphens are broken up here, which keeps the comment readable
    without dropping the operator's text.
    """
    out = xml_text(text)
    while "--" in out:
        out = out.replace("--", "- -")
    # A comment must not end with '-', or the closing delimiter merges.
    return out.rstrip("-")


def xml_text(text: str) -> str:
    """Escape a value for use as Tableau XML element text."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\r", " ").replace("\n", " ")
    )


# ---------------------------------------------------------------------------
# The model.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ColumnSpec:
    """One column of one silo asset, as the crosswalk knows it."""

    silo: str
    asset: str
    column: str
    ctype: str | None = None
    pii: str | None = None
    #: Strongest promotion any promoted pair reached for this column.
    #: Carried from the pair, never inferred — a column only claims
    #: MATCH because a real pair says so.
    promotion: str = "NO"
    best_score: float = 0.0
    pair_count: int = 0
    #: Physical namespace of the asset. Part of the identity, so a warehouse
    #: holding ``ventas.orders`` and ``staging.orders`` models them as two
    #: tables in the BI tool rather than one. Empty when the source has none.
    schema: str = ""

    @property
    def table(self) -> str:
        """Stable key for the ``(silo[, schema], asset)`` relation.

        Drops the empty parts, so a source with no namespace keeps the
        pre-v0.8.64 key ``silo/asset`` byte for byte.
        """
        return "/".join(p for p in (self.silo, self.schema, self.asset) if p)

    @property
    def fqn(self) -> str:
        return ".".join(p for p in (self.silo, self.schema, self.asset, self.column) if p)

    @property
    def is_identifier(self) -> bool:
        return self.ctype in IDENTIFIER_CTYPES

    @property
    def regex(self) -> str | None:
        return CTYPE_REGEX.get(self.ctype or "")


@dataclass(frozen=True)
class Relation:
    """A ``(silo, asset)`` pair that the crosswalk actually touched.

    MESH_SILOS never moves data, so a Relation is a *description* of a table
    that already exists on the operator's side. The exporters turn it
    into a table/view/relation declaration; the operator still points
    the tool at their real silo.
    """

    silo: str
    asset: str
    columns: tuple[ColumnSpec, ...] = ()
    schema: str = ""

    @property
    def key(self) -> str:
        return "/".join(p for p in (self.silo, self.schema, self.asset) if p)

    @property
    def name(self) -> str:
        """Tool-neutral identifier (``customers_es/customers_es``)."""
        return slug("_".join(p for p in (self.silo, self.schema, self.asset) if p))

    @property
    def qualified(self) -> str:
        return ".".join(p for p in (self.silo, self.schema, self.asset) if p)

    def column(self, name: str) -> ColumnSpec | None:
        for c in self.columns:
            if c.column == name:
                return c
        return None


@dataclass(frozen=True)
class JoinEdge:
    """A promoted pair, normalised to (from_relation, to_relation).

    Self-pairs (both sides in the same silo/asset) are kept but flagged
    via :attr:`is_self`, because Power BI and Looker can express them
    and Tableau's logical layer can too, but the name has to differ.
    """

    left: ColumnSpec
    right: ColumnSpec
    promotion: str
    best_score: float
    is_self: bool = False


@dataclass(frozen=True)
class Crosswalk:
    """Everything the exporters need, derived once."""

    pairs: tuple[CandidatePair, ...] = ()
    relations: tuple[Relation, ...] = ()
    edges: tuple[JoinEdge, ...] = ()

    # -- convenience ------------------------------------------------------
    @property
    def columns(self) -> tuple[ColumnSpec, ...]:
        return tuple(c for r in self.relations for c in r.columns)

    @property
    def crosswalk_table(self) -> str:
        return "MeshSilosCrosswalk"

    @property
    def matched_edges(self) -> tuple[JoinEdge, ...]:
        return tuple(e for e in self.edges if e.promotion == "MATCH")

    @property
    def join_edges(self) -> tuple[JoinEdge, ...]:
        """Edges that may be emitted as a *structural* relationship.

        Only MATCH, and never a pair inside one silo asset. The reasoning
        is not cosmetic: a relationship in Power BI, a join relation in
        Tableau, a ``join_one`` in LookML and a ``Join`` in OpenMetadata
        all assert "these two columns are the same thing, and these two
        tables are related". A CANDIDATE_LIKELY pair is, by the
        algorithm's own definition, one that has *not* reached that
        conclusion — it is queued for a human to review. Turning one into
        a relationship would assert in a BI tool exactly what silos
        declined to assert, and it would do it silently.

        CANDIDATE_LIKELY pairs are still exported: as rows in the
        crosswalk table, where a steward sees the score and decides.
        """
        return tuple(e for e in self.edges if e.promotion == "MATCH" and not e.is_self)

    def relation_for(self, key: str) -> Relation | None:
        for r in self.relations:
            if r.key == key:
                return r
        return None

    def summary(self) -> dict[str, object]:
        return {
            "pairs": len(self.pairs),
            "relations": len(self.relations),
            "columns": len(self.columns),
            "edges": len(self.edges),
            "matched_edges": len(self.matched_edges),
            "join_edges": len(self.join_edges),
        }


#: Promotion ranking, strongest first. A column that appears in a MATCH
#: pair *and* a CANDIDATE_LIKELY pair is a MATCH column.
_PROMOTION_RANK: dict[str, int] = {"MATCH": 2, "CANDIDATE_LIKELY": 1, "NO": 0}


def _strongest(a: str, b: str) -> str:
    return a if _PROMOTION_RANK.get(a, 0) >= _PROMOTION_RANK.get(b, 0) else b


def _column_attributes(pair: CandidatePair) -> tuple[dict[str, str], dict[str, str]]:
    """Extract per-side ``ctype`` and ``pii`` from a pair's evidence.

    ``left_ctype``/``right_ctype`` come from the lateral worker and are
    per-side. The identifier worker's ``ctype`` is *shared* by
    construction (it only fires when both sides agree), so it is the
    fallback, not the primary source. Same for ``left_pii``/``right_pii``.
    """
    left: dict[str, str] = {}
    right: dict[str, str] = {}
    for ev in pair.evidence:
        extras = ev.extras or {}
        shared_ctype = extras.get("ctype")
        if shared_ctype:
            left.setdefault("ctype", str(shared_ctype))
            right.setdefault("ctype", str(shared_ctype))
        if extras.get("left_pii"):
            left.setdefault("pii", str(extras["left_pii"]))
        if extras.get("right_pii"):
            right.setdefault("pii", str(extras["right_pii"]))
        if extras.get("left_ctype"):
            left["ctype"] = str(extras["left_ctype"])
        if extras.get("right_ctype"):
            right["ctype"] = str(extras["right_ctype"])
    return left, right


def build_crosswalk(
    pairs: Iterable[CandidatePair],
    *,
    include: Sequence[str] = PROMOTED,
) -> Crosswalk:
    """Build the exporter-facing view of ``pairs``.

    ``include`` defaults to every promoted pair (``MATCH`` +
    ``CANDIDATE_LIKELY``) — the same subset ``id_crosswalk.csv``
    contains. Pass ``include=("MATCH",)`` to model only the pairs the
    algorithm is sure about.
    """
    wanted = set(include)
    kept = tuple(p for p in pairs if p.promotion in wanted)

    columns: dict[tuple[str, str, str, str], ColumnSpec] = {}
    edges: list[JoinEdge] = []

    def touch(ref, attrs: dict[str, str], pair: CandidatePair) -> ColumnSpec:
        key = (ref.silo, ref.schema, ref.asset, ref.column)
        prev = columns.get(key)
        if prev is None:
            columns[key] = ColumnSpec(
                silo=ref.silo,
                asset=ref.asset,
                column=ref.column,
                schema=ref.schema,
                ctype=attrs.get("ctype"),
                pii=attrs.get("pii"),
                promotion=pair.promotion,
                best_score=pair.best_score,
                pair_count=1,
            )
        else:
            columns[key] = ColumnSpec(
                silo=prev.silo,
                asset=prev.asset,
                column=prev.column,
                schema=prev.schema,
                ctype=prev.ctype or attrs.get("ctype"),
                pii=prev.pii or attrs.get("pii"),
                promotion=_strongest(prev.promotion, pair.promotion),
                best_score=max(prev.best_score, pair.best_score),
                pair_count=prev.pair_count + 1,
            )
        return columns[key]

    for pair in kept:
        left_attrs, right_attrs = _column_attributes(pair)
        left = touch(pair.left, left_attrs, pair)
        right = touch(pair.right, right_attrs, pair)
        edges.append(
            JoinEdge(
                left=left,
                right=right,
                promotion=pair.promotion,
                best_score=pair.best_score,
                is_self=(left.table == right.table),
            )
        )

    grouped: dict[str, list[ColumnSpec]] = {}
    for col in columns.values():
        grouped.setdefault(col.table, []).append(col)

    relations = tuple(
        Relation(
            silo=cols[0].silo,
            schema=cols[0].schema,
            asset=cols[0].asset,
            columns=tuple(sorted(cols, key=lambda c: c.column)),
        )
        for _key, cols in sorted(grouped.items())
    )
    return Crosswalk(pairs=kept, relations=relations, edges=tuple(edges))


# ---------------------------------------------------------------------------
# Crosswalk rows — the long, one-row-per-pair form that the BI tools read.
# ---------------------------------------------------------------------------

#: Columns of the exported crosswalk table. Kept here (not in each
#: exporter) so the Power BI model, the Tableau datasource, the Looker
#: view and the OpenMetadata schema all describe the *same* table.
CROSSWALK_COLUMNS: tuple[tuple[str, str, str], ...] = (
    # (column name, dax/tmsl type, human description)
    ("pair_key", "string", "Stable identity of this promoted pair"),
    ("promotion", "string", "MATCH or CANDIDATE_LIKELY"),
    ("best_score", "double", "Strongest single evidence score"),
    ("evidence_summary", "string", "Evidence types joined by +"),
    ("evidence_count", "int64", "Number of evidence records behind the promotion"),
    ("left_silo", "string", "Silo of the left column"),
    ("left_schema", "string", "Schema of the left column ('' when the source has none)"),
    ("left_asset", "string", "Asset (table/file) of the left column"),
    ("left_column", "string", "Left column name"),
    ("left_column_fqn", "string", "Left column as silo[/schema]/asset/column"),
    ("left_ctype", "string", "Content-detected type of the left column"),
    ("left_pii", "string", "PII level of the left column"),
    ("right_silo", "string", "Silo of the right column"),
    ("right_schema", "string", "Schema of the right column ('' when the source has none)"),
    ("right_asset", "string", "Asset (table/file) of the right column"),
    ("right_column", "string", "Right column name"),
    ("right_column_fqn", "string", "Right column as silo[/schema]/asset/column"),
    ("right_ctype", "string", "Content-detected type of the right column"),
    ("right_pii", "string", "PII level of the right column"),
)


def crosswalk_rows(cw: Crosswalk) -> list[dict[str, object]]:
    """Flatten the promoted crosswalk into :data:`CROSSWALK_COLUMNS` rows.

    ``pair_key`` is ``silo.asset.column|silo.asset.column`` — readable,
    and stable across runs because the candidate pairs are enumerated
    deterministically by the orchestrator.
    """
    rows: list[dict[str, object]] = []
    for pair in sorted(
        cw.pairs,
        key=lambda p: (p.left.silo, p.left.schema, p.left.asset, p.left.column,
                        p.right.silo, p.right.schema, p.right.asset, p.right.column),
    ):
        left_attrs, right_attrs = _column_attributes(pair)
        left = ".".join(p for p in (pair.left.silo, pair.left.schema, pair.left.asset, pair.left.column) if p)
        right = ".".join(p for p in (pair.right.silo, pair.right.schema, pair.right.asset, pair.right.column) if p)
        left_fqn = "/".join(p for p in (pair.left.silo, pair.left.schema, pair.left.asset, pair.left.column) if p)
        right_fqn = "/".join(p for p in (pair.right.silo, pair.right.schema, pair.right.asset, pair.right.column) if p)
        types = [e.evidence_type.value for e in pair.evidence]
        rows.append(
            {
                "pair_key": f"{left}|{right}",
                "promotion": pair.promotion,
                "best_score": round(pair.best_score, 4),
                "evidence_summary": "+".join(types) if types else "",
                "evidence_count": len(pair.evidence),
                "left_silo": pair.left.silo,
                "left_schema": pair.left.schema,
                "left_asset": pair.left.asset,
                "left_column": pair.left.column,
                "left_column_fqn": left_fqn,
                "left_ctype": left_attrs.get("ctype") or "",
                "left_pii": left_attrs.get("pii") or "",
                "right_silo": pair.right.silo,
                "right_schema": pair.right.schema,
                "right_asset": pair.right.asset,
                "right_column": pair.right.column,
                "right_column_fqn": right_fqn,
                "right_ctype": right_attrs.get("ctype") or "",
                "right_pii": right_attrs.get("pii") or "",
            }
        )
    return rows


#: Column metadata for the silo dimension tables each exporter builds.
#: Those tables list the columns the crosswalk promoted, one row each —
#: they are derived from the crosswalk, so we can write them out.
#:
#: ``silo``/``asset`` are constant per table. They look redundant, and
#: they are carried deliberately: the CSV extract is then self-identifying
#: once it leaves the exporter.
#:
#: ``column_fqn`` is ``silo/asset/column`` and is the primary key of the
#: catalogue. Every relationship the BI exporters emit joins the crosswalk
#: fact table to a catalogue on it. The obvious alternative — joining two
#: catalogues on the pair's two column names (``Dim_a.dni`` to
#: ``Dim_b.contact_nif``) — produces a relationship pointing at columns
#: that do not exist in those tables, because a catalogue has one row per
#: column rather than one column per silo column.
RELATION_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("column_fqn", "string", "Primary key: silo[/schema]/asset/column"),
    ("silo", "string", "Silo this row belongs to"),
    ("schema", "string", "Schema (empty when the source has none)"),
    ("asset", "string", "Asset (table/file) inside the silo"),
    ("column_name", "string", "Column name inside the silo asset"),
    ("column_key", "string", "slug of the column name"),
    ("ctype", "string", "Content-detected type (empty when the profiler was silent)"),
    ("pii", "string", "PII level (empty when unknown)"),
    ("promotion", "string", "Best promotion this column reached in the crosswalk"),
    ("best_score", "double", "Best score reached by this column"),
    ("pair_count", "int64", "How many promoted pairs reference this column"),
)

#: Relation-column name -> Looker/TMSL numeric type, for the exporters
#: that need to type a constant per-relation column.
NUMERIC_RELATION_COLUMNS: frozenset[str] = frozenset({"best_score", "pair_count"})


def relation_rows(rel: Relation) -> list[dict[str, object]]:
    """Rows for one silo dimension table."""
    rows = []
    for c in rel.columns:
        rows.append(
            {
                "column_fqn": "/".join(
                    p for p in (c.silo, c.schema, c.asset, c.column) if p
                ),
                "silo": c.silo,
                "schema": c.schema,
                "asset": c.asset,
                "column_name": c.column,
                "column_key": slug(c.column),
                "ctype": c.ctype or "",
                "pii": c.pii or "",
                "promotion": c.promotion,
                "best_score": round(c.best_score, 4),
                "pair_count": c.pair_count,
            }
        )
    return rows