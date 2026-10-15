"""Statistical signature of a column.

Builds a :class:`mesh_silos.core.DistSignature` from a values iterable.
The signature is what the workers compare on. It is intentionally
small (≈ a few KB) so that the evidence graph stays inspectable.
"""

from __future__ import annotations

from collections import Counter
from typing import Iterable

from ..core import DistSignature
from .schema import pii_level, profile_column

_LENGTH_BUCKETS = ("≤4", "5-8", "9-16", "17-32", "33-64", "≥65")


def _bucket(length: int) -> str:
    if length <= 4:
        return "≤4"
    if length <= 8:
        return "5-8"
    if length <= 16:
        return "9-16"
    if length <= 32:
        return "17-32"
    if length <= 64:
        return "33-64"
    return "≥65"


def signature_from_values(
    values: Iterable[object],
    *,
    sample_size: int = 256,
) -> DistSignature:
    """Compute a content fingerprint.

    Nulls and empties are counted but never profiled.

    The returned signature carries at most ``sample_size`` **verbatim**
    column values in ``DistSignature.sample_values``, and that is load-bearing,
    not a leak of convenience. Four workers compute over those values — exact
    Jaccard, first-letter histograms, month buckets, Bloom sketches — and
    pseudonymising them would break all four *silently*: the digests still
    overlap and the Jaccard is unchanged, while the histogram becomes hex noise
    and the month buckets empty out. So the values are in the signature by
    design, they are in-process only, and no artefact may serialise them — every
    output publishes digests and shape. See the ``P0`` note below for the last
    artefact that got this wrong.
    """
    seq = list(values)
    n = len(seq)
    non_null = [v for v in seq if v is not None and v != ""]
    n_null = n - len(non_null)
    as_str = [str(v) for v in non_null]

    ctype = profile_column(as_str)
    pii = pii_level(ctype)

    # ---- length buckets -------------------------------------------------
    length_counter: Counter[str] = Counter(_bucket(len(s)) for s in as_str)
    length_buckets = {b: length_counter.get(b, 0) for b in _LENGTH_BUCKETS}

    # ---- prefix histogram (first 2 chars, lower) ------------------------
    prefix_counter: Counter[str] = Counter(s[:2].lower() for s in as_str if len(s) >= 2)
    # Cap to top 16 to keep it compact.
    prefix_hist = dict(prefix_counter.most_common(16))

    # ---- first-letter histogram -----------------------------------------
    first_letter_counter: Counter[str] = Counter(s[0].lower() for s in as_str if s and s[0].isalpha())
    first_letter_hist = dict(first_letter_counter.most_common(16))

    # ---- numeric / alpha / space ratios --------------------------------
    # v0.8.45: this used to be three independent passes over every
    # character of every value —
    #   sum(sum(1 for c in s if c.isdigit()) for s in as_str)   (x3)
    # — which on a 750k-row weave made `builtins.sum` the single hottest
    # entry in the profile (680 654 calls, ~6 s cumulative), cProfile-
    # measured. Counting once with ``Counter.update`` (a C-level bulk
    # update) and summing the tiny distinct-character table afterwards
    # gives the identical ratios in one pass instead of three.
    lengths = [len(s) for s in as_str]
    total = sum(lengths)
    if as_str:
        char_counts: Counter[str] = Counter()
        for s in as_str:
            char_counts.update(s)
        digit_chars = sum(n for c, n in char_counts.items() if c.isdigit())
        alpha_chars = sum(n for c, n in char_counts.items() if c.isalpha())
        space_chars = sum(n for c, n in char_counts.items() if c.isspace())
        digit_ratio = digit_chars / max(total, 1)
        alpha_ratio = alpha_chars / max(total, 1)
        space_ratio = space_chars / max(total, 1)
    else:
        digit_ratio = alpha_ratio = space_ratio = 0.0

    # ---- min / max length and lexical ----------------------------------
    if as_str:
        min_len, max_len = min(lengths), max(lengths)
        min_lex = min(as_str)
        max_lex = max(as_str)
    else:
        min_len = max_len = 0
        min_lex = max_lex = None

    # ---- sample (first N) ----------------------------------------------
    # P0 (2026-10): ``DistSignature.sample_values`` is MISNAMED. What
    # goes in here is verbatim column content — real emails, NIFs, IBANs,
    # phone numbers. The "redacted" in the name has never been true.
    #
    # Do not "fix" this by masking here. The workers need value identity,
    # not value text: ValueOverlapWorker computes an exact Jaccard over
    # the sets, DistributionWorker takes first letters, TemporalWorker
    # buckets by month, StructuralWorker builds a Bloom sketch and
    # FrameworkWorker regex-matches a declared legal form. Any per-value
    # pseudonym or digest breaks all four silently — the digests still
    # overlap, so the Jaccard is unchanged and nothing looks wrong, while
    # the first-letter histogram becomes hex noise and the month buckets
    # become empty. The reasoner prompt would likewise receive digests
    # instead of the values it is asked to compare.
    #
    # The rename this note used to ask for **has landed**: the attribute is
    # ``DistSignature.sample_values`` on both ``DistSignature`` and the cache
    # format. Treat it as raw personal data anyway — in-process only, never
    # serialise it into an artefact. The one worker that used to do exactly
    # that (IdentifierWorker) no longer does.
    sample = tuple(as_str[:sample_size])

    # ---- uniqueness ----------------------------------------------------
    uniq = len(set(as_str))

    return DistSignature(
        n=n,
        n_null=n_null,
        n_uniq_estimate=uniq,
        lang=None,
        pii=pii,
        ctype=ctype,
        length_buckets=length_buckets,
        prefix_hist=prefix_hist,
        first_letter_hist=first_letter_hist,
        min_len=min_len,
        max_len=max_len,
        min_lex=min_lex,
        max_lex=max_lex,
        digit_ratio=digit_ratio,
        alpha_ratio=alpha_ratio,
        space_ratio=space_ratio,
        sample_values=sample,
    )
