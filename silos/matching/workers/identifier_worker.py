"""IdentifierWorker — promotes columns that share a strong CType.

The most conservative worker in the toolbox. If two columns both
profile as ``email`` (or ``phone_e164``, ``iban``, ``nif_es`` …) by
content, we emit a single ``IDENTIFIER`` Evidence with score 1.0 and a
human-readable rationale.

If the two columns profile as the SAME weak CType (``id_weak``,
``numeric``, ``enum``) we do NOT promote — that signal is too noisy.
The header is irrelevant: a column called ``id`` is not promoted just
because its neighbour is also called ``id``.
"""

from __future__ import annotations

from typing import Iterable

from ...core import CType, Evidence, EvidenceType
from .base import ColumnMeta

#: CTypes strong enough that *content alone* is enough to promote.
STRONG_CTYPES: frozenset[CType] = frozenset(
    {
        CType.EMAIL,
        CType.PHONE_E164,
        CType.NIF_ES,
        CType.NIF_PT,
        CType.CIF_ES,
        CType.IBAN,
        CType.BIC,
        CType.EIN,
        CType.ID_STRONG,
    }
)


class IdentifierWorker:
    """Match columns whose content is unambiguously the same identifier."""

    @property
    def worker_id(self) -> str:
        return "identifier_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        # Suggest every unordered pair whose ctype is in STRONG_CTYPES.
        strong_idx = [i for i, m in enumerate(metas) if m.signature.ctype in STRONG_CTYPES]
        for a in range(len(strong_idx)):
            for b in range(a + 1, len(strong_idx)):
                yield strong_idx[a], strong_idx[b]

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        lc = left.signature.ctype
        rc = right.signature.ctype

        if lc in STRONG_CTYPES and lc == rc:
            # Same strong ctype, by content. Promote.
            yield Evidence(
                worker_id=self.worker_id,
                score=1.0,
                rationale=(
                    f"Both columns profile as {lc.value!r} from their content. "
                    f"Left sample: {left.signature.sample_redacted[0] if left.signature.sample_redacted else '∅'}; "
                    f"right sample: {right.signature.sample_redacted[0] if right.signature.sample_redacted else '∅'}."
                ),
                evidence_type=EvidenceType.IDENTIFIER,
                extras={
                    "ctype": lc.value,
                    "left_pii": left.signature.pii.value,
                    "right_pii": right.signature.pii.value,
                },
            )
            return

        # If both are IBAN but one happens to lack the country prefix on
        # a few rows (rare corruption), we still want the worker to see
        # it. Below is the borderline cross-ctype case: e.g. NIF_ES vs
        # NIF_PT — different regex, same concept.
        _CROSS = {
            (CType.NIF_ES, CType.NIF_PT): "national_id_cross_country",
            (CType.NIF_PT, CType.NIF_ES): "national_id_cross_country",
        }
        key = (lc, rc)
        if key in _CROSS:
            yield Evidence(
                worker_id=self.worker_id,
                score=0.85,
                rationale=(
                    f"Cross-country national ID pair: {lc.value!r} ↔ {rc.value!r}. "
                    "Sample patterns match the same role even though the "
                    "national format differs."
                ),
                evidence_type=EvidenceType.IDENTIFIER,
                extras={"kind": _CROSS[key]},
            )
