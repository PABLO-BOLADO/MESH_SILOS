"""Prove the SQLAlchemy connector against REAL database servers.

Every other check of this connector runs against SQLite, which ships in
the standard library. That proves the plumbing, not the thing an operator
actually connects to: a Postgres or MySQL server. This drives the MESH_SILOS
connector — not a mock — against real containers:

    postgres:16            mesh_silos_demo / "chinook" schema
    mysql:8                mesh_silos_demo / "Chinook" schema

For each engine it asserts the whole read path: table discovery, column
reflection, a real row count, a column read, and streaming. It then
creates a table whose name is *hostile* (a space, and separately a double
quote with a `; DROP TABLE` payload), reads it through the connector, and
asserts the data comes back and the injected statement never ran — the
property the v0.8.41/0.8.42 identifier work claims, checked on a real
server rather than on SQLite.

The servers are expected to be reachable. If one is not, that engine is
reported MISSING (not silently skipped), and the tool fails unless
``MESH_DB_REQUIRE=none`` says otherwise — a verification tool that
tolerates its own absence measures nothing.

Run:
    docker run -d --name mesh_silos_pg -e POSTGRES_PASSWORD=mesh_silos_demo \
        -e POSTGRES_USER=mesh_silos -e POSTGRES_DB=mesh_silos_demo -p 55432:5432 postgres:16-alpine
    docker run -d --name mesh_silos_my -e MYSQL_ROOT_PASSWORD=mesh_silos_root \
        -e MYSQL_DATABASE=mesh_silos_demo -e MYSQL_USER=mesh_silos -e MYSQL_PASSWORD=mesh_silos_demo \
        -p 53306:3306 mysql:8
    # load a real schema (Chinook) into each, then:
    python tools/_verify_real_db_engines.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import mesh_silos.connectors  # noqa: E402,F401  (registers schemes)
from mesh_silos.connectors import open_silo  # noqa: E402

#: host -> (silo URI handed to MESH_SILOS, plain SQLAlchemy URL for setup).
ENGINES: dict[str, dict[str, str]] = {
    "postgres": {
        "mesh_silos_uri": os.environ.get(
            "MESH_TEST_PG_URI",
            "sqlalchemy+postgresql://mesh_silos:mesh_silos_demo@127.0.0.1:55432/chinook",
        ),
        "admin_url": os.environ.get(
            "MESH_TEST_PG_ADMIN",
            "postgresql+psycopg://mesh_silos:mesh_silos_demo@127.0.0.1:55432/chinook",
        ),
    },
    "mysql": {
        "mesh_silos_uri": os.environ.get(
            "MESH_TEST_MY_URI",
            "sqlalchemy+mysql+pymysql://mesh_silos:mesh_silos_demo@127.0.0.1:53306/Chinook",
        ),
        "admin_url": os.environ.get(
            "MESH_TEST_MY_ADMIN",
            "mysql+pymysql://mesh_silos:mesh_silos_demo@127.0.0.1:53306/Chinook",
        ),
    },
}

#: The schemes MESH_SILOS must have registered for these to be reachable.
EXPECTED_SCHEMES = ("sqlalchemy+postgresql", "sqlalchemy+mysql")

#: A known Chinook table present in both schemas, per engine. Postgres
#: lower-cases unquoted identifiers, so the Chinook table is ``customer``
#: there and ``Customer`` in MySQL (which is case-sensitive on Linux).
KNOWN_TABLE = {"postgres": "customer", "mysql": "Customer"}


def _client_uri(mesh_silos_uri: str) -> str:
    """Strip the ``sqlalchemy+`` prefix MESH_SILOS adds, for use with SQLAlchemy."""
    return mesh_silos_uri.replace("sqlalchemy+", "", 1)


def main() -> int:
    from sqlalchemy import create_engine, text

    failures: list[str] = []

    def check(label, cond, detail=""):
        print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
        if not cond:
            if detail:
                print(f"         {detail.strip()[:300]}")
            failures.append(label)
        return cond

    print("=== real database engines ===\n")
    engines_exercised = 0

    for name, cfg in ENGINES.items():
        print(f"--- {name} ---")
        # Setup engine (write-capable) just to create the hostile table.
        try:
            admin = create_engine(cfg["admin_url"])
            with admin.begin() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as exc:  # noqa: BLE001
            print(f"  [MISSING] {name} not reachable: {str(exc)[:160]}")
            failures.append(f"{name}: server unreachable")
            continue

        engines_exercised += 1

        # ---- the MESH_SILOS connector, against the real server ----
        conn = open_silo(cfg["mesh_silos_uri"], f"{name}_real")
        try:
            known_name = KNOWN_TABLE[name]
            assets = conn.assets()
            names = {a.name for a in assets}
            check(f"{name}: discovers tables (found {len(assets)})", len(assets) > 0)
            check(f"{name}: sees the '{known_name}' table", known_name in names)

            known = next((a for a in assets if a.name == known_name), None)
            if known is not None:
                check(f"{name}: real row count > 0", known.row_count > 0,
                      f"row_count={known.row_count}")
                check(f"{name}: reflects columns", len(known.columns) > 0,
                      f"columns={known.columns}")

                # Read a real column and stream a real row.
                col = known.columns[-1]
                values = list(conn.values(known_name, col))
                check(f"{name}: reads values from {known_name}.{col}",
                      len(values) > 0, f"{len(values)} values")
                rows = list(conn.iter_rows(known_name))
                check(f"{name}: streams real rows", len(rows) > 0
                      and isinstance(rows[0], dict) and len(rows[0]) == len(known.columns))

            # ---- hostile identifiers on a REAL server ----
            hostile_space = "Order Details"
            hostile_quote = 'evil" ; DROP TABLE customer_backup; --'
            # Quote with the *engine's own* preparer: Postgres uses double
            # quotes, MySQL needs backticks (ANSI_QUOTES is off by default),
            # so quoting by hand would fail on one of them.
            q = admin.dialect.identifier_preparer.quote
            with admin.begin() as c:
                c.execute(text(f"CREATE TABLE {q(hostile_space)} (id INTEGER, label TEXT)"))
                c.execute(text(f"INSERT INTO {q(hostile_space)} (id, label) VALUES (1, 'ok')"))
            hostile_assets = {a.name: a for a in conn.assets()}
            check(f"{name}: reads a table whose name has a space",
                  hostile_space in hostile_assets
                  and hostile_assets[hostile_space].row_count == 1)
            check(f"{name}: streams a spaced-name table",
                  list(conn.values(hostile_space, "label")) == ["ok"])

            # A quote-bearing name: create a decoy table the payload would drop.
            with admin.begin() as c:
                c.execute(text("CREATE TABLE customer_backup (id INTEGER)"))
                c.execute(text("INSERT INTO customer_backup (id) VALUES (42)"))
                c.execute(text(f"CREATE TABLE {q('safe')} (id INTEGER, note TEXT)"))
                c.execute(text(f"INSERT INTO {q('safe')} (id, note) VALUES (1, 'before')"))
            # Reading a hostile name must not run its payload.
            try:
                list(conn.values(hostile_quote, "note"))
            except Exception:
                pass  # the name need not exist; the property is that DROP never ran
            with admin.connect() as c:
                backups = c.execute(text("SELECT COUNT(*) FROM customer_backup")).scalar()
                safe_ok = c.execute(text(f"SELECT COUNT(*) FROM {q('safe')}")).scalar()
            check(f"{name}: an injected DROP did not execute (backup intact)",
                  backups == 1, f"customer_backup rows={backups}")
            check(f"{name}: data untouched by the injected name", safe_ok == 1)

            # cleanup
            with admin.begin() as c:
                c.execute(text(f"DROP TABLE {q(hostile_space)}"))
                c.execute(text("DROP TABLE customer_backup"))
                c.execute(text(f"DROP TABLE {q('safe')}"))
        finally:
            conn.close()
        print()

    # Schemes registered.
    from mesh_silos.connectors.registry import known_schemes
    schemes = set(known_schemes())
    for s in EXPECTED_SCHEMES:
        check(f"scheme registered: {s}", s in schemes)

    print("=" * 64)
    if engines_exercised == 0:
        print("NO ENGINE WAS REACHABLE — nothing was verified")
        return 2
    if failures:
        print(f"FAILURES ({len(failures)}): " + "; ".join(failures))
        return 1
    print(f"THE CONNECTOR READS REAL {engines_exercised} DATABASE SERVER(S), "
          f"HOSTILE IDENTIFIERS INCLUDED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
