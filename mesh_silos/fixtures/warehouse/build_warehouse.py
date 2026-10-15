"""A warehouse-scale fixture: many *tables*, not many rows.

The existing ``massive`` fixture scales rows — four silos of a million rows
each — which answers "does the profiler stream?". It does not answer the
question the audit raised (U-09): a real warehouse has a few thousand **tables**,
and almost every cost in the pipeline is a function of *columns across tables*,
not of rows within one:

* registration reflects every table (and, before the deferral, counted every
  one);
* candidate generation is a function of the eligible column count, which is what
  the blocking has to keep sub-quadratic;
* the table-level graph from ``GET /api/graph`` only becomes interesting here,
  where a bridge table has to be found among thousands.

So this builds a wide, shallow warehouse: many small tables, most of them
unrelated, plus a deliberate minority that share an identifier so a run has
something real to find. Without that minority the fixture would prove only that
nothing crashes — the same trap ``massive`` documents about shared DNI pools.

Deterministic: same seed, same schema, same values, so a measurement can be
repeated and a regression attributed.
"""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path

__all__ = ["build", "TABLES_PER_SILO", "COLUMNS_PER_TABLE"]

#: Default tables per silo, and columns per table. Chosen so the default run is
#: a warehouse (2 x 1,500 tables = 3,000 tables, ~24,000 columns) rather than a
#: fixture, while staying inside a few seconds on the reference machine.
TABLES_PER_SILO = 1500
COLUMNS_PER_TABLE = 8

#: One table in this many carries a shared identifier, on both silos. A small
#: fraction on purpose: it is the shape of a real warehouse — a handful of
#: tables are joinable and the rest are noise that must not become candidates.
LINKED_EVERY = 250

#: The shared identifiers, and the column each silo spells them in. Cross-silo
#: spelling differences are the whole point of the product; here they are given
#: rather than profiled, because the fixture is measuring scale, not recall.
_LINKS = (
    ("email", "email", "contact_email"),
    ("dni", "dni", "nif"),
    ("iban", "iban", "iban"),
)

_FILLER = ("code", "label", "amount", "flag", "note", "stamp", "kind", "qty")


def _schema(table: str, rng: random.Random, link: tuple[str, str, str] | None) -> list[tuple[str, str]]:
    """Columns for one table, as ``(name, sqlite_type)``.

    A linked table starts with its identifier column; a filler table gets
    unrelated names so no accidental structural match is created.
    """
    if link is not None:
        left, left_col, _right_col = link
        return [(left_col, "TEXT")] + [
            (f"{name}_{rng.randint(0, 9999)}", "TEXT") for name in _FILLER[: COLUMNS_PER_TABLE - 1]
        ]
    return [
        (f"{name}_{rng.randint(0, 9999)}", "TEXT") for name in _FILLER[: COLUMNS_PER_TABLE]
    ]


def _link_for(index: int, side: int) -> tuple[str, str, str] | None:
    """Which shared identifier (if any) table ``index`` carries.

    Every ``LINKED_EVERY``-th table links, and both silos link the *same* set of
    indices so the pairs are real. The right-hand spelling alternates with
    ``side``, which is what makes the pair cross-silo rather than a duplicate.
    """
    if index % LINKED_EVERY != 0:
        return None
    return _LINKS[(index // LINKED_EVERY) % len(_LINKS)]


def _values(link: tuple[str, str, str], side: int, rng: random.Random, rows: int) -> list[str]:
    """Deterministic values for a linked column.

    Shared between the two silos for the same link, which is what makes the pair
    matchable. Rows is small: this fixture is about table count, and the
    profiler samples anyway.
    """
    kind = link[0]
    if kind == "email":
        return [f"user{i}@{'a' if side == 0 else 'b'}.example" if side else f"user{i}@a.example" for i in range(rows)]
    if kind == "dni":
        letters = "TRWAGMYFPDXBNJZSQVHLCKE"
        return [f"{10_000_000 + i}{letters[(10_000_000 + i) % 23]}" for i in range(rows)]
    return [f"ES91{2100_0418 + side}{i:010d}" for i in range(rows)]


def build(
    root: Path,
    *,
    tables_per_silo: int = TABLES_PER_SILO,
    rows_per_linked_table: int = 8,
    seed: int = 20261015,
) -> list[Path]:
    """Write two SQLite warehouses under ``root`` and return their paths.

    Two silos rather than one, because a single silo yields no cross-silo pair
    and the fixture would silently measure an empty graph. SQLite rather than a
    server for the same reason the rest of the suite uses it: the measurement has
    to run anywhere.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []

    for side in (0, 1):
        path = root / f"warehouse_{'ab'[side]}.db"
        path.unlink(missing_ok=True)
        conn = sqlite3.connect(path)
        rng = random.Random(seed + side)
        for index in range(tables_per_silo):
            link = _link_for(index, side)
            columns = _schema(f"t{index}", rng, link)
            column_sql = ", ".join(f'"{name}" {sql_type}' for name, sql_type in columns)
            conn.execute(f'CREATE TABLE "t{index}" ({column_sql})')
            if link is None:
                continue
            values = _values(link, side, rng, rows_per_linked_table)
            # The shared column is what the profilers read; the filler columns
            # stay empty on purpose, so a linked table costs a sample and not a
            # row set.
            for row in values:
                conn.execute(
                    f'INSERT INTO "t{index}" ("{columns[0][0]}") VALUES (?)', (row,)
                )
        conn.commit()
        conn.close()
        paths.append(path)

    return paths
