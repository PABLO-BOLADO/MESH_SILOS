"""The dbt project: structure, names, and tests that restate the crosswalk.

A generated dbt project is only worth something if dbt can parse it and
the tests it declares would actually catch silo drift, so these tests
assert on the parsed YAML rather than on substrings.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric.identifiers import slugify
from mesh_silos.fabric.routes_to_dbt import build_dbt_project, build_model_sql, write_dbt_project
from mesh_silos.fabric.route_model import build_route_model


def _pair(
    silo_a: str, asset_a: str, col_a: str,
    silo_b: str, asset_b: str, col_b: str,
    *,
    evidence: tuple[str, ...] = ("IDENTIFIER",),
) -> CandidatePair:
    evs = tuple(
        Evidence(worker_id=w.lower(), score=1.0, rationale="fixture", evidence_type=EvidenceType(w))
        for w in evidence
    )
    return CandidatePair(
        left=ColumnRef(silo_a, asset_a, col_a),
        right=ColumnRef(silo_b, asset_b, col_b),
        evidence=evs,
    )


def _pairs() -> list[CandidatePair]:
    return [
        _pair("customers_es", "customers_es", "dni", "crm_export", "crm_export.csv", "contact_nif"),
        _pair("customers_es", "customers_es", "dni", "kyc", "kyc_records.json", "doc_number"),
        _pair("crm", "crm_export.csv", "fecha_alta", "kyc", "kyc_records.json", "alta",
              evidence=("TEMPORAL", "PATTERN")),
    ]


def _project() -> dict[str, str]:
    return build_dbt_project(_pairs())


# ---------------------------------------------------------------------------
# Structure.
# ---------------------------------------------------------------------------


def test_expected_files_exist():
    files = _project()
    assert "dbt_project.yml" in files
    assert "profiles.yml" in files
    assert "models/schema.yml" in files
    # One route model per concept, plus one staging model per asset.
    assert "models/mesh_silos_contact_nif.sql" in files or "models/mesh_silos_dni.sql" in files
    assert any(p.startswith("models/staging/stg_") for p in files)
    assert any(p.startswith("models/mesh_silos_") for p in files)


def test_project_and_profile_yaml_parse():
    proj = yaml.safe_load(_project()["dbt_project.yml"])
    assert proj["name"] == "mesh_silos_fabric"
    assert proj["profile"] == "mesh_silos_fabric"
    assert proj["config-version"] == 2
    assert proj["model-paths"] == ["models"]
    # The profile the project points at must actually exist.
    prof = yaml.safe_load(_project()["profiles.yml"])
    assert "mesh_silos_fabric" in prof
    assert prof["mesh_silos_fabric"]["target"] == "dev"


def test_schema_yaml_parses_and_declares_sources_per_silo():
    schema = yaml.safe_load(_project()["models/schema.yml"])
    assert schema["version"] == 2
    names = {s["name"] for s in schema["sources"]}
    assert {"customers_es", "crm_export", "kyc"} <= names


def test_every_route_model_renders_and_runs_against_staging():
    """The real proof for dbt: render the Jinja and execute the SQL.

    Reading the YAML proves the project is well-formed; it says nothing
    about the model body. A concept with two or more followers used to
    select from ``r.`` while the JOIN introduced ``r1`` / ``r2``, so every
    multi-follower model failed to compile and nothing in the project
    noticed. Here the ``ref()`` is resolved to the staging model, the
    ``config()`` block is stripped the way dbt would, and the statement
    runs.
    """
    import re
    import sqlite3

    files = _project()
    conn = sqlite3.connect(":memory:")
    conn.execute('CREATE TABLE customers_es ("dni" TEXT, "fecha_alta" TEXT)')
    conn.execute("INSERT INTO customers_es VALUES ('1', '2020-01-01')")
    conn.execute('CREATE TABLE "crm_export.csv" ("contact_nif" TEXT, "fecha_alta" TEXT)')
    conn.execute("INSERT INTO \"crm_export.csv\" VALUES ('1', '2020-01-01')")
    conn.execute('CREATE TABLE "kyc_records.json" ("doc_number" TEXT, "alta" TEXT)')
    conn.execute("INSERT INTO \"kyc_records.json\" VALUES ('1', '2020-01-01')")

    schema = yaml.safe_load(files["models/schema.yml"])
    for model in schema["models"]:
        if model["name"].startswith("stg_"):
            source = next(
                s["tables"][0]["name"]
                for s in schema["sources"]
                if model["name"].endswith(slugify(s["name"], fallback="silo") + "_" + slugify(s["tables"][0]["name"], fallback="asset"))
            )
            conn.execute(f'CREATE VIEW "{model["name"]}" AS SELECT * FROM "{source}"')

    ran = 0
    for rel, body in files.items():
        if not rel.startswith("models/mesh_silos_"):
            continue
        sql = re.sub(r"\{\{\s*config\([^)]*\)\s*\}\}", "", body)
        sql = re.sub(r"\{\{\s*ref\(\s*'([^']+)'\s*\)\s*\}\}", r'"\1"', sql)
        # Every alias the SELECT names must be the alias a JOIN introduced.
        assert not re.search(r"(?<![\w.])r\.", sql), f"stale alias r. in {rel}"
        conn.execute(f'CREATE VIEW "{Path(rel).stem}" AS {sql}')
        assert conn.execute(f'SELECT COUNT(*) FROM "{Path(rel).stem}"').fetchone()[0] == 1
        ran += 1
    assert ran >= 2  # at least one concept with two followers


# ---------------------------------------------------------------------------
# Naming.
# ---------------------------------------------------------------------------


def test_accented_column_cannot_become_a_model_name():
    """A crosswalk column may be ``dni español``; dbt would not accept it."""
    pairs = [_pair("crm", "crm_export.csv", "dni español", "kyc", "kyc.json", "nif")]
    files = build_dbt_project(pairs)
    model_paths = [p for p in files if p.startswith("models/mesh_silos_")]
    assert model_paths
    for path in model_paths:
        # The file name is a legal dbt model name.
        assert path[len("models/") : -len(".sql")].replace("_", "").isalnum()
        # ...and the original name still appears, quoted, in the SQL.
        assert '"dni español"' in files[path]
    schema = yaml.safe_load(files["models/schema.yml"])
    for m in schema["models"]:
        if m["name"].startswith("mesh_silos_"):
            assert m["name"].replace("_", "").isalnum()


def test_dotted_asset_name_survives_in_the_source_call():
    files = _project()
    staging = [p for p in files if "crm_export" in p and p.startswith("models/staging/")]
    assert staging
    for path in staging:
        assert "'crm_export.csv'" in files[path]


def test_model_uses_ref_not_a_raw_relation():
    model = build_route_model(_pairs()).concepts[0]
    sql = build_model_sql(model)
    assert "{{ ref(" in sql
    # No unqualified physical relation is referenced in the route model.
    assert 'FROM "customers_es"' not in sql


# ---------------------------------------------------------------------------
# The tests are the contract.
# ---------------------------------------------------------------------------


def _model_entry(schema: dict, name: str) -> dict:
    for m in schema["models"]:
        if m["name"] == name:
            return m
    raise AssertionError(f"model {name} not in schema")


def test_key_column_gets_unique_and_not_null():
    schema = yaml.safe_load(_project()["models/schema.yml"])
    model = build_route_model(_pairs())
    for concept in model.concepts:
        name = f"mesh_silos_{concept.key}"
        entry = _model_entry(schema, name)
        tests = entry["data_tests"]
        kinds = [next(iter(t)) for t in tests]
        assert "unique" in kinds
        assert "not_null" in kinds


def test_relationships_tests_cover_every_joined_column():
    schema = yaml.safe_load(_project()["models/schema.yml"])
    model = build_route_model(_pairs())
    for concept in model.concepts:
        entry = _model_entry(schema, f"mesh_silos_{concept.key}")
        rel = [t["relationships"] for t in entry["data_tests"] if "relationships" in t]
        # One drift test per joined column, each pointing back at the key.
        assert len(rel) == len(concept.followers)
        for r in rel:
            # `to:` is Jinja, evaluated by dbt — not a quoted string.
            assert r["to"] == f"ref('mesh_silos_{concept.key}')"
            assert r["field"]
            assert r["column_name"]


def test_match_tests_are_hard_and_candidate_tests_only_warn():
    """Severity follows the evidence, not optimism -- per test.

    v0.8.19: this used to assert that *every* test on a MATCH concept was
    hard, which is how a project whose first ``dbt build`` fails got
    generated: ``unique`` on a many-side anchor declares a property that
    does not hold, and uniqueness is not something silos can check at
    export time.

    The rule is now per test:

    * ``unique`` is always ``warn`` -- a property of the source data that
      the generator cannot establish;
    * ``not_null`` and ``relationships`` are hard on a MATCH concept and
      warn on a CANDIDATE_LIKELY one.
    """
    schema = yaml.safe_load(_project()["models/schema.yml"])
    model = build_route_model(_pairs())
    assert model.concepts, "no concepts built; this test would pass vacuously"

    seen_unique_as_hard = False
    for concept in model.concepts:
        entry = _model_entry(schema, f"mesh_silos_{concept.key}")
        for t in entry["data_tests"]:
            (name, body), = t.items()
            severity = (body.get("config") or {}).get("severity")
            if name == "unique":
                assert severity == "warn", (
                    f"{concept.key}: unique must never gate a build -- silos cannot "
                    "verify it and a many-side anchor makes it false"
                )
                seen_unique_as_hard = True
            elif concept.promotion == "MATCH":
                assert severity != "warn", f"{concept.key}: {name} should be hard on a MATCH"
            else:
                assert severity == "warn", f"{concept.key}: {name} should warn on a candidate"
    assert seen_unique_as_hard, "no unique test was emitted, so this proved nothing"


def test_no_package_dependency_on_a_test_we_do_not_ship():
    """The project must run without `dbt deps`."""
    text = _project()["models/schema.yml"]
    assert "dbt_utils" not in text


def test_candidate_model_is_a_view_and_match_is_a_table():
    """A candidate route must not be materialised as authoritative data."""
    model = build_route_model(_pairs())
    for concept in model.concepts:
        sql = build_model_sql(concept)
        expected = "table" if concept.promotion == "MATCH" else "view"
        assert f"materialized='{expected}'" in sql


# ---------------------------------------------------------------------------
# Writing.
# ---------------------------------------------------------------------------


def test_write_project_creates_the_tree(tmp_path):
    root = write_dbt_project(_pairs(), tmp_path)
    assert (root / "dbt_project.yml").exists()
    assert (root / "profiles.yml").exists()
    assert (root / "models" / "schema.yml").exists()
    assert (root / "README.md").exists()
    staging = list((root / "models" / "staging").glob("*.sql"))
    assert staging
    # Everything dbt wrote back out is still parseable YAML where YAML.
    assert yaml.safe_load((root / "models" / "schema.yml").read_text(encoding="utf-8"))


def test_readme_states_the_provenance():
    text = _project()["README.md"]
    model = build_route_model(_pairs())
    assert str(model.n_edges) in text
    assert "held back" in text or "not joined" in text


@pytest.mark.parametrize("bad", ["", "  "])
def test_empty_crosswalk_still_yields_a_parseable_project(bad):
    """No promoted pairs must not yield a broken file."""
    files = build_dbt_project([])
    yaml.safe_load(files["dbt_project.yml"])
    yaml.safe_load(files["profiles.yml"])
    yaml.safe_load(files["models/schema.yml"])
    assert not [p for p in files if p.startswith("models/mesh_silos_")]