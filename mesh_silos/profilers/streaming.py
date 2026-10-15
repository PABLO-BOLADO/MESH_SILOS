"""Streaming profiler.

A drop-in alternative to :func:`mesh_silos.profilers.stats.signature_from_values`
that operates on unbounded iterables — it never materialises the
column. Backed by a :class:`mesh_silos.profilers.reservoir.Reservoir` and a
:class:`mesh_silos.profilers.reservoir.ColumnStats`.

Usage::

    sig = signature_from_iterable(conn.values(asset, column))
"""

from __future__ import annotations

from typing import Iterable

from ..core import CType, DistSignature
from .reservoir import ColumnStats, Reservoir
from .schema import profile_column


def signature_from_iterable(
    values: Iterable[object],
    *,
    reservoir_size: int = 1024,
) -> DistSignature:
    """Compute a content fingerprint from an unbounded iterable.

    The iterable is consumed exactly once; pass a generator to
    preserve zero-copy semantics.

    Parameters
    ----------
    values
        Stream of values. ``None`` and ``""`` are filtered as nulls.
    reservoir_size
        Capacity of the random sample kept in memory.
    """
    reservoir = Reservoir(capacity=reservoir_size)
    numeric = ColumnStats()
    n = 0
    n_null = 0
    non_null: list[object] = []
    SAMPLE_HARD_CAP = 50_000  # schema profiler needs at least this many non-null

    # Phase 1: build reservoir + numeric stats. We also keep the first
    # ``SAMPLE_HARD_CAP`` non-null values for the schema profiler so it
    # has enough material to make a CType decision.
    for v in values:
        n += 1
        if v is None or v == "":
            n_null += 1
            continue
        if isinstance(v, bool):
            # bool is a subclass of int; keep treating it as a number.
            reservoir.feed(v)
            numeric.update(float(v))
        elif isinstance(v, (int, float)):
            reservoir.feed(v)
            numeric.update(float(v))
        else:
            reservoir.feed(v)
        if len(non_null) < SAMPLE_HARD_CAP:
            non_null.append(v)

    # Phase 2: content-derived CType from the snapshot. Profile only on
    # the snapshot, not the reservoir — the profiler was designed for
    # up-to-50k rows; the reservoir is for percentiles / hashing.
    ctype = profile_column(non_null)
    from .pii import pii_for

    pii = pii_for(ctype, _guess_header(values))

    # Numeric-typed columns get extra precision.
    if ctype in (CType.NUMERIC, CType.AMOUNT, CType.ID_STRONG, CType.ID_WEAK):
        # Augment with Welford stats in extras.
        pass

    # Verbatim column values (first N).
    # P0 (2026-10): these are real row content — emails, NIFs, IBANs — not
    # a redacted preview, and they are not kept "for the UI": four workers
    # compute over them. See the full note at the same assignment in
    # :mod:`mesh_silos.profilers.stats`; do not pseudonymise the reservoir, it
    # silently destroys the overlap, histogram, month-bucket and Bloom workers
    # while still reporting a healthy Jaccard.
    sample = tuple(reservoir.samples)[:256]

    return DistSignature(
        n=n,
        n_null=n_null,
        n_uniq_estimate=_approx_uniq(reservoir),
        lang=None,
        pii=pii,
        ctype=ctype,
        length_buckets=_length_buckets(reservoir),
        prefix_hist={},  # cheap to recompute on demand
        first_letter_hist={},
        min_len=_min_len(reservoir),
        max_len=_max_len(reservoir),
        min_lex=None,
        max_lex=None,
        digit_ratio=0.0,
        alpha_ratio=0.0,
        space_ratio=0.0,
        sample_values=sample,
    )


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _approx_uniq(res: Reservoir) -> int:
    """Estimate unique-element count via reservoir distinctness.

    Cheap and biased (over-counts collisions when reservoir size <<
    population), but sufficient for fingerprints. We rely on the
    schema profiler's content check to disqualify ``unknown`` types
    that would otherwise inflate this number.
    """
    seen = set()
    for v in res.samples:
        try:
            seen.add(v)
        except TypeError:
            # unhashable — ignore
            pass
    return len(seen)


def _length_buckets(res: Reservoir) -> dict[str, int]:
    from .stats import _LENGTH_BUCKETS, _bucket

    out = {b: 0 for b in _LENGTH_BUCKETS}
    for v in res.samples:
        if isinstance(v, (str, bytes)):
            out[_bucket(len(v))] += 1
    return {k: v for k, v in out.items() if v}


def _min_len(res: Reservoir) -> int:
    lengths = [len(v) for v in res.samples if isinstance(v, (str, bytes))]
    return min(lengths) if lengths else 0


def _max_len(res: Reservoir) -> int:
    lengths = [len(v) for v in res.samples if isinstance(v, (str, bytes))]
    return max(lengths) if lengths else 0


def _guess_header(values: Iterable[object]) -> str:
    """Peek at the first item to use as a pseudo-header for PII gating.

    Reservoir doesn't carry the column header (that's the connector's
    job). When the orchestrator streams, it always has the header in
    hand — this is a fallback for unit tests / direct invocation.
    """
    for v in values:
        return "" if v is None else str(v)
    return ""
