"""The six consumption exporters: generated artefact, parsed structure, hostile input.

This file was rebuilt from scratch after the previous copy was lost to a
binary corruption (29884 bytes of high-entropy data that is not Python at
all and could not be recovered). It therefore asserts only what the
generators in :mod:`mesh_silos.fabric` actually do, read off the code rather
than off an intention:

* ``mesh_silos/fabric/routes_to_powerbi.py`` — TMDL folder + TMSL ``model.bim``
* ``mesh_silos/fabric/routes_to_tableau.py`` — ``.twb`` XML workbook + manifest
* ``mesh_silos/fabric/routes_to_looker.py`` — LookML project + manifest
* ``mesh_silos/fabric/routes_to_openmetadata.py`` — ingest config + v1 entities
* ``mesh_silos/fabric/routes_to_data_quality.py`` — GE suites + SodaCL checks

The bar every exporter has to clear here is: *write an artefact from a
real crosswalk, and have it parse*. Parsing is the floor, not the goal —
see ``test_report_documents_unverified_tool_fidelity`` for what parsing
does not prove.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric._crosswalk import build_crosswalk
from mesh_silos.fabric.registry import EXPORTERS, get_exporter, run_exporter, run_exporter_all

REPO_ROOT = Path(__file__).resolve().parents[2]

#: A table name that tries to break every output format at once: a quote
#: (XML attribute + SQL + TMDL string), a semicolon (statement separator),
#: a newline (SodaCL/YAML line structure) and a ``--`` comment.
HOSTILE_ASSET = 'crm"; DROP TABLE users; --\ntricked'
HOSTILE_COLUMN = "col'; rm -rf / #"


# ---------------------------------------------------------------------------
# Fixtures — real CandidatePair objects carrying real profiler evidence.
# ---------------------------------------------------------------------------


def _pair(
    silo_a: str, asset_a: str, col_a: str,
    silo_b: str, asset_b: str, col_b: str,
    *,
    ctype: str | None = None,
    evidence: tuple[str, ...] = ("IDENTIFIER",),
) -> CandidatePair:
    """A pair whose evidence carries a content-detected ``ctype``.

    ``build_crosswalk`` reads ``ctype`` out of the evidence ``extras``
    (``_crosswalk._column_attributes``), so without it every column would
    profile as untyped and the identifier expectations would never fire.
    """
    extras: dict[str, object] = {}
    if ctype:
        extras = {"ctype": ctype, "left_ctype": ctype, "right_ctype": ctype}
    evs = tuple(
        Evidence(
            worker_id=w.lower(),
            score=1.0,
            rationale="fixture",
            evidence_type=EvidenceType(w),
            extras=dict(extras),
        )
        for w in evidence
    )
    return CandidatePair(
        left=ColumnRef(silo_a, asset_a, col_a),
        right=ColumnRef(silo_b, asset_b, col_b),
        evidence=evs,
    )


def _pairs() -> list[CandidatePair]:
    return [
        _pair("customers_es", "customers_es", "dni", "crm_export", "crm_export.csv",
              "contact_nif", ctype="nif_es"),
        _pair("customers_es", "customers_es", "fecha_alta", "customers_pt",
              "clientes_pt", "data_registo", ctype=None,
              evidence=("TEMPORAL", "PATTERN")),
        _pair("branches", "branches.csv", "branch_name", "kyc_records",
              "kyc_records.json", "branch_label", ctype="name"),
    ]


def _hostile_pairs() -> list[CandidatePair]:
    return [
        _pair("evil", HOSTILE_ASSET, HOSTILE_COLUMN, "kyc_records",
              "kyc_records.json", "doc_number", ctype="nif_es"),
    ]


def _crosswalk(pairs: list[CandidatePair] | None = None):
    return build_crosswalk(pairs if pairs is not None else _pairs())


# ---------------------------------------------------------------------------
# 0. The registry itself.
# ---------------------------------------------------------------------------


def test_registry_six_exporters_resolve_to_real_callables():
    """Every registry entry names a module/attr that really imports."""
    names = {s.name for s in EXPORTERS}
    assert names == {
        "powerbi", "tableau", "looker", "openmetadata",
        "great_expectations", "soda",
    }
    for spec in EXPORTERS:
        assert callable(spec.load())
        assert spec.produces, f"{spec.name} declares no artefact"


def test_crosswalk_from_real_pairs_is_not_empty():
    """Sanity: the fixture really reaches the exporters as promoted pairs."""
    cw = _crosswalk()
    assert cw.relations and cw.join_edges
    assert all(e.promotion == "MATCH" for e in cw.join_edges)


# ---------------------------------------------------------------------------
# 1. Power BI — TMDL folder + TMSL model.bim
# ---------------------------------------------------------------------------


def test_powerbi_generates_tmdl_and_bim_from_a_real_crosswalk(tmp_path):
    out = get_exporter("powerbi").load()(_pairs(), tmp_path)
    assert out["tmdl_model"].exists() and out["tmsl"].exists()
    assert (tmp_path / "model" / "database.tmdl").exists()
    assert list(out["tmdl_tables"].glob("*.tmdl"))
    # The M partitions reference CSV extracts that must actually exist,
    # or Power BI fails to load every table with "column not found".
    assert list(out["data"].glob("*.csv"))


def test_powerbi_bim_is_valid_json_with_tmsl_keys(tmp_path):
    out = get_exporter("powerbi").load()(_pairs(), tmp_path)
    model = json.loads(out["tmsl"].read_text(encoding="utf-8"))

    # Keys the TMSL schema (and therefore TOM/Tabular Editor) requires.
    assert {"name", "compatibilityLevel", "tables", "relationships"} <= set(model)
    assert isinstance(model["compatibilityLevel"], int)
    assert model["tables"] and model["relationships"]

    names = {t["name"] for t in model["tables"]}
    assert "MeshSilosCrosswalk" in names
    # One Dim_<relation> table per (silo, asset) the crosswalk touched.
    assert names == {"MeshSilosCrosswalk"} | {
        f"Dim_{r.name}" for r in _crosswalk().relations
    }
    for table in model["tables"]:
        assert {"name", "columns", "partitions"} <= set(table)
        for col in table["columns"]:
            assert {"name", "dataType"} <= set(col)
        for part in table["partitions"]:
            assert part["source"]["type"] == "m"

    # One active + one inactive relationship per joined catalogue.
    active = [r for r in model["relationships"] if r.get("isActive")]
    inactive = [r for r in model["relationships"] if not r.get("isActive")]
    assert active and inactive
    for rel in model["relationships"]:
        assert {"name", "fromTable", "fromColumn", "toTable", "toColumn"} <= set(rel)

    assert model["measures"]
    for m in model["measures"]:
        assert {"name", "expression"} <= set(m)


def test_powerbi_hostile_table_name_stays_inside_a_json_string(tmp_path):
    """A quote/semicolon in an asset name must not break model.bim.

    The hostile text *is* preserved in descriptions -- that is correct and
    desirable, an operator must be able to see the real silo name. What
    must not happen is that it escapes from a string value into TOML/TMSL
    structure, so the assertion is on where it may appear, not that it
    is absent.
    """
    out = get_exporter("powerbi").load()(_hostile_pairs(), tmp_path)
    raw = out["tmsl"].read_text(encoding="utf-8")
    model = json.loads(raw)  # would raise if escaping were broken

    # No table, column or relationship *name* may carry a statement
    # separator or a quote -- names are what TOM binds.
    for table in model["tables"]:
        assert not any(c in table["name"] for c in (';', '"', "--"))
        for col in table["columns"]:
            assert not any(c in col["name"] for c in (';', '"', "--"))
    for rel in model["relationships"]:
        assert not any(c in rel["name"] for c in (';', '"', "--"))
    for measure in model["measures"]:
        assert not any(c in measure["expression"] for c in ("DROP TABLE", ";", "--"))


# ---------------------------------------------------------------------------
# 2. Tableau — .twb XML workbook
# ---------------------------------------------------------------------------


def test_tableau_generates_workbook_and_csv_extracts(tmp_path):
    out = get_exporter("tableau").load()(_pairs(), tmp_path)
    assert out["twb"].exists() and out["manifest"].exists()
    assert out["twb"].name.endswith(".twb")
    assert list(out["dir"].glob("*.csv"))


def test_tableau_workbook_is_well_formed_xml_with_expected_nodes(tmp_path):
    out = get_exporter("tableau").load()(_pairs(), tmp_path)
    root = ET.parse(out["twb"]).getroot()

    assert root.tag == "workbook"
    datasources = root.findall("./datasources/datasource")
    assert datasources, "workbook carries no datasource"
    ds = datasources[0]
    assert ds.get("caption") and ds.get("version")
    assert ds.find("./connection") is not None
    # The logical layer: one named-connection and one relation per asset.
    assert ds.findall(".//named-connection")
    assert ds.findall(".//relation")
    assert ds.findall(".//column")


def test_tableau_manifest_json_is_parseable_and_reports_scope(tmp_path):
    out = get_exporter("tableau").load()(_pairs(), tmp_path)
    manifest = json.loads(out["manifest"].read_text(encoding="utf-8"))
    assert manifest["generator"] == "mesh_silos.fabric.routes_to_tableau"
    assert manifest["workbook"] == "mesh_silos_crosswalk.twb"
    assert manifest["relations"] == len(_crosswalk().relations) + 1
    # 'joins' + 'self_pairs_skipped' partitions the crosswalk's *pairs*
    # (routes_to_tableau.py:332), not the join relations in the workbook.
    cw = _crosswalk()
    assert manifest["joins"] == len([e for e in cw.edges if not e.is_self])
    assert manifest["joins"] + manifest["self_pairs_skipped"] == len(cw.edges)
    assert manifest["crosswalk"]["pairs"] > 0
    # It must state its own limits rather than imply completeness.
    assert manifest["sheets_generated"] == 0
    assert manifest["physical_connections"] == "placeholder"


def test_tableau_hostile_name_cannot_break_out_of_an_xml_attribute(tmp_path):
    """A raw double quote in an attribute is the real injection vector."""
    out = get_exporter("tableau").load()(_hostile_pairs(), tmp_path)
    root = ET.parse(out["twb"]).getroot()  # raises if XML is malformed

    for elem in root.iter():
        assert "<" not in (elem.text or ""), "unescaped markup leaked into XML text"
        for value in elem.attrib.values():
            assert "<" not in value and "\n" not in value


# ---------------------------------------------------------------------------
# 3. Looker — LookML project
# ---------------------------------------------------------------------------


def test_looker_generates_project_views_and_explores(tmp_path):
    out = get_exporter("looker").load()(_pairs(), tmp_path)
    lkml = [n for n in out if n.endswith(".lkml")]
    assert lkml, "no .lkml written"
    assert "silos.project.lkml" in out
    assert "connections/silos.connection.lkml" in out
    looker_dir = out["manifest.json"].parent
    assert list(looker_dir.glob("views/*.view.lkml"))
    assert list(looker_dir.glob("explores/*.explore.lkml"))


def _lkml_braces_balanced(text: str) -> bool:
    """Brace balance, ignoring braces inside a quoted string or ``${…}``.

    LookML is a brace dialect, so this is the minimum a file must satisfy
    before any grammar question is worth asking.
    """
    depth = 0
    in_str = False
    in_ref = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif in_ref:
            if ch == "}":
                in_ref = False
        elif ch == '"':
            in_str = True
        elif text.startswith("${", i):
            in_ref = True
            i += 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0 and not in_str and not in_ref


def test_looker_every_lkml_declares_a_lookml_root_object(tmp_path):
    """Every ``.lkml`` must be LookML, not YAML.

    v0.8.5: this test used to assert ``yaml.safe_load`` succeeded. That
    was asserting the defect — LookML is a brace-delimited dialect
    Looker parses itself and never reads as YAML, so a file that parsed
    as YAML was a file Looker could not load.
    """
    out = get_exporter("looker").load()(_pairs(), tmp_path)
    parsed = {}
    for name, path in out.items():
        if not name.endswith(".lkml"):
            continue
        text = path.read_text(encoding="utf-8")
        assert _lkml_braces_balanced(text), f"{name} has unbalanced LookML braces"
        parsed[name] = text

    views = {n: d for n, d in parsed.items() if ".view.lkml" in n}
    explores = {n: d for n, d in parsed.items() if ".explore.lkml" in n}
    assert views and explores

    for name, text in views.items():
        assert "view:" in text, f"{name} has no view declaration"
        assert "sql_table_name:" in text, f"{name} view has no sql_table_name"
        assert "dimension:" in text, f"{name} view exposes no dimension"
    for name, text in explores.items():
        assert "explore:" in text, f"{name} has no explore declaration"
        assert "join_" in text, f"{name} declares no joins"

    assert "connection" in parsed["connections/silos.connection.lkml"]
    assert "project" in parsed["silos.project.lkml"]

    # A view must expose the crosswalk columns as dimensions.
    view_text = parsed[[n for n in views if "customers_es" in n][0]]
    assert "dni" in view_text and "column_fqn" in view_text


def test_looker_manifest_json_is_parseable(tmp_path):
    out = get_exporter("looker").load()(_pairs(), tmp_path)
    manifest = json.loads(out["manifest.json"].read_text(encoding="utf-8"))
    assert manifest["generator"] == "mesh_silos.fabric.routes_to_looker"
    assert manifest["dialect"] == "snowflake"
    assert manifest["files"]
    assert manifest["crosswalk"]["pairs"] > 0


def test_looker_hostile_name_does_not_break_the_block_structure(tmp_path):
    """A hostile asset name must not be able to open or close a block.

    Each ``.lkml`` file must still declare exactly ONE root object, and
    the root must be the one its filename promises. A hostile name that
    injects a second ``view:`` or an unterminated brace would show up
    here as either a brace imbalance or an extra root.
    """
    expected_root = {
        ".project.lkml": "project:",
        ".model.lkml": None,          # include_model may be off by default
        ".connection.lkml": "connection:",
        ".view.lkml": "view:",
        ".explore.lkml": "explore:",
    }
    out = get_exporter("looker").load()(_hostile_pairs(), tmp_path)
    checked = 0
    for name, path in out.items():
        if not name.endswith(".lkml"):
            continue
        text = path.read_text(encoding="utf-8")
        assert _lkml_braces_balanced(text), f"{name} lost brace balance under a hostile name"

        suffix = next((s for s in expected_root if name.endswith(s)), None)
        if suffix is None:
            continue
        want = expected_root[suffix]
        roots = [
            line.strip()
            for line in text.splitlines()
            if line.strip().startswith(("view:", "explore:", "connection:", "project:"))
        ]
        if want is None:
            assert len(roots) <= 1, f"{name} declares {len(roots)} root objects"
        else:
            assert len(roots) == 1, f"{name} declares {len(roots)} root objects: {roots[:3]}"
            assert roots[0].startswith(want), f"{name} root is {roots[0][:40]!r}, expected {want!r}"
        checked += 1
    assert checked, "no .lkml produced, so nothing was actually checked"


# ---------------------------------------------------------------------------
# 4. OpenMetadata — ingest config + v1 entities
# ---------------------------------------------------------------------------


def test_openmetadata_generates_config_entities_and_csvs(tmp_path):
    out = get_exporter("openmetadata").load()(_pairs(), tmp_path)
    assert out["ingest"].exists() and out["entities"].exists()
    assert out["readme"].exists()
    assert list((out["ingest"].parent / "data").glob("*.csv"))


def test_openmetadata_entities_json_has_v1_table_entities_with_joins(tmp_path):
    out = get_exporter("openmetadata").load()(_pairs(), tmp_path)
    doc = json.loads(out["entities"].read_text(encoding="utf-8"))

    assert "entities" in doc and "tables" in doc["entities"]
    tables = doc["entities"]["tables"]
    assert tables

    fqns = set()
    n_joins = 0
    for wrapper in tables:
        entity = wrapper["entity"]
        assert {"name", "fullyQualifiedName", "tableType", "columns"} <= set(entity)
        assert entity["tableType"] == "Table"
        # v0.8.2: ``name`` is the simple table name and the FQN is the
        # fully-qualified ``service.database.schema.name``. Before this
        # the exporter put the whole FQN in both, which is not the shape
        # OpenMetadata's Table entity declares.
        assert entity["fullyQualifiedName"].endswith("." + entity["name"])
        assert entity["fullyQualifiedName"] != entity["name"]
        for col in entity["columns"]:
            assert {"name", "dataType"} <= set(col)
        for join in entity.get("joins", []):
            assert {"joinTable", "tableJoin"} <= set(join)
            # v0.8.2: ``joinTable`` is a string FQN. It used to be a
            # list, which the Table entity schema rejects.
            assert isinstance(join["joinTable"], str) and join["joinTable"]
            assert join["tableJoin"]["joinType"] in {"Inner", "Left", "Right", "Full"}
            assert "condition" in join["tableJoin"]
            n_joins += 1
        fqns.add(entity["fullyQualifiedName"])

    # Every promoted MATCH pair must reach at least one join.
    assert n_joins == len(_crosswalk().join_edges)
    assert len(fqns) == len(_crosswalk().relations) + 1


def test_openmetadata_ingest_json_uses_the_real_pipeline_shape(tmp_path):
    """The ingest doc must match the ``IngestionPipeline`` shape.

    v0.8.2: the exporter nested everything under a single ``config`` key
    with a singular ``sink``. ``openmetadata-ingestion`` reads
    top-level ``sourceConfig`` / ``sinks`` / ``workflow``, so the old
    document would have been silently ignored.
    """
    out = get_exporter("openmetadata").load()(_pairs(), tmp_path)
    cfg = json.loads(out["ingest"].read_text(encoding="utf-8"))

    assert "sourceConfig" in cfg and "sinks" in cfg and "workflow" in cfg
    for absent in ("config", "sink", "source"):
        assert absent not in cfg, f"legacy {absent!r} key still present in the ingest doc"
    assert isinstance(cfg["sinks"], list) and cfg["sinks"], "sinks must be a non-empty list"
    for sink in cfg["sinks"]:
        assert sink.get("config"), "each sink needs its own config block"
    assert cfg["sourceConfig"]["type"] == "file"
    assert cfg["workflow"]["type"] == "metadata"


def test_openmetadata_hostile_name_stays_a_json_string_value(tmp_path):
    out = get_exporter("openmetadata").load()(_hostile_pairs(), tmp_path)
    doc = json.loads(out["entities"].read_text(encoding="utf-8"))
    for wrapper in doc["entities"]["tables"]:
        entity = wrapper["entity"]
        assert ";" not in entity["name"]
        # v0.8.2: this was ``... or True``, an assertion that could never
        # fail. Now that ``name`` is the simple name it is a real check:
        # the FQN must end in exactly that name, and no FQN component may
        # carry the injected punctuation.
        assert entity["fullyQualifiedName"].split(".")[-1] == entity["name"]
        for part in entity["fullyQualifiedName"].split("."):
            assert ";" not in part and '"' not in part
    ingest = json.loads(out["ingest"].read_text(encoding="utf-8"))
    assert ingest["sourceConfig"]["type"] == "file"


# ---------------------------------------------------------------------------
# 5. Great Expectations suites
# ---------------------------------------------------------------------------


def test_great_expectations_generates_one_suite_per_relation(tmp_path):
    out = get_exporter("great_expectations").load()(_pairs(), tmp_path)
    suites = out["suites"]
    assert suites
    assert out["count"] == len(suites)
    for path in suites:
        assert path.exists() and path.suffix == ".json"


def test_great_expectations_suites_are_parseable_gexpectation_json(tmp_path):
    out = get_exporter("great_expectations").load()(_pairs(), tmp_path)
    for path in out["suites"]:
        suite = json.loads(path.read_text(encoding="utf-8"))
        assert {"expectation_suite_name", "expectations"} <= set(suite)
        assert isinstance(suite["expectations"], list) and suite["expectations"]
        for exp in suite["expectations"]:
            assert "expectation_type" in exp
            assert "kwargs" in exp

    ctype_suite = json.loads(
        (out["dir"] / "customers_es_customers_es.json").read_text(encoding="utf-8")
    )
    types = {e["expectation_type"] for e in ctype_suite["expectations"]}
    # The column profiled as nif_es must carry the unique + regex rules.
    assert "expect_column_values_to_be_unique" in types
    assert "expect_column_values_to_match_regex" in types
    assert "expect_column_values_to_not_be_null" in types
    assert "expect_table_row_count_to_be_between" in types
    regex = next(
        e for e in ctype_suite["expectations"]
        if e["expectation_type"] == "expect_column_values_to_match_regex"
    )
    assert regex["kwargs"]["column"] == "dni"


def test_great_expectations_suite_carries_a_data_asset(tmp_path):
    """GE needs a data asset to attach a suite to, not just bare columns."""
    out = get_exporter("great_expectations").load()(_pairs(), tmp_path)
    for path in out["suites"]:
        suite = json.loads(path.read_text(encoding="utf-8"))
        assert "data_asset_type" in suite


def test_great_expectations_hostile_name_does_not_break_json(tmp_path):
    out = get_exporter("great_expectations").load()(_hostile_pairs(), tmp_path)
    for path in out["suites"]:
        assert json.loads(path.read_text(encoding="utf-8")) is not None


# ---------------------------------------------------------------------------
# 6. SodaCL checks
# ---------------------------------------------------------------------------


def test_soda_generates_checks_yaml(tmp_path):
    out = get_exporter("soda").load()(_pairs(), tmp_path)
    assert out["checks"].exists()
    assert out["checks"].name == "checks.yaml"


def test_soda_checks_yaml_is_parseable_and_sodacl_shaped(tmp_path):
    out = get_exporter("soda").load()(_pairs(), tmp_path)
    raw = out["checks"].read_text(encoding="utf-8")
    doc = yaml.safe_load(raw)

    assert isinstance(doc, dict)
    blocks = [k for k in doc if k.startswith("checks for ")]
    assert blocks, "no SodaCL 'checks for <dataset>' block"
    for block in blocks:
        assert isinstance(doc[block], list) and doc[block]
        # Every check body must mention a SodaCL verb.
        verbs = ("must be", "row_count", "missing:", "invalid:", "duplicate:")
        flat = json.dumps(doc[block])
        assert any(v in flat for v in verbs), block

    # The crosswalk's own pair identity must be asserted somewhere.
    assert "pair_key" in raw
    assert "must be unique" in raw


def test_soda_hostile_name_does_not_break_yaml_or_inject_a_block(tmp_path):
    out = get_exporter("soda").load()(_hostile_pairs(), tmp_path)
    raw = out["checks"].read_text(encoding="utf-8")
    doc = yaml.safe_load(raw)
    blocks = [k for k in doc if k.startswith("checks for ")]
    # The crosswalk block is always emitted, plus one per silo. The
    # newline and quote in the hostile name must not have minted an extra
    # block nor broken the document -- yaml.safe_load is the proof.
    assert blocks == ["checks for mesh_silos_crosswalk", "checks for evil",
                      "checks for kyc_records"]
    assert not any("\n" in k for k in doc)
    # The hostile column survives only as a properly quoted scalar or key:
    # YAML doubled its apostrophe rather than letting it terminate.
    def _strings(node):
        if isinstance(node, dict):
            for k, v in node.items():
                yield from _strings(k)
                yield from _strings(v)
        elif isinstance(node, list):
            for item in node:
                yield from _strings(item)
        elif isinstance(node, str):
            yield node

    assert any("rm -rf" in s for s in _strings(doc))


# ---------------------------------------------------------------------------
# 7. Registry-level orchestration over a real crosswalk.
# ---------------------------------------------------------------------------


def test_run_exporter_all_succeeds_for_every_registered_exporter(tmp_path):
    results = run_exporter_all(_pairs(), tmp_path)
    assert len(results) == len(EXPORTERS)
    for res in results:
        assert res.ok, f"{res.name}: {type(res.error).__name__}: {res.error}"
        assert res.outputs


def test_run_exporter_reports_failure_without_raising(tmp_path):
    """One broken exporter must not take the registry down.

    ``ExporterSpec`` is a frozen dataclass, so the spec is replaced rather
    than mutated -- which is exactly how a registry entry goes bad in the
    field (a rename upstream leaves a stale ``attr``).
    """
    import dataclasses

    good = get_exporter("soda")
    broken = dataclasses.replace(good, attr="write_soda_but_renamed_upstream")
    import mesh_silos.fabric.registry as reg

    original = reg.EXPORTERS
    reg.EXPORTERS = tuple(broken if s.name == "soda" else s for s in original)
    try:
        res = reg.run_exporter("soda", _pairs(), tmp_path)
    finally:
        reg.EXPORTERS = original

    assert res.ok is False
    assert isinstance(res.error, AttributeError)


def test_unknown_exporter_name_raises_with_the_known_names():
    with pytest.raises(KeyError) as exc:
        get_exporter("quobicle")
    assert "powerbi" in str(exc.value)


# ---------------------------------------------------------------------------
# 8. Fidelity honesty — what parsing does NOT prove.
# ---------------------------------------------------------------------------


def test_report_documents_unverified_tool_fidelity(tmp_path):
    """Pin the honest boundary of this suite.

    Every test above proves the artefact is *generated and parses*. It does
    not prove Power BI Desktop, Tableau Desktop, Looker, OpenMetadata, GE
    or Soda can open it — none of those are installed in CI, and the
    air-gap forbids fetching one.

    What this suite DID find and fix, recorded here so the claim is not
    quietly widened back:

    * the ``.lkml`` files used to be emitted as plain YAML
      (``dimensions:`` / ``- name:``) whereas LookML is a brace-delimited
      dialect Looker parses itself — it was never read as YAML at all;
    * ``model.tmdl`` used to emit ``measure`` blocks at model scope,
      whereas TMDL nests measures inside their table;
    * OpenMetadata's ``joins[].joinTable`` used to be a list where the
      entity schema declares a string.

    Those are now real LookML, real containment and a real string. What
    remains unproven is whether the target applications accept them —
    that needs the applications, not a structural parser.

    Note: this test previously read from ``out/expt_fabric/``, a
    gitignored scratch directory that does not exist in a clean checkout,
    so the assertion it guarded never actually ran. It now generates the
    artefacts itself.
    """
    names = {s.name for s in EXPORTERS}
    assert names >= {"powerbi", "tableau", "looker"}

    # 1. LookML is a brace dialect, not YAML. Assert on the generated text.
    out = get_exporter("looker").load()(_pairs(), tmp_path)
    view_files = [(n, p) for n, p in out.items() if n.endswith(".view.lkml")]
    assert view_files, "the Looker exporter produced no .view.lkml at all"
    text = view_files[0][1].read_text(encoding="utf-8")
    assert "view:" in text and "{" in text and "dimension:" in text, (
        "the .lkml no longer looks like LookML"
    )
    # A bare YAML key/value dump is the bug this guards against.
    assert not text.lstrip().startswith("dimensions:"), (
        ".lkml is YAML again, not LookML"
    )
    assert _lkml_braces_balanced(text), "generated .lkml has unbalanced braces"

    # 2. TMDL measures live inside their table.
    out = get_exporter("powerbi").load()(_pairs(), tmp_path)
    model_text = out["tmdl_model"].read_text(encoding="utf-8")
    assert "measure " not in model_text, (
        "model.tmdl declares a measure at model scope again"
    )
    table_files = sorted(out["tmdl_tables"].glob("*.tmdl"))
    assert table_files, "no table .tmdl files were emitted"
    assert any("measure " in p.read_text(encoding="utf-8") for p in table_files), (
        "the measures disappeared entirely instead of moving into a table"
    )