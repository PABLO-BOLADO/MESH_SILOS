"""The CSP/export match — the failure that made every page render blank.

Measured, while auditing v0.8.58: 12 of the 14 hashes in
`mesh_silos/backend/csp_hashes.json` matched nothing in the export being served. Next.js
writes a fresh build-id into every build, so the inline hydration bootstrap
changes bytes on every `npm run build`, and only `scripts/build_ui.py` rewrites
the hash file. Serving the stale pair makes `script-src` block that bootstrap:
React never hydrates and **every route stays on "Checking your session…"**.

There is no server-side symptom. `/healthz` answers 200, `/` answers 200, the
static files are served, and the only signal is a CSP violation in a browser
console. That is why the check exists in the launcher and why these tests
assert both directions — it warns on drift, and it stays silent on the real
export, so it cannot become noise that gets ignored.

The negative direction matters as much as the positive one: a warning that
fires on a correct installation is a warning an operator learns to scroll past,
and then the real one is missed too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mesh_silos.launcher import _csp_coverage_warning
from mesh_silos.security.csp import hashes_for_html, scan_export, uncovered_hashes

REPO = Path(__file__).resolve().parents[2]
EXPORT = REPO / "mesh_silos" / "frontend" / "out"
HASH_FILE = REPO / "mesh_silos" / "backend" / "csp_hashes.json"


# ---------------------------------------------------------------------------
# The hasher itself.
# ---------------------------------------------------------------------------


def test_inline_script_is_hashed_and_external_is_not():
    html = (
        '<script>window.__x = 1</script>'
        '<script src="/chunk.js"></script>'
        '<script type="module">boot()</script>'
    )
    hashes = hashes_for_html(html)
    assert len(hashes) == 2, "a script with src= must not be hashed"
    assert all(h.startswith("'sha256-") and h.endswith("'") for h in hashes)


def test_the_same_body_hashes_the_same_way():
    """Stable across runs — otherwise the committed file could never match."""
    one = hashes_for_html("<script>const a = 1</script>")
    two = hashes_for_html("<script>const a = 1</script>")
    assert one == two


def test_a_changed_body_changes_the_hash():
    """The property the whole mechanism rests on."""
    first = hashes_for_html("<script>build='abc'</script>")
    second = hashes_for_html("<script>build='xyz'</script>")
    assert first != second


def test_scan_reports_the_shape_the_hash_file_has(tmp_path):
    (tmp_path / "index.html").write_text("<script>a()</script>", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "index.html").write_text("<script>b()</script>", encoding="utf-8")
    result = scan_export(tmp_path)
    assert set(result) == {"html_files_scanned", "inline_scripts_found", "unique_hashes"}
    assert result["html_files_scanned"] == 2
    assert result["inline_scripts_found"] == 2
    assert len(result["unique_hashes"]) == 2


def test_uncovered_hashes_is_directional(tmp_path):
    """Only what is missing from the policy counts, never the other way."""
    (tmp_path / "index.html").write_text("<script>real()</script>", encoding="utf-8")
    present = scan_export(tmp_path)["unique_hashes"]
    assert uncovered_hashes(tmp_path, present) == []
    assert uncovered_hashes(tmp_path, []) == present
    # A policy hash with no matching script is stale, not a problem to report:
    # it blocks nothing. Reporting it would flag every rebuild.
    assert uncovered_hashes(tmp_path, present + ["'sha256-" + "A" * 43 + "='"]) == []


# ---------------------------------------------------------------------------
# The startup check.
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not EXPORT.is_dir(), reason="UI export not staged")
def test_the_real_export_is_covered_so_the_check_stays_silent():
    """The gate that matters. If this fails, the shipped UI is broken."""
    assert _csp_coverage_warning(EXPORT) is None, (
        "the loaded CSP does not cover the export being served — every page "
        "would render 'Checking your session…'. Run:\n"
        "  python scripts/build_ui.py --stage-only"
    )


def test_drift_is_reported_and_names_the_fix(tmp_path, monkeypatch):
    """A doctored export must produce the message, with the command in it."""
    export = tmp_path / "out"
    export.mkdir()
    (export / "index.html").write_text(
        "<script>window.__next_bootstrap = 'a-new-build-id'</script>",
        encoding="utf-8",
    )

    # Point the backend's loaded hashes at something that cannot match.
    import mesh_silos.backend.app as app_module

    monkeypatch.setattr(app_module, "_CSP_SCRIPT_HASHES", ["'sha256-" + "B" * 43 + "='"])

    message = _csp_coverage_warning(export)
    assert message is not None
    assert "1 of 1" in message, "the count must name how many scripts are blocked"
    assert "scripts/build_ui.py --stage-only" in message, (
        "the message must name the command that fixes it"
    )


def test_an_empty_policy_is_not_reported_as_drift(tmp_path, monkeypatch):
    """An absent `csp_hashes.json` degrades to the stricter policy on purpose.

    `mesh_silos/backend/app.py::_load_csp_script_hashes` returns `[]` when the file is
    missing, and the documented behaviour is to stand on `script-src 'self'`
    rather than silently add `unsafe-inline`. That is a different failure with
    a different fix, so this check must not claim drift.
    """
    export = tmp_path / "out"
    export.mkdir()
    (export / "index.html").write_text("<script>x()</script>", encoding="utf-8")

    import mesh_silos.backend.app as app_module

    monkeypatch.setattr(app_module, "_CSP_SCRIPT_HASHES", [])
    assert _csp_coverage_warning(export) is None


def test_it_never_raises_on_startup(tmp_path, monkeypatch):
    """A launcher that dies because it could not measure a UI is worse than one
    that starts and says nothing."""
    monkeypatch.setattr(
        "mesh_silos.security.csp.scan_export",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert _csp_coverage_warning(tmp_path) is None


@pytest.mark.skipif(not HASH_FILE.is_file(), reason="no committed hash file")
def test_the_committed_hash_file_is_well_formed():
    """The backend only accepts well-formed sha256 expressions, and anything
    else it drops. A malformed file would silently weaken the policy."""
    import json

    from mesh_silos.security.csp import SHA256_EXPRESSION_RE

    data = json.loads(HASH_FILE.read_text(encoding="utf-8"))
    hashes = data.get("unique_hashes") or []
    assert hashes, "the committed hash file is empty"
    for h in hashes:
        assert SHA256_EXPRESSION_RE.fullmatch(h), f"malformed source expression: {h}"


@pytest.mark.skipif(not EXPORT.is_dir(), reason="UI export not staged")
def test_the_staged_export_is_complete():
    """A partial export (a failed build that still wrote index.html) is worse
    than none: the launcher mounts it and serves a broken page."""
    for required in ("index.html", "login/index.html", "map/index.html", "_next/static"):
        assert (EXPORT / required).exists(), f"staged export is missing {required}"


def test_the_scan_is_fast_enough_for_the_startup_path():
    """It runs inside every `python -m mesh_silos`, so it cannot be expensive.

    Not a micro-benchmark: a guard that takes a second on startup is one
    somebody removes.
    """
    import time

    if not EXPORT.is_dir():
        pytest.skip("UI export not staged")
    start = time.perf_counter()
    scan_export(EXPORT)
    assert time.perf_counter() - start < 1.0
