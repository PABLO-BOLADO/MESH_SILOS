"""The Looker exporter emits real LookML, and the structure is proved here.

What was wrong
--------------
``mesh_silos.fabric.routes_to_looker`` used to write every ``.lkml`` with
``yaml.safe_dump`` and its own docstring claimed that "Looker reads
LookML after a YAML pre-pass, so a file ``safe_load`` accepts is a file
Looker can tokenise". That is false: LookML is a brace-delimited DSL and
a ``.lkml`` file is never read as YAML. The old output::

    dimensions:
      - name: mesh_silos_customer_id

cannot be loaded by Looker at all, so the project was claiming a working
export it did not have.

What these tests actually check
-------------------------------
There is no Looker instance and no network in silos' air-gapped test
environment, so **nothing here has been opened by Looker** and no test
in this file claims otherwise. What is checked is the *structure* of the
generated text, with a tokeniser written for this file
(:func:`tokenise`) rather than borrowed from YAML:

- braces balance — every ``{`` is closed, and every one of them belongs
  to a block the exporter meant to emit;
- every block's last parameter statement ends with ``;;``;
- every ``view:`` declares ``sql_table_name``;
- every ``dimension:`` declares a ``type`` and a ``sql``;
- every ``join_*`` clause names a view and declares ``sql_on`` and a
  ``relationship``;
- every parameter *name* and every ``${...}`` field reference matches
  ``[a-z0-9_]`` — the shapes :func:`mesh_silos.fabric._crosswalk.slug`
  produces, so no customer string can reach either position.

Those are necessary conditions for Looker's lexer to accept a file.
They are not evidence that Looker accepts it; :func:`test_manifest_says_
plainly_that_no_looker_ever_loaded_this` pins that boundary in the
artefact itself.

The structural assertions run against a **real** crosswalk: the
synthetic bank built and woven by ``mesh_silos.fixtures.synthetic_bank``,
through the same loader and registry entry the CLI uses.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml

from mesh_silos.connectors import open_silo
from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric._crosswalk import RELATION_COLUMNS, Relation, build_crosswalk
from mesh_silos.fabric.registry import run_exporter
from mesh_silos.fabric.routes_to_looker import CROSSWALK_VIEW, view_name_for
from mesh_silos.fixtures.synthetic_bank.build_fixture import build as build_bank
from mesh_silos.matching import weave

#: Every name the hostile fixture tries to smuggle past the emitter. The
#: first three are the ones that matter for LookML specifically: ``{``
#: and ``}`` open and close blocks, ``;;`` terminates a statement, and a
#: quoted ``"`` ends a string literal. ``${`` additionally opens a
#: LookML parameter reference.
HOSTILE_COLUMN = 'col"; rm -rf / # { dimension: sneaky { sql: ${table} }'
HOSTILE_ASSET = 'crm"; DROP TABLE users; -- { view: sneaky {'
HOSTILE_SILO = "silo}; exploration: sneaky { sql: \";; }"


# ---------------------------------------------------------------------------
# A small LookML tokeniser and block parser.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    kind: str  # open | close | string | ref | text | comment | nl
    start: int
    end: int
    text: str


def tokenise(source: str) -> list[Token]:
    """Split LookML into the token kinds the grammar distinguishes.

    Order matters and is the whole point: a ``"`` is consumed as a
    string *including* its escapes before any brace inside it is looked
    at, and ``${...}`` is consumed as one reference. A ``{`` that only
    becomes visible here is a real block delimiter.
    """
    tokens: list[Token] = []
    index, size = 0, len(source)
    while index < size:
        char = source[index]
        if char == "#" and (index == 0 or source[index - 1] == "\n"):
            stop = source.find("\n", index)
            stop = size if stop < 0 else stop
            tokens.append(Token("comment", index, stop, source[index:stop]))
            index = stop
        elif char == '"':
            stop = index + 1
            while stop < size:
                if source[stop] == "\\":
                    stop += 2
                    continue
                if source[stop] == '"':
                    stop += 1
                    break
                stop += 1
            tokens.append(Token("string", index, stop, source[index:stop]))
            index = stop
        elif source.startswith("${", index):
            stop = source.find("}", index)
            stop = size if stop < 0 else stop + 1
            tokens.append(Token("ref", index, stop, source[index:stop]))
            index = stop
        elif char == "{":
            tokens.append(Token("open", index, index + 1, char))
            index += 1
        elif char == "}":
            tokens.append(Token("close", index, index + 1, char))
            index += 1
        elif char == "\n":
            tokens.append(Token("nl", index, index + 1, char))
            index += 1
        else:
            stop = index
            while stop < size and source[stop] not in '"{}#\n':
                if source.startswith("${", stop):
                    break
                stop += 1
            stop = max(stop, index + 1)
            tokens.append(Token("text", index, stop, source[index:stop]))
            index = stop
    return tokens


@dataclass
class Block:
    header: str  # everything on the line before the opening brace
    params: list[str] = field(default_factory=list)
    children: list["Block"] = field(default_factory=list)

    @property
    def kind(self) -> str:
        return self.header.split(":", 1)[0].strip()

    @property
    def name(self) -> str:
        _, _, rest = self.header.partition(":")
        return rest.strip()


def parse_blocks(source: str) -> list[Block]:
    """Parse LookML into a block tree. Raises if the braces do not balance."""
    roots: list[Block] = []
    stack: list[Block] = []
    line: list[str] = []

    for token in tokenise(source):
        if token.kind in ("text", "string", "ref"):
            line.append(token.text)
        elif token.kind == "nl":
            if line and stack:
                statement = "".join(line).strip()
                if statement and ":" in statement:
                    stack[-1].params.append(statement)
            line = []
        elif token.kind == "open":
            block = Block(header="".join(line).strip())
            line = []
            if stack:
                stack[-1].children.append(block)
            else:
                roots.append(block)
            stack.append(block)
        elif token.kind == "close":
            if not stack:
                raise AssertionError(f"unbalanced '}}' at offset {token.start}")
            stack.pop()
            line = []
        elif token.kind == "comment":
            continue

    if stack:
        raise AssertionError(f"unclosed block {stack[-1].header!r}")
    if line:
        trailing = "".join(line).strip()
        if trailing and stack:
            stack[-1].params.append(trailing)
    return roots


def walk(blocks: list[Block]) -> list[Block]:
    """Every block in the tree, parents before children."""
    out: list[Block] = []
    for block in blocks:
        out.append(block)
        out.extend(walk(block.children))
    return out


#: A LookML identifier as ``_crosswalk.slug`` produces it.
_SAFE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
#: ``${field}`` inside a view, or ``${view.field}`` across one — both
#: halves slug-shaped, which is what makes them emitter-generated.
_SAFE_REF = re.compile(r"^\$\{[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)?\}$")

_TOP_LEVEL = {"project", "model", "connection", "view", "explore"}


def assert_valid_lookml(name: str, source: str) -> None:
    """Assert the generated text is structurally well-formed LookML.

    Raises AssertionError on the first violation; returns the block tree
    so callers can make assertions about its contents.
    """
    roots = parse_blocks(source)
    assert len(roots) == 1, f"{name}: expected exactly one top-level object, got {len(roots)}"
    root = roots[0]
    assert root.kind in _TOP_LEVEL, f"{name}: unknown top-level object {root.kind!r}"

    for block in walk(roots):
        where = f"{name}: {block.header!r}"

        # A parameter name is an identifier, never customer data.
        for statement in block.params:
            head = statement.split(":", 1)[0].strip()
            assert _SAFE_NAME.match(head), f"{where}: unsafe parameter name {head!r}"

        # LookML wants the last statement of a block terminated.
        if block.params:
            last = block.params[-1].rstrip()
            assert last.endswith(";;"), f"{where}: last statement not terminated: {last!r}"

        if block.kind == "view":
            assert any(
                p.startswith("sql_table_name:") for p in block.params
            ), f"{where}: view declares no sql_table_name"
            assert block.children, f"{where}: view has no dimension or measure block"
        elif block.kind == "dimension":
            assert any(p.startswith("type:") for p in block.params), (
                f"{where}: dimension declares no type"
            )
            assert any(p.startswith("sql:") for p in block.params), (
                f"{where}: dimension declares no sql"
            )
        elif block.kind == "measure":
            assert any(p.startswith("type:") for p in block.params), (
                f"{where}: measure declares no type"
            )
        elif block.kind.startswith("join_"):
            assert block.name, f"{where}: join names no view"
            assert any(p.startswith("sql_on:") for p in block.params), (
                f"{where}: join declares no sql_on"
            )
            assert any(p.startswith("relationship:") for p in block.params), (
                f"{where}: join declares no relationship"
            )

    # Every brace in the file belongs to a block the exporter emitted:
    # a value that escaped its quotes would show up here as an extra
    # brace and fail the balance check in parse_blocks.
    braces = [t for t in tokenise(source) if t.kind in ("open", "close")]
    assert len(braces) == 2 * len(walk(roots)), (
        f"{name}: {len(braces)} brace(s) for {len(walk(roots))} block(s) — "
        "a brace escaped a quoted value"
    )

    # Field references only ever name a slug.
    for token in tokenise(source):
        if token.kind == "ref":
            assert _SAFE_REF.match(token.text), (
                f"{name}: unsafe field reference {token.text!r}"
            )
    return roots


def skeleton(source: str) -> list[str]:
    """The block tree's shape, with every name and value discarded."""
    out: list[str] = []

    def visit(blocks: list[Block], depth: int) -> None:
        for block in blocks:
            out.append(f"{'  ' * depth}{block.kind}")
            for statement in block.params:
                out.append(f"{'  ' * depth}{statement.split(':', 1)[0].strip()}")
            visit(block.children, depth + 1)

    visit(parse_blocks(source), 0)
    return out


# ---------------------------------------------------------------------------
# Fixtures.
# ---------------------------------------------------------------------------


def _pair(
    silo_a: str,
    asset_a: str,
    col_a: str,
    silo_b: str,
    asset_b: str,
    col_b: str,
    *,
    ctype: str | None = None,
    evidence: tuple[str, ...] = ("IDENTIFIER",),
) -> CandidatePair:
    """A pair whose evidence carries a content-detected ``ctype``.

    ``build_crosswalk`` reads ``ctype`` out of the evidence ``extras``,
    so without it every column profiles as untyped.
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


def _benign_pairs() -> list[CandidatePair]:
    """Two promoted pairs across two silos — the shape of the real weave."""
    return [
        _pair("customers_es", "customers_es", "dni", "crm_export", "crm_export.csv",
              "contact_nif", ctype="nif_es"),
        _pair("branches", "branches.csv", "branch_name", "kyc_records",
              "kyc_records.json", "branch_label", ctype="name"),
    ]


def _hostile_pairs() -> list[CandidatePair]:
    """The benign pairs with every silo, asset and column name hostile.

    Same relations, same column counts, same promotions — only the names
    change. That is what lets
    :func:`test_hostile_names_do_not_change_the_shape_of_the_output`
    compare the two block trees position for position.
    """
    return [
        _pair(HOSTILE_SILO, HOSTILE_ASSET, HOSTILE_COLUMN,
              "crm_export", "crm_export.csv", "contact_nif", ctype="nif_es"),
        _pair("branches", "branches.csv", "branch_name",
              "kyc_records", "kyc_records.json", HOSTILE_COLUMN, ctype="name"),
    ]


def _export(pairs: list[CandidatePair], out_dir: Path) -> dict[str, Path]:
    result = run_exporter("looker", pairs, out_dir)
    assert result.ok, f"Looker exporter failed: {result.error!r}"
    return result.outputs


def _skeletons(root: Path) -> list[list[str]]:
    """The block shape of every .lkml under ``root/looker``, order-free."""
    shapes = [
        skeleton(path.read_text(encoding="utf-8"))
        for path in (root / "looker").rglob("*.lkml")
    ]
    return sorted(shapes, key=repr)


@pytest.fixture(scope="module")
def real_export(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """LookML built from a genuine weave of the synthetic bank.

    This mirrors ``mesh_silos verify`` step for step — build the bank, open
    the same six silos, ``weave`` with the LLM workers off (silos is
    air-gapped), take the promoted subset, hand it to the registry entry
    the CLI resolves. No synthetic ``CandidatePair`` is involved.
    """
    out_dir = tmp_path_factory.mktemp("looker_real")
    fx_dir = out_dir / "fixtures"
    build_bank(fx_dir)
    silos = [
        ("customers_es", str(fx_dir / "customers_es.sqlite")),
        ("customers_pt", str(fx_dir / "customers_pt.sqlite")),
        ("crm_export", str(fx_dir / "crm_export.csv")),
        ("kyc_records", str(fx_dir / "kyc_records.json")),
        ("accounts", str(fx_dir / "accounts.parquet")),
        ("branches", str(fx_dir / "branches.csv")),
    ]
    connectors = [open_silo(uri, name=name) for name, uri in silos]
    try:
        graph = weave(connectors, with_llm=False)
    finally:
        for connector in connectors:
            connector.close()

    promoted = [
        p for p in graph.all_pairs() if p.promotion in ("MATCH", "CANDIDATE_LIKELY")
    ]
    assert promoted, "the real weave promoted nothing; the assertions below would be vacuous"
    return _export(promoted, out_dir)


# ---------------------------------------------------------------------------
# 1. The regression: .lkml is LookML, not YAML.
# ---------------------------------------------------------------------------


def test_view_file_is_lookml_and_not_the_yaml_it_used_to_be(tmp_path):
    """The old artefact parsed as YAML; the new one must not.

    LookML is a brace-delimited DSL that Looker parses itself, so a
    ``.lkml`` file that ``yaml.safe_load`` accepts is not LookML — it is
    YAML wearing a ``.lkml`` extension, which is the defect being fixed.
    """
    outputs = _export(_benign_pairs(), tmp_path)
    view_name = next(n for n in outputs if n.startswith("views/mesh_silos_crosswalk"))
    text = outputs[view_name].read_text(encoding="utf-8")

    assert "view: mesh_silos_crosswalk {" in text
    assert "dimension: " in text, "no dimension blocks: still a YAML dimension list"
    assert "dimensions:" not in text, "the old YAML `dimensions:` list is still there"
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load(text)


def test_real_crosswalk_exports_only_structurally_valid_lookml(real_export):
    """Every generated .lkml, from a real weave, parses as LookML blocks."""
    lkml = {n: p for n, p in real_export.items() if n.endswith(".lkml")}
    assert len(lkml) >= 8, f"expected the project + connection + views + explores, got {sorted(lkml)}"

    for name, path in sorted(lkml.items()):
        source = path.read_text(encoding="utf-8")
        assert source, f"{name} is empty"
        assert_valid_lookml(name, source)


def test_real_crosswalk_explores_carry_well_formed_joins(real_export):
    """Every join clause names a view and states how it joins."""
    crosswalk_explore = real_export[f"explores/{CROSSWALK_VIEW}.explore.lkml"]
    roots = assert_valid_lookml(
        "explores/mesh_silos_crosswalk", crosswalk_explore.read_text(encoding="utf-8")
    )
    joins = [b for b in roots[0].children if b.kind.startswith("join_")]
    assert joins, "the crosswalk explore joined nothing: a MATCH edge reached no silo view"

    for join in joins:
        assert join.kind in {"join_one_to_one", "join_many_to_one",
                             "join_one_to_many", "join_many_to_many"}
        view = join.name.split(" as ")[0].strip()
        assert f"views/{view}.view.lkml" in real_export, (
            f"join names {view!r}, which has no view file"
        )
        relationship = next(p for p in join.params if p.startswith("relationship:"))
        assert relationship.split(":", 1)[1].strip() in {
            "one_to_one", "many_to_one", "one_to_many", "many_to_many",
        }
        # A join that says nothing about which rows correspond would
        # multiply every row in the explore.
        sql_on = next(p for p in join.params if p.startswith("sql_on:"))
        assert "=" in sql_on, f"sql_on is not a condition: {sql_on!r}"


# ---------------------------------------------------------------------------
# 2. The projection is preserved, not reinvented.
# ---------------------------------------------------------------------------


def test_dimension_and_measure_projection_is_unchanged(tmp_path):
    """One dimension pair per promoted column, plus the relation columns.

    This is the projection the previous revision computed, asserted
    against the DSL it is now written in: for each promoted column a
    filter dimension and its hidden ``_value`` half, then one dimension
    per ``RELATION_COLUMNS`` entry, and the same two measures as before.
    """
    pairs = _benign_pairs()
    outputs = _export(pairs, tmp_path)
    cw = build_crosswalk(pairs)
    assert cw.relations, "the fixture produced no relations"

    for rel in cw.relations:
        assert isinstance(rel, Relation)
        roots = assert_valid_lookml(
            f"views/{view_name_for(rel)}",
            outputs[f"views/{view_name_for(rel)}.view.lkml"].read_text(encoding="utf-8"),
        )
        view = roots[0]
        dims = [b.name for b in view.children if b.kind == "dimension"]
        measures = [b.name for b in view.children if b.kind == "measure"]

        expected_dims = len(rel.columns) * 2 + len(RELATION_COLUMNS)
        assert len(dims) == expected_dims, (
            f"{rel.key}: {len(dims)} dimension(s), expected {expected_dims}"
        )
        assert len(set(dims)) == len(dims), f"{rel.key}: duplicate dimension name {dims}"
        assert measures == ["crosswalk_column_count", "match_score_sum"]


def test_only_match_pairs_become_joins(tmp_path):
    """A CANDIDATE_LIKELY pair stays in the base view, never in a join.

    Joining it would assert in a BI tool exactly what MESH_SILOS declined to
    assert. This pins the rule the previous revision documented and the
    DSL now has to express.
    """
    matched = _pair("a_silo", "a_asset", "dni", "b_silo", "b_asset", "nif",
                    ctype="nif_es")
    # Two medium evidence types, so §6 lands it on CANDIDATE_LIKELY.
    likely = _pair("c_silo", "c_asset", "dni", "d_silo", "d_asset", "nif",
                   evidence=("TEMPORAL", "DISTRIBUTION"))
    assert matched.promotion == "MATCH", matched.promotion
    assert likely.promotion == "CANDIDATE_LIKELY", likely.promotion
    promoted = [matched, likely]

    cw = build_crosswalk(promoted)
    joined = {edge.left.table for edge in cw.join_edges} | {
        edge.right.table for edge in cw.join_edges
    }
    assert joined == {"a_silo/a_asset", "b_silo/b_asset"}

    outputs = _export(promoted, tmp_path)
    source = outputs[f"explores/{CROSSWALK_VIEW}.explore.lkml"].read_text(encoding="utf-8")
    assert "c_silo_c_asset" not in source, "a CANDIDATE_LIKELY relation reached a join"


def test_colliding_slugs_get_distinct_dimension_names(tmp_path):
    """Two customer columns can slug to one name; LookML would reject it."""
    pairs = [
        _pair("silo", "asset", "col a", "other", "asset2", "dni", ctype="nif_es"),
        _pair("silo", "asset", "col-a", "other", "asset2", "nif", ctype="nif_es"),
    ]
    outputs = _export(pairs, tmp_path)
    source = outputs["views/silo_asset.view.lkml"].read_text(encoding="utf-8")
    roots = assert_valid_lookml("views/silo_asset", source)
    dims = [b.name for b in roots[0].children if b.kind == "dimension"]

    assert len(dims) == len(set(dims)), f"duplicate dimension names: {dims}"
    assert "col_a" in dims and "col_a_2" in dims


# ---------------------------------------------------------------------------
# 3. Hostile names cannot break out of a quoted value.
# ---------------------------------------------------------------------------


def test_hostile_names_cannot_open_or_close_a_lookml_block(tmp_path):
    """Brace-, terminator- and quote-bearing names stay inside a string.

    The hostile silo, asset and column names carry ``{``, ``}``, ``"``,
    ``;;`` and ``${``. If any of them escaped its quoted value it would
    appear in the token stream as a real block delimiter, a statement
    terminator or a field reference. :func:`assert_valid_lookml` checks
    all three, so a single escaped character fails this test.
    """
    outputs = _export(_hostile_pairs(), tmp_path)
    lkml = {n: p for n, p in outputs.items() if n.endswith(".lkml")}
    assert lkml

    for name, path in sorted(lkml.items()):
        source = path.read_text(encoding="utf-8")
        assert_valid_lookml(name, source)
        for token in tokenise(source):
            if token.kind == "string":
                inner = token.text[1:-1]
                # The tokeniser ends a literal at the first *unescaped*
                # quote, so anything else here means a hostile name
                # closed it early.
                assert not re.search(r'(?<!\\)"', inner), (
                    f"{name}: an unescaped quote inside a value: {token.text!r}"
                )
                # LookML is brace-delimited and defines no brace escape,
                # so the emitter folds them: no value may carry one.
                assert "{" not in inner and "}" not in inner, (
                    f"{name}: a raw brace survived inside a value: {token.text!r}"
                )

    # The data is not silently dropped: every hostile fragment survives,
    # escaped and brace-folded, inside a quoted value somewhere.
    strings = [
        token.text
        for path in lkml.values()
        for token in tokenise(path.read_text(encoding="utf-8"))
        if token.kind == "string"
    ]
    for marker in ("rm -rf", "DROP TABLE users", "dimension:", "sneaky", "$("):
        assert any(marker in s for s in strings), (
            f"the hostile fragment {marker!r} is nowhere in the project; "
            "the exporter is dropping customer data instead of quoting it"
        )


def test_hostile_names_do_not_change_the_shape_of_the_output(tmp_path):
    """The block tree of a hostile export equals that of a benign one.

    This is the strong form of the escape test: not "the braces happen
    to balance" but "the exporter emitted the same blocks and the same
    parameters, with only the string values changed".
    """
    benign = tmp_path / "benign"
    hostile = tmp_path / "hostile"
    _export(_benign_pairs(), benign)
    _export(_hostile_pairs(), hostile)

    assert _skeletons(benign) == _skeletons(hostile), (
        "hostile names changed the block structure of the generated project"
    )


# ---------------------------------------------------------------------------
# 4. The artefact states what was and was not verified.
# ---------------------------------------------------------------------------


def test_manifest_says_plainly_that_no_looker_ever_loaded_this(real_export):
    """A green test suite must not imply a tool nobody here can run.

    MESH_SILOS makes compliance promises, and "Looker export works" was one
    of the false ones. The manifest is where an operator will look, so
    the unverified part is written there, not only in this docstring.
    """
    manifest = json.loads(real_export["manifest.json"].read_text(encoding="utf-8"))
    assert manifest["generator"] == "mesh_silos.fabric.routes_to_looker"
    assert "LookML" in manifest["grammar"]
    assert "never read as YAML" in manifest["grammar"]
    assert manifest["verified"], "the manifest claims nothing was checked"
    unverified = " ".join(manifest["not_verified"]).lower()
    assert "no looker instance" in unverified
    assert manifest["crosswalk"]["pairs"] > 0


def test_connection_file_declares_the_dialect_and_every_relation(real_export):
    """The connection block keeps its shape and stays valid LookML."""
    source = real_export["connections/silos.connection.lkml"].read_text(encoding="utf-8")
    roots = assert_valid_lookml("connections/silos.connection.lkml", source)
    connection = roots[0]
    assert connection.kind == "connection"
    assert connection.name == "silos"

    params = {p.split(":", 1)[0].strip() for p in connection.params}
    assert {"dialect_name", "schema"} <= params

    tables = {b.name.strip('"') for b in connection.children if b.kind == "sql_table"}
    assert CROSSWALK_VIEW in tables
    for child in connection.children:
        assert child.kind == "sql_table"
        assert any(p.startswith("connection_name:") for p in child.params)


def test_model_file_includes_the_view_and_explore_files(real_export):
    """The model must name the files the other blocks live in."""
    source = real_export["model/silos.model.lkml"].read_text(encoding="utf-8")
    roots = assert_valid_lookml("model/silos.model.lkml", source)
    model = roots[0]
    assert model.kind == "model"
    assert any(p.startswith("connection:") for p in model.params)
    include = next(p for p in model.params if p.startswith("include:"))
    assert "views/*.view.lkml" in include
    assert "explores/*.explore.lkml" in include
    # A bare `explore: <name>` is not a LookML parameter: it names an
    # object where the grammar expects a value.
    assert not any(p.startswith("explore:") for p in model.params)


def test_project_file_declares_exactly_one_project_object(real_export):
    source = real_export["silos.project.lkml"].read_text(encoding="utf-8")
    roots = assert_valid_lookml("silos.project.lkml", source)
    assert roots[0].kind == "project"
    assert roots[0].name == "mesh_silos_crosswalk"
    assert Path(real_export["silos.project.lkml"]).is_file()