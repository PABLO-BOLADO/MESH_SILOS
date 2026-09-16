"""Core domain types for silos.

These types are the *lingua franca* between connectors, profilers,
workers, the orchestrator and exporters. They are deliberately small,
deterministic, and JSON-serialisable so they can travel through:

- in-process queues (Sprint 1, threading),
- serialised audit logs,
- the static ``map.html`` evidence graph.

Nothing here performs I/O. Anything that touches a user silo lives in
``silos.connectors`` and is gated by the read-only contract enforced
in ``silos.connectors.base``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Iterable


# ---------------------------------------------------------------------------
# Column type — assigned by the schema profiler from CONTENT, not headers.
# ---------------------------------------------------------------------------


class CType(str, Enum):
    """Semantic column type, detected from the values themselves.

    Header names are NOT promoted here. Two columns called ``id`` can
    legitimately be ``id_strong`` in one silo and ``free_text`` in
    another; the profiler decides.
    """

    EMAIL = "email"
    PHONE_E164 = "phone_e164"
    NIF_ES = "nif_es"
    CIF_ES = "cif_es"
    NIF_PT = "nif_pt"
    IBAN = "iban"
    BIC = "bic"
    DATETIME = "datetime"
    DATE = "date"
    AMOUNT = "amount"
    ENUM = "enum"
    ID_STRONG = "id_strong"
    ID_WEAK = "id_weak"
    NAME = "name"
    ADDRESS = "address"
    FREE_TEXT = "free_text"
    BOOLEAN = "boolean"
    NUMERIC = "numeric"
    ISO_COUNTRY = "iso_country"
    ISO_CURRENCY = "iso_currency"
    EIN = "ein"
    UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# PII / GDPR special-category classification.
# ---------------------------------------------------------------------------


class PII(str, Enum):
    """Coarse PII level. The compliance officer-friendly narrative lives
    in :mod:`silos.compliance`."""

    NONE = "none"               # publicly known data (country codes, currencies)
    LOW = "low"                 # quasi-identifiers in isolation
    MEDIUM = "medium"           # identifying on its own (email, phone)
    HIGH = "high"               # direct identifier (NIF, IBAN, BIC)
    SPECIAL = "special"         # GDPR Art. 9 — health, ideology, biometric …
    PAYROLL = "payroll"         # hard-excluded per master prompt §2.6


# ---------------------------------------------------------------------------
# Hard-excluded patterns.
# ---------------------------------------------------------------------------


#: Substrings (case-insensitive) that flag a silo / table / column as
#: payroll-class. Detection triggers refusal unless ``--allow-payroll``
#: is passed explicitly.
EXCLUDED_PATTERNS: tuple[str, ...] = (
    "nomina", "nómina", "nomina_",
    "salario", "salary", "sueldo", "wage",
    "irpf",
    "mutua", "mutual",
    "finiquito", "settlement", "severance",
    "cotizacion", "cotización", "contribution",
    "afiliacion_sindical", "union_affiliation",
    "salud_laboral", "occupational_health",
    "sancion_disciplinaria", "disciplinary_action",
    "afiliacion", "afiliación",
    "trabajador", "empleado_rrhh",
)

#: GDPR Art. 9 special-category patterns. Detected, not silently
#: materialised; the worker emits an Evidence of type ``SPECIAL`` and
#: the column is reduced to pseudonymised statistics.
SPECIAL_PATTERNS: tuple[str, ...] = (
    "salud", "health", "diagnostico", "diagnosis",
    "ideologia", "ideology", "religion", "orientacion", "orientation",
    "biometric", "biometrico",
    "criminal", "penales",
    "racial", "etnia", "ethnicity",
)


# ---------------------------------------------------------------------------
# Evidence / CandidatePair.
# ---------------------------------------------------------------------------


class EvidenceType(str, Enum):
    """Origin of a piece of evidence in a CandidatePair."""

    IDENTIFIER = "IDENTIFIER"
    DISTRIBUTION = "DISTRIBUTION"
    EMBEDDING = "EMBEDDING"
    TEMPORAL = "TEMPORAL"
    FK_STRUCTURAL = "FK_STRUCTURAL"
    LATERAL_2HOP = "LATERAL_2HOP"
    FRAMEWORK_GUIDED = "FRAMEWORK_GUIDED"
    PATTERN = "PATTERN"
    SPECIAL = "SPECIAL"          # GDPR Art. 9 hit
    EXCLUSION = "EXCLUSION"      # payroll hit
    SEMANTIC = "SEMANTIC"        # local-LLM reasoner verdict


#: Per the matching algorithm in MASTER_PROMPT §6.
STRONG_EVIDENCE: frozenset[EvidenceType] = frozenset({
    EvidenceType.IDENTIFIER,
    EvidenceType.LATERAL_2HOP,
    EvidenceType.FRAMEWORK_GUIDED,
    EvidenceType.FK_STRUCTURAL,
})

MEDIUM_EVIDENCE: frozenset[EvidenceType] = frozenset({
    EvidenceType.DISTRIBUTION,
    EvidenceType.EMBEDDING,
    EvidenceType.TEMPORAL,
    EvidenceType.PATTERN,
})


@dataclass(frozen=True)
class Evidence:
    """One atomic piece of evidence supporting a ``CandidatePair``."""

    worker_id: str
    score: float                       # in [0.0, 1.0]
    rationale: str                     # human-readable, auditor-first
    evidence_type: EvidenceType
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["evidence_type"] = self.evidence_type.value
        return d

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Evidence":
        return cls(
            worker_id=payload["worker_id"],
            score=float(payload["score"]),
            rationale=payload["rationale"],
            evidence_type=EvidenceType(payload["evidence_type"]),
            extras=payload.get("extras") or {},
        )


@dataclass(frozen=True)
class ColumnRef:
    """Pointer to a column inside an asset inside a silo."""

    silo: str
    asset: str
    column: str

    def to_dict(self) -> dict[str, str]:
        return {"silo": self.silo, "asset": self.asset, "column": self.column}

    @classmethod
    def from_dict(cls, payload: dict[str, str]) -> "ColumnRef":
        return cls(
            silo=payload["silo"],
            asset=payload["asset"],
            column=payload["column"],
        )


@dataclass(frozen=True)
class CandidatePair:
    """A pair of columns considered for matching."""

    left: ColumnRef
    right: ColumnRef
    evidence: tuple[Evidence, ...] = field(default_factory=tuple)

    def add(self, ev: Evidence) -> "CandidatePair":
        """Return a new CandidatePair with ``ev`` appended."""
        return CandidatePair(self.left, self.right, (*self.evidence, ev))

    @property
    def has_strong(self) -> bool:
        return any(e.evidence_type in STRONG_EVIDENCE for e in self.evidence)

    @property
    def medium_count(self) -> int:
        return sum(1 for e in self.evidence if e.evidence_type in MEDIUM_EVIDENCE)

    @property
    def best_score(self) -> float:
        if not self.evidence:
            return 0.0
        return max(e.score for e in self.evidence)

    @property
    def promotion(self) -> str:
        """Apply the master-prompt §6 promotion rules.

        Hard exclusion (payroll) and GDPR Art. 9 reduction take
        precedence over MATCH / CANDIDATE_LIKELY. The compliance officer
        must never see a payroll column promoted to MATCH, no matter
        how strong the structural evidence.
        """
        if any(e.evidence_type == EvidenceType.EXCLUSION for e in self.evidence):
            return "EXCLUDED"
        if any(e.evidence_type == EvidenceType.SPECIAL for e in self.evidence):
            return "REDUCED"
        if self.has_strong:
            return "MATCH"
        if self.medium_count >= 2:
            return "CANDIDATE_LIKELY"
        # SLM referee is not in Sprint 1; single-medium never promotes.
        return "NO"

    def to_dict(self) -> dict[str, Any]:
        return {
            "left": self.left.to_dict(),
            "right": self.right.to_dict(),
            "evidence": [e.to_dict() for e in self.evidence],
            "promotion": self.promotion,
            "best_score": self.best_score,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidatePair":
        return cls(
            left=ColumnRef.from_dict(payload["left"]),
            right=ColumnRef.from_dict(payload["right"]),
            evidence=tuple(Evidence.from_dict(e) for e in payload.get("evidence", [])),
        )


# ---------------------------------------------------------------------------
# Distribution signature — content fingerprint (NOT header).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DistSignature:
    """Content fingerprint of a column. See MASTER_PROMPT §6."""

    n: int
    n_null: int
    n_uniq_estimate: int
    lang: str | None
    pii: PII
    ctype: CType
    length_buckets: dict[str, int] = field(default_factory=dict)
    prefix_hist: dict[str, int] = field(default_factory=dict)
    first_letter_hist: dict[str, int] = field(default_factory=dict)
    min_len: int = 0
    max_len: int = 0
    min_lex: str | None = None
    max_lex: str | None = None
    digit_ratio: float = 0.0
    alpha_ratio: float = 0.0
    space_ratio: float = 0.0
    sample_redacted: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "n": self.n,
            "n_null": self.n_null,
            "n_uniq_estimate": self.n_uniq_estimate,
            "lang": self.lang,
            "pii": self.pii.value,
            "ctype": self.ctype.value,
            "length_buckets": dict(self.length_buckets),
            "prefix_hist": dict(self.prefix_hist),
            "first_letter_hist": dict(self.first_letter_hist),
            "min_len": self.min_len,
            "max_len": self.max_len,
            "min_lex": self.min_lex,
            "max_lex": self.max_lex,
            "digit_ratio": self.digit_ratio,
            "alpha_ratio": self.alpha_ratio,
            "space_ratio": self.space_ratio,
            "sample_redacted": list(self.sample_redacted),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "DistSignature":
        return cls(
            n=int(payload["n"]),
            n_null=int(payload["n_null"]),
            n_uniq_estimate=int(payload["n_uniq_estimate"]),
            lang=payload.get("lang"),
            pii=PII(payload["pii"]),
            ctype=CType(payload["ctype"]),
            length_buckets=dict(payload.get("length_buckets") or {}),
            prefix_hist=dict(payload.get("prefix_hist") or {}),
            first_letter_hist=dict(payload.get("first_letter_hist") or {}),
            min_len=int(payload.get("min_len", 0)),
            max_len=int(payload.get("max_len", 0)),
            min_lex=payload.get("min_lex"),
            max_lex=payload.get("max_lex"),
            digit_ratio=float(payload.get("digit_ratio", 0.0)),
            alpha_ratio=float(payload.get("alpha_ratio", 0.0)),
            space_ratio=float(payload.get("space_ratio", 0.0)),
            sample_redacted=tuple(payload.get("sample_redacted") or ()),
        )


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def iter_pairs(items: Iterable[Any]) -> Iterable[tuple[Any, Any]]:
    """Yield all unique unordered pairs from ``items``.

    Helper kept here because both the orchestrator and the CLI use it,
    and we want one tested implementation.
    """
    seq = list(items)
    n = len(seq)
    for i in range(n):
        for j in range(i + 1, n):
            yield seq[i], seq[j]