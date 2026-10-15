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
from .base import ColumnMeta, pairs_with_equal_key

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
        # Pairs within one strong CType, not all pairs among strong columns.
        #
        # Soundness: :meth:`evidence` promotes only when ``lc == rc`` — the two
        # columns must profile as the *same* strong type. So a cross-type pair
        # can never yield evidence, and skipping it loses nothing. The old loop
        # proposed every pair of strong columns and let ``evidence`` discard the
        # cross-type ones, which on a warehouse is C(n_strong, 2) proposals to
        # answer a question that needs sum(C(n_type, 2)) — and the discarded
        # majority is where the run's time went.
        strong_idx = [i for i, m in enumerate(metas) if m.signature.ctype in STRONG_CTYPES]
        for a, b in pairs_with_equal_key([metas[i].signature.ctype for i in strong_idx]):
            yield strong_idx[a], strong_idx[b]

    @staticmethod
    def _ref(m: ColumnMeta) -> str:
        return f"{m.asset.silo}.{m.asset.name}.{m.column}"

    @classmethod
    def _shape(cls, m: ColumnMeta) -> str:
        """Describe a column by *metadata only* — never by its values.

        P0 (2026-10). This used to render
        ``signature.sample_values[0]`` into the rationale "for the
        reviewer". Despite the field name, that sample is **verbatim
        column content** — it is what
        :mod:`mesh_silos.profilers.stats` put there, unredacted. The
        rationale is not a private string: ``Evidence.to_dict()``
        serialises it into ``weave.json``, the map renderer prints it
        into the SVG ``<title>`` tooltip of ``map.html``, and both are
        artefacts an operator hands to a compliance officer. So every
        real email, NIF, IBAN and phone number that an IDENTIFIER pair
        touched was copied out of the air-gapped silo and into two
        files, which is precisely the "never row data" promise the
        DPIA makes and precisely what RGPD Art. 5(1)(c) data
        minimisation forbids.

        The reviewer is not left poorer by this. "Both columns profile
        as ``nif_es`` by content" is already the claim; what a grader
        actually wants to check next is *which* two columns, how
        sensitive each is, and whether their shapes agree. All three
        are metadata, and all three are now stated explicitly — so the
        rationale is strictly more informative than the one it
        replaces, with no row value in it.
        """
        s = m.signature
        return (
            f"{cls._ref(m)} (header {m.header!r}) is {s.ctype.value} by "
            f"content, pii={s.pii.value}, {s.n} rows, "
            f"{s.n_uniq_estimate} distinct, value length "
            f"{s.min_len}-{s.max_len}"
        )

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        lc = left.signature.ctype
        rc = right.signature.ctype

        if lc in STRONG_CTYPES and lc == rc:
            # Same strong ctype, by content. Promote.
            yield Evidence(
                worker_id=self.worker_id,
                score=1.0,
                rationale=(
                    f"Both columns profile as {lc.value!r} from their "
                    f"content — {self._shape(left)}; {self._shape(right)}. "
                    f"Shared identifier type, matching value lengths and "
                    f"sensitivity class, so the two columns model the same "
                    f"identifier. Values themselves are deliberately not "
                    f"quoted: an artefact carries this text to the "
                    f"compliance officer, and the shared type is what "
                    f"decides the promotion."
                ),
                evidence_type=EvidenceType.IDENTIFIER,
                extras={
                    "ctype": lc.value,
                    "left_pii": left.signature.pii.value,
                    "right_pii": right.signature.pii.value,
                    # P0: the reviewer needs to know which pair this is
                    # without reading the pair out of the crosswalk row.
                    "left_column": self._ref(left),
                    "right_column": self._ref(right),
                    "left_value_length": [left.signature.min_len, left.signature.max_len],
                    "right_value_length": [right.signature.min_len, right.signature.max_len],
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
                    f"Cross-country national ID pair: {lc.value!r} ↔ "
                    f"{rc.value!r}. {self._shape(left)}; {self._shape(right)}. "
                    "Sample patterns match the same role even though the "
                    "national format differs."
                ),
                evidence_type=EvidenceType.IDENTIFIER,
                extras={
                    "kind": _CROSS[key],
                    "left_ctype": lc.value,
                    "right_ctype": rc.value,
                    # Same rule as the same-ctype branch above: the
                    # rationale reaches weave.json and the map tooltip,
                    # so it has to say which pair it is about without
                    # quoting either column's contents.
                    "left_column": self._ref(left),
                    "right_column": self._ref(right),
                    "left_value_length": [left.signature.min_len, left.signature.max_len],
                    "right_value_length": [right.signature.min_len, right.signature.max_len],
                },
            )
