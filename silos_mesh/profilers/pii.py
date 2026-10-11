"""PII / GDPR special-category detection.

Combines content-derived CType with HEADER context to flag Art. 9
special categories. Headers alone are NEVER sufficient — the column
must both be content-typed AND named like an Art. 9 column for the
flag to fire. This keeps false-positive rates acceptable.
"""

from __future__ import annotations

from ..core import (
    EXCLUDED_PATTERNS,
    PII,
    SPECIAL_PATTERNS,
    CType,
)


def pii_for(ctype: CType, header: str) -> PII:
    """Compose header context with content CType.

    Precedence:
      1. Payroll patterns → ``PAYROLL`` (hard-excluded).
      2. Special-category patterns → ``SPECIAL`` (Art. 9 GDPR).
      3. Content-derived level for everything else.
    """
    h = (header or "").lower()

    for pattern in EXCLUDED_PATTERNS:
        if pattern in h:
            return PII.PAYROLL

    if ctype in (CType.FREE_TEXT, CType.NAME, CType.UNKNOWN):
        for pattern in SPECIAL_PATTERNS:
            if pattern in h:
                return PII.SPECIAL

    return _content_level(ctype)


def _content_level(ctype: CType) -> PII:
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
