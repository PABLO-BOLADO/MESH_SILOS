"""Compliance generators — DPIA / DPA / EU AI Act Annex IV / ENS report.

Each generator renders a structured document from the project state,
the orchestrator's evidence graph and a Knowledge Framework (if
present). Documents are produced as both Markdown (human-readable)
and JSON (machine-readable for downstream tooling).

The generators never phone home — every claim is sourced from the
local evidence graph and the in-process state. An auditor can
inspect the chain by following SHA-256 hashes from
``artefacts.sha256`` to the per-decision ``Evidence`` record.

## Claim honesty (v0.7.6)

An audit found this bundle asserting, in the present tense, two controls
the product does not implement — AES-256-GCM encryption at rest, and a
``mesh_silos wipe`` command — while ``annex_iv.json`` in the same directory
said "planned Sprint 0.2". One document lied and its sibling told the
truth, which is the worst possible state for a tool whose whole purpose
is to be believed by a DPO.

So the rule here is mechanical rather than editorial:

* :data:`VERIFIED_CONTROLS` is the **allow-list**. A control may be
  written in the present tense only if it appears here, with the
  file:line that implements it.
* :data:`NOT_IMPLEMENTED` holds the statutory controls MESH_SILOS does *not*
  implement. They are rendered with the same "planned Sprint 0.2"
  wording Annex IV already used, and they stay in the document: a
  requirement that disappears from the report is a requirement nobody
  ever implements.
* Anything a document cannot measure is reported as **not assessed**,
  never as a green tick.

``tests/unit/test_compliance_claims.py`` walks the rendered bundle and
fails if a claim outside the allow-list is asserted, if a not-implemented
control is stated as present, or if any ``silos <subcommand>`` mentioned
in the prose is not a real subcommand.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core import STRONG_EVIDENCE, CandidatePair, EvidenceType
from ..i18n import t
from .identity import CONTROLLER_PLACEHOLDER, project_name

# ---------------------------------------------------------------------------
# Claim registry — the single place that decides what may be asserted.
# ---------------------------------------------------------------------------

#: Wording used for every control that is required by law but absent from
#: the code base. Kept as a constant so the DPIA, the DPA and Annex IV
#: cannot drift apart and contradict each other again.
PLANNED = "planned Sprint 0.2 — not implemented"

#: Controls these documents may assert as implemented, each mapped to the
#: mechanism that backs it. If a claim is not in here, it does not get
#: written in the present tense.
VERIFIED_CONTROLS: dict[str, str] = {
    "read_only_silos": (
        "Read-only is enforced in independent layers, and the layer named "
        "here was not sufficient alone. SQLite silos are opened "
        "`file:<path>?mode=ro` "
        "(`mesh_silos/connectors/sqlite_connector.py:66`), but `mode=ro` covers "
        "the *main* database only: on that same handle `ATTACH` opens a "
        "second database read-write, and CREATE/INSERT/COMMIT through it "
        "wrote a new file on disk (measured), with a relative path "
        "resolving outside the silo directory entirely. The connector's "
        "handle is therefore a read-only connection that refuses every "
        "statement before SQLite parses it, and SQL-backed silos raise "
        "`ReadOnlyViolationError` from a `before_cursor_execute` hook "
        "(`mesh_silos/connectors/sqlalchemy_connector.py:592`); the DuckDB "
        "connector opens the file with the engine's own guard "
        "(`mesh_silos/connectors/duckdb_connector.py:168`), so a write raises "
        "inside DuckDB rather than being classified here; SQLite-backed "
        "engines additionally open `mode=ro`. That hook's PRAGMA "
        "allow-list matches introspection names only, and **a PRAGMA that "
        "assigns a value is refused whatever its name** — a name-only list "
        "let `journal_mode=WAL` and `user_version=42` rewrite the customer "
        "silo's header, observed as a sha256 change. The file connectors "
        "(CSV / JSON / Parquet) have no write path to guard at all. "
        "`ReadOnlyError` (`mesh_silos/connectors/base.py:9`) is the *declared* "
        "contract every connector must honour "
        "(`mesh_silos/connectors/base.py:107`) — no connector in the tree "
        "currently raises it, because each one is closed by a stronger "
        "mechanism instead. CLI commands open silos read-only and write "
        "only under `--out-dir`."
    ),
    "air_gap": (
        "`mesh_silos/security/air_gap.py:421` patches `socket.create_connection`, "
        "`socket.socket.connect`, `connect_ex`, `socket.sendto` and "
        "`socket.sendmsg` (loopback and `AF_UNIX` excepted), plus "
        "`getaddrinfo`. `probe()` (`mesh_silos/security/air_gap.py:612`) exercises "
        "the **live** callables - `create_connection`, `socket.connect`, "
        "`getaddrinfo`, UDP `socket.sendto` - and only an `AirGapViolation` "
        "counts as blocked, so the honest answer can be `no`. `connect_ex` and "
        "`sendmsg` are patched but not probed (structural only; `sendmsg` is "
        "absent on Windows). `gethostbyname*`, `gethostbyaddr` and "
        "`getnameinfo` remain unpatched: they can resolve but cannot "
        "transmit. `$MESH_ALLOW_NETWORK=1` is reported, never hidden."
    ),
    "signed_audit_log": (
        "`mesh_silos/compliance/signed_audit_log.py:128` signs each entry with "
        "Ed25519 and chains `sha256(json + \"\\n\" + signature)`. The signing "
        "key is generated per process unless `$MESH_AUDIT_PRIVATE_KEY_PEM` is "
        "set (`mesh_silos/compliance/signed_audit_log.py:61`) — an ephemeral key "
        "still detects tampering, but only by whoever holds the public key "
        "printed in the record."
    ),
    "artefact_manifest": (
        "`mesh_silos/cli.py:1428` writes `artefacts.sha256` over the artefact list "
        "declared at `mesh_silos/cli.py:1398`. The compliance bundle itself is *not* "
        "in that list: each document stamps its generation time and the DPIA hashes "
        "its own contents, so a manifest covering them would differ on every run "
        "and certify nothing. The rule is stated in the code, at "
        "`mesh_silos/outputs/artefact_set.py:141` (`NOT_HASHED`), rather than left "
        "in a comment."
    ),
    "signature_cache": (
        "`mesh_silos/profilers/cache.py` fingerprints each source file as "
        "`(mtime_ns, sha256)` and keys the profile cache on that pair, so a "
        "changed source is re-profiled and an unchanged one is not. Since "
        "v0.8.67 it is **on by default** (`out/cache.sqlite`; `--no-cache` opts "
        "out) and its payloads are **encrypted** — see "
        "`profile_cache_encryption`. Measured against the shipped fixtures: 35 "
        "columns of 20 000 rows went from 5.8 s to 0.13 s on the second pass, "
        "and the 4 800 columns of a 300-table silo from 0.81 s to 0.58 s. "
        "It is an optimisation, not a control. It was also inert until v0.8.18: "
        "the SQLite connection was opened without `check_same_thread=False`, so "
        "every call from the orchestrator's thread pool raised `ProgrammingError` "
        "and the surrounding `except Exception: pass` swallowed it -- zero rows "
        "written and zero read, for the whole life of the feature."
    ),
    "profile_cache_encryption": (
        "Profile payloads are written **encrypted, AES-256-GCM**, under a key "
        "stretched per purpose with HKDF-SHA256 "
        "(`mesh_silos/security/at_rest.py::AtRestCipher`). A profile is not statistics: it "
        "carries `sample_values` verbatim plus `min_lex`/`max_lex`, so the cache "
        "file held real emails, NIFs and IBANs in cleartext from its "
        "introduction until v0.8.67. The key comes from `$MESH_AT_REST_KEY`, "
        "`$MESH_AT_REST_KEY_FILE` or a generated `$MESH_KEYS_DIR/at-rest.key` "
        "restricted to its owner (`mesh_silos/security/permissions.py::restrict_file`); with "
        "no key configured the payloads are written in cleartext and that fact "
        "is logged once, and `GET /healthz` reports which of the two states is "
        "in force. **Limit, stated rather than implied:** the key sits beside "
        "the data, so this protects a copied file, a backup and an accidental "
        "publication — not an attacker who already reads the whole directory."
    ),
    "payroll_exclusion": (
        "`EXCLUDED_PATTERNS` (`mesh_silos/core.py:84`) flags a payroll-class header; "
        "`mesh_silos/profilers/pii.py:31` maps the match to `PII.PAYROLL`; "
        "`CandidatePair.promotion` short-circuits to `EXCLUDED` "
        "(`mesh_silos/core.py:429`) whatever the other evidence says. Detection is "
        "**header-based**: a payroll column with an uninformative header is "
        "not detected."
    ),
    "art9_blocking": (
        "`SPECIAL_PATTERNS` (`mesh_silos/core.py:116`) → `PII.SPECIAL` "
        "(`mesh_silos/profilers/pii.py:36`) → promotion `REDUCED` "
        "(`mesh_silos/core.py:431`). The artefact writers receive the promoted "
        "subset (`mesh_silos/cli.py:975`), so a `REDUCED` pair's column *header* "
        "never reaches one. The compliance documents are the exception and are "
        "reasoned: `write_compliance_documents` hands them the full pair list, "
        "because the counts they print of withheld pairs would otherwise be "
        "structural zeros, and no generator reads `.column` — only promotion "
        "counts and silo names. They are blocked, *not* pseudonymised."
    ),
    "promotion_rules": (
        "`STRONG_EVIDENCE` / `MEDIUM_EVIDENCE` / `NEGATIVE_EVIDENCE` are declared "
        "at `mesh_silos/core.py:193-225` and applied in `CandidatePair.promotion` "
        "(`mesh_silos/core.py:415`). MATCH requires strong evidence "
        "(IDENTIFIER, FK_STRUCTURAL, VALUE_OVERLAP) or a local-LLM SEMANTIC "
        "verdict corroborated by at least one algorithmic medium "
        "(`mesh_silos/core.py:461`)."
    ),
    "backend_rbac": (
        "`VALID_ROLES = (steward, engineer, reviewer, auditor)` "
        "(`mesh_silos/backend/auth.py:94`) and the single-source role × endpoint matrix at "
        "`mesh_silos/backend/auth.py:738`, enforced by `require_role()` and regression-"
        "tested cell by cell. Applies to the **HTTP backend only** — the CLI "
        "has no authentication of any kind."
    ),
    "in_process_metrics": (
        "`mesh_silos/backend/observability.py:104` keeps in-process counters "
        "(`http_requests_total`, `reasoner_calls_total`, `connector_open_total`) "
        "served at `GET /metrics`. In-memory only: nothing is persisted across "
        "restarts and no failed-job counter exists."
    ),
    "eupl_licence": "The repository ships `LICENSE` (EUPL-1.2) and declares the same licence in `pyproject.toml`.",
    "knowledge_framework": (
        "`FrameworkWorker` (`mesh_silos/matching/workers/framework_worker.py:42`) "
        "reads the analyst's draft written by `POST /api/intake/save` "
        "(`mesh_silos/backend/app.py::save_intake`), resolves the `entidades_criticas` / "
        "`identificadores_esperados` map "
        "(`mesh_silos/matching/workers/framework_worker.py:122`) and emits "
        "`FRAMEWORK_GUIDED` strong evidence "
        "(`mesh_silos/matching/workers/framework_worker.py:264`). It is wired into "
        "the default worker set (`mesh_silos/matching/workers/pipeline.py:54`). "
        "**Precondition:** it emits nothing unless "
        "`data/intake/framework.yml` exists, so a project that never ran the "
        "intake classifies exactly as it did before v0.8.0 — the framework is "
        "an input to classification, never a substitute for it."
    ),
}

#: Statutory controls MESH_SILOS does **not** implement. Rendered with
#: :data:`PLANNED`; never asserted in the present tense.
NOT_IMPLEMENTED: dict[str, str] = {
    "encryption_at_rest": (
        "**RGPD Art. 32(1)(a) / Art. 28(3)(c) — required, not implemented for "
        "the payloads themselves.** MESH_SILOS never copies a silo's rows: the "
        "connectors read a source in place, so a silo's own bytes are encrypted "
        "by the Controller's volume or full-disk encryption, outside this "
        "product. The one store the product *does* write that contains row "
        "content is the profile cache, and that is encrypted since v0.8.67 "
        "(`mesh_silos/security/at_rest.py::get_cipher`, AES-256-GCM) — recorded separately "
        "as `profile_cache_encryption`. Emitted artefacts carry column *names* "
        "and pair metadata rather than values, and land in cleartext, so volume "
        "encryption is still required for them. "
        f"Full-disk encryption of silo payloads is {PLANNED}."
    ),
    "secure_erasure": (
        "**RGPD Art. 17 and Art. 28(3)(g) — required, not implemented.** There "
        "is no `mesh_silos wipe` subcommand: `python -m mesh_silos --help` lists "
        "`init, silo, inspect, weave, export, map, demos, fixtures, "
        "check-air-gap, model, verify, train`. Derived state is removed by the "
        "operator deleting `out/` by hand — no secure overwrite, no key "
        "destruction, no registry of what a run created. An optional "
        "fine-tuned model (`mesh_silos train merge`) and the profile cache "
        "`out/cache.sqlite` are removed by the same manual step."
    ),
    "rbac_on_cli": (
        "**RGPD Art. 32(1)(b) — required, not implemented for the CLI.** "
        "Role-based access control exists in the HTTP backend "
        "(`mesh_silos/backend/auth.py:94`, `mesh_silos/backend/auth.py::require_role`), "
        "but `mesh_silos weave`, "
        "`mesh_silos verify` and `mesh_silos export` authenticate nobody and authorise "
        "nothing: anyone with filesystem access to a silo can run them."
    ),
    "pseudonymisation": (
        "**RGPD Art. 32(1)(a) / Art. 4(5) — required, not implemented.** "
        "Art. 9 columns are blocked from promotion "
        "(`REDUCED`); they are not pseudonymised. No pseudonymisation routine "
        "exists anywhere in the code base, so the only available mitigation is "
        "exclusion."
    ),
}


def _control_register() -> dict[str, dict[str, str]]:
    """Machine-readable ``{key: {status, evidence}}`` for the whole bundle.

    The DPIA renders it as a table and ``annex_iv.json`` carries it under
    §7 (Cybersecurity), so a machine consumer can check a claim without
    parsing prose.
    """
    reg: dict[str, dict[str, str]] = {}
    for key, ev in VERIFIED_CONTROLS.items():
        reg[key] = {"status": "implemented", "evidence": ev}
    for key, why in NOT_IMPLEMENTED.items():
        reg[key] = {"status": "not_implemented", "evidence": why}
    return reg


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------

_DIGEST_PLACEHOLDER = "__SHA256_PLACEHOLDER__"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(payload: str | bytes) -> str:
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _seal(body: str) -> str:
    """Replace the digest placeholder with the SHA-256 of the body.

    The digest covers the document with the digest field set to
    :data:`_DIGEST_PLACEHOLDER`, so anyone can recompute it. v0.7.5 hashed
    ``_now_iso()`` instead — the timestamp — and printed
    "any modification invalidates the SHA-256 above" underneath it, which
    was an integrity claim the document could not honour.

    Only the first occurrence is substituted: the second one explains the
    recipe and must keep naming the literal placeholder.
    """
    return body.replace(_DIGEST_PLACEHOLDER, _sha256(body), 1)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _licence_path() -> Path:
    return _repo_root() / "LICENSE"


def _has_licence() -> bool:
    try:
        return _licence_path().is_file()
    except OSError:
        return False


def _air_gap_facts() -> dict[str, Any]:
    """Live air-gap posture. Never guesses; never raises.

    The guard is installed first when it is not already in place, so the
    probe tests the control MESH_SILOS actually ships rather than a process
    that simply never guarded anything.
    """
    from ..security import air_gap

    try:
        installed = air_gap.install_air_gap_guard()
        report = air_gap.probe()
    except Exception as exc:  # noqa: BLE001 — a probe must not break the bundle
        return {
            "status": "not assessed",
            "detail": f"the air-gap probe could not run ({type(exc).__name__}: {exc})",
            "blocked": None,
            "escapees": [],
            "guard_installed": None,
            "evidence": "mesh_silos/security/air_gap.py:612 (probe)",
        }
    if report.blocked:
        status, detail = "verified", report.detail
    else:
        status = "NOT ENFORCED"
        detail = report.detail
    return {
        "status": status,
        "detail": detail,
        "blocked": report.blocked,
        "escapees": list(report.escapees),
        "guard_installed": bool(installed and report.guard_installed),
        "evidence": "mesh_silos/security/air_gap.py:612 (probe) — live callables, "
                    "only an AirGapViolation counts as blocked",
    }


def _signed_audit_facts(out_dir: Path) -> dict[str, Any]:
    """Verify the signed audit log this run produced, if there is one.

    ``mesh_silos verify`` writes ``<out>/audit.jsonl`` before the bundle, so
    the compliance documents live one level below it.
    """
    candidates = [Path(out_dir).parent / "audit.jsonl", Path(out_dir) / "audit.jsonl"]
    log_path = next((p for p in candidates if p.is_file()), None)
    if log_path is None:
        return {
            "status": "not assessed",
            "detail": "no signed audit log found next to this bundle "
                      "(expected audit.jsonl in the parent output directory)",
            "entries": 0,
            "chain_intact": None,
            "anchored": None,
            "path": None,
        }
    try:
        import os as _os

        from .signed_audit_log import SignedAuditLog

        log = SignedAuditLog(log_path)
        # v0.8.36: verify against the configured anchor when there is
        # one. Previously the check read the public key out of the record
        # it was verifying, so a fully re-signed chain reported "verified"
        # -- and this is the block that publishes the ENS integrity
        # control. With no anchor configured the result is genuine
        # internal consistency but NOT proof of custody, and the status
        # says so rather than implying otherwise.
        anchor = _os.environ.get("MESH_AUDIT_PUBLIC_KEY_HEX", "").strip() or None
        ok, n = log.verify(expected_pub=anchor)
        anchored = bool(anchor)
        if not ok:
            status, detail = "BROKEN CHAIN", (
                f"{n} entr{'y' if n == 1 else 'ies'}; signature + hash chain "
                f"did NOT verify" + ("" if anchored else " (no anchor configured)")
            )
        elif anchored:
            status, detail = "verified (anchored)", (
                f"{n} entr{'y' if n == 1 else 'ies'}; signature + hash chain "
                f"verified against the pinned public key"
            )
        else:
            status, detail = "verified (self-consistent only)", (
                f"{n} entr{'y' if n == 1 else 'ies'}; internal consistency "
                f"verified, but NO anchor: whoever can write this file can "
                f"re-sign it. Set MESH_AUDIT_PUBLIC_KEY_HEX to make this "
                f"a custody claim."
            )
        return {
            "status": status,
            "detail": detail,
            "entries": n,
            "chain_intact": bool(ok),
            "anchored": anchored,
            "path": str(log_path),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "not assessed",
            "detail": f"the signed audit log could not be verified "
                      f"({type(exc).__name__}: {exc})",
            "entries": 0,
            "chain_intact": None,
            "path": str(log_path),
        }


def _inference_log_facts(out_dir: Path) -> dict[str, Any]:
    """Summarise the SLM inference log this run produced, if any.

    MASTER §2.8: the reasoner's decisions must be logged (input hash,
    prompt, output, model version, impact). The log is written next to
    the audit log by ``mesh_silos/slm/reasoner.py``, so it is looked for in
    the same places as ``audit.jsonl``.

    Mirrors :func:`_signed_audit_facts` deliberately — an auditor
    should not have to learn two shapes of "was this run's evidence
    sound?".
    """
    candidates = [
        Path(out_dir).parent / "inference_log.jsonl",
        Path(out_dir) / "inference_log.jsonl",
    ]
    log_path = next((p for p in candidates if p.is_file()), None)
    if log_path is None:
        return {
            "status": "no inferences recorded",
            "detail": (
                "no inference_log.jsonl next to this bundle — expected it "
                "in the parent output directory when the SLM reasoner ran"
            ),
            "inferences": 0,
            "runs": 0,
            "chain_intact": None,
            "models": [],
            "path": None,
            "entries": [],
        }
    try:
        from ..slm.inference_log import InferenceLog

        log = InferenceLog(log_path)
        s = log.summary()
        return {
            "status": "verified" if s["chain_intact"] else "BROKEN CHAIN",
            "detail": (
                f"{s['inferences']} inference(s) across {s['runs']} run(s); "
                f"Ed25519 signature + SHA-256 chain "
                f"{'verified' if s['chain_intact'] else 'did NOT verify'}"
            ),
            "inferences": s["inferences"],
            "runs": s["runs"],
            "chain_intact": s["chain_intact"],
            "models": s["models"],
            "path": str(log_path),
            "entries": list(log.inferences()),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "not assessed",
            "detail": f"the inference log could not be verified ({type(exc).__name__}: {exc})",
            "inferences": 0,
            "runs": 0,
            "chain_intact": None,
            "models": [],
            "path": str(log_path),
            "entries": [],
        }


def _promoted_has_evidence(pairs: list[CandidatePair], promo: str, *types: EvidenceType) -> int:
    """How many pairs promoted to ``promo`` carry at least one of ``types``."""
    return sum(
        1 for p in pairs
        if p.promotion == promo and any(e.evidence_type in types for e in p.evidence)
    )


def _risk_status(pairs: list[CandidatePair], promo: str, *types: EvidenceType) -> tuple[str, str]:
    """Derive a risk status from the run instead of colouring it by hand.

    Used for the "must never be promoted" risks: any pair that reaches
    ``promo`` while still carrying one of ``types`` is a stop-the-line
    FAIL, and their presence is the FAIL condition.

    Returns ``(status, reason)``; the reason is printed next to the status.
    """
    labels = " / ".join(t.value for t in types)
    n = _promoted_has_evidence(pairs, promo, *types)
    if n == 0:
        return "OK", f"no {promo} pair carries {labels} evidence"
    return "FAIL", f"{n} {promo} pair(s) carry {labels} evidence"


def _reidentification_status(pairs: list[CandidatePair]) -> tuple[str, str]:
    """Re-identification risk, read as a control rather than as evidence.

    Carrying IDENTIFIER evidence is the *desired* state for a MATCH — so
    the check is inverted relative to :func:`_risk_status`. What matters
    is whether every MATCH rests on STRONG evidence, or whether any pair
    was promoted on weaker grounds (a SEMANTIC verdict, or shape alone).
    """
    matches = [p for p in pairs if p.promotion == "MATCH"]
    if not matches:
        return "NOT ASSESSED", "no MATCH pair was promoted on this run"
    weak = [p for p in matches if not any(e.evidence_type in STRONG_EVIDENCE for e in p.evidence)]
    if not weak:
        return (
            "OK",
            f"all {len(matches)} MATCH pair(s) rest on STRONG evidence "
            f"({' / '.join(sorted(t.value for t in STRONG_EVIDENCE))})",
        )
    return (
        "ATTENTION",
        f"{len(weak)} of {len(matches)} MATCH pair(s) were promoted without "
        f"STRONG evidence — check whether an LLM SEMANTIC verdict carried them",
    )


def _register_table() -> str:
    """The claim register as a Markdown table — the DPIA's audit trail."""
    reg = _control_register()
    rows = []
    for key in sorted(reg):
        item = reg[key]
        if item["status"] == "implemented":
            claim, ev = "implemented", item["evidence"]
        else:
            claim, ev = "**required, not implemented**", NOT_IMPLEMENTED[key]
        rows.append(f"| `{key}` | {claim} | {ev} |")
    return "\n".join(rows)


# ---------------------------------------------------------------------------
# DPIA (Data Protection Impact Assessment) — RGPD Article 35.
# ---------------------------------------------------------------------------


def write_dpia(
    project: Any,
    pairs: list[CandidatePair],
    out_dir: Path,
    *,
    knowledge_framework: dict | None = None,
) -> Path:
    """Render the Article 35 DPIA.

    The ``**Project**`` line comes from :func:`mesh_silos.compliance.identity.
    project_name`, which renders a visible marker when no name was supplied.
    It used to print the literal ``default``, which read as a project genuinely
    called "default" rather than as a missing value.
    """
    """Render a DPIA in Markdown.

    Sections follow AEPD's template. Every control is either verified
    (with the file:line that implements it) or explicitly reported as
    required-but-absent; nothing is asserted because it reads well.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "DPIA.md"

    n_total = len(pairs)
    n_match = sum(1 for p in pairs if p.promotion == "MATCH")
    n_excluded = sum(1 for p in pairs if p.promotion == "EXCLUDED")
    n_reduced = sum(1 for p in pairs if p.promotion == "REDUCED")
    silos = sorted({ref.silo for p in pairs for ref in (p.left, p.right)})

    # -- derived risk statuses -------------------------------------------
    ident_status, ident_why = _reidentification_status(pairs)
    payroll_status, payroll_why = _risk_status(pairs, "MATCH", EvidenceType.EXCLUSION)
    special_status, special_why = _risk_status(pairs, "MATCH", EvidenceType.SPECIAL)
    air_gap = _air_gap_facts()
    air_status = air_gap["status"]

    generated = _now_iso()

    body = f"""# {t('compliance.titles.dpia')}
*Article 35 RGPD · LOPDGDD §77*

- **Project**: {project_name(project)}
- **Generated**: {generated}
- **SHA-256 (this document)**: `{_DIGEST_PLACEHOLDER}` — SHA-256 of this file
  with the digest field set to the literal `{_DIGEST_PLACEHOLDER}`.
- **Silos in scope**: {len(silos)} ({", ".join(silos) if silos else "none"})
- **Pairs assessed**: {n_total} (MATCH={n_match}, EXCLUDED={n_excluded}, REDUCED={n_reduced})

## 0. How to read this document

Every technical claim below is one of two things:

* **verified** — implemented, with the file and line that implements it;
* **required, not implemented** — demanded by a regulation, absent from the
  code, and named as such.

Section 6 is the full register, and `annex_iv.json` carries the same list
under §7 as `control_register`. A control that this document cannot
measure is reported as **not assessed**, not as a pass.

## 1. Description of the processing

MESH_SILOS reads from {len(silos)} user-controlled silo(s) to produce a
*virtual* mapping — joins, hierarchies, translation tables, validation
rules and golden records — exported as CSV / Parquet / SQL / dbt /
Neo4j / Power BI / Tableau / Looker artefacts.

What "virtual" means precisely, because the boundary matters:

* the artefacts carry **column-level metadata** — silo, asset, column,
  inferred type, PII level, evidence types and scores — never row data;
* the tool never executes anything in the user's infrastructure;
* the tool never phones home, subject to the air-gap result in §3.

Scope limit: `write_translation_tables()`
(`mesh_silos/outputs/real_artefacts.py:90`) **can** emit sampled source values
into CSV when a caller supplies a `fetch_values` provider. No shipped CLI
path does (`mesh_silos/cli.py:974`, `:1361` are the two call sites, and both
pass two arguments), so `mesh_silos verify` and `mesh_silos export`
write metadata only. An integrator who passes a provider inherits the
obligation to treat those CSVs as personal data.

## 2. Necessity & proportionality

The tool's purpose is to consolidate reporting across internal silos
without buying a datalake or running a multi-year MDM project. The
proportionality test rests on:

* the orchestrator is **read-only** on user data — SQLite silos are opened
  `mode=ro` and SQL-backed silos are refused by a statement hook
  (`VERIFIED_CONTROLS.read_only_silos`);
* payroll-class columns are **hard-excluded** from promotion
  (`VERIFIED_CONTROLS.payroll_exclusion`) — detection is header-based, which
  is a detection limit, not a guarantee;
* Art. 9 categories are **blocked** from promotion
  (`VERIFIED_CONTROLS.art9_blocking`). They are **not** pseudonymised; exclusion is a weaker measure than pseudonymisation (see §5).

## 3. Risks to data subjects

Status is derived from this run, not asserted:

* **OK** — the control held on this run.
* **ATTENTION** — a promoted pair rests on weaker evidence than intended;
  a human should look at the named pairs.
* **FAIL** — a pair was promoted while carrying evidence that must block
  promotion (payroll, Art. 9). Stop-the-line, not a formatting nit.
* **NOT ASSESSED** — nothing on this run settles the question.

| Risk | Mitigation | Status | Derived from |
|---|---|---|---|
| Re-identification via JOINed identifiers | MATCH requires STRONG evidence (IDENTIFIER / FK_STRUCTURAL / VALUE_OVERLAP) or an LLM verdict corroborated by ≥1 algorithmic medium | {ident_status} | {ident_why} |
| Payroll disclosure | `EXCLUDED_PATTERNS`; promotion short-circuits to `EXCLUDED` | {payroll_status} | {payroll_why} ({n_excluded} pair(s) excluded this run) |
| Special-category (Art. 9) disclosure | `SPECIAL_PATTERNS` → promotion `REDUCED`, never promoted | {special_status} | {special_why} ({n_reduced} pair(s) reduced this run) |
| Outbound network exfiltration | Air-gap guard, probed live at generation time | {air_status} | {air_gap["detail"]} |

Not covered by this table: an LLM SEMANTIC verdict can promote a pair on
its own when one algorithmic medium corroborates it
(`mesh_silos/core.py:461`). That is a real re-identification path and it is
**not** measured here.

## 4. Measures envisaged

**Implemented** (evidence in §6):

* read-only silo access; `mesh_silos weave` / `verify` / `export` write only
  under `--out-dir`;
* profile cache keyed on `(mtime_ns, sha256)` — a changed source is
  re-profiled;
* Ed25519-signed, hash-chained audit log written per promoted pair;
* `artefacts.sha256` manifest over the artefact list declared in
  `mesh_silos/cli.py:1398` — the compliance bundle is **not** in that list, and
  `mesh_silos/outputs/artefact_set.py:141` gives the reason;
* role-based access control in the HTTP backend (not in the CLI);
* the analyst's Knowledge Framework draft is consumed by
  `FrameworkWorker` as `FRAMEWORK_GUIDED` strong evidence — but only when
  `data/intake/framework.yml` exists, so it is an input to classification
  and never a substitute for the profilers.

**Organisational** — the operator runs the orchestrator on a hardened
workstation or container. Until §5's at-rest control ships, encryption is
**not** MESH_SILOS's job: it must come from volume-level encryption applied by
the Controller.

## 5. Safeguards — Art. 32 requirements, implemented or not

{chr(10).join("* " + NOT_IMPLEMENTED[k] for k in ("encryption_at_rest", "secure_erasure", "rbac_on_cli", "pseudonymisation"))}

Art. 32's other measures are not complete either. **Availability and
integrity** are only partially covered, by the signed audit chain and the
SHA-256 manifest. **The ability to restore availability** (RGPD Art.
32(1)(c), (d)) is not implemented at all: there is no backup or restore
path in the product.

## 6. Claim register

Every control asserted anywhere in this bundle, and what backs it.

| Control | Status | Evidence / basis |
|---|---|---|
{_register_table()}

## 7. Annex

* **Processing inventory**: every `Evidence` record hangs off a
  `CandidatePair`, and every pair references its originating columns by
  `(silo, asset, column)` — so any promotion can be walked back to the
  column it came from.
* **Transfers outside the EEA**: none by the tool itself. This rests on
  the air-gap result in §3 (**{air_status}** in this run) and assumes
  `$MESH_ALLOW_NETWORK` is not set. Cloud warehouse silos
  (`mesh_silos/connectors/cloud.py`) are read from the Controller's own
  accounts, so their residency follows the account, not this document.
* **Silo manifest**: not emitted. `mesh_silos verify` does not write
  `silo_manifest.json`; the inventory above is the substitute.

---

**Reviewer**: ______________________  **Date**: ______________

*This document is auto-generated from the local evidence graph. Recompute
the SHA-256 above to detect modification.*
"""
    out.write_text(_seal(body), encoding="utf-8")
    return out


# ---------------------------------------------------------------------------
# DPA (Data Processing Agreement) — RGPD Article 28.
# ---------------------------------------------------------------------------


def write_dpa(
    project: Any,
    out_dir: Path,
    *,
    controller: str = CONTROLLER_PLACEHOLDER,
    processor: str = "PABLO-BOLADO",
) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "DPA.md"
    air_gap = _air_gap_facts()

    body = f"""# {t('compliance.titles.dpa')}
*RGPD Article 28*

- **Controller**: {controller}
- **Processor**: {processor}
- **Subject matter**: local execution of the MESH_SILOS orchestrator against
  the Controller's data silos.
- **Duration**: as long as the Controller maintains a MESH_SILOS project.
- **Generated**: {_now_iso()}

## 1. Subject matter & duration

The Processor executes MESH_SILOS on the Controller's infrastructure
under the Controller's sole authority. The tool ships an air-gap guard
that closes every egress vector CPython exposes, with a documented,
**reported** escape hatch (`$MESH_ALLOW_NETWORK=1`).

At generation time the live probe answered: **{air_gap["status"]}** —
{air_gap["detail"]}. If that is not `verified`, the Controller must not
treat this installation as air-gapped.

## 2. Nature & purpose

Produce a *virtual* mapping of the Controller's silos. Output artefacts
(`id_crosswalk`, `golden_records`, `validation_rules`, etc.) carry
column-level metadata — silo, asset, column, inferred type, PII level,
evidence and scores — and are deployed by the Controller. The Processor
never executes them in the Controller's infrastructure.

## 3. Categories of data

Assigned by the Processor's content profilers, which emit a `CType` and
a `PII` level from the values themselves, plus two hard-coded pattern
catalogues (`EXCLUDED_PATTERNS`, `SPECIAL_PATTERNS` in `mesh_silos/core.py`).

The Knowledge Framework YAML **is** read, by `FrameworkWorker`, as context
for classification — it resolves the `entidades_criticas` /
`identificadores_esperados` map into `FRAMEWORK_GUIDED` strong evidence.
It emits nothing unless `data/intake/framework.yml` exists, so a project
that never ran the intake classifies exactly as it did before: it is an
input to the Controller's decision, never a substitute for it, and never
the last word. The Controller remains responsible for the final
classification.

## 4. Sub-processors

None. The Processor operates the tool exclusively on the Controller's
infrastructure. If the Controller registers a cloud warehouse silo, that
vendor becomes a sub-processor of the Controller's own choosing, not of
the Processor.

## 5. Security measures

Implemented — evidence in `DPIA.md` §6:

* read-only access to source silos (SQLite `mode=ro`; SQL-backed silos raise
  `ReadOnlyViolationError` from a statement hook);
* outbound network blocked at the Python interpreter level, probed live
  at generation time (result above);
* Ed25519-signed, hash-chained audit log, one entry per promoted pair;
* SHA-256 chain-of-custody manifest over the artefacts listed in
  `mesh_silos/cli.py:1398`.

**Required by Art. 32 / Art. 28 but NOT implemented** — the Processor
makes no representation on these, and the Controller must cover them
contractually or technically on its own side:

* encryption of personal data at rest — **not implemented for silo payloads and
  emitted artefacts**; MESH_SILOS reads silos in place (so their bytes are the
  Controller's volume encryption to protect) and writes artefacts, which carry
  column names and pair metadata, in cleartext. The one store it writes that
  holds row *values* is the profile cache, and that one is encrypted —
  AES-256-GCM, `mesh_silos/security/at_rest.py`;
* erasure on request — **not implemented**; no `mesh_silos wipe` subcommand
  exists, and neither shredding nor key destruction is provided.

## 6. Data-subject rights

The Controller remains the sole point of contact for data subjects.

For erasure (Art. 17), MESH_SILOS provides **no tooling**. The Controller's
procedure today is a manual deletion of the run's output directory; the
Processor will not certify that procedure as secure erasure.

---

**Controller sign-off**: ______________________
**Processor sign-off**: ______________________  (PABLO-BOLADO)
"""
    out.write_text(body, encoding="utf-8")
    return out


# ---------------------------------------------------------------------------
# EU AI Act Annex IV — technical file for high-risk AI systems.
# ---------------------------------------------------------------------------


def write_eu_ai_act_annex_iv(
    project: Any,
    pairs: list[CandidatePair],
    out_dir: Path,
) -> Path:
    """Emit Annex IV as both JSON (machine) and Markdown (auditor)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    n_total = len(pairs)
    n_match = sum(1 for p in pairs if p.promotion == "MATCH")
    n_likely = sum(1 for p in pairs if p.promotion == "CANDIDATE_LIKELY")
    n_excluded = sum(1 for p in pairs if p.promotion == "EXCLUDED")
    n_reduced = sum(1 for p in pairs if p.promotion == "REDUCED")
    silos = sorted({ref.silo for p in pairs for ref in (p.left, p.right)})
    audit = _signed_audit_facts(out_dir)
    air_gap = _air_gap_facts()
    reg = _control_register()
    # MASTER §2.8: the SLM inference trail for THIS run.
    inferences = _inference_log_facts(out_dir)

    cybersecurity = [
        "Read-only SQLite (mode=ro) — mesh_silos/connectors/sqlite_connector.py:66",
        f"Air-gap guard, probed live at generation time — mesh_silos/security/air_gap.py:612 "
        f"→ {air_gap['status']}: {air_gap['detail']}",
        f"Ed25519 audit-log signing — mesh_silos/compliance/signed_audit_log.py:128 "
        f"→ {audit['status']}: {audit['detail']}",
        f"AES-256-GCM at rest — profile cache payloads only "
        f"(mesh_silos/security/at_rest.py, measured above). Silo payloads are read "
        f"in place and artefacts land in cleartext: full-disk encryption is not "
        f"implemented by the product, {PLANNED}.",
    ]

    payload = {
        "schema_version": "0.2",
        "generated_at": _now_iso(),
        "control_register": reg,
        "annex_iv": [
            {
                "id": 1,
                "topic": "General description of the AI system",
                "purpose": (
                    "MESH_SILOS produces a virtual mapping of the Controller's "
                    "internal silos. The orchestrator is deterministic and "
                    "rule-based. An optional local LLM reasoner can act as a "
                    "tie-breaker: a SEMANTIC verdict promotes a pair only "
                    "when at least one algorithmic medium corroborates it "
                    "(mesh_silos/core.py:461). No model is loaded unless the "
                    "operator supplies one locally."
                ),
                "stakeholders": ["Data Architects", "BI Leads", "Compliance Officers"],
                "scope": list(silos),
            },
            {
                "id": 2,
                "topic": "Detailed description of system elements",
                "elements": [
                    {"name": "Connectors", "path": "mesh_silos/connectors/", "license": "EUPL-1.2"},
                    {"name": "Profilers", "path": "mesh_silos/profilers/", "license": "EUPL-1.2"},
                    {"name": "Workers", "path": "mesh_silos/matching/workers/", "license": "EUPL-1.2"},
                    {"name": "Orchestrator", "path": "mesh_silos/matching/orchestrator.py", "license": "EUPL-1.2"},
                    {"name": "Evidence graph", "path": "mesh_silos/matching/evidence_graph.py", "license": "EUPL-1.2"},
                    {"name": "Air-gap guard", "path": "mesh_silos/security/air_gap.py", "license": "EUPL-1.2"},
                ],
            },
            {
                "id": 3,
                "topic": "Data and data governance",
                "training_data": (
                    "None for the orchestrator: it is rule-based. The optional "
                    "SLM pipeline (mesh_silos/slm/train/) builds its SFT dataset "
                    "from this tool's own weave.json — it does not read the "
                    "source silos, but the resulting dataset.jsonl contains "
                    "column names and metadata."
                ),
                "validation_data": (
                    "Synthetic bank fixture (60 customers, 6 silos) built by "
                    "mesh_silos/fixtures/synthetic_bank/build_fixture.py "
                    "(N_CUSTOMERS=60). It is synthetic: no real personal data "
                    "is involved in validation."
                ),
                "data_governance": (
                    "All data stays on the Controller's infrastructure. "
                    "Payroll columns and Art. 9 special categories are blocked "
                    "from promotion before any artefact is emitted "
                    "(mesh_silos/core.py:429, mesh_silos/core.py:431). Art. 9 columns are "
                    "excluded, not pseudonymised."
                ),
            },
            {
                "id": 4,
                "topic": "Computational resources",
                "runtime": "Local Python 3.11+, pyarrow, PyYAML, SQLAlchemy.",
                "hardware": "Any x86_64 / arm64 workstation; no GPU required.",
            },
            {
                "id": 5,
                "topic": "Logging (automatic event logs)",
                "automatic_logs": audit["entries"] > 0,
                "audit_log_size": audit["entries"],
                # v0.8.38: this said ``audit["chain_intact"]``, i.e.
                # "signed" meant "self-consistent". `_audit_log_facts()`
                # already fetched the anchor two lines above and the
                # adjacent `evidence` string spells out "NO anchor" when
                # there is none -- so the boolean contradicted the
                # sentence printed beside it. Gated on the anchor now,
                # with the weaker property published under its own name
                # so the reader loses nothing.
                "audit_log_signed": bool(audit["chain_intact"]) and bool(audit.get("anchored")),
                "audit_log_chain_intact": audit["chain_intact"],
                "evidence": (
                    f"mesh_silos/compliance/signed_audit_log.py — {audit['status']}: "
                    f"{audit['detail']}"
                    + (f" (log: {audit['path']})" if audit["path"] else "")
                ),
                # MASTER §2.8 — every LLM adjudication of this run, with
                # input hash, prompt, output, model identity and impact.
                # Prompts and outputs are PII-redacted before they reach
                # disk; prompt_sha256 / output_sha256 keep the verbatim
                # text provable without storing it.
                "inference_log": {
                    "status": inferences["status"],
                    "detail": inferences["detail"],
                    "path": inferences["path"],
                    "chain_intact": inferences["chain_intact"],
                    "runs": inferences["runs"],
                    "models": inferences["models"],
                    "redaction": (
                        "emails, DNI/NIE/NIF, IBAN, SIP, card numbers and ES "
                        "phone numbers are replaced by truncated-SHA-256 "
                        "pseudonyms (mesh_silos/slm/inference_log.py:redact); the "
                        "verbatim text is proven by prompt_sha256 / "
                        "output_sha256, not stored"
                    ),
                    "inferences": inferences["entries"],
                },
            },
            {
                "id": 6,
                "topic": "Risk management system",
                "risks": [
                    {
                        "risk": "False-positive MATCH",
                        "mitigation": "Distribution + Temporal corroboration; CANDIDATE_LIKELY before MATCH.",
                    },
                    {
                        "risk": "LLM tie-breaker promotes a pair",
                        "mitigation": "A SEMANTIC verdict alone cannot promote: at least one "
                                      "algorithmic medium must corroborate (mesh_silos/core.py:461). "
                                      "Not separately measured in this file.",
                    },
                    {
                        "risk": "Payroll disclosure",
                        "mitigation": "EXCLUDED_PATTERNS catalogue; promotion short-circuit. "
                                      "Detection is header-based.",
                    },
                    {
                        "risk": "Outbound exfiltration",
                        "mitigation": f"create_connection / socket.connect / getaddrinfo patched; "
                                      f"live probe at generation time → {air_gap['status']}.",
                    },
                    {
                        "risk": "Art. 9 leakage into artefacts",
                        "mitigation": "SPECIAL evidence forces promotion REDUCED; the artefact "
                                      "writers receive the promoted subset (mesh_silos/cli.py:975).",
                    },
                ],
            },
            {
                "id": 7,
                "topic": "Cybersecurity",
                "measures": cybersecurity,
                "not_implemented": [
                    {"control": key, "basis": NOT_IMPLEMENTED[key]}
                    for key in NOT_IMPLEMENTED
                ],
                "control_register": reg,
            },
            {
                "id": 8,
                "topic": "Post-market monitoring",
                "monitoring": [
                    "In-process Prometheus counters for HTTP requests, reasoner "
                    "calls and connector opens, served at GET /metrics "
                    "(mesh_silos/backend/observability.py:104). In-memory only; nothing is "
                    "persisted across restarts.",
                    "NOT IMPLEMENTED: a failed-job counter. Connector and "
                    "reasoner outcomes are labelled but no job-level failure "
                    "metric exists.",
                    "Air-gap probe on demand (GET /air-gap, "
                    "mesh_silos check-air-gap, mesh_silos/security/air_gap.py:612) — not "
                    "on every request, as this file previously claimed.",
                    "Chain-of-custody SHA-256 manifest per `mesh_silos verify` run "
                    "(mesh_silos/cli.py:1428), not per release.",
                ],
            },
        ],
        "metrics": {
            "pairs_total": n_total,
            "match": n_match,
            "candidate_likely": n_likely,
            "excluded": n_excluded,
            "reduced": n_reduced,
        },
    }
    out_json = out_dir / "annex_iv.json"
    out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    out_md = out_dir / "annex_iv.md"
    rows = "".join(f"| {item['id']} | {item['topic']} | _see JSON_ |\n" for item in payload["annex_iv"])
    out_md.write_text(
        f"# EU AI Act · Annex IV technical file\n\n"
        f"- Generated: {payload['generated_at']}\n"
        f"- Pairs analysed: **{n_total}** (MATCH={n_match}, "
        f"CANDIDATE_LIKELY={n_likely}, EXCLUDED={n_excluded}, REDUCED={n_reduced})\n"
        f"- Air-gap at generation time: **{air_gap['status']}** — {air_gap['detail']}\n"
        f"- Signed audit log: **{audit['status']}** — {audit['detail']}\n"
        f"- SLM inference log: **{inferences['status']}** — {inferences['detail']}\n"
        f"- Controls required but **not implemented**: "
        f"{', '.join(sorted(NOT_IMPLEMENTED))}\n\n"
        f"## Section index\n\n"
        f"| § | Topic | Detail |\n|---|---|---|\n{rows}"
        f"\n\nSee `annex_iv.json` for the full machine-readable record, "
        f"including `control_register`.\n",
        encoding="utf-8",
    )
    return out_md


# ---------------------------------------------------------------------------
# ENS-media readiness report (Spain).
# ---------------------------------------------------------------------------


def write_ens_readiness(
    project: Any,
    pairs: list[CandidatePair],
    out_dir: Path,
) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "ens_readiness.md"

    n_total = len(pairs)
    n_match = sum(1 for p in pairs if p.promotion == "MATCH")

    # v0.7.5 hardcoded `air_gap = True` and `has_signed_audit = True` and
    # then added 0.20 + 0.20 for licence and open source — a floor of 80/100
    # that no run could ever drop below. Every dimension is now measured,
    # and an unmeasurable one is excluded from the denominator instead of
    # counted as a pass.
    dims: list[tuple[str, float, str, str, str]] = [
        (
            "Functional match",
            0.20,
            ("OK" if n_match else "NOT ASSESSED"),
            f"{n_match} / {n_total} pairs promoted to MATCH",
            "out/id_crosswalk.csv",
        ),
    ]

    air_gap = _air_gap_facts()
    air_status = ("verified" if air_gap["blocked"] else air_gap["status"])
    dims.append((
        "Air-gap",
        0.20,
        air_status,
        air_gap["detail"],
        "mesh_silos/security/air_gap.py:612 (probe, live callables)",
    ))

    audit = _signed_audit_facts(out_dir)
    dims.append((
        "Signed audit trail",
        0.20,
        audit["status"],
        audit["detail"],
        "mesh_silos/compliance/signed_audit_log.py + audit.jsonl",
    ))

    licence_ok = _has_licence()
    dims.append((
        "Licence",
        0.20,
        "OK" if licence_ok else "NOT ASSESSED",
        "EUPL-1.2, source available" if licence_ok else "LICENSE not found in the package",
        "LICENSE",
    ))
    dims.append((
        "Open source",
        0.20,
        "OK" if licence_ok else "NOT ASSESSED",
        "EUPL-1.2 copyleft source" if licence_ok else "LICENSE not found in the package",
        "LICENSE, pyproject.toml",
    ))

    # A dimension earns its weight on any positive result, not only on the
    # literal "OK": "verified" is the air-gap probe and the signed-chain
    # check holding, which is a pass. Scoring only "OK" reported a run whose
    # two strongest controls had just been verified as 60/100.
    PASSING = ("OK", "verified")
    assessed = [d for d in dims if d[2] in PASSING + ("FAIL", "NOT ENFORCED", "BROKEN CHAIN")]
    unassessed = [d for d in dims if d not in assessed]
    total_weight = sum(d[1] for d in assessed)
    earned = sum(d[1] for d in assessed if d[2] in PASSING)
    score = (earned / total_weight) if total_weight > 0 else 0.0

    rows = "\n".join(
        f"| {name} | {status} | {detail} | `{ev}` |"
        for name, _w, status, detail, ev in dims
    )
    gaps = [
        "**ENS-alto**: required for public-sector deployments; not implemented.",
        "**Operational runbook**: missing; produce before production cutover.",
        "**Disaster recovery**: not exercised. The orchestrator is stateless, "
        "but the profile cache (`out/cache.sqlite`) and any fine-tuned model "
        "are not replicated, and the product ships no backup or restore path.",
        "**Encryption at rest**: profile-cache payloads are encrypted "
        "(AES-256-GCM, `mesh_silos/security/at_rest.py`); silo payloads are read in "
        "place and artefacts land in cleartext, so volume encryption is still "
        "required (RGPD Art. 32(1)(a)).",
        "**Erasure on request**: not implemented — there is no `mesh_silos wipe` "
        "subcommand.",
        "**Access control on the CLI**: none. RBAC exists in the HTTP backend "
        "(`mesh_silos/backend/auth.py:94`), not in `mesh_silos weave` / `verify` / `export`.",
    ]
    body = f"""# {t('compliance.titles.ens')}

- **Project**: {project_name(project)}
- **Generated**: {_now_iso()}
- **Score**: **{score * 100:.0f} / 100** over {len(assessed)} assessed dimension(s)
  ({total_weight * 100:.0f} of 100 weighted points)

> This is **not** a CCN certification assessment. It measures only the
> dimensions below, on this run. A dimension that could not be measured is
> excluded from the score and listed as such — it is never counted as a
> pass.

## Dimension coverage

| Dimension | Result | Detail | Evidence |
|---|---|---|---|
{rows}

{'**Excluded from the score (not measurable from this run):** ' + ', '.join(d[0] for d in unassessed) if unassessed else 'Every dimension above was measurable on this run.'}

## Gaps (operator action required)

{chr(10).join("* " + g for g in gaps)}

---

*This report is generated automatically from the local evidence graph.
Re-run ``mesh_silos verify`` to refresh.*
"""
    out.write_text(body, encoding="utf-8")
    return out


# ---------------------------------------------------------------------------
# Bundle all four into a single ``compliance/`` directory.
# ---------------------------------------------------------------------------


def write_compliance_bundle(
    project: Any,
    pairs: list[CandidatePair],
    out_dir: Path,
    *,
    knowledge_framework: dict | None = None,
    controller: str = CONTROLLER_PLACEHOLDER,
    processor: str = "PABLO-BOLADO",
) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = [
        write_dpia(project, pairs, out_dir, knowledge_framework=knowledge_framework),
        write_dpa(project, out_dir, controller=controller, processor=processor),
        write_eu_ai_act_annex_iv(project, pairs, out_dir),
        write_ens_readiness(project, pairs, out_dir),
    ]
    return paths