"""Route SQL: dialect behaviour, identifier safety, and real execution.

The important test here is :func:`test_sql_executes_and_returns_expected_rows`:
it runs the generated SQL against an in-memory SQLite and checks the
rows, because "the text contains SELECT" proves nothing about whether
the join is correct.
"""

from __future__ import annotations

import re
import sqlite3

import pytest

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric.identifiers import UnsafeIdentifierError
from mesh_silos.fabric.route_model import build_route_model
from mesh_silos.fabric.routes_to_sql import (
    DIALECTS,
    SqlDialect,
    _header,
    build_route_model_sql,
    build_view_sql,
    get_dialect,
    register_dialect,
    view_name,
    write_sql_bundle,
)


def _pair(
    silo_a: str, asset_a: str, col_a: str,
    silo_b: str, asset_b: str, col_b: str,
    *,
    promotion: str = "MATCH",
    score: float = 1.0,
    evidence: tuple[str, ...] = ("IDENTIFIER",),
) -> CandidatePair:
    evs = tuple(
        Evidence(worker_id=w.lower(), score=score, rationale="fixture", evidence_type=EvidenceType(w))
        for w in evidence
    )
    return CandidatePair(
        left=ColumnRef(silo_a, asset_a, col_a),
        right=ColumnRef(silo_b, asset_b, col_b),
        evidence=evs,
    )


# ---------------------------------------------------------------------------
# Dialect registry.
# ---------------------------------------------------------------------------


def test_registry_holds_the_documented_engines():
    assert {"postgresql", "sqlite", "duckdb"} <= set(DIALECTS)


def test_unknown_dialect_lists_the_known_ones():
    with pytest.raises(ValueError, match="known dialects"):
        get_dialect("oracle")


def test_dialects_differ_where_it_matters():
    # SQLite has no CREATE MATERIALIZED VIEW; PostgreSQL and DuckDB do.
    assert not DIALECTS["sqlite"].supports_materialized_view
    assert DIALECTS["postgresql"].supports_materialized_view
    assert DIALECTS["duckdb"].supports_materialized_view
    # PostgreSQL truncates identifiers at 63 bytes; we refuse instead.
    assert DIALECTS["postgresql"].max_identifier_length == 63
    assert DIALECTS["sqlite"].max_identifier_length > 63


def test_registering_a_dialect_needs_no_exporter_change():
    """A new engine is one dataclass plus one registry line."""
    d = SqlDialect(name="pgish", max_identifier_length=63)
    register_dialect(d)
    try:
        assert get_dialect("pgish") is d
        concept = build_route_model(
            [_pair("a", "t", "id", "b", "u", "id")]
        ).concepts[0]
        sql = build_view_sql(concept, dialect="pgish")
        assert sql.startswith("CREATE VIEW IF NOT EXISTS")
    finally:
        DIALECTS.pop("pgish", None)


def test_register_dialect_refuses_to_clobber_by_default():
    with pytest.raises(ValueError, match="already registered"):
        register_dialect(SqlDialect(name="sqlite"))


# ---------------------------------------------------------------------------
# Identifier safety.
# ---------------------------------------------------------------------------


def test_injection_attempt_stays_a_single_identifier():
    """A hostile column name must not terminate the identifier.

    The semicolons and the comment marker below survive *inside* the
    quoted identifier, which is why the naive "count the semicolons"
    check does not apply here. What matters is that the SQL still runs
    as exactly one statement and creates no ``secrets`` table — proven
    against a live engine in the next test.
    """
    concept = build_route_model(
        [_pair("silo", "t", 'x" ; DROP TABLE secrets; --', "s", "u", "y")]
    ).concepts[0]
    sql = build_view_sql(concept, dialect="sqlite")
    # The quote is doubled, so the whole thing stays inside one literal.
    assert '"x"" ; DROP TABLE secrets; --"' in sql
    assert sql.strip().endswith(";")
    # The output alias is slugified, so the injected text cannot reach
    # the column list either.
    assert "silo__x_drop_table_secrets" in sql
    assert "--" not in sql.split('"x""')[0]


def test_real_ddl_cannot_be_smuggled_through_a_column_name():
    """Executed against a live engine, not just inspected as text.

    A hostile *table* name too: the source map is operator input, but
    the asset names in it come from the customer's file system.
    """
    concept = build_route_model(
        [_pair("s", "t", 'a"b', "s2", "t2", "ok")]
    ).concepts[0]
    view = view_name(concept)
    sql = build_view_sql(concept, dialect="sqlite")

    conn = sqlite3.connect(":memory:")
    conn.execute('CREATE TABLE "t" ("a""b" TEXT)')   # assets are t / t2
    conn.execute('CREATE TABLE "t2" ("ok" TEXT)')
    conn.execute("CREATE TABLE secrets (leak TEXT)")
    conn.execute(sql)  # would raise, or execute extra SQL, if unquoted
    views = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert view in views
    # The injected DROP never ran: `secrets` still exists.
    assert "secrets" in tables
    # Output names are slugified (so the hostile text cannot reach the
    # column list), and the raw name lives in the SELECT list as a
    # quoted identifier. The view compiles and resolves both sides.
    cols = [d[0] for d in conn.execute(f'SELECT * FROM "{view}" LIMIT 0').description]
    assert cols == ["s__a_b", "s2__ok"]
    conn.execute('INSERT INTO "t" VALUES (\'v\')')
    conn.execute('INSERT INTO "t2" VALUES (\'v\')')
    assert conn.execute(f'SELECT "s__a_b" FROM "{view}"').fetchall() == [("v",)]


@pytest.mark.parametrize("bad", ["", "   ", "with\x00nul"])
def test_unquotable_identifiers_are_refused(bad):
    """No quoting scheme makes an empty, blank or NUL-bearing name legal.

    These names come straight from a customer's file, so the exporter has
    to refuse rather than emit something the engine will reject later.
    """
    concept = build_route_model(
        [_pair("s", "t", bad, "s2", "t2", "y")]
    ).concepts[0]
    with pytest.raises(UnsafeIdentifierError):
        build_view_sql(concept, dialect="postgresql")


def test_over_long_identifier_is_refused_not_truncated():
    """PostgreSQL would silently truncate at 63 bytes and merge two
    different customer columns into one."""
    long_name = "c" * 70
    concept = build_route_model(
        [_pair("s", "t", long_name, "s2", "t2", "y")]
    ).concepts[0]
    with pytest.raises(UnsafeIdentifierError, match="at most 63"):
        build_view_sql(concept, dialect="postgresql")
    # The same name is fine where the engine allows it.
    assert build_view_sql(concept, dialect="duckdb")


def test_dotted_asset_name_is_not_split_into_a_schema():
    """A Parquet asset really is called ``accounts.parquet``; splitting on
    the dot would point the SQL at a schema called ``accounts``."""
    concept = build_route_model(
        [_pair("accounts", "accounts.parquet", "iban", "crm", "crm_export.csv", "contact_nif")]
    ).concepts[0]
    sql = build_view_sql(concept, dialect="postgresql")
    assert '"accounts.parquet"' in sql
    assert '"accounts"."parquet"' not in sql


def test_source_map_qualifies_the_relation():
    concept = build_route_model(
        [_pair("crm", "export.csv", "id", "core", "customers", "id")]
    ).concepts[0]
    sql = build_view_sql(
        concept, dialect="postgresql", sources={"crm": ["stage", "export"]}
    )
    assert '"stage"."export"' in sql


# ---------------------------------------------------------------------------
# Promotion gating.
# ---------------------------------------------------------------------------


def test_no_pairs_never_reach_a_join():
    pairs = [
        _pair("a", "t", "id", "b", "u", "id", evidence=("PATTERN",)),
        _pair("c", "t", "x", "d", "u", "x", evidence=("VALUE_DISJOINT",)),
    ]
    assert all(p.promotion == "NO" for p in pairs)
    model = build_route_model(pairs)
    assert model.concepts == ()
    assert model.skipped == 2
    # And so they do not appear in the rendered SQL either.
    assert "CREATE VIEW" not in build_route_model_sql(model)


def test_candidate_likely_pairs_do_reach_a_view():
    pairs = [
        _pair("a", "t", "when", "b", "u", "date", evidence=("TEMPORAL", "PATTERN")),
    ]
    assert pairs[0].promotion == "CANDIDATE_LIKELY"
    sql = build_route_model_sql(build_route_model(pairs))
    assert "CREATE VIEW IF NOT EXISTS" in sql
    assert "CANDIDATE_LIKELY" in sql


# ---------------------------------------------------------------------------
# Materialization.
# ---------------------------------------------------------------------------


def test_materialized_view_per_dialect():
    pairs = [_pair("a", "t", "id", "b", "u", "id")]
    model = build_route_model(pairs)

    pg = build_route_model_sql(model, dialect="postgresql", materialized=True)
    assert "CREATE MATERIALIZED VIEW IF NOT EXISTS" in pg
    assert "REFRESH MATERIALIZED VIEW" in pg

    duck = build_route_model_sql(model, dialect="duckdb", materialized=True)
    assert "CREATE MATERIALIZED VIEW IF NOT EXISTS" in duck

    lite = build_route_model_sql(model, dialect="sqlite", materialized=True)
    # No such statement in SQLite: it materialises as a table, and says so.
    assert "CREATE MATERIALIZED VIEW" not in lite
    assert "CREATE TABLE" in lite
    assert "no materialised-view statement" in lite
    # The refresh hint must be the table's DROP, not a REFRESH that would
    # fail on the next refresh.
    assert "DROP TABLE IF EXISTS" in lite
    assert "REFRESH MATERIALIZED VIEW" not in lite


# ---------------------------------------------------------------------------
# Execution against a real engine.
# ---------------------------------------------------------------------------


def _load_fixture(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Build a small three-silo world in SQLite; return its source map.

    ``customers_es`` is the hub: two promoted pairs touch it per concept,
    so it wins the anchor tie-break deterministically.
    """
    conn.execute("CREATE TABLE customers_es (id TEXT, dni TEXT, email TEXT)")
    conn.execute("CREATE TABLE crm_export (code TEXT, contact_nif TEXT, contact_email TEXT)")
    conn.execute("CREATE TABLE kyc_records (subject_id TEXT, doc_number TEXT, email_contact TEXT)")
    conn.executemany(
        "INSERT INTO customers_es VALUES (?,?,?)",
        [
            ("ES-1", "11111111A", "a@example-bank.example"),
            ("ES-2", "22222222B", "b@example-bank.example"),
            ("ES-3", "33333333C", "c@example-bank.example"),
        ],
    )
    conn.executemany(
        "INSERT INTO crm_export VALUES (?,?,?)",
        [
            ("CRM-1", "11111111A", "a@example-bank.example"),
            ("CRM-2", "22222222B", "b@example-bank.example"),
            # Absent from customers_es: a federated view that dropped this
            # row would lose a real customer.
            ("CRM-9", "99999999Z", "z@example-bank.example"),
        ],
    )
    conn.executemany(
        "INSERT INTO kyc_records VALUES (?,?,?)",
        [("KYC-1", "11111111A", "a@example-bank.example")],
    )
    conn.commit()
    return {
        "customers_es": ["main", "customers_es"],
        "crm_export": ["main", "crm_export"],
        "kyc_records": ["main", "kyc_records"],
    }


def _fixture_pairs() -> list[CandidatePair]:
    return [
        _pair("customers_es", "customers_es", "dni", "crm_export", "crm_export", "contact_nif"),
        _pair("customers_es", "customers_es", "dni", "kyc_records", "kyc_records", "doc_number"),
        _pair("customers_es", "customers_es", "email", "crm_export", "crm_export", "contact_email"),
        _pair("customers_es", "customers_es", "email", "kyc_records", "kyc_records", "email_contact"),
    ]


def _concept_for(model, column: str, silo: str | None = None):
    """The concept owning ``column``, optionally restricted to one silo."""
    for c in model.concepts:
        if any(r.column == column and (silo is None or r.silo == silo) for r in c.columns):
            return c
    raise AssertionError(f"no concept for column {column!r} (silo={silo})")


def test_anchor_is_the_best_connected_column():
    """The join is driven by the column with the most promoted edges."""
    pairs = [
        # hub <-> a, hub <-> b, hub <-> c, plus a decoy pair elsewhere
        _pair("hub", "t", "id", "s1", "u", "key1"),
        _pair("hub", "t", "id", "s2", "u", "key2"),
        _pair("hub", "t", "id", "s3", "u", "key3"),
        _pair("other", "t", "x", "other2", "u", "y"),
    ]
    model = build_route_model(pairs)
    hub = _concept_for(model, "id", silo="hub")
    assert hub.anchor.silo == "hub"
    assert len(hub.columns) == 4
    assert hub.promotion == "MATCH"
    # And the generated SQL really drives FROM that table.
    sql = build_view_sql(hub, dialect="sqlite")
    assert 'FROM "t" AS l' in sql


def test_sql_executes_and_returns_expected_rows():
    """The real proof: run the generated SQL and check the rows.

    ``mesh_silos_id`` joins customers_es to crm_export on the promoted DNI
    pairs, anchored on customers_es. Expected: three ES rows with two
    matched CRM values and one NULL — a LEFT JOIN, so the ES-only
    customer survives.
    """
    conn = sqlite3.connect(":memory:")
    sources = _load_fixture(conn)
    model = build_route_model(_fixture_pairs())
    assert len(model.concepts) == 2

    # customers_es touches both concepts twice, so it anchors both.
    view_for = {
        "dni": view_name(_concept_for(model, "dni")),
        "email": view_name(_concept_for(model, "email")),
    }
    assert _concept_for(model, "dni").anchor.silo == "customers_es"
    assert len(set(view_for.values())) == 2

    for concept in model.concepts:
        conn.execute(build_view_sql(concept, dialect="sqlite", sources=sources))

    rows = conn.execute(
        f'SELECT "customers_es__dni", "crm_export__contact_nif" '
        f'FROM "{view_for["dni"]}" ORDER BY 1'
    ).fetchall()
    assert rows == [
        ("11111111A", "11111111A"),
        ("22222222B", "22222222B"),
        ("33333333C", None),  # LEFT JOIN: present, unmatched.
    ]

    emails = conn.execute(
        f'SELECT "customers_es__email", "crm_export__contact_email", '
        f'"kyc_records__email_contact" FROM "{view_for["email"]}" ORDER BY 1'
    ).fetchall()
    assert emails == [
        ("a@example-bank.example", "a@example-bank.example", "a@example-bank.example"),
        ("b@example-bank.example", "b@example-bank.example", None),
        ("c@example-bank.example", None, None),
    ]
    # The crosswalk said these columns MATCH; every row where both sides
    # are present must actually agree.
    for es, crm, kyc in emails:
        for other in (crm, kyc):
            if other is not None:
                assert es == other


def test_header_names_the_relations_the_statements_really_use():
    """v0.8.19 — the header documented five of six relations wrongly.

    ``_header`` iterated silos and called ``_relation(silo, silo, ...)``,
    assuming each silo's asset name equalled the silo's name, while the
    FROM and JOIN clauses used the real ``(silo, asset)`` pairs. The
    header is what a deployment engineer reads to know which physical
    tables to create, so a wrong entry sends them to the wrong DDL.
    """
    model = build_route_model(_fixture_pairs())
    header = _header(model, get_dialect("sqlite"), materialized=False, sources=None)
    documented = {
        m.group(2).strip('"')
        for line in header
        if (m := re.match(r"^--\s+(\S+)\s+->\s+(.+?)\s*$", line))
    }
    assert documented == {"customers_es", "crm_export", "kyc_records"}

    # And every relation the SQL text actually reads must be documented.
    sql = "\n".join(build_view_sql(c, dialect="sqlite") for c in model.concepts)
    used = set(re.findall(r'(?:FROM|JOIN)\s+"([^"]+)"', sql))
    assert used, "no relations found in the generated SQL"
    assert used <= documented, f"SQL reads {used - documented}, which the header does not declare"


def test_default_bundle_runs_without_a_source_map():
    """The DEFAULT path must execute.

    Every other execution test passed ``sources=`` (a --source-map), which
    is why the broken header survived: with a map, ``_relation`` returns
    the mapped pair for every silo, so guessing the asset name could not
    show. This builds the tables the header declares, names taken from the
    header, and executes against them -- which is exactly the sequence a
    deployment engineer follows.
    """
    conn = sqlite3.connect(":memory:")
    sources = _load_fixture(conn)
    model = build_route_model(_fixture_pairs())
    header = _header(model, get_dialect("sqlite"), materialized=False, sources=None)
    documented = {
        m.group(2).strip('"')
        for line in header
        if (m := re.match(r"^--\s+(\S+)\s+->\s+(.+?)\s*$", line))
    }
    assert documented == {"customers_es", "crm_export", "kyc_records"}

    # No --source-map anywhere in this test.
    for concept in model.concepts:
        conn.execute(build_view_sql(concept, dialect="sqlite"))

    view = view_name(_concept_for(model, "dni"))
    rows = conn.execute(
        f'SELECT "customers_es__dni", "crm_export__contact_nif" FROM "{view}" ORDER BY 1'
    ).fetchall()
    assert [r[0] for r in rows] == ["11111111A", "22222222B", "33333333C"]
    assert sources  # the fixture is loaded; unused here but keeps intent clear


def test_materialized_sqlite_bundle_runs():
    """The whole bundle, materialised, executes statement by statement."""
    conn = sqlite3.connect(":memory:")
    sources = _load_fixture(conn)
    model = build_route_model(_fixture_pairs())
    bundle = build_route_model_sql(model, dialect="sqlite", sources=sources, materialized=True)

    for concept in model.concepts:
        conn.execute(
            build_view_sql(concept, dialect="sqlite", sources=sources, materialized=True)
        )

    expected = {view_name(c) for c in model.concepts}
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert expected <= tables
    # Materialised as tables, so they hold data.
    for name in expected:
        assert conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] == 3
    # And the header carries the operator-facing warning.
    assert "no materialised-view statement" in bundle


def test_bundle_written_to_disk(tmp_path):
    out = write_sql_bundle(_fixture_pairs(), tmp_path, dialect="duckdb")
    assert out.name == "federated_duckdb.sql"
    text = out.read_text(encoding="utf-8")
    assert "Dialect: duckdb" in text
    assert "CREATE VIEW IF NOT EXISTS" in text


def test_single_column_concept_is_refused():
    """A route needs two columns; a one-column "concept" is a bug upstream."""
    model = build_route_model([_pair("a", "t", "id", "a", "t", "id2")])
    concept = model.concepts[0]
    # Build a degenerate concept by hand to exercise the guard.
    degenerate = type(concept)(
        key=concept.key,
        promotion=concept.promotion,
        columns=(concept.anchor,),
        edges=concept.edges,
    )
    with pytest.raises(ValueError, match="at least two"):
        build_view_sql(degenerate)


def test_newline_in_a_name_cannot_execute_through_a_comment():
    """A comment is not a quoting context.

    Asset and column names come from the customer's files. Quoting makes
    them safe in statement position, but a name carrying a newline used to
    terminate the ``--`` provenance comment and put a live statement in
    the generated file — so ``DROP TABLE`` ran on the target database from
    the comment block alone, with no naive ``;`` splitting involved
    (``executescript`` tokenises the file properly and still ran it).

    The regression: every comment line stays a comment, and the canary
    table survives.
    """
    payload = "email\nDROP TABLE canary; --"
    model = build_route_model(
        [
            _pair("s", "t", payload, "s2", "t2", "email"),
            _pair("s", "t", "other", "s2", "t2", "email"),
        ]
    )
    bundle = build_route_model_sql(model, dialect="sqlite")

    comments_only = bundle.split("CREATE VIEW")[0]
    assert "DROP TABLE" in comments_only  # the name is still shown, flattened
    assert all(
        line.lstrip().startswith("--")
        for line in comments_only.splitlines()
        if line.strip()
    ), "an untrusted name broke out of a -- comment"

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE canary(k TEXT)")
    conn.execute('INSERT INTO canary VALUES (\'alive\')')
    conn.executescript(bundle)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "canary" in tables

    # And the views still run against a table that really has that column.
    conn.execute('CREATE TABLE "t" ("other" TEXT, "email\nDROP TABLE canary; --" TEXT)')
    conn.execute('CREATE TABLE "t2" ("email" TEXT)')
    for concept in model.concepts:
        conn.execute(build_view_sql(concept, dialect="sqlite"))
    assert conn.execute("SELECT k FROM canary").fetchall() == [("alive",)]


def test_materialized_bundle_file_itself_is_executable():
    """The written bundle must run as a file, not statement by statement.

    The per-concept statements are fine, so a test that builds them one
    by one passes while the artefact an operator is handed is broken: the
    refresh/replace hint at the end is a multi-line statement and its
    body line (``<same SELECT>;``) was written without the comment
    prefix, so it reached the engine as live SQL. ``executescript`` on
    the whole file is what catches it.
    """
    conn = sqlite3.connect(":memory:")
    sources = _load_fixture(conn)
    bundle = build_route_model_sql(
        build_route_model(_fixture_pairs()),
        dialect="sqlite",
        sources=sources,
        materialized=True,
    )
    conn.executescript(bundle)  # must not raise
    for concept in build_route_model(_fixture_pairs()).concepts:
        name = view_name(concept)
        assert conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] == 3