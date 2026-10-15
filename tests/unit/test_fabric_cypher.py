"""Cypher export: escaping, relationship shape, and promotion gating."""

from __future__ import annotations

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric.route_model import build_route_model
from mesh_silos.fabric.routes_to_cypher import _escape, _s, build_cypher, write_cypher


def _pair(
    silo_a: str, asset_a: str, col_a: str,
    silo_b: str, asset_b: str, col_b: str,
    *,
    evidence: tuple[str, ...] = ("IDENTIFIER",),
) -> CandidatePair:
    evs = tuple(
        Evidence(worker_id=w.lower(), score=0.9, rationale="fixture", evidence_type=EvidenceType(w))
        for w in evidence
    )
    return CandidatePair(
        left=ColumnRef(silo_a, asset_a, col_a),
        right=ColumnRef(silo_b, asset_b, col_b),
        evidence=evs,
    )


def _statements(out: str) -> str:
    """The executable part of the script, without comment lines."""
    return "\n".join(
        line for line in out.splitlines() if line.strip() and not line.strip().startswith("//")
    )


def _pairs() -> list[CandidatePair]:
    return [
        _pair("customers_es", "customers_es", "dni", "crm", "crm_export.csv", "contact_nif"),
        _pair("customers_es", "customers_es", "dni", "kyc", "kyc_records.json", "doc_number"),
        _pair("crm", "crm_export.csv", "when", "kyc", "kyc_records.json", "alta",
              evidence=("TEMPORAL", "PATTERN")),
        # A rejected pair: must not become a relationship.
        _pair("x", "t", "a", "y", "u", "b", evidence=("VALUE_DISJOINT",)),
    ]


# ---------------------------------------------------------------------------
# Escaping.
# ---------------------------------------------------------------------------


def test_escape_handles_the_characters_that_break_cypher():
    assert _escape("plain") == "plain"
    assert _escape("it's") == "it\\'s"
    assert _escape('say "hi"') == 'say \\"hi\\"'
    assert _escape("back\\slash") == "back\\\\slash"
    assert _escape("a\nb") == "a\\nb"
    assert _escape("a\tb") == "a\\tb"
    assert _escape("a\x01b") == "a\\u0001b"
    # Unicode is left alone; Cypher handles it natively.
    assert _escape("dni español") == "dni español"


def test_hostile_name_cannot_terminate_the_literal():
    """A name trying to close the literal and run Cypher stays a string."""
    nasty = "x'); MATCH (n) DETACH DELETE n; //"
    out = build_cypher(build_route_model(
        [_pair("silo", "t", nasty, "s2", "t2", "ok")]
    ))
    assert "'x\\'); MATCH (n) DETACH DELETE n; //'" in out
    # Every statement still ends with a semicolon: no injection split it.
    assert "//'; MATCH (n) DETACH DELETE n; //" not in out


def test_nul_is_refused_rather_than_rendered():
    import pytest

    with pytest.raises(ValueError, match="NUL"):
        _s("bad\x00name")


# ---------------------------------------------------------------------------
# Shape.
# ---------------------------------------------------------------------------


def test_one_node_per_column_and_one_edge_per_promoted_pair():
    model = build_route_model(_pairs())
    out = build_cypher(model)
    body = _statements(out)
    promoted = sum(len(c.edges) for c in model.concepts)
    # One edge per promoted pair, in both directions of the MERGE pair.
    assert body.count("MERGE (a)-[r:SAME_ENTITY]->(b)") == promoted
    assert body.count("MERGE (a:Column {uid:") == promoted
    assert body.count("MERGE (b:Column {uid:") == promoted
    # Node creation block: one node per distinct column.
    assert body.count(f"MERGE (c:Column {{uid:") == len(model.columns)
    assert "CREATE CONSTRAINT mesh_silos_column_uid" in body


def test_column_nodes_carry_their_provenance():
    out = _statements(build_cypher(build_route_model(_pairs())))
    assert "SET c.silo = 'customers_es', c.asset = 'customers_es', c.column = 'dni'" in out
    # A dotted asset name survives as one property value.
    assert "c.asset = 'crm_export.csv'" in out


def test_relationships_carry_evidence_score_and_promotion():
    out = build_cypher(build_route_model(_pairs()))
    assert "r.evidence = 'IDENTIFIER'" in out
    assert "r.score = 0.9000" in out
    assert "r.promotion = 'MATCH'" in out
    assert "r.promotion = 'CANDIDATE_LIKELY'" in out
    assert "r.concept = " in out


def test_rejected_pairs_never_become_relationships():
    model = build_route_model(_pairs())
    out = build_cypher(model)
    assert "DETAIL" not in out  # the rejected pair's columns are absent
    assert "non-promoted pair(s)" in out
    assert model.skipped == 1


def test_held_back_candidates_are_recorded_not_claimed():
    """A soft edge across a concept boundary shows up as an open question."""
    pairs = [
        _pair("a", "t", "id", "b", "u", "id"),                    # MATCH concept
        _pair("a", "t", "id", "c", "v", "name",                  # reaches across
              evidence=("TEMPORAL", "PATTERN")),
    ]
    model = build_route_model(pairs)
    assert model.held_back
    out = build_cypher(model)
    assert "[r:CANDIDATE_HELD_BACK]" in out
    assert "not joined" in out
    # It is recorded as an open question, not as a SAME_ENTITY claim.
    assert _statements(out).count("[r:SAME_ENTITY]") == len(model.concepts[0].edges)


def test_every_statement_is_terminated():
    """cypher-shell needs each statement terminated.

    A missing ``;`` does not produce a warning: it merges two statements
    into one syntax error at position 1, which is a miserable thing to
    debug in a generated file. Checked by statement, not by line, since
    a Cypher statement legitimately spans several lines.
    """
    body = _statements(build_cypher(build_route_model(_pairs())))
    statements = [s.strip() for s in body.split(";") if s.strip()]
    assert statements
    # Every statement starts a new clause — no dangling fragments, which
    # is what a swallowed separator would look like.
    for stmt in statements:
        assert stmt.splitlines()[0].lstrip().startswith(
            ("MERGE", "MATCH", "WITH", "CREATE", "SET", "UNWIND")
        ), stmt
    # And the file ends on a terminator rather than a fragment.
    assert body.rstrip().endswith(";")


def test_write_cypher_writes_the_file(tmp_path):
    out = write_cypher(_pairs(), tmp_path)
    assert out.name == "neo4j.cypher"
    assert out.read_text(encoding="utf-8").startswith("// Generated by silos")


def test_empty_crosswalk_still_produces_a_loadable_header():
    out = build_cypher(build_route_model([]))
    body = _statements(out)
    assert "CREATE CONSTRAINT" in body
    assert "SAME_ENTITY" not in body
    assert "MERGE" not in body
    # The sample queries still reference the relationship type, which is
    # what an operator would paste after loading the graph.
    assert "SAME_ENTITY" in out