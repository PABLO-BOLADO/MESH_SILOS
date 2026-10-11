"""Content-based column type detection.

The cardinal rule from MASTER_PROMPT §2.4 — **match by content, not by
column name**. This module reads the *values* of a column and assigns
a :class:`silos_mesh.core.CType`. Headers are consulted only to *break
ties* between equally-plausible content types (e.g. ``id_strong`` vs
``id_weak``) and are never sufficient on their own.

All detection rules are deliberately simple regexes / numeric
heuristics. We are not running a model; we are running deterministic
guards. This keeps the orchestrator reproducible across machines and
suitable for air-gapped environments.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

from ..core import PII, CType

# ---------------------------------------------------------------------------
# Regex catalogue. Order matters: more specific patterns first.
# ---------------------------------------------------------------------------

_RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_RE_PHONE_E164 = re.compile(r"^\+[1-9]\d{6,14}$")
_RE_NIF_ES = re.compile(r"^\d{8}[A-Z]$")
_RE_CIF_ES = re.compile(r"^[ABCDEFGHJNPQRSUVW]\d{7}[A-Z0-9]$")
_RE_NIF_PT = re.compile(r"^\d{9}$")
_RE_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$")
_RE_BIC = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_RE_EIN = re.compile(r"^\d{2}-\d{7}$")
_RE_ISO_COUNTRY = re.compile(r"^[A-Z]{2}$")
_RE_ISO_CURRENCY = re.compile(r"^[A-Z]{3}$")
_RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RE_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$")
_RE_AMOUNT = re.compile(r"^-?\d{1,3}(?:[.,]\d{3})*[.,]\d{1,4}$|^-?\d+[.,]\d{1,4}$")
_RE_BOOL = re.compile(r"^(true|false|yes|no|0|1)$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Public API.
# ---------------------------------------------------------------------------


def profile_column(values: Iterable[object]) -> CType:
    """Return the most likely :class:`CType` for ``values``.

    ``values`` may include ``None``. We ignore nulls and profile the
    remainder. We need at least 3 non-null samples to commit to a
    non-``unknown`` type.
    """

    samples = [v for v in values if v is not None and v != ""]
    if len(samples) < 3:
        return CType.UNKNOWN

    as_str = [str(v).strip() for v in samples]

    # ---- exact-match detectors ------------------------------------------
    if _all_match(_RE_EMAIL, as_str):
        return CType.EMAIL
    if _all_match(_RE_PHONE_E164, as_str):
        return CType.PHONE_E164
    if _all_match(_RE_NIF_ES, as_str):
        return CType.NIF_ES
    if _all_match(_RE_NIF_PT, as_str):
        return CType.NIF_PT
    if _all_match(_RE_CIF_ES, as_str):
        return CType.CIF_ES
    if _all_match(_RE_IBAN, as_str):
        return CType.IBAN
    if _all_match(_RE_BIC, as_str):
        return CType.BIC
    if _all_match(_RE_EIN, as_str):
        return CType.EIN
    if _all_match(_RE_ISO_COUNTRY, as_str):
        # Disambiguate country (2 letters) vs currency (3 letters).
        if all(len(s) == 2 for s in as_str):
            return CType.ISO_COUNTRY
        return CType.ISO_CURRENCY
    if _all_match(_RE_ISO_CURRENCY, as_str):
        return CType.ISO_CURRENCY
    if _all_match(_RE_DATETIME, as_str):
        return CType.DATETIME
    if _all_match(_RE_DATE, as_str):
        return CType.DATE
    if _all_match(_RE_AMOUNT, as_str):
        return CType.AMOUNT
    if _all_match(_RE_BOOL, as_str):
        return CType.BOOLEAN

    # ---- numeric (lenient) ----------------------------------------------
    numeric_likes = sum(1 for s in as_str if _looks_numeric(s))
    if numeric_likes / len(as_str) >= 0.95:
        # Long sequences of digits with high uniqueness ⇒ strong id.
        digit_lengths = [len(s) for s in as_str if _looks_numeric(s)]
        if digit_lengths:
            avg_len = sum(digit_lengths) / len(digit_lengths)
            uniq = len(set(as_str))
            if avg_len >= 10 and uniq / len(as_str) >= 0.9:
                return CType.ID_STRONG
            if avg_len >= 4 and uniq / len(as_str) >= 0.5:
                return CType.ID_WEAK
        return CType.NUMERIC

    # ---- enum (low cardinality string) ----------------------------------
    counter = Counter(as_str)
    if 1 < len(counter) <= max(3, int(0.05 * len(as_str))) and all(
        re.match(r"^[A-Za-z0-9 _\-./]{1,32}$", s) for s in counter
    ):
        # Multi-word strings ("Ana Alonso") are NAMES, not enums.
        # Enums are short tokens like ``retail`` / ``premium``.
        if all(len(s.split()) == 1 for s in counter):
            return CType.ENUM

    # ---- name / address / free_text -------------------------------------
    alpha_ratio_likes = sum(1 for s in as_str if _looks_alpha(s, min_ratio=0.7))
    if alpha_ratio_likes / len(as_str) >= 0.85:
        # Address-like: contains digits AND letters.
        has_digit = any(re.search(r"\d", s) for s in as_str)
        has_comma = any("," in s for s in as_str)
        if has_digit and has_comma:
            return CType.ADDRESS
        # First-last word structure ⇒ name.
        word_counts = [len(s.split()) for s in as_str]
        if 2 <= sum(word_counts) / len(word_counts) <= 5:
            return CType.NAME
        return CType.FREE_TEXT

    return CType.UNKNOWN


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _all_match(regex: re.Pattern[str], items: list[str]) -> bool:
    return all(regex.match(x) for x in items)


def _looks_numeric(s: str) -> bool:
    cleaned = s.replace(",", "").replace(".", "").replace("-", "").replace("+", "")
    return cleaned.isdigit()


def _looks_alpha(s: str, min_ratio: float) -> bool:
    letters = sum(1 for c in s if c.isalpha())
    return (letters / max(len(s), 1)) >= min_ratio


def pii_level(ctype: CType) -> PII:
    """Heuristic PII level from a content-derived CType.

    This is intentionally conservative: anything that *can* identify a
    person on its own is at least ``MEDIUM``.
    """
    mapping = {
        CType.EMAIL: PII.MEDIUM,
        CType.PHONE_E164: PII.MEDIUM,
        CType.NIF_ES: PII.HIGH,
        CType.NIF_PT: PII.HIGH,
        CType.CIF_ES: PII.HIGH,
        CType.IBAN: PII.HIGH,
        CType.BIC: PII.MEDIUM,
        CType.EIN: PII.MEDIUM,
        CType.ISO_COUNTRY: PII.NONE,
        CType.ISO_CURRENCY: PII.NONE,
        CType.DATETIME: PII.LOW,
        CType.DATE: PII.LOW,
        CType.AMOUNT: PII.LOW,
        CType.ENUM: PII.LOW,
        CType.ID_STRONG: PII.MEDIUM,
        CType.ID_WEAK: PII.LOW,
        CType.NAME: PII.MEDIUM,
        CType.ADDRESS: PII.MEDIUM,
        CType.FREE_TEXT: PII.LOW,
        CType.BOOLEAN: PII.NONE,
        CType.NUMERIC: PII.LOW,
        CType.UNKNOWN: PII.LOW,
    }
    return mapping[ctype]
