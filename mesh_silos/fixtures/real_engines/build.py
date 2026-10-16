"""Build the real-engine fixture: one table per engine type, one shared key.

The point of this fixture is the **engine** dimension, which no other fixture
covers: ``synthetic_bank`` spreads one bank's shape over CSV / JSON / Parquet /
SQLite, but every silo in it is still a *file*. Here the same Spanish NIF
(``dni``) and the same company NIF (``nif``) are written into **different
engines**, so a weave produces pairs that cross engines and a bridge table shows
up.

Shape (deterministic; no randomness that drifts across runs, no Internet):

  * ``clientes.csv``      **csv**     ``dni``, ``nombre``, ``email``
  * ``polizas.parquet``   **parquet** ``dni``, ``poliza_id``, ``prima``
  * ``erp.sqlite``        **sqlite**  ``proveedores(nif, razon_social, iban)``
                                      ``puente(dni, nif)``
  * ``analitica.duckdb``  **duckdb**  ``contratos(dni, contrato_id, importe)``
                          (only when the ``duckdb`` package is importable)

The **common identifier** is ``dni``: it is present, with identical values, in
the CSV, the Parquet file, the SQLite bridge table and (when built) the DuckDB
table — four engines. The SQLite ``puente`` table is the **bridge**: it holds a
person ``dni`` (linking it to the csv / parquet / duckdb silos) *and* a company
``nif`` (linking it to ``proveedores`` in its own silo), so it reaches two or
more silos other than its own — the transitory-node case
:mod:`mesh_silos.matching.relationship_graph` exists to report.

Run it directly::

    python -m mesh_silos.fixtures.real_engines.build <out-dir>
"""

from __future__ import annotations

import csv
import importlib.util
import sqlite3
from pathlib import Path

#: Engine labels this builder *attempts*, in the order it writes them. ``duckdb``
#: is built only when its driver is importable; the builder's manifest says which
#: ones actually landed, so a consumer never has to guess.
ENGINES: tuple[str, ...] = ("csv", "parquet", "sqlite", "duckdb")

#: ``engine -> [qualified table names]`` written by :func:`build` (the DuckDB row
#: is present only when the engine was built).
MANIFEST: dict[str, tuple[str, ...]] = {
    "csv": ("clientes",),
    "parquet": ("polizas",),
    "sqlite": ("proveedores", "puente"),
    "duckdb": ("contratos",),
}

#: Rows written to every table. Small on purpose: the fixture is run by tests,
#: and its job is to cross engines, not to be large.
N_ROWS = 24

#: The identifier that crosses every engine.
COMMON_KEY = "dni"


def _dni(i: int) -> str:
    """A synthetic Spanish NIF shape: 8 digits + a letter. Fictional."""
    digits = f"{10_000_000 + i * 7_919:08d}"
    return digits + "TRWAGMYFPDXBNJZSQVHLCKE"[i % 23]


def _nif(i: int) -> str:
    """A synthetic *company* NIF shape: letter + 7 digits + letter. Fictional."""
    return "B" + f"{2_000_000 + i * 3_571:07d}" + "J"


def _email(i: int) -> str:
    return f"cliente{i}@example.es"


def _nombre(i: int) -> str:
    return f"Cliente {i} Ficticio"


def _duckdb_available() -> bool:
    """Whether the ``duckdb`` driver is importable (it is an optional extra)."""
    try:
        return importlib.util.find_spec("duckdb") is not None
    except (ImportError, ValueError):
        return False


def _write_csv(path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([COMMON_KEY, "nombre", "email"])
        for i in range(N_ROWS):
            w.writerow([_dni(i), _nombre(i), _email(i)])


def _write_parquet(path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.table(
        {
            COMMON_KEY: [_dni(i) for i in range(N_ROWS)],
            "poliza_id": [f"POL-{i:05d}" for i in range(N_ROWS)],
            "prima": [round(100.0 + i * 3.5, 2) for i in range(N_ROWS)],
        }
    )
    pq.write_table(table, path)


def _write_sqlite(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE proveedores (nif TEXT, razon_social TEXT, iban TEXT)")
        conn.executemany(
            "INSERT INTO proveedores VALUES (?,?,?)",
            [
                (_nif(i), f"Proveedor {i} S.L.", f"ES91{i:018d}")
                for i in range(N_ROWS)
            ],
        )
        # The bridge: a person key and a company key in one table.
        conn.execute("CREATE TABLE puente (dni TEXT, nif TEXT)")
        conn.executemany(
            "INSERT INTO puente VALUES (?,?)",
            [(_dni(i), _nif(i)) for i in range(N_ROWS)],
        )
        conn.commit()
    finally:
        conn.close()


def _write_duckdb(path: Path) -> None:
    """Write the DuckDB silo. The driver is imported lazily and only when present."""
    import duckdb

    con = duckdb.connect(str(path))
    try:
        con.execute("CREATE TABLE contratos (dni VARCHAR, contrato_id VARCHAR, importe DOUBLE)")
        con.executemany(
            "INSERT INTO contratos VALUES (?,?,?)",
            [
                (_dni(i), f"CTR-{i:05d}", round(500.0 + i * 11.25, 2))
                for i in range(N_ROWS)
            ],
        )
    finally:
        con.close()


def build(out_dir: Path) -> dict:
    """Write the fixture into ``out_dir`` and return its manifest.

    The returned dict has the keys a caller needs to register the silos through
    the API: ``out_dir``, ``engines`` (the ones actually built), ``tables``
    (engine -> qualified names), ``files`` (engine -> filename), and
    ``common_key``. ``skipped`` lists engines that were requested but not built,
    with the reason — never silently dropped.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    files: dict[str, str] = {}
    tables: dict[str, list[str]] = {}
    skipped: dict[str, str] = {}

    csv_path = out_dir / "clientes.csv"
    _write_csv(csv_path)
    files["csv"] = csv_path.name
    tables["csv"] = ["clientes"]

    parquet_path = out_dir / "polizas.parquet"
    _write_parquet(parquet_path)
    files["parquet"] = parquet_path.name
    tables["parquet"] = ["polizas"]

    sqlite_path = out_dir / "erp.sqlite"
    _write_sqlite(sqlite_path)
    files["sqlite"] = sqlite_path.name
    tables["sqlite"] = ["proveedores", "puente"]

    if _duckdb_available():
        duckdb_path = out_dir / "analitica.duckdb"
        _write_duckdb(duckdb_path)
        files["duckdb"] = duckdb_path.name
        tables["duckdb"] = ["contratos"]
    else:
        skipped["duckdb"] = "the `duckdb` package is not installed (optional extra)"

    built = tuple(e for e in ENGINES if e in tables)
    return {
        "out_dir": str(out_dir),
        "engines": built,
        "tables": {e: tables[e] for e in built},
        "files": {e: files[e] for e in built},
        "common_key": COMMON_KEY,
        "skipped": skipped,
    }


def main(argv: list[str] | None = None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    out_dir = Path(args[0]) if args else Path("out/real_engines")
    manifest = build(out_dir)
    print(f"[real_engines] built {len(manifest['engines'])} engine(s) in {manifest['out_dir']}")
    for engine in manifest["engines"]:
        print(f"  {engine:8}: {manifest['files'][engine]} -> {', '.join(manifest['tables'][engine])}")
    for engine, reason in manifest["skipped"].items():
        print(f"  {engine:8}: SKIPPED ({reason})")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
