"""ValueOverlapWorker — verifies actual value overlap, not just shape.

## Why this worker exists (v0.6.0)

The pre-v0.6 pipeline promoted two columns to ``MATCH`` purely because
they *shaped* alike:

* ``IdentifierWorker`` fires on "both columns profile as ``nif_es``"
  — it never checks whether a single value is shared. Two unrelated
  NIF columns from two banks that happen to store different people
  still matched.
* ``DistributionWorker`` fires on first-letter / length-bucket
  similarity — so two *categorical* columns (``hospitales.Tipo`` vs
  ``hospitales.Nombre``) both being low-cardinality strings produced
  ``DISTRIBUTION + PATTERN`` = two mediums = ``CANDIDATE_LIKELY``.

That second case is the observed false-positive pattern: enums promote
because their shape matches, even though they model different concepts.

## What this worker does

It computes the **exact Jaccard overlap of the value sets** on the
profiled samples. This is the signal the shape-only workers cannot
produce:

* Two columns describing the *same* entity have genuinely shared
  values (a customer's NIF appears in both).
* Two columns describing *different* concepts have ~zero shared
  values, even when their shape is identical.

It emits two evidence types:

``VALUE_OVERLAP`` (strong)
    Exact Jaccard ≥ :data:`_OVERLAP_STRONG` — the columns demonstrably
    share real values. Promotes to ``MATCH`` when corroborated.

``VALUE_DISJOINT`` (negative)
    Jaccard ≈ 0 while both columns are low-cardinality enums — they
    look alike but share nothing. This vetoes the shape-only mediums
    so an enum-vs-enum pair can no longer reach ``CANDIDATE_LIKELY``
    on shape alone.

## Cost

Sets are built from ``signature.sample_redacted`` (≤ 256 samples), so
the worker is O(1) in the underlying row count — it never scans the
full column. That keeps it usable at the 1M-row scale.
"""

from __future__ import annotations

from typing import Iterable

from ...core import Evidence, EvidenceType
from .base import ColumnMeta

#: Jaccard overlap at or above which we trust a real match.
_OVERLAP_STRONG = 0.30

#: Jaccard at or below which two enums are "the same shape, no shared
#: content" — a negative signal.
_DISJOINT = 0.05

#: Below this many samples we cannot trust the overlap estimate at all.
_MIN_SAMPLES = 8

#: CTypes whose values are *instance identifiers*. For these, shared
#: values genuinely mean "same real-world entity", so a high overlap
#: is a match.
_INSTANCE_CTYPES: frozenset[str] = frozenset(
    {
        "email",
        "phone_e164",
        "nif_es",
        "nif_pt",
        "cif_es",
        "iban",
        "bic",
        "ein",
        "id_strong",
    }
)

#: A column counts as a *dimension* (a lookup category) only when it is
#: small in absolute terms AND sparse relative to its row count.
#:
#: The relative test is essential and was missing in the first cut. A
#: 60-row column with 60 distinct values is an identifier (one value per
#: row), not a category — but an absolute "<= 64 distinct" test called
#: it a category and vetoed perfectly reasonable identifier pairs.
_DIMENSION_MAX_DISTINCT = 32
_DIMENSION_MAX_DENSITY = 0.5


def _is_instance_column(sig) -> bool:
    return getattr(sig.ctype, "value", "") in _INSTANCE_CTYPES


def _is_dimension(sig, values: set[str]) -> bool:
    """True when a column is a lookup category rather than an identifier.

    Both tests must pass:

    * absolute — few distinct values (:data:`_DIMENSION_MAX_DISTINCT`);
    * relative — those values are a small share of the rows
      (:data:`_DIMENSION_MAX_DENSITY`), so the column repeats.

    A column with as many distinct values as rows fails the relative
    test regardless of its absolute count, which is what separates
    ``sucursal`` (8 values / 60 rows) from ``id`` (60 values / 60 rows).
    """
    n = max(int(getattr(sig, "n", 0) or 0), len(values), 1)
    if len(values) > _DIMENSION_MAX_DISTINCT:
        return False
    return (len(values) / n) <= _DIMENSION_MAX_DENSITY


def _value_set(sig) -> set[str]:
    """Normalised, non-empty value set from a signature's samples.

    Values are lower-cased and stripped because SILOS deliberately
    matches identifiers across formatting variants (12.345.678-A vs
    12345678A is the same NIF). We keep the punctuation so distinct
    concepts stay distinct.
    """
    out: set[str] = set()
    for s in sig.sample_redacted:
        if not isinstance(s, str):
            continue
        v = s.strip().lower()
        if v:
            out.add(v)
    return out


class ValueOverlapWorker:
    """Promote on *shared values*; veto on *shape-equal but disjoint*."""

    @property
    def worker_id(self) -> str:
        return "value_overlap_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        # Every pair with enough samples on both sides. The sample cap
        # keeps this cheap; we are scoring sample sets, not columns.
        eligible = [i for i, m in enumerate(metas) if len(m.signature.sample_redacted) >= _MIN_SAMPLES]
        for a in range(len(eligible)):
            for b in range(a + 1, len(eligible)):
                yield eligible[a], eligible[b]

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        lsig, rsig = left.signature, right.signature
        if len(lsig.sample_redacted) < _MIN_SAMPLES or len(rsig.sample_redacted) < _MIN_SAMPLES:
            return

        lvals = _value_set(lsig)
        rvals = _value_set(rsig)
        if not lvals or not rvals:
            return

        shared = lvals & rvals
        union = lvals | rvals
        jaccard = len(shared) / len(union) if union else 0.0

        l_dimension = _is_dimension(lsig, lvals)
        r_dimension = _is_dimension(rsig, rvals)
        both_instance = _is_instance_column(lsig) and _is_instance_column(rsig)

        # ---- perfect-overlap guard --------------------------------------
        # When *both* sides are lookup dimensions, a high overlap is a
        # property of the lookup, not evidence of shared identity: both
        # columns list the same ten cities by construction. Real
        # identifier columns hold one value per entity, so a shared
        # value there does mean "same entity".
        if l_dimension and r_dimension and not both_instance:
            yield Evidence(
                worker_id=self.worker_id,
                score=1.0 - jaccard,
                rationale=(
                    f"Shared lookup dimension ({len(lvals)} and "
                    f"{len(rvals)} distinct values over "
                    f"{getattr(lsig, 'n', '?')} and {getattr(rsig, 'n', '?')} "
                    f"rows, Jaccard={jaccard:.1%}) but neither column is an "
                    "instance identifier. Two columns listing the same "
                    "categories overlap by construction; that is not "
                    "evidence they model the same entity."
                ),
                evidence_type=EvidenceType.VALUE_DISJOINT,
                extras={
                    "jaccard": round(jaccard, 4),
                    "left_cardinality": len(lvals),
                    "right_cardinality": len(rvals),
                    "reason": "shared_dimension_not_identity",
                },
            )
            return

        if jaccard >= _OVERLAP_STRONG:
            yield Evidence(
                worker_id=self.worker_id,
                score=min(1.0, jaccard),
                rationale=(
                    f"Real value overlap: {len(shared)} shared values "
                    f"(Jaccard={jaccard:.1%}) out of {len(union)} distinct. "
                    "These columns carry the same actual data, not just "
                    "the same shape."
                ),
                evidence_type=EvidenceType.VALUE_OVERLAP,
                extras={
                    "jaccard": round(jaccard, 4),
                    "shared_count": len(shared),
                    "union_count": len(union),
                    "examples": sorted(shared)[:3],
                },
            )
            return

        # Negative signal: a lookup dimension that shares nothing with
        # the other column. The shape workers will happily call this a
        # match — a category column and a per-row id column can look
        # statistically similar — but mixing a category with an entity
        # column is never a real match, so we veto it.
        #
        # At least ONE side must be a dimension. Two high-cardinality
        # columns that share nothing are left alone: they may be
        # independent surrogate keys in two silos (ES-00001 vs
        # CRM-00001), which is precisely the CANDIDATE_LIKELY case a
        # human reviewer exists to resolve.
        if (l_dimension or r_dimension) and not both_instance and jaccard <= _DISJOINT and len(union) > 1:
            yield Evidence(
                worker_id=self.worker_id,
                score=1.0 - jaccard,
                rationale=(
                    f"Lookup-dimension column shares no values with the "
                    f"other column (Jaccard={jaccard:.1%}). Left has "
                    f"{len(lvals)} distinct values, right has {len(rvals)} "
                    f"— a category column cannot be joined to "
                    f"{'a category' if r_dimension else 'an entity'} "
                    "column. Shape-only evidence must not promote this."
                ),
                evidence_type=EvidenceType.VALUE_DISJOINT,
                extras={
                    "jaccard": round(jaccard, 4),
                    "left_cardinality": len(lvals),
                    "right_cardinality": len(rvals),
                    "reason": "category_vs_other_no_overlap",
                },
            )
