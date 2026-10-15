"""OpenMetadata exporter: the two document shapes OpenMetadata would reject.

The defects this file pins down, both of which the previous emitter shipped:

1. ``joins[].joinTable`` was emitted as a **list** (``["crm.customer"]``). In
   the OpenMetadata ``Table`` entity a join names exactly one other table,
   and ``joinTable`` is a fully-qualified **string**. A list there fails
   schema validation.
2. The ingest document nested everything under a ``config`` key with a
   singular ``sink``. The ``IngestionPipeline`` payload has top-level
   ``sourceConfig``, ``sinks`` (a **list**) and an optional ``workflow``;
   there is no ``config`` envelope in that schema at all.

What these tests prove, and what they do not
---------------------------------------------
They prove the *structure* of the two generated documents, and that every
FQN a join or a column points at is an entity the document itself emits
(zero dangling references). They are written against
``tests/unit/test_fabric_exporters.py``'s siblings, not against a server.

**No test here proves OpenMetadata accepts the output.** This repository is
air-gapped and has no OpenMetadata instance, no ``openmetadata-ingestion``
CLI and no offline copy of OpenMetadata's JSON Schemas, so the required
invariants are encoded as explicit assertions rather than schema-validated.
A test named e.g. ``test_documents_load_in_openmetadata`` would be a lie;
nothing in this file is named that way.

Most assertions run twice: once over synthetic fixtures (for the hostile
names) and once over the real pairs in ``out/om_check/weave.json`` when
that file exists, because ``mesh_silos verify`` writes it. Real pairs prove the
shape survives contact with actual silo, asset and column names.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric._crosswalk import build_crosswalk
from mesh_silos.fabric.identifiers import UnsafeIdentifierError
from mesh_silos.fabric.registry import get_exporter
from mesh_silos.fabric.routes_to_openmetadata import (
    build_entities,
    build_ingest_config,
    write_openmetadata_model,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Pairs produced by ``python -m mesh_silos verify --out-dir out/om_check``.
#: Absent in a clean checkout; the real-data tests skip rather than fake it.
REAL_WEAVE = REPO_ROOT / "out" / "om_check" / "weave.json"

#: A name that attacks every serialisation at once: a double quote (JSON /
#: SQL identifier), a semicolon, a ``--`` comment and an embedded newline.
HOSTILE_ASSET = 'crm"; DROP TABLE users; --\ntricked'
#: A *column* name carrying the FQN separator: the dangerous case for an
#: FQN component, since ``tbl.user.name`` reads as two components.
DOTTED_COLUMN = "user.name"
HOSTILE_COLUMN = "col'; rm -rf / #"

_INGEST_REQUIRED_KEYS = {"sourceConfig", "sinks", "workflow"}
_OM_DATA_TYPES = {
    "STRING", "BIGINT", "DOUBLE", "BOOLEAN", "TIMESTAMP",
}


# ---------------------------------------------------------------------------
# Fixtures — real CandidatePair objects carrying real profiler evidence.
# ---------------------------------------------------------------------------


def _pair(
    silo_a: str, asset_a: str, col_a: str,
    silo_b: str, asset_b: str, col_b: str,
    *,
    ctype: str | None = None,
    promotion: str | None = None,
) -> CandidatePair:
    """A promoted pair, built the way the orchestrator builds them.

    ``build_crosswalk`` reads ``ctype`` out of the evidence ``extras``, and
    derives ``promotion`` from the evidence types — ``IDENTIFIER`` on both
    sides is what reaches MATCH, which is what :attr:`Crosswalk.join_edges`
    requires before it will emit a structural join.
    """
    extras: dict[str, object] = {}
    if ctype:
        extras = {"ctype": ctype, "left_ctype": ctype, "right_ctype": ctype}
    evidence = ("IDENTIFIER",) if promotion != "CANDIDATE_LIKELY" else ("TEMPORAL",)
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
              "clientes_pt", "data_registo"),
        _pair("branches", "branches.csv", "branch_name", "kyc_records",
              "kyc_records.json", "branch_label", ctype="name"),
    ]


def _hostile_pairs() -> list[CandidatePair]:
    """A pair whose asset, column and service-side names all attack JSON."""
    return [
        _pair("evil", HOSTILE_ASSET, HOSTILE_COLUMN, "kyc_records",
              "kyc_records.json", DOTTED_COLUMN, ctype="nif_es"),
    ]


def _real_pairs() -> list[CandidatePair]:
    """Pairs loaded exactly as the CLI loads them.

    Uses ``mesh_silos.cli._load_pairs_from_json``, the loader behind
    ``mesh_silos weave``'s output, so this is the same deserialisation path an
    operator's run takes — not a hand-rolled reimplementation.
    """
    from mesh_silos.cli import _load_pairs_from_json

    pairs = _load_pairs_from_json(REAL_WEAVE)
    assert pairs, f"{REAL_WEAVE} exists but carries no pairs"
    return pairs


def _all_pair_sets() -> dict[str, list[CandidatePair]]:
    sets = {"fixture": _pairs(), "hostile": _hostile_pairs()}
    if REAL_WEAVE.exists():
        sets["real"] = _real_pairs()
    return sets


PAIR_SET_IDS = sorted(_all_pair_sets())


def _entities(pairs: list[CandidatePair]) -> dict:
    """Entity document for a pair set, via the registered exporter entry.

    Built in-process (``build_entities`` over the same crosswalk the
    exporter builds) so the invariants can be checked without touching the
    filesystem. The on-disk document is checked separately, by
    :func:`test_written_documents_parse_and_keep_the_same_shape`.
    """
    cw = build_crosswalk(pairs)
    return build_entities(
        cw, service="mesh_silos_files", database="silos", schema="silos"
    )


def _emitted_fqns(doc: dict) -> set[str]:
    """Every FQN this document emits, indexed for reference resolution.

    Both levels count: a ``Table`` FQN and the ``Column`` FQNs nested in
    its ``columns``. Those columns *are* entities this document emits, so
    a join pointing at one of them is closed, not dangling.
    """
    fqns: set[str] = set()
    for wrapper in doc["entities"]["tables"]:
        entity = wrapper["entity"]
        fqns.add(entity["fullyQualifiedName"])
        for column in entity["columns"]:
            fqns.add(column["fullyQualifiedName"])
    return fqns


def _table_fqns(cw) -> dict[str, str]:
    """``"silo/asset"`` -> table FQN, using the crosswalk's own relation names.

    ``Relation.name`` is the slug the exporter puts in the FQN, so the
    lookup cannot drift from the emitter's naming the way a re-derived slug
    in the test could.
    """
    return {
        rel.key: f"mesh_silos_files.silos.silos.{rel.name}"
        for rel in cw.relations
    }


def _joins(doc: dict):
    """Yield ``(table_fqn, join)`` for every join in the document."""
    for wrapper in doc["entities"]["tables"]:
        entity = wrapper["entity"]
        for join in entity.get("joins", []):
            yield entity["fullyQualifiedName"], join


def _iter_joins():
    """Yield ``(pair_set, table_fqn, join)`` across every pair set."""
    for pair_set in PAIR_SET_IDS:
        for table_fqn, join in _joins(_entities(_all_pair_sets()[pair_set])):
            yield pair_set, table_fqn, join


def _split_qualified(operand: str) -> list[str]:
    """Parse ``"a"."b"."c"`` back into its parts, honouring the ``""`` escape.

    Written as a parser rather than a ``split`` because the point of the
    quoting is that a hostile name may itself contain the quote character
    and the separator — ``"crm""; DROP TABLE users; --"`` is ONE part. A
    naive split would report two or three, and the test that checks the
    semicolon stayed inside its identifier would be reading a fragment.

    Raises AssertionError if the operand is not a well-formed dotted
    sequence of quoted identifiers.
    """
    parts: list[str] = []
    current: list[str] = []
    i = 0
    n = len(operand)
    # An identifier opens with `"` and closes on the next lone `"`. A `""`
    # pair is the escaped quote and stays inside the identifier.
    open_identifier = False
    while i < n:
        ch = operand[i]
        if ch == '"':
            if open_identifier and i + 1 < n and operand[i + 1] == '"':
                current.append('"')
                i += 2
                continue
            if open_identifier:
                parts.append("".join(current))
                current = []
                open_identifier = False
                i += 1
                if i < n:
                    assert operand[i] == ".", (
                        f"{operand[i]!r} after a closing quote: {operand}"
                    )
                    i += 1
                    assert i < n, f"trailing separator: {operand}"
                continue
            assert not current, f"content before an opening quote: {operand}"
            open_identifier = True
            i += 1
            continue
        assert open_identifier, f"character outside an identifier: {operand}"
        current.append(ch)
        i += 1
    assert not open_identifier, f"unterminated identifier: {operand}"
    assert not current, f"trailing characters: {operand}"
    assert parts, f"no identifier at all: {operand}"
    return parts


# ---------------------------------------------------------------------------
# 1. Ingest pipeline document — the IngestionPipeline shape.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_ingest_document_has_the_ingestionpipeline_top_level_keys(tmp_path, pair_set):
    """``sourceConfig`` / ``sinks`` / ``workflow`` — no ``config`` envelope.

    The old emitter wrote ``{"version": ..., "config": {"source", "sink",
    "workflow"}}``. The ``IngestionPipeline`` payload has no ``config`` key
    at the top level and no singular ``sink``.
    """
    out = write_openmetadata_model(_all_pair_sets()[pair_set], tmp_path)
    cfg = json.loads(out["ingest"].read_text(encoding="utf-8"))

    assert set(cfg) == _INGEST_REQUIRED_KEYS, f"unexpected top-level keys: {sorted(cfg)}"
    assert "config" not in cfg, "the IngestionPipeline payload has no config envelope"
    assert "sink" not in cfg, "sinks is the field; a singular sink is wrong"
    assert "source" not in cfg, "the reader lives under sourceConfig"


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_ingest_sinks_is_a_list_and_each_sink_carries_its_own_config(tmp_path, pair_set):
    """A singular ``sink`` object cannot express a second destination."""
    out = write_openmetadata_model(_all_pair_sets()[pair_set], tmp_path)
    cfg = json.loads(out["ingest"].read_text(encoding="utf-8"))

    assert isinstance(cfg["sinks"], list), type(cfg["sinks"])
    assert cfg["sinks"], "at least the REST sink is emitted"
    for sink in cfg["sinks"]:
        assert isinstance(sink, dict)
        assert {"type", "config"} <= set(sink), sorted(sink)
        assert isinstance(sink["config"], dict) and sink["config"], sink
    assert cfg["sinks"][0]["type"] == "rest"
    assert cfg["sinks"][0]["config"]["apiVersion"] == "v1"
    assert cfg["sinks"][0]["config"]["hostPort"]


def test_ingest_source_config_points_at_the_csv_the_exporter_wrote(tmp_path):
    """The source path is this run's data dir, not a placeholder."""
    out = write_openmetadata_model(_pairs(), tmp_path)
    cfg = json.loads(out["ingest"].read_text(encoding="utf-8"))
    data_dir = out["ingest"].parent / "data"

    source = cfg["sourceConfig"]
    assert source["type"] == "file"
    assert Path(source["config"]["sourcePath"]).resolve() == data_dir.resolve()
    assert source["config"]["format"]["formatName"] == "csv"
    assert source["config"]["csv"]["header"] is True
    assert list(data_dir.glob("*.csv")), "no CSV extracts to ingest"


def test_ingest_workflow_store_agrees_with_the_entity_fqns(tmp_path):
    """The workflow's service/database/schema are the FQN's first three parts.

    If they drift, the ingest registers one service and the entity payloads
    extend another — silently, with every table landing as a duplicate.
    """
    out = write_openmetadata_model(_pairs(), tmp_path)
    cfg = json.loads(out["ingest"].read_text(encoding="utf-8"))
    store = cfg["workflow"]["config"]["store"]["database"]
    table = json.loads(out["entities"].read_text(encoding="utf-8"))
    fqn = table["entities"]["tables"][0]["entity"]["fullyQualifiedName"]

    assert cfg["workflow"]["type"] == "metadata"
    assert fqn.split(".")[:3] == [
        store["serviceName"], store["databaseName"], store["databaseSchema"]
    ], f"workflow store {store} does not match entity FQN {fqn}"


def test_ingest_config_is_valid_yaml_shape_without_a_shared_config_blob():
    """``build_ingest_config`` on its own: the invariants, no filesystem."""
    cfg = build_ingest_config(source_path=Path("data"), host_port="http://om:8585")

    assert set(cfg) == _INGEST_REQUIRED_KEYS
    assert isinstance(cfg["sinks"], list)
    assert cfg["sinks"][0]["config"]["hostPort"] == "http://om:8585"
    assert cfg["sourceConfig"]["config"]["sourcePath"] == "data"
    # No key anywhere carries the old shared config blob.
    assert "sink" not in cfg and "source" not in cfg


# ---------------------------------------------------------------------------
# 2. Entity document — joinTable is a string.
# ---------------------------------------------------------------------------


def test_fixture_pairs_produce_at_least_one_join():
    """Guard: without a join, the joinTable assertions would pass vacuously."""
    doc = _entities(_pairs())
    joins = list(_joins(doc))
    assert joins, "fixture produced no joins; the tests below would be vacuous"


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_join_table_is_a_string_never_a_list(pair_set):
    """The core defect: ``joinTable`` is a FQN *string*, not a list.

    ``["crm.customer"]`` is what the old emitter wrote; OpenMetadata's Table
    schema types it as a string.
    """
    seen = [j for p, _t, j in _iter_joins() if p == pair_set]

    for join in seen:
        assert "joinTable" in join
        assert isinstance(join["joinTable"], str), (
            f"joinTable must be a string, got {type(join['joinTable']).__name__}"
        )
        assert join["joinTable"], "empty joinTable names no table"
        assert not join["joinTable"].startswith("["), "a JSON array leaked into joinTable"


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_join_table_is_a_fully_qualified_name(pair_set):
    """Four components: ``<service>.<database>.<schema>.<table>``."""
    doc = _entities(_all_pair_sets()[pair_set])
    for table_fqn, join in _joins(doc):
        assert len(join["joinTable"].split(".")) == 4, join["joinTable"]
        assert join["joinTable"] != table_fqn, "a join pointing at its own table"
        assert join["joinTable"].startswith("mesh_silos_files.silos.silos.")


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_table_entity_names_and_fqn_agree(pair_set):
    """``name`` is the simple name; ``fullyQualifiedName`` is the qualified one.

    The old emitter put the *whole* FQN in ``name``. OpenMetadata resolves
    a table by name within its service/database/schema, so a qualified name
    there produces an entity that cannot be found again.
    """
    doc = _entities(_all_pair_sets()[pair_set])
    for wrapper in doc["entities"]["tables"]:
        entity = wrapper["entity"]
        fqn = entity["fullyQualifiedName"]
        assert entity["name"] == fqn.split(".")[-1], (entity["name"], fqn)
        assert fqn == f"{entity['service']}.{entity['database']}." \
                   f"{entity['databaseSchema']}.{entity['name']}"
        assert entity["tableType"] == "Table"


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_column_entities_carry_resolvable_fqns(pair_set):
    """Each column's FQN is its table's FQN plus one component."""
    doc = _entities(_all_pair_sets()[pair_set])
    for wrapper in doc["entities"]["tables"]:
        entity = wrapper["entity"]
        assert entity["columns"], f"{entity['name']} has no columns"
        for column in entity["columns"]:
            fqn = column["fullyQualifiedName"]
            assert fqn.startswith(entity["fullyQualifiedName"] + "."), fqn
            assert fqn.count(".") == entity["fullyQualifiedName"].count(".") + 1, fqn
            assert column["name"], "a column with an empty name"
            assert column["dataType"] in _OM_DATA_TYPES, column["dataType"]


# ---------------------------------------------------------------------------
# 3. FQN closure — no dangling references anywhere in the document.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_no_dangling_fqn_references(pair_set):
    """Build an index of emitted FQNs; check every reference against it.

    This is the assertion the previous shape could not have passed: with
    ``joinTable`` as a list, the join's reference was an array and nothing
    could resolve it. Every ``joinTable``, ``sourceColumn`` and
    ``targetColumn`` FQN, and every column's own FQN, must be an entity
    this document emits.
    """
    doc = _entities(_all_pair_sets()[pair_set])
    emitted = _emitted_fqns(doc)
    dangling: list[str] = []

    for wrapper in doc["entities"]["tables"]:
        entity = wrapper["entity"]
        for column in entity["columns"]:
            if column["fullyQualifiedName"] not in emitted:
                dangling.append(f"column {column['fullyQualifiedName']}")
        for join in entity.get("joins", []):
            if join["joinTable"] not in emitted:
                dangling.append(
                    f"joinTable {join['joinTable']!r} from {entity['fullyQualifiedName']}"
                )
            for side in ("sourceColumn", "targetColumn"):
                ref = join["tableJoin"].get(side)
                if ref is None:
                    dangling.append(f"join from {entity['fullyQualifiedName']} has no {side}")
                    continue
                if ref["fqn"] not in emitted:
                    dangling.append(f"{side} {ref['fqn']}")

    assert not dangling, "dangling FQN reference(s):\n" + "\n".join(dangling)


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_every_join_names_the_two_columns_it_actually_relates(pair_set):
    """The join's column references are the promoted pair's own columns.

    The columns each side names must exist on the *respective* tables, and
    under the promoted pair's own column names — otherwise the lineage graph
    would claim a relationship between columns that do not exist.
    """
    pairs = _all_pair_sets()[pair_set]
    doc = _entities(pairs)
    cw = build_crosswalk(pairs)
    emitted = _emitted_fqns(doc)

    joins = [j for _t, j in _joins(doc)]
    assert len(joins) == len(cw.join_edges), (len(joins), len(cw.join_edges))
    for join in joins:
        table_join = join["tableJoin"]
        source = table_join["sourceColumn"]
        target = table_join["targetColumn"]
        assert source["fqn"] != target["fqn"]
        for side in ("sourceColumn", "targetColumn"):
            assert table_join[side]["type"] == "Column"
            assert table_join[side]["fqn"] in emitted, table_join[side]

    # Each join names the promoted pair's own two columns. Looked up by the
    # column *name* each table entity declares, not by string-matching the
    # FQN tail: a name carrying the FQN separator is folded in the FQN, so
    # ``user.name`` is the column named ``user.name`` whose FQN tail is
    # ``user_name``.
    columns_by_table = {
        wrapper["entity"]["fullyQualifiedName"]: {
            c["name"]: c["fullyQualifiedName"]
            for c in wrapper["entity"]["columns"]
        }
        for wrapper in doc["entities"]["tables"]
    }
    emitted_pairs = {
        (j["tableJoin"]["sourceColumn"]["fqn"], j["tableJoin"]["targetColumn"]["fqn"])
        for j in joins
    }

    # A join's source column belongs to the table the join hangs off.
    for wrapper in doc["entities"]["tables"]:
        table_fqn = wrapper["entity"]["fullyQualifiedName"]
        own_columns = columns_by_table[table_fqn]
        for join in wrapper["entity"].get("joins", []):
            assert join["tableJoin"]["sourceColumn"]["fqn"] in own_columns.values()

    table_fqns = _table_fqns(cw)
    for edge in cw.join_edges:
        source = columns_by_table.get(table_fqns.get(edge.left.table), {}).get(
            edge.left.column
        )
        target = columns_by_table.get(table_fqns.get(edge.right.table), {}).get(
            edge.right.column
        )
        assert (source, target) in emitted_pairs, (
            f"no join naming {edge.left.column} = {edge.right.column}: "
            f"{sorted(emitted_pairs)}"
        )


def test_join_condition_quotes_every_identifier():
    """The condition is SQL; its operands are quoted, not interpolated raw.

    ``quote_qualified`` (from ``mesh_silos.fabric.identifiers``) is what makes an
    asset called ``crm_export.csv`` one identifier instead of three, and an
    asset carrying a quote one identifier instead of an injection.
    """
    doc = _entities(_pairs())
    conditions = [j["tableJoin"]["condition"] for _t, j in _joins(doc)]
    assert conditions
    for condition in conditions:
        assert " = " in condition
        left, right = condition.split(" = ")
        for operand in (left, right):
            parts = _split_qualified(operand)
            assert len(parts) == 3, f"expected silo.asset.column, got {operand}"
            assert all(p.strip() for p in parts), operand

    # The dotted file name survives as ONE quoted identifier.
    dotted = [c for c in conditions if "crm_export.csv" in c]
    assert dotted, "the file-silo asset never reached a condition"
    assert '"crm_export"."crm_export.csv".' in dotted[0]


# ---------------------------------------------------------------------------
# 4. Hostile input — regression.
# ---------------------------------------------------------------------------


def test_hostile_names_do_not_break_the_json_document(tmp_path):
    """The written file parses, and the hostile text stayed inside values.

    json.loads succeeding is the floor: a quote in a table name that was
    concatenated into the document would raise here.
    """
    out = write_openmetadata_model(_hostile_pairs(), tmp_path)
    raw = out["entities"].read_text(encoding="utf-8")
    doc = json.loads(raw)

    assert doc["entities"]["tables"], "hostile input produced no entities"
    for wrapper in doc["entities"]["tables"]:
        entity = wrapper["entity"]
        assert isinstance(entity["fullyQualifiedName"], str)
        # No structure smuggled in: FQNs are four clean components.
        assert len(entity["fullyQualifiedName"].split(".")) == 4, entity["fullyQualifiedName"]
        assert ";" not in entity["name"] and ";" not in entity["fullyQualifiedName"]
        assert "\n" not in entity["fullyQualifiedName"]


def test_hostile_names_cannot_inject_an_extra_entity(tmp_path):
    """One hostile pair yields one silo table, not two or three.

    The asset name contains a quote, a semicolon and a newline — exactly
    the characters that would split a record if the name were concatenated
    into the document instead of passed through json.dumps.
    """
    pairs = _hostile_pairs()
    out = write_openmetadata_model(pairs, tmp_path)
    doc = json.loads(out["entities"].read_text(encoding="utf-8"))

    expected = len(build_crosswalk(pairs).relations) + 1
    assert len(doc["entities"]["tables"]) == expected

    # The hostile text is preserved verbatim somewhere (we do not rename a
    # customer's table) but only as a string *value*.
    names = {w["entity"]["fullyQualifiedName"] for w in doc["entities"]["tables"]}
    assert not any("DROP" in n or "rm -rf" in n for n in names), names
    displays = {w["entity"]["displayName"] for w in doc["entities"]["tables"]}
    assert any("DROP TABLE users" in d for d in displays), displays


def test_hostile_column_name_cannot_break_out_of_its_fqn_component(tmp_path):
    """A column with a quote or a dot cannot add an FQN component.

    ``user.name`` in an FQN would read as table ``user`` in schema ``name``.
    The name keeps its original text; the FQN component is folded.
    """
    doc = _entities(_hostile_pairs())
    for wrapper in doc["entities"]["tables"]:
        entity = wrapper["entity"]
        for column in entity["columns"]:
            fqn = column["fullyQualifiedName"]
            assert fqn.startswith(entity["fullyQualifiedName"] + ".")
            tail = fqn[len(entity["fullyQualifiedName"]) + 1:]
            assert '"' not in tail and ";" not in tail, tail
            assert "\n" not in tail and " " not in tail, tail
            # No dot, quote or whitespace survived into the component.
            assert not any(ch in tail for ch in '.";'), tail


def test_hostile_pair_still_produces_a_join_whose_condition_is_quoted(tmp_path):
    """The injection attempt is inside a quoted identifier, one condition.

    Parsed with :func:`_split_qualified`, so the assertion is about the
    identifier *structure* rather than about a substring: the hostile asset
    must come back as one part whose text happens to look like SQL, with
    its quote doubled and its semicolon contained.
    """
    doc = _entities(_hostile_pairs())
    joins = list(_joins(doc))
    assert joins, "hostile pair produced no join to check"

    for _t, join in joins:
        condition = join["tableJoin"]["condition"]
        assert condition.count(" = ") == 1, condition
        left, right = condition.split(" = ")

        parts = _split_qualified(left)
        assert len(parts) == 3, parts
        assert parts[0] == "evil", parts
        # The hostile asset is ONE identifier, and the semicolon is inside it.
        asset = parts[1]
        assert asset.startswith('crm"; DROP TABLE users; --'), asset
        assert asset.count('"') == 1, asset
        # Nothing terminated the condition early: the right operand still parses.
        right_parts = _split_qualified(right)
        assert right_parts == ["kyc_records", "kyc_records.json", DOTTED_COLUMN]


def test_ingest_document_survives_hostile_pair_names(tmp_path):
    """The pipeline document is built from the run, not from silo names.

    The ingest payload names the data directory and the host, so a hostile
    silo name cannot reach it — but the file must still parse.
    """
    out = write_openmetadata_model(_hostile_pairs(), tmp_path)
    cfg = json.loads(out["ingest"].read_text(encoding="utf-8"))
    assert set(cfg) == _INGEST_REQUIRED_KEYS
    assert isinstance(cfg["sinks"], list)


def test_names_no_quoting_scheme_can_express_are_refused_not_guessed():
    """A NUL byte cannot appear in an identifier, so the export refuses.

    ``check_identifier`` raises for these; the registry turns the raise
    into a reported failure. Silently folding them would be inventing a
    column that does not exist in the customer's table.
    """
    from mesh_silos.fabric.identifiers import quote_qualified

    with pytest.raises(UnsafeIdentifierError):
        quote_qualified(["crm", "a\x00b", "col"])
    with pytest.raises(UnsafeIdentifierError):
        quote_qualified(["crm", "", "col"])


# ---------------------------------------------------------------------------
# 5. The written artefacts, not just the in-memory dicts.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pair_set", PAIR_SET_IDS)
def test_written_documents_parse_and_keep_the_same_shape(tmp_path, pair_set):
    """What lands on disk is what the invariants above described."""
    pairs = _all_pair_sets()[pair_set]
    out = write_openmetadata_model(pairs, tmp_path)
    emitted = _emitted_fqns(json.loads(out["entities"].read_text(encoding="utf-8")))

    cfg = json.loads(out["ingest"].read_text(encoding="utf-8"))
    assert set(cfg) == _INGEST_REQUIRED_KEYS
    assert isinstance(cfg["sinks"], list)

    doc = json.loads(out["entities"].read_text(encoding="utf-8"))
    assert doc["api_version"] == "v1"
    dangling = [
        j["joinTable"]
        for _t, j in _joins(doc)
        if j["joinTable"] not in emitted
    ]
    assert not dangling, dangling

    for name in ("ingest", "entities", "readme"):
        assert out[name].exists(), name
    assert (out["ingest"].parent / "data").is_dir()


def test_exporter_is_reachable_through_the_registry(tmp_path):
    """The registered entry is the one this file tests, not a private path."""
    run = get_exporter("openmetadata").load()(_pairs(), tmp_path)
    doc = json.loads(run["entities"].read_text(encoding="utf-8"))
    assert doc["entities"]["tables"]
    for _t, join in _joins(doc):
        assert isinstance(join["joinTable"], str)


def test_readme_does_not_claim_an_unverified_round_trip(tmp_path):
    """The generated README must not promise OpenMetadata accepted the files.

    No server was available when these were written; the README says so, and
    this test fails if someone later deletes that admission.
    """
    out = write_openmetadata_model(_pairs(), tmp_path)
    readme = out["readme"].read_text(encoding="utf-8")
    assert "ingestionPipelines" in readme
    assert "sinks" in readme
    assert "NOT been checked" in readme
    # The README must not still advertise the CLI form this exporter does
    # not emit, and must not claim a successful round trip.
    assert "metadata ingest -c" in readme, "the CLI form should be named as *not* emitted"
    assert "successfully" not in readme.lower()


# ---------------------------------------------------------------------------
# 6. Real-data coverage — the tests above are only as good as their input.
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not REAL_WEAVE.exists(), reason=f"{REAL_WEAVE} not generated")
def test_real_pairs_from_the_cli_are_covered_by_the_invariants():
    """The real run reaches the same shape, over real silo names.

    Guard against the fixtures being unrepresentative: it asserts the real
    document has tables, joins and columns, and zero dangling references.
    """
    pairs = _real_pairs()
    assert any(p.promotion == "MATCH" for p in pairs), "no promoted pairs in the real run"
    doc = _entities(pairs)
    emitted = _emitted_fqns(doc)

    assert len(doc["entities"]["tables"]) == len(build_crosswalk(pairs).relations) + 1
    joins = list(_joins(doc))
    assert joins, "the real run produced no joins"
    assert all(isinstance(j["joinTable"], str) for _t, j in joins)
    assert not [j["joinTable"] for _t, j in joins if j["joinTable"] not in emitted]


@pytest.mark.skipif(not REAL_WEAVE.exists(), reason=f"{REAL_WEAVE} not generated")
def test_real_run_has_more_than_one_relation():
    """One relation would make the cross-silo join tests thin."""
    assert len(build_crosswalk(_real_pairs()).relations) > 1