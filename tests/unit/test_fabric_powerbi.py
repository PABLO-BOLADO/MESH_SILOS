"""Power BI TMDL structure: a measure belongs to its table.

The exporter writes two artefacts from one in-memory model: a TMDL
folder (``model/``) and a TMSL ``model.bim``. TMSL holds ``measures`` at
model scope and that is correct. **TMDL does not**: a TMDL ``measure`` is
a child of a ``table``, so a measure emitted next to the ``table``
declarations in ``model.tmdl`` is not valid TMDL, and Power BI Desktop
refuses to load such a model. That placement is what these tests pin.

What is verified, precisely
---------------------------
The generated text is parsed into a block tree (TMDL nests by
indentation, and optionally by braces; both are handled), and over that
tree:

* every ``measure`` header is a **direct child** of a ``table`` header,
  in every generated ``.tmdl`` file;
* ``model.tmdl`` itself declares tables only;
* every table a measure's DAX references was actually emitted, and it is
  the table that owns the measure;
* a hostile silo/asset name cannot add a block, a header or a line of
  its own to the emitted TMDL;
* ``model.bim`` still parses and still carries the TMSL keys
  (``compatibilityLevel`` / ``tables`` / ``relationships`` /
  ``measures``), and its measures reference emitted tables.

The invariant is checked over a synthetic crosswalk *and* over the pairs
a real ``python -m mesh_silos verify --out-dir out/pbi_check`` produced; the
real-data case skips when that (gitignored) artefact is absent.

What is **not** verified
------------------------
No Power BI Desktop and no network access exist on this machine, so
nothing here proves Power BI Desktop loads the model. These are
structural claims about emitted text. There is deliberately no test
named "loads in Power BI" or "opens in Power BI": such a name would
assert a control this suite cannot exercise.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Sequence

import pytest

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric.routes_to_powerbi import write_powerbi_model

REPO_ROOT = Path(__file__).resolve().parents[2]
#: Produced by ``python -m mesh_silos verify --out-dir out/pbi_check``.
REAL_WEAVE = REPO_ROOT / "out" / "pbi_check" / "weave.json"

#: The crosswalk fact table the DAX measures aggregate.
CROSSWALK_TABLE = "MeshSilosCrosswalk"

#: The measures both serialisations must carry, in order.
MEASURE_NAMES = (
    "Crosswalk Row Count",
    "Matched Pairs",
    "Candidate Pairs",
    "Average Best Score",
    "Paired Columns",
    "High PII Paired Columns",
)

#: DAX table reference: ``'MeshSilosCrosswalk'[col]`` / ``COUNTROWS('T')``.
_DAX_TABLE_REF = re.compile(r"'([^']+)'")

#: TMDL object keywords. A line is a block header only when its first
#: token is one of these; everything else is a property or a continuation
#: line. That is what keeps the M partition source (which contains ``let``,
#: ``in`` and ``Source = ...``) from being mistaken for structure.
_KEYWORDS = frozenset({
    "model", "database", "table", "column", "measure", "relationship",
    "hierarchy", "partition", "annotation", "calculatedTable",
    "dataAccessOptions", "legacyRedirects", "role", "expression",
})

#: Blocks that contain no other blocks. Indentation alone cannot place a
#: header in this dialect: a ``table`` sits at indent 0, its ``column``
#: children and its properties at indent 1 and 2 respectively, and a
#: ``measure`` is *also* at indent 2 — one level below the ``column`` that
#: precedes it and one level above nothing. TMDL resolves that with its
#: grammar, not with whitespace: a ``column`` has no child blocks, so a
#: header landing at that depth belongs to the ``table``.
_LEAF_KEYWORDS = _KEYWORDS - {"model", "database", "table", "dataAccessOptions",
                              "legacyRedirects"}


# ---------------------------------------------------------------------------
# TMDL block tree.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    """One TMDL block: its keyword, its name, its own lines, its children.

    ``header`` keeps the full opening line, because in TMDL the payload of
    a ``measure`` or a ``partition`` (``= <expression>``) is part of the
    header rather than a property line.
    """

    kind: str
    name: str
    indent: int
    lineno: int
    header: str = ""
    body: list[str] = field(default_factory=list)
    children: list["Node"] = field(default_factory=list)

    def walk(self) -> Iterator["Node"]:
        yield self
        for child in self.children:
            yield from child.walk()


def _header(line: str) -> tuple[str, str] | None:
    """``(kind, name)`` when ``line`` opens a block, else ``None``."""
    stripped = line.strip()
    if stripped in ("{", "}"):
        return None
    token = stripped.split(None, 1)[0]
    kind = token.rstrip("{").strip()
    if kind not in _KEYWORDS:
        return None
    rest = stripped[len(token):].strip()
    if rest.startswith("{"):
        rest = rest[1:].strip()
    return kind, rest.split("=", 1)[0].strip()


def parse_tmdl(text: str) -> list[Node]:
    """Parse TMDL text into its top-level blocks."""
    root = Node(kind="<file>", name="", indent=-1, lineno=0)
    stack: list[Node] = [root]
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped == "}":
            if len(stack) > 1:
                stack.pop()
            continue
        indent = len(raw) - len(raw.lstrip("\t"))
        head = _header(raw)
        if head is None:
            stack[-1].body.append(stripped)
            continue
        # Same indent closes the previous sibling...
        while len(stack) > 1 and stack[-1].indent >= indent:
            stack.pop()
        # ...and a header cannot live inside a block that has none.
        while len(stack) > 2 and stack[-1].kind in _LEAF_KEYWORDS:
            stack.pop()
        node = Node(kind=head[0], name=head[1], indent=indent, lineno=lineno,
                    header=stripped)
        stack[-1].children.append(node)
        stack.append(node)
    return root.children


def flatten(nodes: Sequence[Node]) -> list[Node]:
    out: list[Node] = []
    for node in nodes:
        out.extend(node.walk())
    return out


def ancestors_of(node: Node, tree: Sequence[Node]) -> list[Node]:
    """Root-to-parent chain of ``node``; empty when ``node`` is top level."""
    for candidate in flatten(tree):
        if any(child is node for child in candidate.children):
            return ancestors_of(candidate, tree) + [candidate]
    return []


def unquote(token: str) -> str:
    """``'a name'`` / ``"a name"`` -> ``a name``; TMDL quotes are not content."""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"":
        return token[1:-1]
    return token


def tmdl_files(model_dir: Path) -> list[Path]:
    """Every ``.tmdl`` file of the model folder, in a stable order."""
    files = [model_dir / "model.tmdl", model_dir / "database.tmdl",
             model_dir / "relationships.tmdl"]
    files.extend(sorted((model_dir / "tables").glob("*.tmdl")))
    return [f for f in files if f.exists()]


def read_tmdl(path: Path) -> list[Node]:
    return parse_tmdl(path.read_text(encoding="utf-8"))


def measure_nodes(model_dir: Path) -> list[tuple[Path, Node, list[Node]]]:
    """Every ``measure`` header in the folder, with its file and its tree."""
    found = []
    for path in tmdl_files(model_dir):
        tree = read_tmdl(path)
        found.extend(
            (path, node, tree) for node in flatten(tree) if node.kind == "measure"
        )
    return found


def declared_tables(model_dir: Path) -> set[str]:
    """Tables the folder actually *defines* (headers inside tables/*.tmdl).

    ``model.tmdl`` also says ``table X``, but there that is a *reference*
    to the definition, so it is not counted as one.
    """
    return {
        unquote(node.name)
        for path in sorted((model_dir / "tables").glob("*.tmdl"))
        for node in flatten(read_tmdl(path))
        if node.kind == "table"
    }


def dax_refs(node: Node) -> set[str]:
    """Tables a measure's DAX names, e.g. ``COUNTROWS('MeshSilosCrosswalk')``.

    Only the expression is scanned — the text after ``=`` on the header
    line plus the block's continuation lines. The measure's *name* is
    quoted as well and would otherwise read as a table reference.
    """
    expression = node.header.split("=", 1)[1] if "=" in node.header else ""
    return set(_DAX_TABLE_REF.findall(" ".join([expression, *node.body])))


# ---------------------------------------------------------------------------
# Fixtures.
# ---------------------------------------------------------------------------


def _pair(
    silo_a: str, asset_a: str, col_a: str,
    silo_b: str, asset_b: str, col_b: str,
    *evidence: str,
) -> CandidatePair:
    return CandidatePair(
        left=ColumnRef(silo_a, asset_a, col_a),
        right=ColumnRef(silo_b, asset_b, col_b),
        evidence=tuple(
            Evidence(worker_id=w.lower(), score=0.9, rationale="fixture",
                     evidence_type=EvidenceType(w))
            for w in evidence
        ),
    )


#: An asset name carrying a quote, a statement separator, a closing brace
#: and embedded newlines carrying TMDL headers of its own.
HOSTILE = 'tbl"; DROP TABLE x; -- }\n\tmeasure \'injected\' = 1\ntable '


def synthetic_pairs() -> list[CandidatePair]:
    """A MATCH pair, a CANDIDATE_LIKELY pair and one rejected pair."""
    return [
        _pair("customers_es", "customers", "dni",
              "crm", "crm_export.csv", "contact_nif", "IDENTIFIER"),
        _pair("customers_es", "customers", "alta",
              "crm", "crm_export.csv", "alta_fecha", "TEMPORAL", "PATTERN"),
        # Rejected: must not add a table to the model.
        _pair("x", "t", "a", "y", "u", "b", "VALUE_DISJOINT", "PATTERN"),
    ]


def hostile_pairs() -> list[CandidatePair]:
    return [
        _pair("silo", HOSTILE, 'dni"; --', "silo2", "ok", "nif", "IDENTIFIER"),
        _pair("silo", HOSTILE, 'other"; --', "silo2", "ok", "other", "IDENTIFIER"),
    ]


@pytest.fixture(scope="module")
def synthetic_model(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("pbi_synthetic")
    write_powerbi_model(synthetic_pairs(), out)
    return out


@pytest.fixture(scope="module")
def hostile_model(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("pbi_hostile")
    write_powerbi_model(hostile_pairs(), out)
    return out


@pytest.fixture(scope="module")
def real_model(tmp_path_factory) -> Path:
    """The exporter run over a real ``mesh_silos verify`` crosswalk.

    The CLI loader is imported here, not at module scope, because
    importing :mod:`mesh_silos.cli` installs the product's socket guard for the
    whole pytest process — this suite should not change global state for
    tests it has nothing to do with.
    """
    from mesh_silos.cli import _load_pairs_from_json  # noqa: PLC0415

    if not REAL_WEAVE.exists():
        pytest.skip(
            f"{REAL_WEAVE} is absent; regenerate it with "
            "'python -m mesh_silos verify --out-dir out/pbi_check'"
        )
    promoted = [
        p for p in _load_pairs_from_json(REAL_WEAVE)
        if p.promotion in ("MATCH", "CANDIDATE_LIKELY")
    ]
    assert promoted, f"no promoted pair in {REAL_WEAVE}"
    out = tmp_path_factory.mktemp("pbi_real")
    write_powerbi_model(promoted, out)
    return out


# ---------------------------------------------------------------------------
# 1. The defect: measures are direct children of their table.
# ---------------------------------------------------------------------------


def test_every_measure_is_a_direct_child_of_a_table(synthetic_model):
    """The invariant the defect violated.

    Before the fix the measures were emitted at model scope, as siblings
    of the ``table`` declarations in ``model.tmdl``: invalid TMDL, which
    Power BI Desktop's TMDL parser rejects.
    """
    found = measure_nodes(synthetic_model / "model")
    assert len(found) == len(MEASURE_NAMES), "the measure set changed"
    for path, node, tree in found:
        chain = ancestors_of(node, tree)
        assert chain, f"{path.name}:{node.lineno} {node.name!r} is top level"
        parent = chain[-1]
        assert parent.kind == "table", (
            f"{path.name}:{node.lineno} measure {unquote(node.name)!r} is nested "
            f"under {parent.kind!r}, not directly under a table"
        )
        assert unquote(parent.name) == CROSSWALK_TABLE


def test_every_measure_is_a_direct_child_of_a_table_on_real_data(real_model):
    """Same invariant over the pairs ``mesh_silos verify`` actually promoted."""
    found = measure_nodes(real_model / "model")
    assert found
    for path, node, tree in found:
        chain = ancestors_of(node, tree)
        assert chain, f"{path.name}:{node.lineno} {node.name!r} is top level"
        assert chain[-1].kind == "table", (
            f"{path.name}:{node.lineno} measure {unquote(node.name)!r} is not a "
            "direct child of a table"
        )


def test_model_tmdl_declares_tables_only(synthetic_model):
    """``model.tmdl`` is the table list; the measures live in the tables."""
    text = (synthetic_model / "model" / "model.tmdl").read_text(encoding="utf-8")
    assert not [n for n in flatten(parse_tmdl(text)) if n.kind == "measure"]
    for raw in text.splitlines():
        assert not raw.strip().startswith("measure"), raw


def test_the_crosswalk_table_carries_the_measures_and_dim_tables_do_not(synthetic_model):
    tables_dir = synthetic_model / "model" / "tables"
    tree = read_tmdl(tables_dir / f"{CROSSWALK_TABLE}.tmdl")
    tables = [n for n in flatten(tree) if n.kind == "table"]
    assert [unquote(t.name) for t in tables] == [CROSSWALK_TABLE]
    measures = [unquote(m.name) for m in tables[0].children if m.kind == "measure"]
    assert measures == list(MEASURE_NAMES)
    # A column catalogue aggregates nothing, so it declares no measure.
    dims = sorted(tables_dir.glob("Dim_*.tmdl"))
    assert dims
    for path in dims:
        assert not [n for n in flatten(read_tmdl(path)) if n.kind == "measure"], path.name


def test_every_measure_aggregates_a_table_that_was_emitted(synthetic_model):
    model_dir = synthetic_model / "model"
    emitted = declared_tables(model_dir)
    assert CROSSWALK_TABLE in emitted
    for path, node, tree in measure_nodes(model_dir):
        refs = dax_refs(node)
        assert refs, f"measure {unquote(node.name)!r} references no table"
        assert refs <= emitted, f"measure {unquote(node.name)!r}: {sorted(refs - emitted)}"
        owner = ancestors_of(node, tree)[-1]
        assert unquote(owner.name) in refs, (
            f"measure {unquote(node.name)!r} is filed under "
            f"{unquote(owner.name)!r} but aggregates {sorted(refs)}"
        )


def test_model_declares_exactly_the_tables_it_defines(synthetic_model):
    """``model.tmdl`` and ``tables/*.tmdl`` cannot disagree about the tables."""
    model_dir = synthetic_model / "model"
    refs = [
        unquote(n.name)
        for n in flatten(read_tmdl(model_dir / "model.tmdl"))
        if n.kind == "table"
    ]
    defined = declared_tables(model_dir)
    assert len(refs) == len(set(refs)), "duplicate table declaration"
    assert set(refs) == defined
    assert {p.stem for p in (model_dir / "tables").glob("*.tmdl")} == defined


def test_relationships_point_at_declared_tables_and_columns(synthetic_model):
    model_dir = synthetic_model / "model"
    columns = {
        unquote(table.name): {
            unquote(col.name) for col in table.children if col.kind == "column"
        }
        for path in (model_dir / "tables").glob("*.tmdl")
        for table in flatten(read_tmdl(path))
        if table.kind == "table"
    }
    tree = read_tmdl(model_dir / "relationships.tmdl")
    rels = [n for n in flatten(tree) if n.kind == "relationship"]
    assert rels, "a MATCH pair must produce relationships"
    for rel in rels:
        props = dict(line.split(": ", 1) for line in rel.body if ": " in line)
        for end in ("from", "to"):
            table, column = (unquote(p) for p in props[f"{end}Column"].split(".", 1))
            assert table in columns, f"{rel.name}: table {table} was never emitted"
            assert column in columns[table], f"{rel.name}: {table}.{column} missing"


# ---------------------------------------------------------------------------
# 2. The TMSL half must not regress with the TMDL fix.
# ---------------------------------------------------------------------------


def test_bim_still_parses_and_carries_the_tmsl_keys(synthetic_model):
    """TMSL *does* hold measures at model scope; that stays correct.

    TMSL keys the TMDL change cannot disturb: TOM / Tabular Editor needs
    ``compatibilityLevel``, ``tables``, ``relationships`` and ``measures``.
    """
    model_json = json.loads((synthetic_model / "model.bim").read_text(encoding="utf-8"))
    assert {"name", "compatibilityLevel", "tables", "relationships",
            "measures"} <= set(model_json)
    assert isinstance(model_json["compatibilityLevel"], int)
    assert model_json["compatibilityLevel"] >= 1500
    assert model_json["tables"] and model_json["relationships"]
    assert [m["name"] for m in model_json["measures"]] == list(MEASURE_NAMES)

    emitted = {t["name"] for t in model_json["tables"]}
    assert CROSSWALK_TABLE in emitted
    for measure in model_json["measures"]:
        assert {"name", "expression"} <= set(measure)
        refs = set(_DAX_TABLE_REF.findall(measure["expression"]))
        assert refs <= emitted, f"{measure['name']}: {sorted(refs - emitted)}"
    for rel in model_json["relationships"]:
        assert rel["fromTable"] in emitted and rel["toTable"] in emitted


def test_bim_still_parses_and_carries_the_tmsl_keys_on_real_data(real_model):
    model_json = json.loads((real_model / "model.bim").read_text(encoding="utf-8"))
    assert {"name", "compatibilityLevel", "tables", "relationships",
            "measures"} <= set(model_json)
    assert model_json["tables"] and model_json["measures"]
    assert {t["name"] for t in model_json["tables"]} == declared_tables(
        real_model / "model"
    )


def test_bim_and_tmdl_describe_one_model_not_two(synthetic_model):
    """The two serialisations carry the same measures — same questions asked."""
    model_json = json.loads((synthetic_model / "model.bim").read_text(encoding="utf-8"))
    tmdl_names = {unquote(node.name) for _, node, _ in measure_nodes(
        synthetic_model / "model")}
    assert tmdl_names == {m["name"] for m in model_json["measures"]}


# ---------------------------------------------------------------------------
# 3. Hostile silo / asset / column names.
# ---------------------------------------------------------------------------


def test_hostile_names_cannot_add_a_block_of_their_own(hostile_model):
    """An asset name cannot inject a ``measure`` or ``table`` header.

    The hostile name reaches the exporter in three places: the table name
    (``Dim_<slug>``), the ``///`` description of the table, and the CSV
    extract. Two of those are interpolated into TMDL text, so both are
    checked by structure, not by string matching.
    """
    model_dir = hostile_model / "model"
    all_nodes = [
        (path, node)
        for path in tmdl_files(model_dir)
        for node in flatten(read_tmdl(path))
    ]
    # The crosswalk plus one Dim_ per (silo, asset) the pairs touched: both
    # hostile pairs touch the same two, so the hostile name adds no table.
    definitions = [
        node for path, node in all_nodes
        if node.kind == "table" and path.parent.name == "tables"
    ]
    assert len(definitions) == 3
    assert {unquote(t.name) for t in definitions} == declared_tables(model_dir)
    # ... and it is referenced exactly as often as it is defined.
    referenced = [
        node for path, node in all_nodes
        if node.kind == "table" and path.name == "model.tmdl"
    ]
    assert {unquote(t.name) for t in referenced} == declared_tables(model_dir)

    measures = [node for _, node in all_nodes if node.kind == "measure"]
    assert [unquote(m.name) for m in measures] == list(MEASURE_NAMES)
    dims = [unquote(t.name) for t in definitions if unquote(t.name).startswith("Dim_")]
    assert len(dims) == 2, dims
    for name in dims:
        # Dim_<slug>: a slug, so the hostile text cannot ride in on a header.
        assert re.fullmatch(r"Dim_[a-z0-9_]+", name), name
    for _, node in all_nodes:
        assert "\n" not in node.name
        assert "DROP TABLE" not in node.name
        assert not node.header.rstrip().endswith("{")


def test_hostile_names_cannot_break_out_of_a_doc_comment(hostile_model):
    """A description is folded to one line before it reaches ``///``."""
    model_dir = hostile_model / "model"
    for path in tmdl_files(model_dir):
        for raw in path.read_text(encoding="utf-8").splitlines():
            if "DROP TABLE" in raw:
                # Hostile text survives only inside a doc comment; it never
                # becomes a line of TMDL of its own.
                assert raw.strip().startswith("///"), raw
            assert not raw.strip().startswith("measure 'injected'"), raw

    # Each table still has exactly the two description comment lines, which
    # is only true if the embedded newlines were folded away.
    table = next(
        node for path in (model_dir / "tables").glob("*.tmdl")
        for node in flatten(read_tmdl(path))
        if node.kind == "table" and node.name.startswith("Dim_")
    )
    comments = [line for line in table.body if line.startswith("///")]
    assert len(comments) == 2, comments
    assert comments[0] == "/// Description"


def test_hostile_names_stay_inside_the_bim_json_strings(hostile_model):
    """``model.bim`` stays parseable and names no injected measure."""
    model_json = json.loads((hostile_model / "model.bim").read_text(encoding="utf-8"))
    for table in model_json["tables"]:
        assert not any(c in table["name"] for c in (';', '"', "--"))
        for col in table["columns"]:
            assert not any(c in col["name"] for c in (';', '"', "--"))
    assert [m["name"] for m in model_json["measures"]] == list(MEASURE_NAMES)
    assert "injected" not in json.dumps(model_json["measures"])