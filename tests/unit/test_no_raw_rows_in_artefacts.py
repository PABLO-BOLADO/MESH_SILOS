"""No raw row data may reach any artefact (P0, 2026-10).

Why this test exists
--------------------
The DPIA §1 asserts the artefacts carry "never row data" and that
verify/export "write metadata only". That was false.

``IdentifierWorker`` rendered ``signature.sample_values[0]`` into its
evidence ``rationale``. Despite the field name that sample is **verbatim
column content** — real emails, NIFs, IBANs and phone numbers, straight
out of the silo. ``Evidence.to_dict()`` serialises the rationale into
``weave.json``; the map renderer prints it into the SVG ``<title>``
tooltip of ``map.html``. Both are artefacts an operator hands to a
compliance officer, so every identifier value an IDENTIFIER pair touched
was copied out of the air-gapped silo into two files.

This is an **execution** test, not a unit test over a helper. It runs
the real pipeline as a subprocess (``python -m mesh_silos verify``), then
scans every byte it wrote. A unit test over ``IdentifierWorker`` would
have passed while ``map.html`` still leaked, because the leak was the
whole serialisation path, not the worker alone.

How the scan avoids lying to itself
-----------------------------------
* The raw values are read back out of the fixture that the run just
  built. Nothing is hardcoded, so the test cannot pass by checking
  values that happen not to exist.
* The fixture input directory is excluded — those files *are* the silos,
  they are supposed to hold personal data, and asserting otherwise would
  be a test that cannot pass. Every artefact the run *produced* is in
  scope, including the crosswalk, the parquet, the signed audit log,
  the inference log and the compliance bundle.
* :func:`test_the_scan_actually_covered_the_artefacts` guards against a
  vacuous pass: if the file list collapses, the zero-hit assertion in
  the test above it means nothing.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Artefacts ``mesh_silos verify`` must emit. Checked so that a run which
#: silently stopped producing some of them cannot turn the leak scan
#: into a vacuous pass.
REQUIRED_ARTEFACTS = (
    "weave.json",
    "map.html",
    "id_crosswalk.csv",
    "id_crosswalk.parquet",
    "audit.jsonl",
    "golden_records.csv",
    "validation_rules.yaml",
    "fk_candidates.csv",
    "temporal_windows.csv",
    "executive_summary.html",
    "compliance_readiness.html",
    "compliance/DPIA.md",
    "compliance/DPA.md",
    "compliance/annex_iv.json",
)


@pytest.fixture(scope="module")
def verified_run(tmp_path_factory) -> Path:
    """Run the real pipeline once; return the artefact directory."""
    out_dir = tmp_path_factory.mktemp("artefacts")
    env = dict(os.environ)
    # Keep any side-car (inference log) inside the tmp dir.
    env["MESH_OUT_DIR"] = str(out_dir)
    env["MESH_INFERENCE_LOG"] = str(out_dir / "inference_log.jsonl")
    env.pop("MESH_LLM_ENABLED", None)
    env.pop("MESH_DIGEST_SALT", None)

    proc = subprocess.run(
        [sys.executable, "-m", "mesh_silos", "verify", "--out-dir", str(out_dir)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"`mesh_silos verify` failed (exit {proc.returncode}).\n"
        f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )
    return out_dir


@pytest.fixture(scope="module")
def raw_values(verified_run: Path) -> dict[str, set[str]]:
    """Harvest the real row values out of the fixture just built."""
    fx = verified_run / "fixtures"
    emails: set[str] = set()
    phones: set[str] = set()
    dnis: set[str] = set()
    ibans: set[str] = set()
    nifs_pt: set[str] = set()

    con = sqlite3.connect(fx / "customers_es.sqlite")
    for d, e, t, i in con.execute("SELECT dni, email, telefono, iban FROM customers_es"):
        dnis.add(d)
        emails.add(e)
        phones.add(t)
        ibans.add(i)
    con.close()

    con = sqlite3.connect(fx / "customers_pt.sqlite")
    for n, e, t, i in con.execute("SELECT nif, email, telefone, iban FROM clientes_pt"):
        nifs_pt.add(n)
        emails.add(e)
        phones.add(t)
        ibans.add(i)
    con.close()

    import csv as _csv
    with (fx / "crm_export.csv").open(encoding="utf-8") as fh:
        for row in _csv.DictReader(fh):
            emails.add(row["contact_email"])
            phones.add(row["contact_phone"])
            dnis.add(row["contact_nif"])

    kyc = json.loads((fx / "kyc_records.json").read_text(encoding="utf-8"))
    for r in (kyc["records"] if isinstance(kyc, dict) else kyc):
        dnis.add(r["doc_number"])
        emails.add(r["email_contact"])
        phones.add(r["phone_e164"])

    # Nothing shorter than 6 characters is a useful probe — a short
    # "value" would match ordinary prose and turn the scan into noise.
    values = {
        "email": {v for v in emails if len(v) >= 6},
        "phone": {v for v in phones if len(v) >= 6},
        "nif_es": {v for v in dnis if len(v) >= 6},
        "nif_pt": {v for v in nifs_pt if len(v) >= 6},
        "iban": {v for v in ibans if len(v) >= 6},
    }
    for kind, vals in values.items():
        assert vals, f"fixture harvest for {kind} came back empty; scan would be vacuous"
    return values


def _artefact_files(out_dir: Path) -> list[Path]:
    """Every file the run emitted, minus the fixture INPUT silos."""
    return [
        p for p in sorted(out_dir.rglob("*"))
        if p.is_file() and "fixtures" not in p.relative_to(out_dir).parts
    ]


def test_the_scan_actually_covered_the_artefacts(verified_run: Path) -> None:
    """Anti-vacuity guard — the leak scan must have real files to read."""
    present = {
        str(p.relative_to(verified_run)).replace("\\", "/")
        for p in _artefact_files(verified_run)
    }
    missing = [a for a in REQUIRED_ARTEFACTS if a not in present]
    assert not missing, (
        f"verify did not emit {missing}; the raw-value scan below would be "
        f"asserting against a truncated artefact set. Present: {sorted(present)}"
    )


def test_no_artefact_contains_raw_row_data(verified_run: Path, raw_values) -> None:
    """Zero occurrences of any fixture row value, in ANY emitted file."""
    import pyarrow.parquet as pq

    leaks: dict[str, dict[str, int]] = {}
    scanned = 0

    for path in _artefact_files(verified_run):
        rel = str(path.relative_to(verified_run)).replace("\\", "/")
        if path.suffix == ".parquet":
            blobs = []
            for batch in pq.ParquetFile(path).iter_batches():
                blobs.append(" ".join(str(v) for v in batch.to_pydict().values()))
            text = "\n".join(blobs)
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
        scanned += 1
        hits = {
            kind: sum(text.count(v) for v in vals)
            for kind, vals in raw_values.items()
        }
        hits = {k: n for k, n in hits.items() if n}
        if hits:
            leaks[rel] = hits

    assert not leaks, (
        f"raw row data reached {len(leaks)} artefact(s): {leaks}. "
        f"The DPIA claims artefacts carry no row data."
    )
    assert scanned >= len(REQUIRED_ARTEFACTS), f"only scanned {scanned} file(s)"


def test_identifier_rationale_is_still_useful(verified_run: Path, raw_values) -> None:
    """The fix must not have emptied the rationale a reviewer reads.

    A rationale that says nothing is not a redaction, it is a deleted
    audit trail. For every IDENTIFIER record we require it to still name
    both columns and state the shared type, the PII class and the shape —
    i.e. everything a human needs to grade the pair — while carrying no
    row value.
    """
    graph = json.loads((verified_run / "weave.json").read_text(encoding="utf-8"))
    pairs = graph.get("pairs") or graph.get("by_promotion") or {}
    groups = pairs.values() if isinstance(pairs, dict) else [pairs]

    records = [
        e
        for group in groups
        for pair in group
        for e in pair.get("evidence", [])
        if e.get("worker_id") == "identifier_worker_v1"
        and e.get("evidence_type") == "IDENTIFIER"
    ]
    assert records, "no IDENTIFIER evidence at all — scan would be vacuous"

    for e in records:
        r = e["rationale"]
        extras = e.get("extras", {})
        assert r.strip(), "an IDENTIFIER rationale is empty; the reviewer has nothing"
        assert extras.get("left_column"), "IDENTIFIER extras lost the left column"
        assert extras.get("right_column"), "IDENTIFIER extras lost the right column"
        assert extras["left_column"] in r, "left column missing from rationale"
        assert extras["right_column"] in r, "right column missing from rationale"
        # The shared (or crossed) type must still be stated in prose.
        ctype = extras.get("ctype") or extras.get("left_ctype")
        assert ctype, f"IDENTIFIER extras lost the ctype: {extras}"
        assert ctype in r, "column type missing from rationale"
        # The discriminating statistics a grader checks.
        assert "pii=" in r, "PII class missing from rationale"
        assert "value length" in r, "value-length shape missing from rationale"
        # And nothing that looks like a row.
        assert not any(v in r for vals in raw_values.values() for v in vals), (
            f"rationale still carries a raw value: {r[:200]}"
        )


def test_map_tooltip_is_clean(verified_run: Path, raw_values) -> None:
    """The map renders the rationale into an SVG tooltip — check it too."""
    html = (verified_run / "map.html").read_text(encoding="utf-8", errors="replace")
    hits = [
        v for vals in raw_values.values() for v in vals if v in html
    ]
    assert not hits, f"map.html tooltip carries {len(hits)} raw value(s)"


def test_promotion_is_unchanged(verified_run: Path) -> None:
    """Redaction must not silently degrade matching (23 / 5, as before)."""
    graph = json.loads((verified_run / "weave.json").read_text(encoding="utf-8"))
    counts: dict[str, int] = {}
    for group in (graph.get("by_promotion") or {}).values():
        for pair in group:
            counts[pair["promotion"]] = counts.get(pair["promotion"], 0) + 1
    assert counts.get("MATCH") == 23, f"MATCH count changed: {counts}"
    assert counts.get("CANDIDATE_LIKELY") == 5, f"CANDIDATE_LIKELY changed: {counts}"