"""End-to-end: the real crosswalk from the synthetic bank, exported three ways.

This is the acceptance test for the route exporters. It runs the actual
pipeline (``mesh_silos verify``'s own fixture builder + weave), exports SQL,
dbt and Cypher, then **executes the generated SQL against SQLite** and
checks the rows against ``id_crosswalk.csv`` — the promotion decision the
crosswalk recorded, checked against the rows the join actually returns.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from mesh_silos.connectors import open_silo
from mesh_silos.fabric.route_export import ROUTE_EXPORTERS, run_route_exporters
from mesh_silos.fabric.route_model import build_route_model
from mesh_silos.fabric.routes_to_sql import DIALECTS, build_route_model_sql, view_name
from mesh_silos.matching import weave
from mesh_silos.outputs import write_candidates_json

N_CUSTOMERS = 60


@pytest.fixture(scope="module")
def woven(tmp_path_factory):
    """Weave the synthetic-bank fixture once for the whole module."""
    from mesh_silos.fixtures.synthetic_bank.build_fixture import build

    root = tmp_path_factory.mktemp("fabric_e2e")
    fx = root / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)
    build(fx)

    silos = [
        ("customers_es", str(fx / "customers_es.sqlite")),
        ("customers_pt", str(fx / "customers_pt.sqlite")),
        ("crm_export", str(fx / "crm_export.csv")),
        ("kyc_records", str(fx / "kyc_records.json")),
        ("accounts", str(fx / "accounts.parquet")),
        ("branches", str(fx / "branches.csv")),
    ]
    connectors = [open_silo(uri, name=name) for name, uri in silos]
    try:
        graph = weave(connectors)
    finally:
        for c in connectors:
            c.close()

    weave_path = root / "weave.json"
    write_candidates_json(graph, weave_path)
    payload = json.loads(weave_path.read_text(encoding="utf-8"))
    pairs = []
    from mesh_silos.core import CandidatePair

    for group in payload.get("by_promotion", {}).values():
        for raw in group:
            pairs.append(CandidatePair.from_dict(raw))
    return {"pairs": pairs, "root": root, "fx": fx, "silos": silos}


def _promoted(pairs):
    return [p for p in pairs if p.promotion in ("MATCH", "CANDIDATE_LIKELY")]


# ---------------------------------------------------------------------------
# The exporters run on a real crosswalk.
# ---------------------------------------------------------------------------


def test_real_crosswalk_has_enough_to_export(woven):
    promoted = _promoted(woven["pairs"])
    assert len(promoted) >= 20, "fixture regression: the weave stopped matching"
    assert sum(1 for p in promoted if p.promotion == "MATCH") >= 6


def test_all_three_exporters_run_on_a_real_crosswalk(woven, tmp_path):
    out = tmp_path / "out"
    written = run_route_exporters(woven["pairs"], out, sorted(ROUTE_EXPORTERS))
    by_suffix = {p.suffix: p for p in written if p.suffix == ".sql"}
    assert by_suffix, "no SQL bundle written"
    sql = next(p for p in written if p.name.startswith("federated_"))
    dbt = next(p for p in written if p.is_dir())
    cypher = next(p for p in written if p.suffix == ".cypher")

    assert (dbt / "dbt_project.yml").exists()
    assert (dbt / "models" / "schema.yml").exists()
    assert sql.stat().st_size > 500
    assert "SAME_ENTITY" in cypher.read_text(encoding="utf-8")


def test_emitter_registry_is_what_the_cli_documents():
    assert set(ROUTE_EXPORTERS) == {"sql", "dbt", "cypher"}
    for desc in ROUTE_EXPORTERS.values():
        assert desc.strip()


# ---------------------------------------------------------------------------
# The real proof: execute the generated SQL against SQLite.
# ---------------------------------------------------------------------------


def _load_fixtures_into_sqlite(conn: sqlite3.Connection, fx: Path) -> dict[str, list[str]]:
    """Materialise the six fixture silos as SQLite tables.

    The generated SQL is dialect-driven, and SQLite is the dialect this
    repo can execute without a server, so the fixture is loaded into
    SQLite under the same asset names the crosswalk recorded. ``main``
    is the in-memory database's own schema.
    """
    # The two SQLite silos are attached and *copied* into ``main``: a
    # SQLite view may not reference an attached database ("view cannot
    # reference objects in database X"), and the generated routes are
    # views. Copying keeps the real rows, column names and types, so the
    # SQL under test is the customer's, not a hand-written stand-in.
    attached: list[tuple[str, str, str]] = [
        ("customers_es", "customers_es.sqlite", "customers_es"),
        ("customers_pt", "customers_pt.sqlite", "clientes_pt"),
    ]
    for silo, fname, table in attached:
        conn.execute(f"ATTACH DATABASE ? AS {_silo_alias(silo)}", (str(fx / fname),))
        conn.execute(f"CREATE TABLE main.{table} AS SELECT * FROM {_silo_alias(silo)}.{table}")
        conn.execute(f"DETACH DATABASE {_silo_alias(silo)}")

    # The file silos become tables: the crosswalk calls the asset
    # `crm_export.csv`, so the loader strips the extension to a legal
    # SQLite relation name and the source map records the mapping.
    conn.execute("CREATE TABLE crm_export (customer_code TEXT, contact_email TEXT, "
                 "contact_phone TEXT, contact_nif TEXT)")
    with (fx / "crm_export.csv").open(encoding="utf-8", newline="") as f:
        conn.executemany("INSERT INTO crm_export VALUES (?,?,?,?)", list(csv.reader(f)))

    kyc = json.loads((fx / "kyc_records.json").read_text(encoding="utf-8"))
    conn.execute("CREATE TABLE kyc_records (subject_id TEXT, doc_number TEXT, "
                 "email_contact TEXT, phone_e164 TEXT)")
    conn.executemany(
        "INSERT INTO kyc_records VALUES (?,?,?,?)",
        [(r["subject_id"], r["doc_number"], r["email_contact"], r["phone_e164"])
         for r in kyc["records"]],
    )

    import pyarrow.parquet as pq

    # Loaded wholesale, all columns: the crosswalk references open_date as
    # well as customer_dni and iban, and a loader that quietly drops a
    # column would make the route fail for the wrong reason.
    accounts = pq.read_table(fx / "accounts.parquet").to_pylist()
    acct_cols = list(accounts[0].keys())
    conn.execute(
        f"CREATE TABLE accounts ({', '.join(f'{c} TEXT' for c in acct_cols)})"
    )
    conn.executemany(
        f"INSERT INTO accounts VALUES ({', '.join('?' * len(acct_cols))})",
        [tuple(str(r[c]) for c in acct_cols) for r in accounts],
    )

    conn.execute("CREATE TABLE branches (branch_id TEXT, branch_name TEXT)")
    with (fx / "branches.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))[1:]
    conn.executemany("INSERT INTO branches VALUES (?,?)", [(r[0], r[1]) for r in rows])
    conn.commit()

    # Every relation lives in ``main``; the leading element of each entry
    # is the schema, so the source map has the same shape an operator
    # would write for a real warehouse ("public", "customers_es").
    return {
        "customers_es": ["main", "customers_es"],
        "customers_pt": ["main", "clientes_pt"],
        "crm_export": ["main", "crm_export"],
        "kyc_records": ["main", "kyc_records"],
        "accounts": ["main", "accounts"],
        "branches": ["main", "branches"],
    }


def _silo_alias(name: str) -> str:
    return name.replace("-", "_")


@pytest.fixture(scope="module")
def sqlite_world(woven):
    conn = sqlite3.connect(":memory:")
    sources = _load_fixtures_into_sqlite(conn, woven["fx"])
    return conn, sources


def test_generated_sql_executes_against_sqlite(woven, sqlite_world):
    """Every concept in the real bundle must run on a real engine."""
    conn, sources = sqlite_world
    model = build_route_model(_promoted(woven["pairs"]))
    assert model.concepts

    # Split with sqlite3's own completeness check rather than on ";".
    # A naive split breaks here because the provenance comments contain
    # semicolons ("...source map; where an object..."), and half a comment
    # is not a statement.
    statements = _split_sql(build_route_model_sql(model, dialect="sqlite", sources=sources))
    created = 0
    for stmt in statements:
        body = "\n".join(
            line for line in stmt.splitlines()
            if line.strip() and not line.strip().startswith("--")
        )
        if not body.strip():
            continue
        conn.execute(body)
        created += 1
    assert created == len(model.concepts)


def _split_sql(script: str) -> list[str]:
    """Split a SQL script into statements, comments included."""
    statements, buffer = [], ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        statements.append(buffer.strip())
    return statements

    views = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
    assert {view_name(c) for c in model.concepts} <= views


def test_route_rows_agree_with_the_crosswalk(woven, sqlite_world, tmp_path):
    """Contrast the executed rows against ``id_crosswalk.csv``.

    The crosswalk says a pair of columns MATCHes. The generated view
    left-joins them. Wherever the view has values on both sides, the
    values must be equal — otherwise the route is lying about a MATCH.
    """
    conn, sources = sqlite_world
    promoted = _promoted(woven["pairs"])
    model = build_route_model(promoted)

    # Persist the crosswalk exactly as `mesh_silos export` writes it.
    from mesh_silos.outputs import write_crosswalk_csv

    crosswalk_path = write_crosswalk_csv(promoted, tmp_path / "id_crosswalk.csv")
    rows = list(csv.DictReader(crosswalk_path.open(encoding="utf-8", newline="")))
    assert rows, "crosswalk is empty; nothing to verify"
    matched = {(r["left_silo"], r["left_column"], r["right_silo"], r["right_column"])
               for r in rows if r["promotion"] == "MATCH"}
    assert len(matched) >= 6

    for concept in model.concepts:
        conn.execute(build_view_sql_for(concept, sources))

        anchor = concept.anchor
        cols = [
            f'"{r.silo}__{_slug(r.column)}"' for r in concept.columns
        ]
        sel = ", ".join(cols)
        out = conn.execute(f'SELECT {sel} FROM "{view_name(concept)}"').fetchall()

        # Every promoted pair is present as a relationship in the graph,
        # so each ordered pair of columns must agree where both filled.
        for edge in concept.edges:
            li = [c.silo for c in concept.columns].index(edge.left.silo)
            ri = [c.silo for c in concept.columns].index(edge.right.silo)
            assert _slug(edge.left.column) in cols[li]
            assert _slug(edge.right.column) in cols[ri]
            disagreements = [
                row for row in out
                if row[li] is not None and row[ri] is not None and row[li] != row[ri]
            ]
            # A LEFT JOIN guarantees equality by construction for the rows
            # it can match, so any disagreement means the join key was
            # not the promoted column.
            assert not disagreements, (
                f"{edge.left.silo}.{edge.left.column} vs "
                f"{edge.right.silo}.{edge.right.column}: {len(disagreements)} "
                "disagreeing rows in the generated view"
            )
        assert anchor in concept.columns


def build_view_sql_for(concept, sources):
    from mesh_silos.fabric.routes_to_sql import build_view_sql

    return build_view_sql(concept, dialect="sqlite", sources=sources)


def _slug(name: str) -> str:
    from mesh_silos.fabric.identifiers import slugify

    return slugify(name)


def test_dni_route_covers_every_customer(woven, sqlite_world):
    """The DNI route is the strongest claim in the fixture (four silos).

    The ES silo is the anchor; all 60 customers must survive the join,
    and every customer the CRM knows must line up on the same DNI.
    """
    conn, sources = sqlite_world
    model = build_route_model(_promoted(woven["pairs"]))
    dni = next(c for c in model.concepts if "dni" in c.key or "nif" in c.key)
    conn.execute(build_view_sql_for(dni, sources))

    cols = [f'"{r.silo}__{_slug(r.column)}"' for r in dni.columns]
    rows = conn.execute(
        f'SELECT {", ".join(cols)} FROM "{view_name(dni)}"'
    ).fetchall()
    # LEFT JOIN on the anchor: no customer is dropped by federation.
    assert len(rows) == N_CUSTOMERS
    # Every row where two silos both have a value agrees.
    for row in rows:
        values = [v for v in row if v is not None]
        assert len(set(values)) == 1, f"route disagrees across silos: {row}"


def test_route_row_counts_match_the_source_silos(woven, sqlite_world):
    """A LEFT JOIN must return the anchor's row count, not fewer."""
    conn, sources = sqlite_world
    model = build_route_model(_promoted(woven["pairs"]))
    for concept in model.concepts:
        conn.execute(build_view_sql_for(concept, sources))
        n = conn.execute(f'SELECT COUNT(*) FROM "{view_name(concept)}"').fetchone()[0]
        anchor_silo = concept.anchor.silo
        anchor_table = sources[anchor_silo][-1]
        expected = conn.execute(
            f'SELECT COUNT(*) FROM {sources[anchor_silo][0]}."{anchor_table}"'
        ).fetchone()[0]
        assert n >= expected, (
            f"{concept.key}: route returned {n} rows but the anchor has {expected}"
        )


# ---------------------------------------------------------------------------
# dbt + Cypher on the real crosswalk.
# ---------------------------------------------------------------------------


def test_dbt_project_from_the_real_crosswalk_parses(woven, tmp_path):
    written = run_route_exporters(woven["pairs"], tmp_path, ["dbt"])
    root = next(p for p in written if p.is_dir())
    schema = yaml.safe_load((root / "models" / "schema.yml").read_text(encoding="utf-8"))
    project = yaml.safe_load((root / "dbt_project.yml").read_text(encoding="utf-8"))

    assert project["name"] == "mesh_silos_fabric"
    model_names = {m["name"] for m in schema["models"]}
    route_models = {n for n in model_names if n.startswith("mesh_silos_")}
    assert route_models, "no route models in the generated schema"

    # Every declared test names a column the model actually selects.
    model_sql = {}
    for sql_file in (root / "models").glob("mesh_silos_*.sql"):
        model_sql[sql_file.stem] = sql_file.read_text(encoding="utf-8")

    for m in schema["models"]:
        if m["name"] not in model_sql:
            continue
        body = model_sql[m["name"]]
        for t in m.get("data_tests", []):
            spec = next(iter(t.values()))
            for field in ("column_name", "field"):
                if field in spec:
                    assert f'"{spec[field]}"' in body, (
                        f"{m['name']}: test on {spec[field]!r}, which the model "
                        "does not select"
                    )


def test_cypher_from_the_real_crosswalk_loads_every_promoted_pair(woven):
    from mesh_silos.fabric.routes_to_cypher import build_cypher

    promoted = _promoted(woven["pairs"])
    model = build_route_model(promoted)
    out = build_cypher(model)
    body = "\n".join(l for l in out.splitlines() if l.strip() and not l.strip().startswith("//"))
    assert body.count("[r:SAME_ENTITY]") == model.n_edges
    assert body.count("[r:CANDIDATE_HELD_BACK]") == len(model.held_back)
    # Every column of the crosswalk is a node.
    assert body.count("MERGE (c:Column {uid:") == len(model.columns)


def test_soft_edges_never_reach_a_join(woven):
    """The fixture contains a real case: a customer's name is a
    DISTRIBUTION+PATTERN candidate against a *branch* name, while the
    customer-name concept is already MATCHed across two silos. That edge
    must not merge the branch directory into the customer-name route."""
    model = build_route_model(_promoted(woven["pairs"]))
    assert model.held_back, "fixture changed: no held-back candidate pair to test"
    for edge in model.held_back:
        assert edge.promotion == "CANDIDATE_LIKELY"
    # No concept contains a column from two unrelated silos via a soft edge.
    for concept in model.concepts:
        if concept.promotion == "MATCH":
            strong = {e for e in concept.edges if e.promotion == "MATCH"}
            assert strong, f"{concept.key} claims MATCH with no MATCH edge"


def test_every_registered_dialect_renders(woven):
    for name in sorted(DIALECTS):
        sql = build_route_model_sql(
            build_route_model(_promoted(woven["pairs"])), dialect=name, materialized=True
        )
        assert "mesh_silos_" in sql
        assert f"Dialect: {name}" in sql


def test_untrusted_names_survive_a_full_export(woven, tmp_path, monkeypatch):
    """A customer's column named with quotes and spaces must not break
    the exporters or produce unquoted SQL."""
    from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType

    hostile = 'nif "ES" 2024; --'
    pair = CandidatePair(
        left=ColumnRef("customers_es", "customers_es", hostile),
        right=ColumnRef("crm_export", "crm_export.csv", "contact_nif"),
        evidence=(Evidence("identifier", 0.95, "fixture", EvidenceType.IDENTIFIER),),
    )
    assert pair.promotion == "MATCH"

    written = run_route_exporters([pair], tmp_path, sorted(ROUTE_EXPORTERS))
    sql = next(p for p in written if p.suffix == ".sql")
    text = sql.read_text(encoding="utf-8")
    # Quoted and doubled — never bare.
    assert f'"{hostile.replace(chr(34), chr(34) * 2)}"' in text
    dbt = next(p for p in written if p.is_dir())
    schema = yaml.safe_load((dbt / "models" / "schema.yml").read_text(encoding="utf-8"))
    route = [m for m in schema["models"] if m["name"].startswith("mesh_silos_")]
    assert route, "the hostile pair produced no model"
    assert route[0]["name"].replace("_", "").isalnum()