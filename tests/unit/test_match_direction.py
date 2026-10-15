"""Match direction — the cardinality of a promoted relation.

The product promotes column pairs but, until this feature, never said how many
rows on one side a row on the other relates to. That cardinality is the thing a
modeller actually joins on, and it is measurable: if every value the profiler
saw in a column is distinct, the column is unique on that side (a ``1``); if
values repeat it is a ``many`` (an ``X``). The direction is the pair of those
two answers, in the order the pair is written — ``1:X`` means the left is the
``1``.

The tests pin the three things that can silently drift:

1. the mapping from uniqueness to a direction, in both orders;
2. that "no rows to measure" is ``?`` and never guessed as ``1:1``;
3. that the value survives serialisation, because it travels in ``weave.json``
   to the API and the interface.
"""

from __future__ import annotations

import pytest

from mesh_silos.core import (
    CARDINALITIES,
    CType,
    Cardinality,
    CandidatePair,
    ColumnRef,
    DistSignature,
    Evidence,
    EvidenceType,
    PII,
    cardinality_from_uniqueness,
    column_is_unique,
)
from mesh_silos.matching.evidence_graph import EvidenceGraph


def _sig(n: int, uniq: int) -> DistSignature:
    return DistSignature(
        n=n,
        n_null=0,
        n_uniq_estimate=uniq,
        lang=None,
        pii=PII.NONE,
        ctype=CType.ID_STRONG,
    )


def _ev(t: EvidenceType = EvidenceType.IDENTIFIER) -> Evidence:
    return Evidence(worker_id="w", score=1.0, rationale="r", evidence_type=t)


class TestUniqueness:
    def test_every_value_distinct_is_unique(self):
        assert column_is_unique(_sig(10, 10)) is True

    def test_more_distinct_than_rows_is_still_unique(self):
        # An estimate can round up; that is unique, not inconsistent.
        assert column_is_unique(_sig(10, 11)) is True

    def test_repeating_values_are_not_unique(self):
        assert column_is_unique(_sig(10, 4)) is False

    def test_no_rows_is_unmeasurable(self):
        """The empty case must be ``None``, not ``False``.

        ``False`` would make an all-null column read as many-to-many, which is
        a claim; ``None`` reads as ``?``, which is the truth.
        """
        assert column_is_unique(_sig(0, 0)) is None


class TestDirection:
    @pytest.mark.parametrize(
        ("left_unique", "right_unique", "expected"),
        [
            (True, True, "1:1"),
            (True, False, "1:X"),
            (False, True, "X:1"),
            (False, False, "X:X"),
        ],
    )
    def test_the_four_measured_directions(self, left_unique, right_unique, expected):
        assert cardinality_from_uniqueness(left_unique, right_unique).value == expected

    def test_an_unmeasurable_side_is_unknown_not_a_guess(self):
        assert cardinality_from_uniqueness(None, True) is Cardinality.UNKNOWN
        assert cardinality_from_uniqueness(True, None) is Cardinality.UNKNOWN
        assert cardinality_from_uniqueness(None, None) is Cardinality.UNKNOWN

    def test_the_order_is_left_to_right(self):
        """Swapping the sides must mirror the direction, not repeat it."""
        assert cardinality_from_uniqueness(True, False).value == "1:X"
        assert cardinality_from_uniqueness(False, True).value == "X:1"

    def test_unknown_is_present_but_is_not_a_choice(self):
        # The set the API validates against includes "?" so it round-trips,
        # but the override request mirrors the four measured ones only.
        assert Cardinality.UNKNOWN.value == "?"
        assert "?" in CARDINALITIES
        assert {"1:1", "1:X", "X:1", "X:X"} <= CARDINALITIES


class TestPairCarriesDirection:
    def test_it_round_trips_through_to_dict(self):
        pair = CandidatePair(
            ColumnRef("s", "a", "c"),
            ColumnRef("s2", "b", "d"),
            (_ev(),),
            "1:X",
        )
        payload = pair.to_dict()
        assert payload["direction"] == "1:X"
        assert CandidatePair.from_dict(payload).direction == "1:X"

    def test_add_preserves_the_direction(self):
        """``add`` rebuilds the pair; it must not drop the direction.

        Every evidence record goes through ``add`` once, so a lost field here
        would erase the direction on the next evidence and only on pairs with
        more than one — the kind of bug that survives a spot check.
        """
        pair = CandidatePair(ColumnRef("s", "a", "c"), ColumnRef("s", "b", "d"), (), "X:1")
        assert pair.add(_ev(EvidenceType.PATTERN)).direction == "X:1"

    def test_absent_is_none_not_unknown(self):
        """Never-computed and computed-but-unmeasurable are different states."""
        pair = CandidatePair(ColumnRef("s", "a", "c"), ColumnRef("s", "b", "d"))
        assert pair.to_dict()["direction"] is None
        assert CandidatePair.from_dict(pair.to_dict()).direction is None


class TestGraphAnnotation:
    def test_each_pair_gets_its_columns_direction(self):
        graph = EvidenceGraph()
        left = ColumnRef("s", "t", "id")
        right = ColumnRef("s2", "t2", "fk")
        graph.add(left, right, _ev())
        graph.annotate_direction({left: _sig(100, 100), right: _sig(100, 4)})
        (pair,) = list(graph.all_pairs())
        assert pair.direction == "1:X"

    def test_a_missing_signature_leaves_the_pair_unannotated(self):
        """The map is the orchestrator's; an absent key is a bug, not a verdict.

        So the pair is left as ``None`` (never computed) rather than ``"?"``
        (computed, unmeasurable) — the two must not be conflated at the edge.
        """
        graph = EvidenceGraph()
        left = ColumnRef("s", "t", "id")
        right = ColumnRef("s2", "t2", "fk")
        graph.add(left, right, _ev())
        graph.annotate_direction({left: _sig(100, 100)})
        (pair,) = list(graph.all_pairs())
        assert pair.direction is None
