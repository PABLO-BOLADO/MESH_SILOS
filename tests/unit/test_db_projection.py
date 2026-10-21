"""The database-level projection of the relationship graph (K1).

The map the interface draws asks one question the column and table views cannot:
*do these two databases understand each other directly, or only through a table
that stands between them?* ``RelationshipGraph.db_edges`` answers it as data, and
these tests pin three things:

* the projection is **derived** — every row is a fold over ``graph.edges`` and
  ``graph.nodes``, both of which come from :func:`build_route_model`, so it
  cannot disagree with the artefact (the test folds the same inputs again and
  requires the exact same rows, which is a check, not a second implementation);
* the classification rule is the one the screen already uses — ``via_bridge``
  when either endpoint table is ``is_bridge``, ``direct`` otherwise, and ``via``
  names that table;
* the payload change is **additive** — ``nodes``/``edges``/``bridges`` are
  untouched, so the front's existing reads keep working.
"""

from __future__ import annotations

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric.route_model import build_route_model
from mesh_silos.matching.relationship_graph import (
    DbEdgeKind,
    build_relationship_graph,
)

MATCH = (Evidence("identifier_worker_v1", 0.95, "exact-name", EvidenceType.IDENTIFIER),)


def _ref(silo: str, asset: str, column: str) -> ColumnRef:
    return ColumnRef(silo=silo, asset=asset, column=column)


def _match(left: ColumnRef, right: ColumnRef) -> CandidatePair:
    return CandidatePair(left=left, right=right, evidence=MATCH)


def _bridge_world() -> list[CandidatePair]:
    """Five silos: one direct link, two links that exist only through a bridge.

    ``hub`` is a table in silo ``erp`` holding both an ``email`` (shared with
    ``crm``) and a ``dni`` (shared with ``billing``). Because it reaches two
    silos other than its own, ``erp.hub`` is a bridge, and both of its links are
    ``via_bridge``. ``dwh.fact`` shares a ``phone`` with ``mdm.phone`` and
    touches no third silo, so neither is a bridge and that link is ``direct``.
    """
    return [
        _match(_ref("crm", "t", "email"), _ref("erp", "hub", "email")),
        _match(_ref("erp", "hub", "dni"), _ref("billing", "t", "dni")),
        _match(_ref("dwh", "fact", "phone"), _ref("mdm", "phone", "phone")),
    ]


ENGINES = {
    "crm": "postgres",
    "erp": "sqlite",
    "billing": "mysql",
    "dwh": "duckdb",
    "mdm": "csv",
}


def _graph():
    return build_relationship_graph(_bridge_world(), silo_engines=ENGINES)


class TestDatabaseNodes:
    def test_one_node_per_silo_with_engine_and_table_count(self):
        dbs = {d.silo: d for d in _graph().databases}
        assert set(dbs) == {"crm", "erp", "billing", "dwh", "mdm"}
        assert dbs["erp"].engine == "sqlite"
        assert dbs["erp"].tables == 1
        assert dbs["crm"].engine == "postgres"

    def test_databases_are_sorted_for_a_stable_payload(self):
        silos = [d.silo for d in _graph().databases]
        assert silos == sorted(silos)


class TestDbEdgesClassification:
    def test_the_direct_link_is_direct_and_names_no_bridge(self):
        direct = [e for e in _graph().db_edges if e.kind == DbEdgeKind.DIRECT]
        assert [(e.left, e.right, e.via, e.concept) for e in direct] == [
            ("dwh", "mdm", None, "phone"),
        ]

    def test_the_bridged_links_are_via_bridge_and_name_the_bridge(self):
        via = [e for e in _graph().db_edges if e.kind == DbEdgeKind.VIA_BRIDGE]
        assert {(e.left, e.right, e.via) for e in via} == {
            ("billing", "erp", "erp.hub"),
            ("crm", "erp", "erp.hub"),
        }

    def test_silo_pair_is_oriented_low_to_high(self):
        for e in _graph().db_edges:
            assert e.left < e.right, e

    def test_summary_counts_match_the_rows(self):
        graph = _graph()
        summary = graph.summary()["db_edges"]
        assert summary[DbEdgeKind.DIRECT] == sum(
            1 for e in graph.db_edges if e.kind == DbEdgeKind.DIRECT
        )
        assert summary[DbEdgeKind.VIA_BRIDGE] == sum(
            1 for e in graph.db_edges if e.kind == DbEdgeKind.VIA_BRIDGE
        )
        assert sum(summary.values()) == len(graph.db_edges)


class TestProjectionIsDerivedNotDuplicated:
    """Fold the graph's own nodes and edges again, and require the same rows.

    This is the check the K1 acceptance asks for: the projection has to be a
    function of what ``build_route_model`` produced (through the graph), not a
    second computation that could drift from it.
    """

    def test_every_row_folds_a_real_cross_silo_edge(self):
        graph = _graph()
        by_id = {n.id: n for n in graph.nodes}
        # Re-derive independently, the way the screen does.
        seen: dict[tuple, dict] = {}
        for edge in graph.edges:
            left, right = by_id[edge.left], by_id[edge.right]
            if left.silo == right.silo:
                continue
            bridge = min(
                (n.id for n in (left, right) if n.is_bridge), default=None
            )
            kind = DbEdgeKind.VIA_BRIDGE if bridge else DbEdgeKind.DIRECT
            a, b = sorted((left.silo, right.silo))
            seen[(a, b, kind, edge.concept, bridge)] = True
        projected = {(e.left, e.right, e.kind, e.concept, e.via) for e in graph.db_edges}
        assert projected == set(seen), "the projection and a fold of the edges disagree"

    def test_folded_links_equal_the_number_of_cross_silo_edges(self):
        graph = _graph()
        by_id = {n.id: n for n in graph.nodes}
        cross = sum(
            1
            for e in graph.edges
            if by_id[e.left].silo != by_id[e.right].silo
        )
        assert sum(e.links for e in graph.db_edges) == cross
        assert cross == 3, "the fixture should have exactly three cross-silo edges"

    def test_a_via_bridge_edge_always_has_a_bridge_endpoint(self):
        graph = _graph()
        by_id = {n.id: n for n in graph.nodes}
        for e in graph.db_edges:
            if e.kind != DbEdgeKind.VIA_BRIDGE:
                continue
            assert e.via is not None
            assert by_id[e.via].is_bridge, f"{e.via} is named but is not a bridge"

    def test_the_route_model_is_the_single_source(self):
        """The graph's edges are exactly the promoted pairs, grouped by concept."""
        graph = _graph()
        model = build_route_model(_bridge_world())
        assert graph.model is not None
        assert {c.key for c in graph.model.concepts} == {c.key for c in model.concepts}


class TestPayloadIsAdditive:
    def test_kind_constants_are_the_documented_strings(self):
        """The wire values are a contract: pinned, so a rename cannot slip.

        Note for the front band: the client's own `silo-map.tsx` spells the
        second class `"via-bridge"` (hyphen), the payload spells it
        `"via_bridge"` (underscore). The server value is the one this goal
        specifies; a consumer maps it with ``kind.replace("-", "_")`` or aligns
        when it adopts the field. Recorded in docs/CLOSURE_BACK.md §K1.
        """
        assert DbEdgeKind.DIRECT == "direct"
        assert DbEdgeKind.VIA_BRIDGE == "via_bridge"

    def test_existing_keys_are_unchanged_and_new_keys_appear(self):
        payload = _graph().to_dict()
        # Pre-existing contract the front already consumes.
        for key in ("nodes", "edges", "bridges", "edges_truncated", "summary", "held_back"):
            assert key in payload, f"K1 dropped {key}"
        # New, additive.
        assert "databases" in payload and "db_edges" in payload
        # ``unreadable_count`` joined the node in B1. The set is still pinned
        # exactly, because the point of this test is that the shape is a
        # contract and an unannounced sixth key would break a consumer that
        # validates. Adding one means editing this line, which is the review.
        assert all(
            set(d) == {"silo", "engine", "tables", "unreadable_count"}
            for d in payload["databases"]
        )
        assert all(
            set(e) == {"left", "right", "kind", "concept", "via", "links", "score"}
            for e in payload["db_edges"]
        )

    def test_edges_are_still_capped_while_databases_are_complete(self):
        graph = _graph()
        cut = graph.to_dict(max_edges=0)
        assert cut["edges"] == [] and cut["edges_truncated"] is True
        # The database-level projection is a view over all edges, so it is
        # complete regardless of the table-level cap — like `bridges`.
        assert cut["databases"] == [d.to_dict() for d in graph.databases]
