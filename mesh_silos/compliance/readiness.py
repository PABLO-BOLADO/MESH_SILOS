"""Compliance readiness, computed from the run rather than asserted.

## Why this exists (v0.7.1)

``mesh_silos verify`` used to write the compliance report with hardcoded
scores::

    compliance={"rgpd_score": 0.92, "lopdgdd_score": 0.88,
                "eu_ai_act_score": 0.81, "ens_media_score": 0.74}

Those numbers describe nothing. They were the same on every run, for
every dataset, whether the evidence supported them or not — in a
product whose entire value is that a promotion can be defended, a
compliance report that cannot fail is worse than no report, exactly
like the air-gap probe that always returned "blocked".

Every score below is derived from the run: how much of the promoted
set is verified against values, how much sensitive data was caught
before promotion, whether the audit trail is intact. A run with no
evidence scores low, and says so.

## v0.7.6 — the two scores that could not fail

Two things here were worse than a missing score:

* ``lopdgdd_score`` was computed from ``[x for x in c if x.key.startswith("rgpd.")]``
  — literally the same controls, the same evidence and the same number as
  the RGPD score, wearing a different name. Two frameworks, one answer.
* ``ens.no_data_movement`` passed ``True`` unconditionally, so the ENS
  score carried a guaranteed 1.0 of free credit.

LOPDGDD is now reported as **not assessed** with its reason attached: the
statutory duties it adds (Art. 77 DPIA record, Art. 28/32 security
measures such as encryption at rest and erasure) are either unimplemented
or invisible to this function, and the RGPD inputs say nothing about
them. ``ens.no_data_movement`` is likewise not assessed here — nothing in
this signature observes whether silo data was written anywhere.

A control that is not assessed is **excluded from the denominator**, never
silently counted as a pass. See ``generators.VERIFIED_CONTROLS`` for the
document-side counterpart: the DPIA says which claims are backed by code.

## v0.8.30 — what ``audit_entries`` counts

``audit.jsonl`` is a chain of custody, not a per-run transcript: it is
append-only, it spans runs, and truncating it would delete signed
decisions. So ``mesh_silos verify`` run twice into the same ``--out`` leaves
28 entries then 56 then 84, and the caller reads the count back with
``SignedAuditLog.verify()``, which counts **every entry in the chain**.

Reported bare, that number answers a question nobody asked: the second
run's document said ``entries=56`` for a run that promoted 28 pairs, and
a DPO signing it was signing a number that does not describe the run it
accompanies. The fix is not to change the log — it is to stop the
report implying the total is the run's own output. Every audit number
published here therefore carries ``*_scope``, and the this-run figure
is published beside it as ``promoted_this_run``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core import EvidenceType


@dataclass(frozen=True)
class Control:
    """One assessable requirement with the evidence that settles it.

    ``assessed=False`` means *we could not measure this*. Such a control
    is excluded from its framework's score rather than reported as a pass,
    and is listed under ``not_assessed`` in :meth:`Readiness.as_dict`.
    """

    key: str
    passed: bool
    weight: float
    why: str
    evidence: dict[str, Any] = field(default_factory=dict)
    assessed: bool = True


@dataclass(frozen=True)
class Readiness:
    scores: dict[str, float]
    controls: list[Control]
    notes: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Flat mapping plus the per-control evidence.

        The flat ``*_score`` keys are what the existing HTML writer
        reads, so they stay at the top level for compatibility; the
        control detail sits alongside them for a human auditor.
        """
        flat: dict[str, Any] = {k: round(v, 3) for k, v in self.scores.items()}
        flat["assessed"] = {
            framework: not any(
                c.key.startswith(f"{framework}.") and not c.assessed
                for c in self.controls
            ) and any(c.key.startswith(f"{framework}.") for c in self.controls)
            for framework in ("rgpd", "lopdgdd", "eu_ai_act", "ens")
        }
        flat["not_assessed"] = [
            {
                "key": c.key,
                "why": c.why,
                "evidence": c.evidence,
            }
            for c in self.controls
            if not c.assessed
        ]
        flat["notes"] = dict(self.notes)
        flat["controls"] = [
            {
                "key": c.key,
                "passed": c.passed,
                "weight": c.weight,
                "why": c.why,
                "evidence": c.evidence,
                "assessed": c.assessed,
            }
            for c in self.controls
        ]
        return flat


def _score(controls: list[Control]) -> float:
    """Weighted pass ratio over the *assessed* controls only.

    A report with no controls must not read as 100% ready, and a control
    we could not measure must not read as a pass — both would inflate the
    denominator with things nobody checked.
    """
    scored = [c for c in controls if c.assessed]
    total = sum(c.weight for c in scored)
    if total <= 0:
        return 0.0
    return sum(c.weight for c in scored if c.passed) / total


#: Published next to every audit-log number this module emits. The audit
#: log is append-only and spans runs, so the count a caller reads back is
#: the whole chain in the output directory — true, and not what a reader
#: assumes when a number sits in a document titled after one run.
_CHAIN_SCOPE = (
    "every signed entry in this output directory's audit.jsonl, "
    "cumulative across runs, not this run's entries"
)


def assess(pairs: list[Any], *, pii_flags: int = 0,
           excluded: int = 0, reduced: int = 0,
           audit_entries: int = 0,
           audit_chain_intact: bool = False,
           audit_chain_anchored: bool = False) -> Readiness:
    """Score one run against the four frameworks MESH_SILOS maps to.

    ``pairs`` are the promoted pairs (MATCH + CANDIDATE_LIKELY) that
    would be acted on. ``pii_flags`` is the number of columns the
    profiler flagged as personal data.
    """
    n_promoted = len(pairs)
    with_value_evidence = sum(
        1 for p in pairs
        if any(e.evidence_type in (EvidenceType.VALUE_OVERLAP,
                                   EvidenceType.IDENTIFIER,
                                   EvidenceType.FK_STRUCTURAL)
               for e in p.evidence)
    )
    negative_recorded = sum(
        1 for p in pairs
        if any(e.evidence_type == EvidenceType.VALUE_DISJOINT
               for e in p.evidence)
    )

    c: list[Control] = []

    # -- RGPD ----------------------------------------------------------
    c.append(Control(
        "rgpd.excludability",
        excluded > 0 or pii_flags == 0,
        1.0,
        "Payroll and special-category columns are blocked from promotion.",
        {"excluded": excluded, "pii_flags": pii_flags},
    ))
    c.append(Control(
        "rgpd.reduction",
        reduced > 0 or pii_flags == 0,
        0.5,
        "GDPR Art. 9 data is reduced rather than promoted outright.",
        {"reduced": reduced},
    ))
    c.append(Control(
        "rgpd.lawful_basis_traceable",
        audit_entries > 0,
        1.0,
        "Decisions are traceable to an audit trail an auditor can read. "
        "audit_entries counts the whole signed chain, so it does not "
        "change when this run adds nothing; promoted_this_run is this "
        "run's own decision count.",
        {"audit_entries": audit_entries,
         "audit_entries_scope": _CHAIN_SCOPE,
         "promoted_this_run": n_promoted},
    ))

    # -- EU AI Act -----------------------------------------------------
    # These three used to read `n_promoted == 0 or <real test>`, i.e. a
    # run that promoted nothing scored 100% on this framework. An empty
    # run is not a compliant run: it is a run with nothing to assess, so
    # the control is reported as not assessed rather than as a pass.
    nothing_promoted = (
        "NOT ASSESSED. Nothing was promoted on this run, so there is no "
        "evidence to assess. This is not a pass."
    )
    c.append(Control(
        "eu_ai_act.evidence_based",
        n_promoted > 0 and with_value_evidence / n_promoted >= 0.8,
        1.5,
        "At least 80% of promoted pairs rest on value-level evidence, "
        "not on shape alone." if n_promoted else nothing_promoted,
        {"promoted": n_promoted, "with_value_evidence": with_value_evidence,
         "ratio": round(with_value_evidence / n_promoted, 3)
                  if n_promoted else None},
        assessed=n_promoted > 0,
    ))
    c.append(Control(
        "eu_ai_act.human_oversight",
        n_promoted > 0 and with_value_evidence < n_promoted,
        1.0,
        "Pairs that are not value-verified are routed to a human rather "
        "than auto-promoted." if n_promoted else nothing_promoted,
        {"unverified": n_promoted - with_value_evidence},
        assessed=n_promoted > 0,
    ))
    c.append(Control(
        "eu_ai_act.contestation",
        n_promoted > 0 and negative_recorded > 0,
        0.5,
        "Disagreeing evidence is recorded rather than discarded."
        if n_promoted else nothing_promoted,
        {"pairs_with_disagreement": negative_recorded},
        assessed=n_promoted > 0,
    ))

    # -- LOPDGDD --------------------------------------------------------
    # v0.7.5 scored this framework with the RGPD control list verbatim:
    #     lopdgdd = _score([x for x in c if x.key.startswith("rgpd.")])
    # Same controls, same evidence, same number. Every LOPDGDD-specific
    # duty — the Art. 77 DPIA record, the Art. 28/32 security measures
    # (encryption at rest, erasure on request), the supervisory-authority
    # coordination — is either unimplemented or invisible to this
    # function, and none of the RGPD inputs speak to them. Republishing
    # the RGPD number under a second name would be the same defect this
    # module was written to end, so the framework is reported as not
    # assessed and the score is 0.0 with `assessed=False`.
    c.append(Control(
        "lopdgdd.security_measures",
        False,
        1.0,
        "NOT ASSESSED. LOPDGDD Art. 28/32 security measures: encryption at "
        "rest and erasure on request are required and not implemented, and "
        "no input to assess() observes either. This is not the same question "
        "as the RGPD controls and must not be scored with them.",
        {"reuse_of_rgpd_controls": False},
        assessed=False,
    ))

    # -- ENS (media, high-criticality) ---------------------------------
    #
    # v0.8.36: this note used to say, unconditionally, "the signed audit
    # log verifies end to end". That is the claim a security audit
    # demolished: `verify()` read the public key out of the record it
    # was verifying, so a chain re-signed wholesale with a foreign key
    # reported `verified` -- and this is the control the ENS report
    # publishes. Integrity is now a property of the ANCHOR: with
    # MESH_AUDIT_PUBLIC_KEY_HEX set, this is a custody claim; without
    # it, it is internal consistency and the note says so.
    if not audit_chain_intact:
        _chain_detail = (
            "The signed audit log did NOT verify. A broken chain is never "
            "reported as compliant, and this run is not scored on it."
        )
    elif audit_chain_anchored:
        _chain_detail = (
            "The signed audit log verifies end to end against the pinned "
            "public key, so a wholesale re-signing by anyone else would "
            "fail. Integrity is a property of the whole chain, which is "
            "why entries counts every run and not this one."
        )
    else:
        _chain_detail = (
            "The signed audit log is internally consistent - no record was "
            "altered without re-signing it - but NO anchor is configured "
            "(MESH_AUDIT_PUBLIC_KEY_HEX is unset), so this is NOT proof of "
            "custody: whoever can write this file can re-sign the whole "
            "chain. The signature key is generated per process by default. "
            "Set MESH_AUDIT_PUBLIC_KEY_HEX to make this a custody claim."
        )

    c.append(Control(
        "ens.integrity_chain",
        audit_chain_intact,
        1.5,
        _chain_detail,
        {"verified": audit_chain_intact, "entries": audit_entries,
         "entries_scope": _CHAIN_SCOPE,
         "anchored": audit_chain_anchored,
         "promoted_this_run": n_promoted},
    ))
    # v0.7.5: `passed=True` with no evidence — a guaranteed 1.0 of free
    # credit in every ENS score. Nothing in this signature observes
    # whether silo data was copied anywhere, so it is reported as not
    # assessed rather than assumed.
    c.append(Control(
        "ens.no_data_movement",
        False,
        1.0,
        "NOT ASSESSED. Artefacts are metadata mappings rather than data "
        "copies, but no input to assess() observes the artefacts written to "
        "disk, so this cannot be scored here. The CLI path is metadata-only "
        "by construction: every writer receives the result of one filter "
        "(mesh_silos/cli.py:183) and never the raw pair list (mesh_silos/cli.py:974, "
        ":1361); a "
        "caller that passes a fetch_values provider to "
        "write_translation_tables() is not.",
        {"observed": False},
        assessed=False,
    ))

    rgpd = _score([x for x in c if x.key.startswith("rgpd.")])
    lopdgdd = _score([x for x in c if x.key.startswith("lopdgdd.")])
    eu_ai = _score([x for x in c if x.key.startswith("eu_ai_act.")])
    ens = _score([x for x in c if x.key.startswith("ens.")])

    return Readiness(
        scores={
            "rgpd_score": rgpd,
            "lopdgdd_score": lopdgdd,
            "eu_ai_act_score": eu_ai,
            "ens_media_score": ens,
        },
        controls=c,
        notes={
            "lopdgdd": (
                "Not assessed: no LOPDGDD-specific control is measurable from "
                "this run. The RGPD inputs do not speak to LOPDGDD duties, "
                "so this score is deliberately not a copy of rgpd_score."
            ),
            "eu_ai_act": (
                "A run that promoted no pairs has nothing to assess here, so "
                "the three EU AI Act controls are reported as not assessed "
                "rather than scoring 100%."
            ),
            "ens": (
                "Scored over the signed-chain control only; the no-data-movement "
                "control is not assessed here and is excluded from the score."
            ),
            "pii_flags": (
                "A pii_flags of 0 means 'no PII detected' in the `mesh_silos verify` "
                "path and 'not measured' in the `mesh_silos export` path, which "
                "reads no signatures: the filter it uses "
                "(mesh_silos/cli.py:183) tests `p.promotion` and nothing else."
            ),
            "audit_entries": (
                "audit_entries / entries count EVERY signed entry in this "
                "output directory's audit.jsonl. The log is an append-only "
                "chain of custody that spans runs, so running `mesh_silos verify` "
                "twice into the same --out leaves 28 entries then 56: the "
                "chain grows, the log is not rewritten, and the number grows "
                "with it. It is published with that scope attached rather "
                "than as this run's output, and promoted_this_run is this "
                "run's own decision count beside it."
            ),
        },
    )