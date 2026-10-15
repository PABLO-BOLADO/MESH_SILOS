"""Data-quality exports: the SodaCL emitter's identifier safety.

What is actually verified here
------------------------------
Every test below asserts on the **parsed** document: ``yaml.safe_load`` must
succeed, and no string anywhere in the resulting structure may contain a line
break. That is the control that matters for SodaCL, and it is provable here
without Soda.

What is NOT verified
--------------------
Soda Core is not installed in this environment and there is no network to
install it, so **no test here claims that Soda parses, accepts or runs the
generated ``checks.yaml``**. The tests prove the file is valid YAML and that
no untrusted identifier survives into it as a SodaCL line break. Whether
Soda's own grammar accepts every construct MESH_SILOS emits remains unverified —
see ``test_fabric_exporters.test_report_documents_unverified_tool_fidelity``,
which records the same boundary for the other exporters.

The defect these tests pin
--------------------------
SodaCL is line-oriented, so a line terminator is what ends the construct a
name sits in — a ``#`` comment, a ``-`` dash comment, or a check line — and
starts a new top-level check. ``yaml.safe_dump`` cannot help: it correctly
quotes a newline, the YAML structure survives, and the *value* still carries
the break. A column called ``col\\n  must be greater than 0`` reached Soda as
two lines — a column reference, then a check of the attacker's choosing, in a
block MESH_SILOS generated. The same class of bug was fixed for SQL comments in
``routes_to_sql``; this is its SodaCL counterpart.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest
import yaml

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.fabric._crosswalk import build_crosswalk
from mesh_silos.fabric.routes_to_data_quality import (
    CROSSWALK_SLUG,
    _comment_text,
    build_soda_document,
    write_soda,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The two breakout shapes from the brief, and what each one aimed at.
#: The first injects a check *inside* a block; the second tries to mint a
#: whole extra ``checks for <dataset>:`` block.
HOSTILE_COLUMN = "col\n  must be greater than 0"
HOSTILE_ASSET = "tbl\r\nchecks for evil:"
INJECTED_CHECK = "must be greater than 0"

#: Line terminators that must not survive into a SodaCL string.
_LINE_BREAKS = "\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"


# ---------------------------------------------------------------------------
# Fixtures — real CandidatePair objects with content-detected ctype evidence.
# ---------------------------------------------------------------------------


def _pair(
    silo_a: str, asset_a: str, col_a: str,
    silo_b: str, asset_b: str, col_b: str,
    *,
    ctype: str | None = None,
) -> CandidatePair:
    extras: dict[str, Any] = {}
    if ctype:
        extras = {"ctype": ctype, "left_ctype": ctype, "right_ctype": ctype}
    evs = (
        Evidence(
            worker_id="identifier",
            score=1.0,
            rationale="fixture",
            evidence_type=EvidenceType("IDENTIFIER"),
            extras=dict(extras),
        ),
    )
    return CandidatePair(
        left=ColumnRef(silo_a, asset_a, col_a),
        right=ColumnRef(silo_b, asset_b, col_b),
        evidence=evs,
    )


def _friendly_pairs() -> list[CandidatePair]:
    return [
        _pair("customers_es", "customers_es", "dni", "crm_export", "crm_export.csv",
              "contact_nif", ctype="nif_es"),
        _pair("branches", "branches.csv", "branch_email", "kyc_records",
              "kyc_records.json", "email_contact", ctype="email"),
    ]


def _hostile_pairs() -> list[CandidatePair]:
    return [
        _pair("crm", HOSTILE_ASSET, HOSTILE_COLUMN, "kyc_records",
              "kyc_records.json", "doc_number", ctype="nif_es"),
    ]


# ---------------------------------------------------------------------------
# Helpers that walk the *parsed* structure, not the text.
# ---------------------------------------------------------------------------


def _strings(node: Any) -> Iterator[str]:
    """Every string in a parsed YAML tree, keys included."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _strings(key)
            yield from _strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _strings(item)
    elif isinstance(node, str):
        yield node


def _parse(document: dict[str, Any]) -> dict[str, Any]:
    """Round-trip through ``yaml.safe_dump`` / ``yaml.safe_load``.

    The dumper is what ``write_soda_checks`` uses, so this is the file the
    operator gets, parsed the way Soda's YAML front end parses it.
    """
    text = yaml.safe_dump(
        document, sort_keys=False, allow_unicode=True, default_flow_style=False, width=4096
    )
    parsed = yaml.safe_load(text)
    assert isinstance(parsed, dict)
    return parsed


def _check_entries(checks: list[Any]) -> list[dict[str, list[str]]]:
    """The ``{column reference: [check, ...]}`` entries of a Soda check list.

    A check list interleaves plain strings (``row_count > 0``) with those
    mappings, so anything walking one has to skip the strings.
    """
    return [b for b in checks if isinstance(b, dict)]


def _multiline(doc: dict[str, Any]) -> list[str]:
    """Strings in ``doc`` that still contain a line break."""
    return [s for s in _strings(doc) if any(c in s for c in _LINE_BREAKS)]


def _standalone_lines(doc: dict[str, Any]) -> list[str]:
    """Lines a SodaCL parser would see on their own, from every string."""
    out: list[str] = []
    for s in _strings(doc):
        out.extend(s.splitlines())
    return out


# ---------------------------------------------------------------------------
# The sanitiser itself.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        "col\n  must be greater than 0",
        "tbl\r\nchecks for evil:",
        "cr\ronly",
        "vertical\x0btab",
        "form\x0cfeed",
        "nel\x85sep",
        "line\u2028sep",
        "para\u2029sep",
    ],
)
def test_comment_text_removes_every_line_break_and_keeps_the_words(payload):
    """The name is flattened, not dropped: the operator still reads it."""
    out = _comment_text(payload)
    assert not any(c in out for c in _LINE_BREAKS), repr(out)
    # Nothing but the terminator is lost, so the hostile wording survives.
    for word in payload.split():
        if word.strip():
            assert word.strip("\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029") in out or word in out


def test_comment_text_leaves_an_ordinary_name_untouched():
    assert _comment_text("contact_nif") == "contact_nif"
    assert _comment_text("") == ""


# ---------------------------------------------------------------------------
# The regression: no identifier may reach SodaCL as more than one line.
# ---------------------------------------------------------------------------


def test_newline_in_a_column_name_cannot_inject_a_check_line():
    """The exact payload from the defect, asserted on the parsed document.

    Before the fix this key parsed as ``'accounts_parquet.col\\n  must be
    greater than 0'`` — one YAML key, two SodaCL lines. The second line is a
    complete SodaCL check.
    """
    doc = _parse(build_soda_document(build_crosswalk(_hostile_pairs())))

    assert _multiline(doc) == [], "an identifier reached the document as two SodaCL lines"
    # The injected check is nowhere in the tree as a node of its own...
    assert INJECTED_CHECK not in list(_strings(doc))
    # ...nor as a line a Soda parser could split out of a value.
    assert INJECTED_CHECK not in [line.strip() for line in _standalone_lines(doc)]


def test_crlf_in_an_asset_name_cannot_mint_a_checks_for_block():
    """``tbl\\r\\nchecks for evil:`` must not become a new top-level block."""
    doc = _parse(build_soda_document(build_crosswalk(_hostile_pairs())))

    assert "checks for evil:" not in doc
    assert list(doc) == [f"checks for {CROSSWALK_SLUG}", "checks for crm", "checks for kyc_records"]
    assert _multiline(doc) == []


def test_hostile_names_stay_visible_to_the_operator():
    """Safety must not become silence: the name is flattened, not erased.

    The asset is slugified (``tbl_checks_for_evil``) because a Soda table
    name has no quoting context; the column keeps its real text because
    Soda has to resolve it against the real silo table.
    """
    doc = _parse(build_soda_document(build_crosswalk(_hostile_pairs())))
    flat = json.dumps(doc, ensure_ascii=False)
    assert "tbl_checks_for_evil" in flat
    assert f"{INJECTED_CHECK}" in flat  # the column name, on one line


def test_a_hostile_name_does_not_break_the_other_exporters_shape():
    """The crosswalk block is untouched by hostile silo names."""
    doc = _parse(build_soda_document(build_crosswalk(_hostile_pairs())))
    cw_block = doc[f"checks for {CROSSWALK_SLUG}"]
    assert isinstance(cw_block, list) and cw_block
    assert any("row_count > 0" in json.dumps(block) for block in cw_block)


# ---------------------------------------------------------------------------
# The documented output is still what it claims to be.
# ---------------------------------------------------------------------------


def test_friendly_document_keeps_its_documented_shape():
    """Positive control: sanitising must not have cost us any real rule."""
    doc = _parse(build_soda_document(build_crosswalk(_friendly_pairs())))

    assert list(doc) == [f"checks for {CROSSWALK_SLUG}", "checks for branches",
                         "checks for crm_export", "checks for customers_es",
                         "checks for kyc_records"]
    pair_key = next(
        entry
        for block in _check_entries(doc[f"checks for {CROSSWALK_SLUG}"][0][f"table {CROSSWALK_SLUG}"])
        for key, entry in block.items()
        if key.endswith(".pair_key")
    )
    assert "must be not null" in pair_key
    assert "must be unique" in pair_key

    # A column the profiler typed as an identifier keeps its unique + regex.
    crm_checks = doc["checks for crm_export"][0]["table crm_export_csv"]
    assert "row_count > 0" in crm_checks
    keys = [k for b in _check_entries(crm_checks) for k in b]
    assert keys == ["crm_export_csv.contact_nif"]
    entry = _check_entries(crm_checks)[0]["crm_export_csv.contact_nif"]
    assert "must be unique" in entry
    assert any(c.startswith("must match pattern ") for c in entry)


# ---------------------------------------------------------------------------
# The artefact on disk, and the same check against real promoted pairs.
# ---------------------------------------------------------------------------


def test_written_checks_yaml_parses_and_carries_no_injected_block(tmp_path):
    """The file ``write_soda`` leaves for the operator, parsed off disk."""
    path = write_soda(_hostile_pairs(), tmp_path)["checks"]
    assert path.name == "checks.yaml"

    raw = path.read_text(encoding="utf-8")
    doc = yaml.safe_load(raw)

    assert isinstance(doc, dict)
    assert "checks for evil:" not in doc
    assert _multiline(doc) == []
    assert INJECTED_CHECK not in list(_strings(doc))
    # The operator-facing header survives sanitisation.
    assert "Generated by silos" in raw
    assert "soda scan -c checks.yaml" in raw


def _real_pairs() -> list[CandidatePair] | None:
    """Promoted pairs from a real ``mesh_silos verify`` run, or ``None``.

    Loaded exactly as the CLI loads them (``cli._load_pairs_from_json``) so
    this exercises the same objects the exporters get in production, not a
    hand-built fixture.
    """
    from mesh_silos.cli import _load_pairs_from_json

    weave = REPO_ROOT / "out" / "dq_check" / "weave.json"
    if not weave.exists():
        return None
    pairs = _load_pairs_from_json(weave)
    promoted = [p for p in pairs if p.promotion in ("MATCH", "CANDIDATE_LIKELY")]
    return promoted or None


def test_real_promoted_pairs_emit_a_checks_document_with_no_embedded_line_break(tmp_path):
    """Real crosswalk, real emitter, parsed result.

    Skipped unless ``out/dq_check/weave.json`` exists — run
    ``python -m mesh_silos verify --out-dir out/dq_check`` to produce it. The
    names here come from the synthetic bank's real connectors, so this proves
    the emitter handles a genuine crosswalk, not only the hostile fixture.
    """
    pairs = _real_pairs()
    if pairs is None:
        pytest.skip("no out/dq_check/weave.json; run `python -m mesh_silos verify --out-dir out/dq_check`")

    out = write_soda(pairs, tmp_path)
    doc = yaml.safe_load(out["checks"].read_text(encoding="utf-8"))

    assert _multiline(doc) == [], "a real identifier reached SodaCL as two lines"
    assert f"checks for {CROSSWALK_SLUG}" in doc
    flat = json.dumps(doc, ensure_ascii=False)
    assert "must be not null" in flat
    assert "must be unique" in flat
    # Every silo in the run got its own block.
    assert len(doc) >= 3