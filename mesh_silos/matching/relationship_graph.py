"""The relationship graph — tables as nodes, concepts as edges.

The crosswalk says "these two *columns* are the same thing". A person
reading it then has to do the graph in their head: which tables, which
silos, and — the question this module exists to answer — **is there a
table that links two silos that are not otherwise related?**

That table is a *bridge* (a transitory node): it holds a key that belongs
to one silo and another key that belongs to a third. It is the most
valuable thing a crosswalk over more than two sources can produce, and
before this module the product could not say it — the grouping lived in
:mod:`mesh_silos.fabric.route_model`, which only the file exporters could
reach, and nothing anywhere turned columns into *tables*.

Definitions, stated plainly because they are the whole contract:

**A node is a table** — ``silo[.schema].asset``. Two columns in the same
table are the same node, and a schema is part of the name (``ventas.orders``
is not ``staging.orders``).

**An edge is a concept link.** A concept that contains a column from table
X and a column from table Y produces one edge ``X—Y``. The edge carries the
concept key, so a reader can always get from the edge back to the exact
columns and their evidence.

**A bridge is a table that reaches two or more *silos*.** Counted on the
edges above: if ``crm`` links to ``erp`` and to ``billing``, it is a bridge,
and it says so with the silos it joins. A table whose every edge stays inside
one silo is not a bridge — that is a within-source relationship, which is a
different claim.

The graph is built from the **promoted** pairs only, through the same
:func:`~mesh_silos.fabric.route_model.build_route_model` the exporters use, so
the screen and the SQL cannot disagree about what the crosswalk says. Nothing
here materialises data; it is a view over pairs already computed.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from ..core import CandidatePair, ColumnRef
from ..fabric.route_model import PROMOTED, RouteModel, build_route_model


def table_id(ref: ColumnRef) -> str:
    """``silo[.schema].asset`` — the table a column lives in, as a string.

    A *display* form. The graph keys on the ``(silo, schema, asset)`` tuple
    (see :func:`table_key`), never on this string, because an asset name may
    itself contain a dot (``crm_export.csv``) and splitting the string back
    apart would put the extension in the schema.

    ``catalog`` is omitted: it names the server, not the table, and two silos
    on the same server are already distinct by ``silo``.
    """
    return ".".join(p for p in (ref.silo, ref.schema, ref.asset) if p)


def table_key(ref: ColumnRef) -> tuple[str, str, str]:
    """``(silo, schema, asset)`` — the graph's node identity, unambiguously."""
    return (ref.silo, ref.schema, ref.asset)


@dataclass
class GraphNode:
    """One table, and what the crosswalk says about it."""

    id: str
    silo: str
    schema: str
    asset: str
    columns: int = 0
    concepts: tuple[str, ...] = ()
    #: Silos this table is connected to through a concept (its own included).
    silos_reached: tuple[str, ...] = ()
    #: Rows in the table, when the silo reported a count; -1 when unknown.
    row_count: int = -1
    #: The engine the silo is backed by — ``csv``, ``sqlite``, ``postgres``, …
    #: Empty when the caller supplied no engine map. It lives on the node so the
    #: interface can colour and label by *engine* without cross-referencing
    #: ``/api/silos``: the previous payload had no way to say it, which is why
    #: a per-engine legend was impossible to draw (``docs/APPLIANCE_AUDIT.md``
    #: §2.3).
    engine: str = ""

    @property
    def is_bridge(self) -> bool:
        """True when this table links two or more *other* silos.

        ``{self.silo}`` is excluded from the count on purpose: a table that
        only touches its own silo is not a bridge, however many columns it
        has in concepts.
        """
        return len(set(self.silos_reached) - {self.silo}) >= 2

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "silo": self.silo,
            "schema": self.schema,
            "asset": self.asset,
            "columns": self.columns,
            "concepts": list(self.concepts),
            "silos_reached": list(self.silos_reached),
            "is_bridge": self.is_bridge,
            "row_count": self.row_count,
            "engine": self.engine,
        }


@dataclass(frozen=True)
class GraphEdge:
    """A table-to-table link produced by one concept."""

    left: str
    right: str
    concept: str
    promotion: str
    score: float
    evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "left": self.left,
            "right": self.right,
            "concept": self.concept,
            "promotion": self.promotion,
            "score": self.score,
            "evidence": list(self.evidence),
        }


@dataclass
class RelationshipGraph:
    """Nodes, edges, and the bridges between them."""

    nodes: tuple[GraphNode, ...] = ()
    edges: tuple[GraphEdge, ...] = ()
    model: RouteModel | None = field(default=None, repr=False)

    @property
    def bridges(self) -> tuple[GraphNode, ...]:
        return tuple(n for n in self.nodes if n.is_bridge)

    def node(self, table: str) -> GraphNode | None:
        for n in self.nodes:
            if n.id == table:
                return n
        return None

    def summary(self) -> dict[str, Any]:
        silos = {n.silo for n in self.nodes}
        engines: dict[str, int] = {}
        for n in self.nodes:
            if n.engine:
                engines[n.engine] = engines.get(n.engine, 0) + 1
        return {
            "tables": len(self.nodes),
            "silos": len(silos),
            "edges": len(self.edges),
            "bridges": len(self.bridges),
            "held_back": len(self.model.held_back) if self.model else 0,
            "concepts": len(self.model.concepts) if self.model else 0,
            # A legend the interface can render without a second request: how
            # many tables each engine contributes. Empty when no engine map was
            # supplied, which is the honest answer rather than a fabricated one.
            "engines": dict(sorted(engines.items())),
        }

    def to_dict(self, *, max_edges: int | None = None) -> dict[str, Any]:
        """The JSON payload.

        ``max_edges`` bounds the edge list (the nodes and the bridge list are
        always complete: a bridge that fell off a page would be a wrong
        answer, not a truncated one). When it truncates, the payload says so
        in ``edges_truncated`` rather than silently dropping the rest.
        """
        edges = self.edges
        truncated = False
        if max_edges is not None and len(edges) > max_edges:
            edges = edges[:max_edges]
            truncated = True
        payload = {
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in edges],
            "bridges": [n.to_dict() for n in self.bridges],
            "edges_truncated": truncated,
            "summary": self.summary(),
        }
        if self.model is not None:
            payload["held_back"] = [
                {
                    "left": e.left.to_dict(),
                    "right": e.right.to_dict(),
                    "promotion": e.promotion,
                    "score": e.score,
                    "why": "reaches across two identifier concepts; a human must rule on it",
                }
                for e in self.model.held_back
            ]
        return payload


def build_relationship_graph(
    pairs: Sequence[CandidatePair],
    *,
    promoted: Sequence[str] = PROMOTED,
    row_counts: dict[str, int] | None = None,
    silo_engines: dict[str, str] | None = None,
) -> RelationshipGraph:
    """Turn a crosswalk into a table-level graph.

    ``row_counts`` maps a table id (the display form, :func:`table_id`) to its
    row count, when the caller has it; it is decoration, never used to decide
    anything.

    ``silo_engines`` maps a silo name to the engine backing it (``csv``,
    ``sqlite``, ``postgres``, …). It is decoration too, but the kind the
    interface needs: each node carries its engine so a legend can be drawn
    without a second request. An absent map leaves every node's engine empty,
    which is an honest "not supplied" rather than a guess.
    """
    engines = silo_engines or {}
    model = build_route_model(pairs, promoted=promoted)

    Key = tuple[str, str, str]
    columns: dict[Key, set[ColumnRef]] = defaultdict(set)
    concepts_of: dict[Key, set[str]] = defaultdict(set)
    reached: dict[Key, set[str]] = defaultdict(set)
    edges: list[GraphEdge] = []
    seen_edges: set[tuple[Key, Key, str]] = set()

    for concept in model.concepts:
        members: dict[Key, set[ColumnRef]] = defaultdict(set)
        for ref in concept.columns:
            key = table_key(ref)
            members[key].add(ref)
            columns[key].add(ref)
            concepts_of[key].add(concept.key)

        tables = sorted(members)
        for key in tables:
            for other in tables:
                if other != key:
                    reached[key].add(other[0])

        best_score = max((e.score for e in concept.edges), default=0.0)
        best_evidence: tuple[str, ...] = ()
        if concept.edges:
            top = max(concept.edges, key=lambda e: e.score)
            best_score = top.score
            best_evidence = top.evidence

        for i, left in enumerate(tables):
            for right in tables[i + 1 :]:
                pair_key = (left, right, concept.key)
                if pair_key in seen_edges:
                    continue
                seen_edges.add(pair_key)
                edges.append(
                    GraphEdge(
                        left=_render(left),
                        right=_render(right),
                        concept=concept.key,
                        promotion=concept.promotion,
                        score=round(best_score, 6),
                        evidence=best_evidence,
                    )
                )

    counts = row_counts or {}
    nodes = []
    for key in sorted(columns):
        silo, schema, asset = key
        display = _render(key)
        nodes.append(
            GraphNode(
                id=display,
                silo=silo,
                schema=schema,
                asset=asset,
                columns=len(columns[key]),
                concepts=tuple(sorted(concepts_of[key])),
                silos_reached=tuple(sorted(reached[key] | {silo})),
                row_count=counts.get(display, -1),
                engine=engines.get(silo, ""),
            )
        )

    edges.sort(key=lambda e: (e.left, e.right, e.concept))
    return RelationshipGraph(nodes=tuple(nodes), edges=tuple(edges), model=model)


def _render(key: tuple[str, str, str]) -> str:
    """``(silo, schema, asset)`` -> the display id, dropping empty parts."""
    return ".".join(p for p in key if p)


def bridges_from_pairs(pairs: Iterable[CandidatePair]) -> list[dict[str, Any]]:
    """Convenience: just the bridges, for a caller that wants only those."""
    return [n.to_dict() for n in build_relationship_graph(list(pairs)).bridges]
