"""Core domain types for silos.

These types are the *lingua franca* between connectors, profilers,
workers, the orchestrator and exporters. They are deliberately small,
deterministic, and JSON-serialisable so they can travel through:

- in-process queues (Sprint 1, threading),
- serialised audit logs,
- the static ``map.html`` evidence graph.

Nothing here performs I/O. Anything that touches a user silo lives in
``mesh_silos.connectors`` and is gated by the read-only contract enforced
in ``mesh_silos.connectors.base``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Iterable, Optional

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
    in :mod:`mesh_silos.compliance`."""

    NONE = "none"  # publicly known data (country codes, currencies)
    LOW = "low"  # quasi-identifiers in isolation
    MEDIUM = "medium"  # identifying on its own (email, phone)
    HIGH = "high"  # direct identifier (NIF, IBAN, BIC)
    SPECIAL = "special"  # GDPR Art. 9 — health, ideology, biometric …
    PAYROLL = "payroll"  # hard-excluded per master prompt §2.6


# ---------------------------------------------------------------------------
# Hard-excluded patterns.
# ---------------------------------------------------------------------------


#: Substrings (case-insensitive) that flag a silo / table / column as
#: payroll-class. Detection triggers refusal unless ``--allow-payroll``
#: is passed explicitly.
EXCLUDED_PATTERNS: tuple[str, ...] = (
    "nomina",
    "nómina",
    "nomina_",
    "salario",
    "salary",
    "sueldo",
    "wage",
    "irpf",
    "mutua",
    "mutual",
    "finiquito",
    "settlement",
    "severance",
    "cotizacion",
    "cotización",
    "contribution",
    "afiliacion_sindical",
    "union_affiliation",
    "salud_laboral",
    "occupational_health",
    "sancion_disciplinaria",
    "disciplinary_action",
    "afiliacion",
    "afiliación",
    "trabajador",
    "empleado_rrhh",
)

#: GDPR Art. 9 special-category patterns. Detected, not silently
#: materialised; the worker emits an Evidence of type ``SPECIAL`` and
#: the column is reduced to pseudonymised statistics.
SPECIAL_PATTERNS: tuple[str, ...] = (
    "salud",
    "health",
    "diagnostico",
    "diagnosis",
    "ideologia",
    "ideology",
    "religion",
    "orientacion",
    "orientation",
    "biometric",
    "biometrico",
    "criminal",
    "penales",
    "racial",
    "etnia",
    "ethnicity",
)


# ---------------------------------------------------------------------------
# Evidence / CandidatePair.
# ---------------------------------------------------------------------------


class EvidenceType(str, Enum):
    """Origin of a piece of evidence in a CandidatePair.

    v0.7.5 removed ``LATERAL_2HOP`` and ``FRAMEWORK_GUIDED``: both were
    listed in :data:`STRONG_EVIDENCE` — so either would have promoted a
    pair alone — but nothing ever emitted them. A declared strong
    signal that can never fire is worse than an absent one.

    v0.7.8 restored ``FRAMEWORK_GUIDED`` **as an implementation**:
    ``mesh_silos/matching/workers/framework_worker.py`` now reads the
    Knowledge Framework the intake captures and emits it. It returns as
    code, which is what the removal note asked for.

    ``LATERAL_2HOP`` stays removed. It needs a genuine two-hop
    traversal (A~B, B~C, therefore A~C), which ``LateralWorker`` does
    not do — it compares a pair directly and emits PATTERN. Adding the
    enum back would reinstate the exact defect it was removed for.

    v0.8.65 fixed ``EMBEDDING``, which carried that defect in reverse.
    It was declared here *and* grouped into :data:`MEDIUM_EVIDENCE`, but
    the worker behind it gated on ``_embed_backend()`` returning a
    hard-coded ``False``, so the type was unreachable by construction —
    while the only code that could have emitted it was a SHA-256
    value-set fingerprint dressed up as a model. It stays declared now
    because the path is reachable and tested: install a backend via
    :func:`mesh_silos.embeddings.set_backend` and
    :class:`~mesh_silos.matching.workers.embedding_worker.EmbeddingWorker`
    emits it with the backend's own name and model on the record.
    ``tests/unit/test_embedding_worker.py`` asserts both halves, so the
    declaration cannot go stale again without a test failing.
    """

    IDENTIFIER = "IDENTIFIER"
    DISTRIBUTION = "DISTRIBUTION"
    EMBEDDING = "EMBEDDING"  # only from EmbeddingWorker, which needs an installed backend
    TEMPORAL = "TEMPORAL"
    FK_STRUCTURAL = "FK_STRUCTURAL"
    FRAMEWORK_GUIDED = "FRAMEWORK_GUIDED"  # the Knowledge Framework pairs them
    PATTERN = "PATTERN"
    SPECIAL = "SPECIAL"  # GDPR Art. 9 hit
    EXCLUSION = "EXCLUSION"  # payroll hit
    SEMANTIC = "SEMANTIC"  # local-LLM reasoner verdict
    VALUE_OVERLAP = "VALUE_OVERLAP"  # exact shared values (strong)
    VALUE_DISJOINT = "VALUE_DISJOINT"  # same shape, no shared values (negative)


#: Per the matching algorithm in MASTER_PROMPT §6.
#:
#: A type here promotes a pair on its own, so a type in this set that cannot fire
#: makes a run understate its own support. v0.7.4 fixed that for
#: ``FK_STRUCTURAL`` (the Bloom sketches it reads were never pre-computed) and
#: v0.8.65 for ``EMBEDDING``.
STRONG_EVIDENCE: frozenset[EvidenceType] = frozenset(
    {
        EvidenceType.IDENTIFIER,
        EvidenceType.FK_STRUCTURAL,
        EvidenceType.VALUE_OVERLAP,
        EvidenceType.FRAMEWORK_GUIDED,
    }
)

#: The middle tier, consumed by :meth:`CandidatePair.promotion` two ways:
#: ``medium_count >= 2`` yields ``CANDIDATE_LIKELY``, and
#: :meth:`CandidatePair._semantic_promotion` requires at least one algorithmic
#: medium before a high-confidence LLM verdict may promote a pair by itself.
#:
#: **``medium_count`` counts evidence *records*, not distinct types.** Two
#: records of one type reach the threshold of two. That matters before adding a
#: medium worker: one that emits twice for a pair, or that re-reports a finding
#: another worker already made, moves pairs to ``CANDIDATE_LIKELY`` without
#: adding independent support. It is why ``EmbeddingWorker``'s SHA-256
#: implementation was deleted in v0.8.65 rather than relabelled — 23 of its 24
#: records were ``VALUE_OVERLAP`` under a second name, i.e. a second medium
#: record for a fact already established exactly.
MEDIUM_EVIDENCE: frozenset[EvidenceType] = frozenset(
    {
        EvidenceType.DISTRIBUTION,
        EvidenceType.EMBEDDING,
        EvidenceType.TEMPORAL,
        EvidenceType.PATTERN,
    }
)

#: Negative evidence that vetoes shape-only promotion.
NEGATIVE_EVIDENCE: frozenset[EvidenceType] = frozenset(
    {
        EvidenceType.VALUE_DISJOINT,
    }
)

#: Local-LLM reasoner verdict tokens. Kept here (not in ``slm.reasoner``)
#: so the promotion rules in :class:`CandidatePair` don't need to import
#: the model-loading module just to read a constant.
VERDICT_MATCH = "MATCH"
VERDICT_NO = "NO"
VERDICT_UNCERTAIN = "UNCERTAIN"


# ---------------------------------------------------------------------------
# Match direction — the cardinality of a promoted relation.
# ---------------------------------------------------------------------------


class Cardinality(str, Enum):
    """How many rows on one side a row on the other side relates to.

    The notation is the one Power BI and ER modellers use, with ``X`` for
    "many" (a value that repeats):

      * ``1:1`` — both columns are unique. One left value matches one
        right value: a bijection over the overlap.
      * ``1:X`` — the left column is unique, the right repeats. One left
        row relates to many right rows (a header row and its lines).
      * ``X:1`` — the left repeats, the right is unique. Many left rows
        relate to one right row (the common foreign-key direction).
      * ``X:X`` — both repeat: many-to-many.

    ``UNKNOWN`` is a real, expected state and not a failure: a column the
    profiler saw no rows for (all-null, or an empty sample) has no
    measured uniqueness, and claiming ``1:1`` for it would be a guess
    dressed up as a fact. It renders as ``?`` so it can never be mistaken
    for a measured verdict.
    """

    ONE_TO_ONE = "1:1"
    ONE_TO_MANY = "1:X"
    MANY_TO_ONE = "X:1"
    MANY_TO_MANY = "X:X"
    UNKNOWN = "?"


#: Every value :class:`Cardinality` can take, for validation at the edges.
CARDINALITIES: frozenset[str] = frozenset(c.value for c in Cardinality)


def column_is_unique(sig: "DistSignature") -> bool | None:
    """Whether every value the profiler saw in a column is distinct.

    ``True`` when the profiler counted as many distinct values as rows
    (``n_uniq_estimate >= n``), ``False`` when values repeat, ``None`` when
    there is nothing to measure (``n <= 0``).

    It measures the *profiled* values, which are whatever the connector
    handed the profiler — not necessarily the whole table. A column read as
    a fixed-size sample can read as unique when the full column repeats.
    That is a real limit of the inference, and it is exactly why a
    direction can be overridden by hand; see :class:`Cardinality`.
    """
    n = getattr(sig, "n", 0)
    if n <= 0:
        return None
    return getattr(sig, "n_uniq_estimate", 0) >= n


def cardinality_from_uniqueness(
    left_unique: bool | None, right_unique: bool | None
) -> Cardinality:
    """Map each side's uniqueness to a :class:`Cardinality`.

    Side order is preserved: ``1:X`` means the **left** is the "1" and the
    right is the "X". Swapping the arguments swaps to ``X:1``.
    """
    if left_unique is None or right_unique is None:
        return Cardinality.UNKNOWN
    if left_unique and right_unique:
        return Cardinality.ONE_TO_ONE
    if left_unique:
        return Cardinality.ONE_TO_MANY
    if right_unique:
        return Cardinality.MANY_TO_ONE
    return Cardinality.MANY_TO_MANY


@dataclass(frozen=True)
class Evidence:
    """One atomic piece of evidence supporting a ``CandidatePair``."""

    worker_id: str
    score: float  # in [0.0, 1.0]
    rationale: str  # human-readable, auditor-first
    evidence_type: EvidenceType
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["evidence_type"] = self.evidence_type.value
        return canonicalise(d)  # v0.8.22: floats written at the published precision; see canonical_float.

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
    """Pointer to a column inside an asset inside a silo.

    ``schema`` and ``catalog`` are part of the identity, not decoration. A
    warehouse routinely holds ``ventas.orders`` and ``staging.orders``; two
    columns addressed only by ``(silo, asset, column)`` would be the same
    node in the evidence graph and their pairs would merge. They default to
    ``""`` so a source with no namespace (CSV, SQLite, XLSX) is unchanged.
    """

    silo: str
    asset: str
    column: str
    schema: str = ""
    catalog: str = ""

    @property
    def qualified_asset(self) -> str:
        """``catalog.schema.asset``, dropping the empty parts."""
        return ".".join(p for p in (self.catalog, self.schema, self.asset) if p)

    def to_dict(self) -> dict[str, str]:
        return {
            "silo": self.silo,
            "asset": self.asset,
            "column": self.column,
            "schema": self.schema,
            "catalog": self.catalog,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, str]) -> "ColumnRef":
        return cls(
            silo=payload["silo"],
            asset=payload["asset"],
            column=payload["column"],
            schema=payload.get("schema", ""),
            catalog=payload.get("catalog", ""),
        )


@dataclass(frozen=True)
class CandidatePair:
    """A pair of columns considered for matching."""

    left: ColumnRef
    right: ColumnRef
    evidence: tuple[Evidence, ...] = field(default_factory=tuple)
    #: Cardinality of the relationship, inferred from the two columns'
    #: profiled uniqueness by the orchestrator (see
    #: :func:`cardinality_from_uniqueness`), or set by hand through the API.
    #: ``None`` means "never computed"; ``"?"`` means "computed and
    #: unmeasurable". The two are distinct on purpose.
    direction: str | None = None

    def add(self, ev: Evidence) -> "CandidatePair":
        """Return a new CandidatePair with ``ev`` appended."""
        return CandidatePair(self.left, self.right, (*self.evidence, ev), self.direction)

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

        Negative evidence (``VALUE_DISJOINT``) blocks promotion to
        MATCH but never *downgrades* an existing strong-evidence match:
        a column pair the algorithm already tied together structurally
        stays matched, but the disagreement is preserved in the evidence
        list for the auditor.
        """
        if any(e.evidence_type == EvidenceType.EXCLUSION for e in self.evidence):
            return "EXCLUDED"
        if any(e.evidence_type == EvidenceType.SPECIAL for e in self.evidence):
            return "REDUCED"
        blocked = self._vetoed
        if self.has_strong and not blocked:
            return "MATCH"
        # LLM tie-breaker: a high-confidence SEMANTIC verdict can nudge
        # an under-supported pair across the threshold. The model alone
        # is not trusted — it needs at least one algorithmic
        # corroboration (any non-SEMANTIC medium) so a noisy model can't
        # promote a pair the algorithm rejected entirely.
        if not blocked:
            sem_promote = self._semantic_promotion()
            if sem_promote is not None:
                return sem_promote
        if self.medium_count >= 2 and not blocked:
            return "CANDIDATE_LIKELY"
        return "NO"

    @property
    def _vetoed(self) -> bool:
        """True when negative evidence forbids shape-only promotion.

        v0.6.0: ``ValueOverlapWorker`` emits ``VALUE_DISJOINT`` when two
        categorical columns share no values. Their shape alone must not
        promote them — this is what stops enum-vs-enum pairs (e.g. a
        hospital *type* column against a hospital *name* column) from
        reaching ``CANDIDATE_LIKELY``.
        """
        return any(e.evidence_type in NEGATIVE_EVIDENCE for e in self.evidence)

    def _semantic_promotion(self) -> Optional[str]:
        """LLM tie-breaker rule (v0.5.1).

        Returns ``"MATCH"`` if a high-confidence SEMANTIC verdict
        corroborates at least one algorithmic medium; ``"NO"`` if a
        high-confidence SEMANTIC NO contradicts the algorithmic
        evidence; ``None`` if the LLM stayed silent or its verdict is
        ambiguous.

        Threshold rationale: the local 1.7B model is noisy. Trust only
        verdicts with ``confidence >= 0.8`` *and* at least one
        non-SEMANTIC algorithmic medium (so a confused model can't
        promote a pair the algorithm rejected outright, and a noisy
        model can't demote one the algorithm matched).
        """
        sem_evs = [e for e in self.evidence if e.evidence_type == EvidenceType.SEMANTIC]
        if not sem_evs:
            return None
        # Confirm there is at least one algorithmic corroboration —
        # otherwise the model is voting alone, which we don't allow.
        algo_mediums = sum(1 for e in self.evidence if e.evidence_type in MEDIUM_EVIDENCE)
        if algo_mediums == 0 and not self.has_strong:
            return None
        best_match = max(
            (e for e in sem_evs if e.extras.get("verdict") == VERDICT_MATCH and e.extras.get("confidence", 0.0) >= 0.8),
            key=lambda e: e.extras.get("confidence", 0.0),
            default=None,
        )
        if best_match is not None:
            return "MATCH"
        best_no = max(
            (e for e in sem_evs if e.extras.get("verdict") == VERDICT_NO and e.extras.get("confidence", 0.0) >= 0.8),
            key=lambda e: e.extras.get("confidence", 0.0),
            default=None,
        )
        if best_no is not None and self.has_strong:
            # Contradiction: algorithm is sure, model says NO with
            # confidence. Honour the algorithm and keep the original
            # MATCH — but record the disagreement for auditors.
            return None
        if best_no is not None and algo_mediums == 1:
            # Demote a single-medium pair the model rejects confidently.
            return "NO"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "left": self.left.to_dict(),
            "right": self.right.to_dict(),
            "evidence": [e.to_dict() for e in self.evidence],
            "promotion": self.promotion,
            "best_score": canonical_float(self.best_score),  # v0.8.22; promotion above uses the UNrounded score.
            "direction": self.direction,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CandidatePair":
        return cls(
            left=ColumnRef.from_dict(payload["left"]),
            right=ColumnRef.from_dict(payload["right"]),
            evidence=tuple(Evidence.from_dict(e) for e in payload.get("evidence", [])),
            direction=payload.get("direction"),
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
    sample_values: tuple[str, ...] = field(default_factory=tuple)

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
            "sample_values": list(self.sample_values),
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
            # Pre-0.8.11 caches serialised this under the aspirational name
            # ``sample_redacted``; read it so an existing cache still loads.
            sample_values=tuple(
                payload.get("sample_values") or payload.get("sample_redacted") or ()
            ),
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


# ---------------------------------------------------------------------------
# Canonical serialisation of floats.
#
# NOTE ON PLACEMENT (v0.8.22): this block deliberately lives at the END of
# the module. ``mesh_silos/compliance/generators.py`` cites this file by
# absolute line number (``mesh_silos/core.py:84``, ``:175``, ``:281``, ``:295``,
# ``:297``, ``:327``) and ``tests/unit/test_compliance_claims.py`` fails
# the build if a citation stops resolving to a real, non-blank line
# carrying the symbol it claims. Adding anything above those lines would
# silently invalidate a compliance citation. Anything new goes here.
# ---------------------------------------------------------------------------

#: Decimal places every float is written at, everywhere an Evidence or a
#: CandidatePair is serialised.
#:
#: v0.8.22. This exists because of a measured defect, not a preference.
#: ``DistributionWorker._jensen_shannon`` and
#: ``TemporalWorker._jensen_shannon`` accumulate ``out += pa*log2(pa/pb)``
#: over a ``set`` of strings. CPython randomises ``str.__hash__`` per
#: process, so that set iterates in a different order in every run, and
#: float addition is not associative — the same inputs summed in a
#: different sequence differ in the last bit. Measured on the synthetic
#: bank fixture: ``jsd_first_letter`` came out as
#: ``-0.4897114524550371`` in one run and ``-0.48971145245503706`` in the
#: next; one JSD took 4 distinct values across 12 hash seeds, spanning
#: 5.2e-18 (~3 ULP). It is NOT the thread pool and NOT profile ordering:
#: ``write_candidates_json`` emits no ``DistSignature``, so the profile
#: cache cannot reach an artefact at all.
#:
#: The numerical fix belongs in those two workers — iterate ``vocab`` in
#: sorted order, or accumulate with ``math.fsum``. Both are verified to
#: collapse the spread to a single value across hash seeds. Those modules
#: were outside this change set, so what ships here is deliberately the
#: SECOND line of defence: it makes the *serialised form* deterministic,
#: not the arithmetic. The in-memory double is untouched and ``promotion``
#: is still computed from the unrounded value, so no promotion decision
#: can move because of this.
#:
#: 12 places is chosen to sit far above the noise and far below anything an
#: auditor reads: ~4 orders of magnitude coarser than the ~5e-18 drift it
#: removes, and still ~9 orders finer than the 2-decimal figures the
#: rationales print. No promotion rule in this module compares a score to a
#: threshold (``0.15``, ``0.5``, ``0.8``) at anything near 1e-12
#: precision, so rounding cannot flip one; and because ``promotion`` is
#: written as its own field, any genuine decision difference still shows
#: up in the bytes even when two scores round to the same 12 places.
SERIALISED_FLOAT_DECIMALS = 12


def canonical_float(value: float) -> float:
    """Round a float to the precision MESH_SILOS publishes it at."""
    return round(float(value), SERIALISED_FLOAT_DECIMALS)


def canonicalise(value: Any) -> Any:
    """Recursively apply :func:`canonical_float` to every float in ``value``.

    ``int`` and ``bool`` pass through untouched: integer counts (``n``,
    ``n_null``) are already exact and must stay ints in the JSON, not
    become floats, and a bool is not a float subclass.
    """
    if isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return canonical_float(value)
    if isinstance(value, dict):
        return {k: canonicalise(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonicalise(v) for v in value]
    return value
