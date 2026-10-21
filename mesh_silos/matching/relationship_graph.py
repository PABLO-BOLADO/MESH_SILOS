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


class DbEdgeKind:
    """The two classes of database-to-database link, as string constants.

    Named here so the projection, the API payload and any consumer name the
    same two values, rather than each spelling ``"direct"``/``"via_bridge"``
    into its own literal that a typo can split.
    """

    DIRECT = "direct"
    VIA_BRIDGE = "via_bridge"


@dataclass(frozen=True)
class DatabaseNode:
    """One database (silo) as a node of the database-level projection."""

    silo: str
    engine: str
    tables: int
    #: How many catalogue reads failed for this silo (tables whose columns
    #: could not be reflected, schemas that could not be listed, row counts that
    #: could not be taken). Zero for a file silo and for a relational one whose
    #: reflection went cleanly. It exists so that *"12 tables"* and *"12 tables
    #: and 3 more I could not read"* are distinguishable without opening a second
    #: endpoint — without it the two render identically, and the first is a lie.
    unreadable_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "silo": self.silo,
            "engine": self.engine,
            "tables": self.tables,
            "unreadable_count": self.unreadable_count,
        }


@dataclass(frozen=True)
class DatabaseEdge:
    """A link between two *databases*, folded from the table-level edges.

    The screen the front builds asks one question the column and table views
    cannot answer: *do these two databases understand each other directly, or
    only through a table that stands between them?* This is that answer,
    expressed as data so the screen and any artefact read the same field.

    **direct** — a table of A and a table of B share a concept and **neither**
    endpoint is a bridge table. The two databases understand each other as they
    are.

    **via_bridge** — the link exists only because at least one endpoint is a
    bridge table (it reaches two or more other silos). ``via`` names that table,
    because "through something" is not an answer a steward can act on.

    A row is one ``(left, right, kind, concept, via)``: the concept is what the
    two share, and ``via`` is singular by construction (a different bridge is a
    different row). ``links`` counts how many table-level edges folded into the
    row, so a reader can tell one shared key from thirty.
    """

    left: str
    right: str
    kind: str
    concept: str
    via: str | None
    links: int
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "left": self.left,
            "right": self.right,
            "kind": self.kind,
            "concept": self.concept,
            "via": self.via,
            "links": self.links,
            "score": self.score,
        }


@dataclass
class RelationshipGraph:
    """Nodes, edges, and the bridges between them."""

    nodes: tuple[GraphNode, ...] = ()
    edges: tuple[GraphEdge, ...] = ()
    model: RouteModel | None = field(default=None, repr=False)
    #: ``{silo: unreadable count}``, used by the database projection. Empty when
    #: the caller supplied nothing, which every file silo legitimately does.
    silo_unreadable: dict[str, int] = field(default_factory=dict, repr=False)

    @property
    def bridges(self) -> tuple[GraphNode, ...]:
        return tuple(n for n in self.nodes if n.is_bridge)

    def node(self, table: str) -> GraphNode | None:
        for n in self.nodes:
            if n.id == table:
                return n
        return None

    @property
    def databases(self) -> tuple[DatabaseNode, ...]:
        """One node per silo present in the graph, with its engine and table count.

        A projection, not a second source of truth: the engine comes from the
        nodes (:meth:`build_relationship_graph` already attached it) and the
        table count is how many of them share the silo. Sorted by silo so the
        list is stable across runs.
        """
        engines: dict[str, str] = {}
        tables: dict[str, int] = {}
        for n in self.nodes:
            tables[n.silo] = tables.get(n.silo, 0) + 1
            if n.silo not in engines or not engines[n.silo]:
                engines[n.silo] = n.engine
        return tuple(
            DatabaseNode(
                silo=silo,
                engine=engines.get(silo, ""),
                tables=tables[silo],
                unreadable_count=int(self.silo_unreadable.get(silo, 0)),
            )
            for silo in sorted(tables)
        )

    @property
    def db_edges(self) -> tuple[DatabaseEdge, ...]:
        """The database-level links, folded from the table-level edges.

        **Derived, never invented.** Every row comes from edges in
        :attr:`edges`, which come from :func:`build_route_model`, so the
        projection and the artefact cannot disagree about what the crosswalk
        says. The classification rule, stated once:

        * an edge inside one silo is not a database link and is skipped;
        * a cross-silo edge is ``via_bridge`` when **either** endpoint table is
          a bridge (``is_bridge``), and ``direct`` otherwise;
        * ``via`` names the bridge table (the lexicographically first when both
          endpoints bridge), or is ``None`` for a direct link.

        Rows are keyed on ``(left, right, kind, concept, via)`` with the silo
        pair sorted, so the orientation is stable and two bridges are two rows.
        """
        by_id = {n.id: n for n in self.nodes}
        acc: dict[tuple[str, str, str, str, str | None], dict[str, Any]] = {}
        for edge in self.edges:
            left = by_id.get(edge.left)
            right = by_id.get(edge.right)
            if left is None or right is None or left.silo == right.silo:
                continue
            bridge = _bridge_asset(left, right)
            kind = DbEdgeKind.VIA_BRIDGE if bridge is not None else DbEdgeKind.DIRECT
            if left.silo <= right.silo:
                a, b = left.silo, right.silo
            else:
                a, b = right.silo, left.silo
            key = (a, b, kind, edge.concept, bridge)
            slot = acc.get(key)
            if slot is None:
                acc[key] = {"links": 1, "score": edge.score}
            else:
                slot["links"] += 1
                slot["score"] = max(slot["score"], edge.score)

        rows = [
            DatabaseEdge(
                left=a,
                right=b,
                kind=kind,
                concept=concept,
                via=via,
                links=slot["links"],
                score=round(slot["score"], 6),
            )
            for (a, b, kind, concept, via), slot in acc.items()
        ]
        rows.sort(key=lambda e: (e.left, e.right, e.kind, e.concept, e.via or ""))
        return tuple(rows)

    def summary(self) -> dict[str, Any]:
        silos = {n.silo for n in self.nodes}
        engines: dict[str, int] = {}
        for n in self.nodes:
            if n.engine:
                engines[n.engine] = engines.get(n.engine, 0) + 1
        db_edges = self.db_edges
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
            # The database-level breakdown, so a caller can read both counts
            # without walking the edge list. ``direct`` + ``via_bridge`` equals
            # the number of rows in ``db_edges``.
            "db_edges": {
                DbEdgeKind.DIRECT: sum(1 for e in db_edges if e.kind == DbEdgeKind.DIRECT),
                DbEdgeKind.VIA_BRIDGE: sum(
                    1 for e in db_edges if e.kind == DbEdgeKind.VIA_BRIDGE
                ),
            },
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
            # Additive: the database-level projection the map draws as clusters
            # and links. Every existing field above is untouched, so a consumer
            # that predates this keeps working.
            "databases": [d.to_dict() for d in self.databases],
            "db_edges": [e.to_dict() for e in self.db_edges],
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
    silo_unreadable: dict[str, int] | None = None,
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

    ``silo_unreadable`` maps a silo name to how many catalogue reads failed.
    Also decoration, and the same kind: it lets a database node separate "this
    is the whole database" from "this is what I could read of it".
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
    return RelationshipGraph(
        nodes=tuple(nodes),
        edges=tuple(edges),
        model=model,
        silo_unreadable=dict(silo_unreadable or {}),
    )


def _render(key: tuple[str, str, str]) -> str:
    """``(silo, schema, asset)`` -> the display id, dropping empty parts."""
    return ".".join(p for p in key if p)


def _bridge_asset(left: GraphNode, right: GraphNode) -> str | None:
    """The bridge table standing between ``left`` and ``right``, or ``None``.

    A database link is ``via_bridge`` when either endpoint table *is* a bridge
    (it reaches two or more other silos — see :attr:`GraphNode.is_bridge`). When
    both are bridges the lexicographically first display id wins, so the answer
    is deterministic; the two are different rows anyway, keyed on ``via``.
    """
    candidates = [n.id for n in (left, right) if n.is_bridge]
    return min(candidates) if candidates else None


def bridges_from_pairs(pairs: Iterable[CandidatePair]) -> list[dict[str, Any]]:
    """Convenience: just the bridges, for a caller that wants only those."""
    return [n.to_dict() for n in build_relationship_graph(list(pairs)).bridges]
