"""The warehouse fixture: deterministic, and covered without paying for it.

``mesh_silos/fixtures/warehouse`` exists so `tools/_measure_weave_budget.py
--tables` can measure at warehouse scale (U-09). This test covers the fixture
itself — determinism, and the fact that it produces something *matchable* — and
runs at a size a unit test can afford.

The distinction matters for the same reason ``massive`` documents it: a fixture
whose silos share no identifier measures only that nothing crashes. So the
fixture deliberately links a small minority of tables, and this test asserts that
the linkage is real and that the unlinked majority stays unlinked.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from mesh_silos.connectors import open_silo
from mesh_silos.fixtures.warehouse import LINKED_EVERY, build
from mesh_silos.fixtures.warehouse.build_warehouse import _link_for


class TestTheFixtureIsDeterministic:
    def test_two_builds_of_the_same_seed_are_byte_shape_identical(self, tmp_path: Path):
        """A measurement that cannot be repeated cannot be attributed."""
        first = build(tmp_path / "a", tables_per_silo=12, seed=7)
        second = build(tmp_path / "b", tables_per_silo=12, seed=7)
        for left, right in zip(first, second, strict=True):
            assert _schema(left) == _schema(right)

    def test_a_different_seed_gives_different_filler_columns(self, tmp_path: Path):
        """The seed has to matter, or the determinism above is trivial."""
        first = build(tmp_path / "a", tables_per_silo=4, seed=7)
        second = build(tmp_path / "b", tables_per_silo=4, seed=8)
        assert _schema(first[0]) != _schema(second[0])


class TestTheFixtureIsMatchable:
    def test_the_linked_minority_links_and_the_majority_does_not(self):
        """The property the fixture would silently lack.

        Returning ``None`` for every table would give a fixture that builds two
        warehouses, weaves them, finds nothing, and reports a very fast run —
        the failure mode ``massive`` documents about inventing per-silo DNIs.
        """
        linked = [i for i in range(50) if _link_for(i, 0) is not None]
        assert linked, "no table in 50 links, so the fixture has nothing to find"
        assert len(linked) < 50 / 2, "most tables should be unlinked noise"
        assert linked == [i for i in range(50) if _link_for(i, 1) is not None], (
            "the two silos must link the same tables, or no pair is cross-silo"
        )

    def test_the_shared_column_is_spelled_differently_on_each_side(self):
        """A cross-silo match has to be a match *despite* the spelling.

        This is the product's whole claim, so the fixture must not hand it two
        identical column names — that would make the measurement satirical.
        """
        link = _link_for(0, 0)
        assert link is not None
        assert link[1] != link[2], "both silos spell the identifier the same way"

    def test_a_small_warehouse_produces_pairs(self, tmp_path: Path):
        """End to end at a size a unit test can afford: the pairs are real.

        Deliberately not a timing assertion — that is what the budget tool is
        for, and it runs at 300x this size where the signal exists.
        """
        from mesh_silos.matching import weave

        paths = build(tmp_path / "wh", tables_per_silo=LINKED_EVERY + 1)
        conns = [open_silo(f"sqlalchemy+sqlite:///{p}", name=p.stem) for p in paths]
        try:
            graph = weave(conns)
            pairs = list(graph.all_pairs())
        finally:
            for c in conns:
                c.close()

        assert pairs, "the fixture produced no candidate pair at all"
        silos = {p.left.silo for p in pairs} | {p.right.silo for p in pairs}
        assert len(silos) == 2, f"every pair stayed inside one silo: {silos}"


class TestTheMetadataIsIntact:
    def test_every_table_reports_its_columns(self, tmp_path: Path):
        paths = build(tmp_path / "wh", tables_per_silo=5)
        conn = open_silo(f"sqlalchemy+sqlite:///{paths[0]}")
        try:
            assets = conn.assets()
        finally:
            conn.close()
        assert len(assets) == 5
        assert all(asset.columns for asset in assets)


def _schema(path: Path) -> str:
    """The whole schema and content of a fixture database, as text.

    Compared as text rather than by file hash on purpose: SQLite's file bytes
    carry page layout and a change of that is not a change of the fixture. The
    schema *is* the fixture.
    """
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute(
            "SELECT type, name, sql FROM sqlite_master ORDER BY name"
        ).fetchall()
        dumped = [tuple(r) for r in rows]
        for (_type, name, _sql) in rows:
            if _type != "table":
                continue
            dumped.append((name, conn.execute(f'SELECT * FROM "{name}"').fetchall()))
        return repr(dumped)
    finally:
        conn.close()
