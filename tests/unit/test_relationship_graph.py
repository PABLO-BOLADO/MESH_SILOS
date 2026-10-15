"""The relationship graph — tables, edges, and the bridges between silos.

The feature exists to answer one question the column-level views cannot:
*is there a table that links two silos?* The tests are written around that
question rather than around the data structures, and they encode two facts
about the model that are easy to get wrong:

* **One concept is one connected component.** Two strong pairs that share a
  column are *one* concept, not two. A test that wants two concepts sharing a
  table must give the table two *different* keys.
* **``held_back`` is not "the weak pairs".** A ``CANDIDATE_LIKELY`` pair that
  stands alone is a candidate concept and *is* graphed; only a weak pair that
  reaches across an existing ``MATCH`` concept is held back.
"""

from __future__ import annotations

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.matching.relationship_graph import (
    RelationshipGraph,
    build_relationship_graph,
    bridges_from_pairs,
    table_id,
    table_key,
)

MATCH = (Evidence("identifier_worker_v1", 0.95, "exact-name", EvidenceType.IDENTIFIER),)
SOFT = (
    Evidence("distribution_worker_v1", 0.6, "shape", EvidenceType.DISTRIBUTION),
    Evidence("pattern_worker_v1", 0.5, "name", EvidenceType.PATTERN),
)


def _ref(silo: str, asset: str, column: str, schema: str = "") -> ColumnRef:
    return ColumnRef(silo=silo, asset=asset, column=column, schema=schema)


def _match(left: ColumnRef, right: ColumnRef) -> CandidatePair:
    return CandidatePair(left=left, right=right, evidence=MATCH)


def _soft(left: ColumnRef, right: ColumnRef) -> CandidatePair:
    return CandidatePair(left=left, right=right, evidence=SOFT)


# --------------------------------------------------------------------------
# Names: identity is a tuple, because asset names contain dots
# --------------------------------------------------------------------------


class TestNames:
    def test_display_id_joins_the_non_empty_parts(self):
        assert table_id(_ref("crm", "orders", "id")) == "crm.orders"
        assert table_id(_ref("crm", "orders", "id", schema="ventas")) == "crm.ventas.orders"

    def test_key_is_the_tuple_even_when_the_asset_has_dots(self):
        # A CSV silo: the asset is a file name and contains the extension. If
        # the graph parsed the display id back apart, "csv" would become a
        # schema and two different files could fuse. The tuple cannot.
        ref = _ref("exports", "crm_export.csv", "customer_id")
        assert table_key(ref) == ("exports", "", "crm_export.csv")
        assert table_id(ref) == "exports.crm_export.csv"

    def test_two_files_in_one_silo_do_not_fuse(self):
        a = _ref("exports", "crm_export.csv", "customer_id")
        b = _ref("exports", "erp_export.csv", "customer_id")
        graph = build_relationship_graph([_match(a, b)])
        assert {n.id for n in graph.nodes} == {
            "exports.crm_export.csv",
            "exports.erp_export.csv",
        }

    def test_schema_is_part_of_the_table_identity(self):
        a = _ref("db", "orders", "id", schema="ventas")
        b = _ref("db", "orders", "id", schema="staging")
        graph = build_relationship_graph([_match(a, b)])
        assert {n.id for n in graph.nodes} == {"db.ventas.orders", "db.staging.orders"}


# --------------------------------------------------------------------------
# Bridges: the point of the whole feature
# --------------------------------------------------------------------------


class TestBridges:
    def test_a_table_holding_keys_from_two_silos_is_a_bridge(self):
        # crm.customers holds two different keys: a customer key shared with
        # erp, and a branch key shared with billing. It is therefore the
        # transitory table between erp and billing.
        pairs = [
            _match(_ref("crm", "customers", "customer_id"), _ref("erp", "invoices", "customer_id")),
            _match(_ref("crm", "customers", "branch_id"), _ref("billing", "branches", "branch_id")),
        ]
        graph = build_relationship_graph(pairs)
        bridges = {n.id: n for n in graph.bridges}
        assert set(bridges) == {"crm.customers"}
        assert set(bridges["crm.customers"].silos_reached) == {"billing", "crm", "erp"}

    def test_a_table_that_only_touches_its_own_silo_is_not_a_bridge(self):
        pairs = [_match(_ref("crm", "customers", "id"), _ref("crm", "leads", "customer_id"))]
        graph = build_relationship_graph(pairs)
        assert graph.bridges == ()
        node = graph.node("crm.customers")
        assert node is not None
        assert node.is_bridge is False

    def test_reaching_exactly_one_other_silo_is_not_a_bridge(self):
        # Two silos, linked once. Real, and not a bridge: nothing is
        # transitory about it.
        pairs = [_match(_ref("crm", "customers", "id"), _ref("erp", "invoices", "customer_id"))]
        assert build_relationship_graph(pairs).bridges == ()

    def test_the_bridge_helper_returns_the_same_tables(self):
        pairs = [
            _match(_ref("crm", "customers", "customer_id"), _ref("erp", "invoices", "customer_id")),
            _match(_ref("crm", "customers", "branch_id"), _ref("billing", "branches", "branch_id")),
        ]
        assert [b["id"] for b in bridges_from_pairs(pairs)] == ["crm.customers"]

    def test_one_table_joining_three_silos_is_the_only_bridge(self):
        pairs = [
            _match(_ref("a", "link", "k1"), _ref("b", "t", "k1")),
            _match(_ref("a", "link", "k2"), _ref("c", "t2", "k2")),
        ]
        graph = build_relationship_graph(pairs)
        assert [n.id for n in graph.bridges] == ["a.link"]

    def test_a_single_chain_across_three_silos_bridges_all_of_them(self):
        # One concept, three tables in three silos: the key is genuinely the
        # same everywhere, so each table does reach two other silos. Reported
        # as three bridges because that is what the evidence says — the
        # "only the middle is transitory" reading would be a guess.
        pairs = [
            _match(_ref("a", "t", "k"), _ref("b", "u", "k")),
            _match(_ref("a", "t", "k"), _ref("c", "v", "k")),
        ]
        graph = build_relationship_graph(pairs)
        assert {n.id for n in graph.bridges} == {"a.t", "b.u", "c.v"}

    def test_a_bridge_is_reported_even_when_its_edges_are_truncated(self):
        pairs = [
            _match(_ref("crm", "customers", "customer_id"), _ref("erp", "invoices", "customer_id")),
            _match(_ref("crm", "customers", "branch_id"), _ref("billing", "branches", "branch_id")),
        ]
        payload = build_relationship_graph(pairs).to_dict(max_edges=0)
        assert payload["edges"] == []
        assert [b["id"] for b in payload["bridges"]] == ["crm.customers"]


# --------------------------------------------------------------------------
# Edges
# --------------------------------------------------------------------------


class TestEdges:
    def test_several_column_pairs_between_two_tables_are_one_table_edge(self):
        # Three strong pairs, all tied together through a.t.x, form ONE
        # concept spanning only two tables — so exactly one table-level edge,
        # not three. The table view is the collapse of the column view.
        pairs = [
            _match(_ref("a", "t", "x"), _ref("b", "u", "x")),
            _match(_ref("a", "t", "x"), _ref("b", "u", "y")),
            _match(_ref("a", "t", "x"), _ref("b", "u", "z")),
        ]
        graph = build_relationship_graph(pairs)
        assert len(graph.edges) == 1
        assert {graph.edges[0].left, graph.edges[0].right} == {"a.t", "b.u"}
        assert graph.node("a.t").columns == 1
        assert graph.node("b.u").columns == 3

    def test_pairs_that_share_no_column_stay_separate_concepts(self):
        # Two keys between the same two tables are two relationships, not one:
        # customers joined to invoices on customer_id AND to branches on
        # branch_id. Collapsing them would invent a join that does not exist.
        pairs = [
            _match(_ref("a", "t", "customer_id"), _ref("b", "u", "customer_id")),
            _match(_ref("a", "t", "branch_id"), _ref("b", "u", "branch_id")),
        ]
        graph = build_relationship_graph(pairs)
        assert len(graph.edges) == 2
        assert len({e.concept for e in graph.edges}) == 2
        assert graph.node("a.t").columns == 2

    def test_an_edge_between_two_tables_of_the_same_silo_is_kept(self):
        graph = build_relationship_graph([_match(_ref("a", "t", "x"), _ref("a", "u", "x"))])
        assert len(graph.edges) == 1
        assert {graph.edges[0].left, graph.edges[0].right} == {"a.t", "a.u"}

    def test_columns_of_the_same_table_do_not_make_an_edge(self):
        pairs = [_match(_ref("a", "t", "x"), _ref("a", "t", "y"))]
        graph = build_relationship_graph(pairs)
        assert graph.edges == ()
        assert graph.node("a.t").columns == 2

    def test_an_edge_carries_the_promotion_the_score_and_the_evidence(self):
        edge = build_relationship_graph([_match(_ref("a", "t", "x"), _ref("b", "u", "x"))]).edges[0]
        assert edge.promotion == "MATCH"
        assert edge.score == 0.95
        assert edge.evidence == ("IDENTIFIER",)

    def test_the_edge_carries_the_concept_key_so_it_can_be_traced_back(self):
        graph = build_relationship_graph([_match(_ref("a", "t", "x"), _ref("b", "u", "x"))])
        edge = graph.edges[0]
        assert edge.concept
        assert edge.concept in graph.node("a.t").concepts
        assert edge.concept in graph.node("b.u").concepts

    def test_edges_are_sorted_so_two_runs_agree(self):
        pairs = [
            _match(_ref("z", "t", "x"), _ref("y", "u", "x")),
            _match(_ref("a", "t", "x"), _ref("b", "u", "x")),
        ]
        edges = build_relationship_graph(pairs).edges
        assert [(e.left, e.right) for e in edges] == sorted((e.left, e.right) for e in edges)

    def test_nodes_are_sorted_too(self):
        pairs = [
            _match(_ref("z", "t", "x"), _ref("y", "u", "x")),
            _match(_ref("a", "t", "x"), _ref("b", "u", "x")),
        ]
        ids = [n.id for n in build_relationship_graph(pairs).nodes]
        assert ids == sorted(ids)


# --------------------------------------------------------------------------
# Promotion and the held-back report
# --------------------------------------------------------------------------


class TestPromotion:
    def test_a_lone_weak_pair_is_still_graphed_as_a_candidate_concept(self):
        # CANDIDATE_LIKELY is a promoted promotion; a weak pair with nowhere
        # to conflict is a route worth showing, not a rejection.
        graph = build_relationship_graph([_soft(_ref("a", "t", "x"), _ref("b", "u", "x"))])
        assert len(graph.edges) == 1
        assert graph.edges[0].promotion == "CANDIDATE_LIKELY"
        assert graph.model.held_back == ()

    def test_a_weak_pair_reaching_across_a_match_is_held_back(self):
        # MATCH ties a.t.x to b.u.x; a weak pair wants to drag c.v.x into the
        # same name. Reported, never joined: a human rules on it.
        pairs = [
            _match(_ref("a", "t", "x"), _ref("b", "u", "x")),
            _soft(_ref("a", "t", "x"), _ref("c", "v", "x")),
        ]
        graph = build_relationship_graph(pairs)
        assert [e.promotion for e in graph.edges] == ["MATCH"]
        assert len(graph.model.held_back) == 1
        assert graph.node("c.v") is None

    def test_rejected_pairs_never_reach_the_graph(self):
        # EXCLUDED is not a promotion the graph may materialise.
        excluded = CandidatePair(
            left=_ref("hr", "staff", "salary"),
            right=_ref("crm", "customers", "salary"),
            evidence=(Evidence("payroll_guard", 1.0, "payroll hit", EvidenceType.EXCLUSION),),
        )
        graph = build_relationship_graph([excluded])
        assert graph.edges == ()
        assert graph.nodes == ()

    def test_held_back_edges_are_reported_in_the_payload_with_a_reason(self):
        pairs = [
            _match(_ref("a", "t", "x"), _ref("b", "u", "x")),
            _soft(_ref("a", "t", "x"), _ref("c", "v", "x")),
        ]
        payload = build_relationship_graph(pairs).to_dict()
        assert len(payload["held_back"]) == 1
        entry = payload["held_back"][0]
        assert entry["why"]
        assert entry["left"]["silo"] == "a"
        assert entry["right"]["silo"] == "c"


# --------------------------------------------------------------------------
# The payload
# --------------------------------------------------------------------------


class TestPayload:
    def _graph(self) -> RelationshipGraph:
        pairs = [
            _match(_ref("crm", "customers", "customer_id"), _ref("erp", "invoices", "customer_id")),
            _match(_ref("crm", "customers", "branch_id"), _ref("billing", "branches", "branch_id")),
        ]
        return build_relationship_graph(pairs, row_counts={"crm.customers": 4200})

    def test_payload_shape_and_summary(self):
        payload = self._graph().to_dict()
        assert {"nodes", "edges", "bridges", "edges_truncated", "summary"} <= set(payload)
        summary = payload["summary"]
        assert summary["tables"] == 3
        assert summary["silos"] == 3
        assert summary["edges"] == 2
        assert summary["bridges"] == 1
        assert summary["concepts"] == 2

    def test_row_counts_are_reported_and_unknown_is_minus_one(self):
        payload = self._graph().to_dict()
        by_id = {n["id"]: n for n in payload["nodes"]}
        assert by_id["crm.customers"]["row_count"] == 4200
        assert by_id["erp.invoices"]["row_count"] == -1

    def test_max_edges_truncates_the_edges_and_says_so(self):
        payload = self._graph().to_dict(max_edges=1)
        assert len(payload["edges"]) == 1
        assert payload["edges_truncated"] is True

    def test_no_truncation_is_reported_honestly(self):
        payload = self._graph().to_dict(max_edges=99)
        assert len(payload["edges"]) == 2
        assert payload["edges_truncated"] is False

    def test_nodes_carry_their_concepts_and_are_json_safe(self):
        payload = self._graph().to_dict()
        node = next(n for n in payload["nodes"] if n["id"] == "crm.customers")
        assert node["concepts"]
        assert isinstance(node["silos_reached"], list)
        assert node["is_bridge"] is True

    def test_a_non_bridge_node_says_so_in_the_payload(self):
        payload = self._graph().to_dict()
        node = next(n for n in payload["nodes"] if n["id"] == "erp.invoices")
        assert node["is_bridge"] is False
        assert node["silos_reached"] == ["crm", "erp"]

    def test_empty_input_is_an_empty_graph_not_an_error(self):
        payload = build_relationship_graph([]).to_dict()
        assert payload["nodes"] == []
        assert payload["edges"] == []
        assert payload["bridges"] == []
        assert payload["summary"]["tables"] == 0
        assert payload["summary"]["bridges"] == 0
