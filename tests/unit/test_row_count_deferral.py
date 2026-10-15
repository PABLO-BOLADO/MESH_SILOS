"""Row counts are deferred on a large silo, and taken on demand.

One ``SELECT COUNT(*)`` per table is what made a warehouse unusable: reflection
of a few thousand tables takes a moment, but counting them is one full scan
each, so ``POST /api/silos`` spent minutes doing work no caller had asked for
while the operator watched a spinner. The audit recorded it as U-04's remaining
half — "a discovery job so `POST /api/silos` does not run a `COUNT(*)` per
table".

The policy is a threshold, and a threshold is a thing that must be *stated*:
below it nothing changed at all, above it every asset is marked, and the marking
distinguishes "we chose not to count" from "the table is empty" and from "the
source would not answer".

## Why the proof is a statement log and not a stopwatch

A timing assertion would pass on the machine it was written on and fail on a
loaded one, and SQLite cannot demonstrate the speed-up in the first place: its
``COUNT(*)`` is cheap and its *reflection* is what costs, so deferring the counts
makes ``assets()`` no faster on a 200-table SQLite file. What is true on every
dialect, and is the actual claim, is that **no count statement is issued**. That
is what these tests assert.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from mesh_silos.connectors import open_silo
from mesh_silos.connectors.sqlalchemy_connector import _ROW_COUNT_MAX_ASSETS


def _warehouse(path: Path, tables: int, *, rows: int = 3) -> Path:
    """A SQLite database with ``tables`` tables, each holding ``rows`` rows."""
    conn = sqlite3.connect(path)
    for i in range(tables):
        conn.execute(f"CREATE TABLE t{i} (a INTEGER, b TEXT)")
        if rows:
            conn.executemany(
                f"INSERT INTO t{i} (a, b) VALUES (?, ?)",
                [(j, f"v{j}") for j in range(rows)],
            )
    conn.commit()
    conn.close()
    return path


class _StatementLog:
    """Every SQL statement an engine executes, for one block of code."""

    def __init__(self, engine) -> None:
        from sqlalchemy import event

        self.statements: list[str] = []
        self._engine = engine
        self._record = (
            lambda conn, cursor, stmt, params, ctx, many: self.statements.append(stmt)
        )
        event.listen(engine, "after_cursor_execute", self._record)

    def __enter__(self) -> "_StatementLog":
        return self

    def __exit__(self, *exc: object) -> None:
        from sqlalchemy import event

        event.remove(self._engine, "after_cursor_execute", self._record)

    @property
    def counts(self) -> list[str]:
        return [s for s in self.statements if "COUNT(*)" in s.upper()]


def _big(tmp_path: Path, name: str, *, rows: int = 3) -> Path:
    return _warehouse(tmp_path / name, _ROW_COUNT_MAX_ASSETS + 1, rows=rows)


class TestBelowTheThreshold:
    def test_counts_are_taken_exactly_as_before(self, tmp_path: Path):
        """Nothing changes for a fixture, a SQLite file or an ordinary project."""
        path = _warehouse(tmp_path / "small.db", 3, rows=4)
        conn = open_silo(f"sqlalchemy+sqlite:///{path}")
        try:
            assets = conn.assets()
        finally:
            conn.close()
        assert len(assets) <= _ROW_COUNT_MAX_ASSETS
        for asset in assets:
            assert asset.row_count == 4
            assert "row_count_deferred" not in asset.extras

    def test_the_counts_are_actually_issued(self, tmp_path: Path):
        """The other half of the contract, so the test above means something."""
        path = _warehouse(tmp_path / "small.db", 3)
        conn = open_silo(f"sqlalchemy+sqlite:///{path}")
        try:
            with _StatementLog(conn._engine) as log:
                assets = conn.assets()
        finally:
            conn.close()
        assert len(log.counts) == len(assets), (
            "a small silo must still be counted, or the threshold has become a "
            "silent behaviour change rather than a policy"
        )

    def test_an_empty_table_is_zero_not_unknown(self, tmp_path: Path):
        """The falsy-zero bug the deferral work uncovered, pinned.

        The inherited expression was ``int(... .scalar() or -1)``, which maps a
        legitimate ``0`` to ``-1`` because ``0`` is falsy — so every empty table
        in every run so far was reported as "row count unavailable".
        ``COUNT(*)`` always returns exactly one row, so ``None`` from ``scalar()``
        means the query did not run, and only that is unknown.
        """
        path = tmp_path / "empty.db"
        raw = sqlite3.connect(path)
        raw.execute("CREATE TABLE empty_table (a TEXT)")
        raw.commit()
        raw.close()

        conn = open_silo(f"sqlalchemy+sqlite:///{path}")
        try:
            asset = conn.assets()[0]
            direct = conn.count_rows("empty_table")
        finally:
            conn.close()
        assert asset.row_count == 0
        assert direct == 0


class TestAboveTheThreshold:
    def test_no_count_statement_is_issued_at_all(self, tmp_path: Path):
        """The claim, verified rather than timed."""
        tables = _ROW_COUNT_MAX_ASSETS + 1
        path = _big(tmp_path, "big.db")
        conn = open_silo(f"sqlalchemy+sqlite:///{path}")
        try:
            with _StatementLog(conn._engine) as log:
                assets = conn.assets()
        finally:
            conn.close()
        assert len(assets) == tables
        assert log.counts == [], (
            f"assets() still counts rows on a {tables}-table silo: {log.counts[:3]}"
        )

    def test_every_asset_says_the_count_was_deferred(self, tmp_path: Path):
        tables = _ROW_COUNT_MAX_ASSETS + 1
        path = _big(tmp_path, "big.db")
        conn = open_silo(f"sqlalchemy+sqlite:///{path}")
        try:
            assets = conn.assets()
        finally:
            conn.close()
        assert all(a.row_count == -1 for a in assets)
        assert all(a.extras.get("row_count_deferred") is True for a in assets)

    def test_the_metadata_is_still_complete(self, tmp_path: Path):
        """Deferring a count must not cost the caller anything else.

        The point is to skip a scan, not to degrade reflection — so columns and
        declared keys are still there.
        """
        path = _big(tmp_path, "big.db")
        conn = open_silo(f"sqlalchemy+sqlite:///{path}")
        try:
            assets = conn.assets()
        finally:
            conn.close()
        assert assets[0].columns == ("a", "b")
        assert assets[0].has_declared_keys is True

    def test_a_count_is_available_on_demand_for_one_table(self, tmp_path: Path):
        """What makes the deferral a deferral and not a loss."""
        path = _big(tmp_path, "big.db", rows=7)
        conn = open_silo(f"sqlalchemy+sqlite:///{path}")
        try:
            assets = conn.assets()
            assert assets[0].row_count == -1
            assert conn.count_rows("t0") == 7
            assert conn.count_rows("t5") == 7
        finally:
            conn.close()

    def test_an_unknown_table_answers_minus_one_rather_than_raising(self, tmp_path: Path):
        """A missing table is a fact to report, not a reason to lose the run."""
        path = _big(tmp_path, "big.db")
        conn = open_silo(f"sqlalchemy+sqlite:///{path}")
        try:
            assert conn.count_rows("no_such_table") == -1
        finally:
            conn.close()


# The endpoint the complaint was actually about — ``POST /api/silos`` calling
# ``assets()`` — is asserted in ``tests/integration/test_backend_e2e.py``
# (``TestSiloRegistrationCost``), where the authenticated client fixture already
# exists. The behaviour follows from ``assets()`` above; what the integration
# test adds is that the endpoint really does hand the deferral through to the
# payload instead of filling the number in afterwards.
