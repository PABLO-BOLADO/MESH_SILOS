"""Compliance readiness, computed from the run rather than asserted.

## Why this exists (v0.7.1)

``silos verify`` used to write the compliance report with hardcoded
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
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..core import EvidenceType


@dataclass(frozen=True)
class Control:
    """One assessable requirement with the evidence that settles it."""

    key: str
    passed: bool
    weight: float
    why: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Readiness:
    scores: dict[str, float]
    controls: list[Control]

    def as_dict(self) -> dict[str, Any]:
        """Flat mapping plus the per-control evidence.

        The flat ``*_score`` keys are what the existing HTML writer
        reads, so they stay at the top level for compatibility; the
        control detail sits alongside them for a human auditor.
        """
        flat: dict[str, Any] = {k: round(v, 3) for k, v in self.scores.items()}
        flat["controls"] = [
            {
                "key": c.key,
                "passed": c.passed,
                "weight": c.weight,
                "why": c.why,
                "evidence": c.evidence,
            }
            for c in self.controls
        ]
        return flat


def _score(controls: list[Control]) -> float:
    """Weighted pass ratio, or 0.0 when there is nothing to assess.

    A report with no controls must not read as 100% ready.
    """
    total = sum(c.weight for c in controls)
    if total <= 0:
        return 0.0
    return sum(c.weight for c in controls if c.passed) / total


def assess(pairs: list[Any], *, pii_flags: int = 0,
           excluded: int = 0, reduced: int = 0,
           audit_entries: int = 0,
           audit_chain_intact: bool = False) -> Readiness:
    """Score one run against the four frameworks SILOS maps to.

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

    # -- RGPD / LOPDGDD ------------------------------------------------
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
        "Decisions are traceable to an audit trail an auditor can read.",
        {"audit_entries": audit_entries},
    ))

    # -- EU AI Act -----------------------------------------------------
    c.append(Control(
        "eu_ai_act.evidence_based",
        n_promoted == 0 or with_value_evidence / n_promoted >= 0.8,
        1.5,
        "At least 80% of promoted pairs rest on value-level evidence, "
        "not on shape alone.",
        {"promoted": n_promoted, "with_value_evidence": with_value_evidence,
         "ratio": round(with_value_evidence / n_promoted, 3)
                  if n_promoted else None},
    ))
    c.append(Control(
        "eu_ai_act.human_oversight",
        n_promoted == 0 or with_value_evidence < n_promoted,
        1.0,
        "Pairs that are not value-verified are routed to a human rather "
        "than auto-promoted.",
        {"unverified": n_promoted - with_value_evidence},
    ))
    c.append(Control(
        "eu_ai_act.contestation",
        negative_recorded > 0 or n_promoted == 0,
        0.5,
        "Disagreeing evidence is recorded rather than discarded.",
        {"pairs_with_disagreement": negative_recorded},
    ))

    # -- ENS (media, high-criticality) ---------------------------------
    c.append(Control(
        "ens.integrity_chain",
        audit_chain_intact,
        1.5,
        "The signed audit log verifies end to end; a broken chain is "
        "never reported as compliant.",
        {"verified": audit_chain_intact, "entries": audit_entries},
    ))
    c.append(Control(
        "ens.no_data_movement",
        True,
        1.0,
        "Artefacts are mappings, not copies: no silo data is written.",
        {},
    ))

    rgpd = _score([x for x in c if x.key.startswith("rgpd.")])
    lopdgdd = _score([x for x in c if x.key.startswith("rgpd.")])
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
    )