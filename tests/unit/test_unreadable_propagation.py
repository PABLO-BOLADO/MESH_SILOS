"""A silo that was read only in part must not look like a complete one (B1).

The connector can now say *what* it could not read (`diagnostics()`), and this
module pins the other half: that the answer **travels**. A report that stays
inside the connector is a report nobody reads, and the two endpoints an operator
actually looks at are `/api/silos` (the summary list) and `/api/graph` (the map).

The assertion in each case is the same shape, and it is deliberately a
*difference* rather than a presence: a silo with 12 tables and 3 unreadable
reads fails if it renders identically to a silo with 12 tables and none — a
check that only asserted "the field exists" would pass while the two screens
still looked the same.
"""

from __future__ import annotations

import pytest

pytest.importorskip("sqlalchemy", reason="the connector under test is SQLAlchemy-backed")
pytest.importorskip("fastapi", reason="/api/silos and /api/graph are FastAPI routes")

import mesh_silos.backend.app as app  # noqa: E402
from mesh_silos.backend.paging import silo_summary  # noqa: E402
from mesh_silos.matching.relationship_graph import build_relationship_graph  # noqa: E402

_UNREADABLE = [
    {
        "schema": "public",
        "asset": "orders",
        "kind": "columns",
        "reason": "_Boom: type not supported",
    }
]


class TestTheSummaryCarriesTheCount:
    def test_a_partial_silo_differs_from_a_complete_one(self):
        complete = silo_summary(
            {"name": "a", "uri": "csv:x.csv", "assets": [{"columns": ["x"]}],
             "unreadable": [], "unreadable_count": 0}
        )
        partial = silo_summary(
            {"name": "a", "uri": "csv:x.csv", "assets": [{"columns": ["x"]}],
             "unreadable": _UNREADABLE, "unreadable_count": 1}
        )
        assert complete != partial, (
            "the two summaries must not render identically, or the dashboard "
            "cannot tell a complete catalogue from a partial one"
        )
        assert partial["unreadable_count"] == 1
        assert complete["unreadable_count"] == 0

    def test_a_silo_recorded_without_diagnostics_reads_as_zero(self):
        """Every file silo, and every pre-existing caller, hits this branch."""
        assert silo_summary({"name": "a", "uri": "csv:x.csv", "assets": []})["unreadable_count"] == 0


class TestTheRegistrationCarriesIt:
    def test_register_silo_keeps_the_report_at_the_silo_level(self):
        original = app._state._project
        try:
            app._state.reset()
            app._state.project.register_silo(
                "sqlalchemy+postgresql://h/db",
                "warehouse",
                [{"name": "customers", "columns": ["id"]}],
                {"unreadable": _UNREADABLE, "unreadable_count": 1},
            )
            silo = app._state.project.silos[0]
            assert silo["unreadable_count"] == 1
            assert silo["unreadable"] == _UNREADABLE
        finally:
            app._state._project = original

    def test_the_map_only_lists_silos_that_are_missing_something(self):
        original = app._state._project
        try:
            app._state.reset()
            app._state.project.register_silo("csv:a.csv", "clean", [], {})
            app._state.project.register_silo(
                "sqlalchemy+postgresql://h/db", "partial", [], {"unreadable": _UNREADABLE}
            )
            assert app._silo_unreadable() == {"partial": 1}, (
                "a complete silo must not appear, or every silo looks suspicious"
            )
        finally:
            app._state._project = original


class TestTheGraphNodeCarriesIt:
    def test_the_database_node_publishes_the_count(self):
        graph = build_relationship_graph(_one_pair(), silo_unreadable={"warehouse": 3})
        databases = {d.silo: d for d in graph.databases}
        assert databases["warehouse"].unreadable_count == 3
        assert graph.to_dict()["databases"][0]["unreadable_count"] == 3

    def test_without_the_map_the_count_is_zero_not_missing(self):
        graph = build_relationship_graph(_one_pair())
        assert all(d.unreadable_count == 0 for d in graph.databases)
        assert "unreadable_count" in graph.to_dict()["databases"][0]


def _one_pair():
    """One promoted pair, enough to put two tables and one silo in the graph."""
    from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType

    left = ColumnRef(silo="warehouse", asset="orders", column="dni")
    right = ColumnRef(silo="warehouse", asset="customers", column="dni")
    evidence = Evidence(
        worker_id="identifier_worker_v1",
        score=0.9,
        rationale="same identifier concept",
        evidence_type=EvidenceType.IDENTIFIER,
    )
    return [CandidatePair(left=left, right=right, evidence=[evidence])]
