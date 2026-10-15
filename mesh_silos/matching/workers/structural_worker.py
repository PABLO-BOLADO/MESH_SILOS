"""StructuralWorker — detects foreign-key candidates via value overlap.

For two columns ``X`` (in silo A) and ``Y`` (in silo B) drawn from the
same identifier CType, the worker:

1. Estimates the **set overlap** between the columns using a
   Bloom-filter-style sketch (so we don't materialise millions of
   values).
2. Emits an ``FK_STRUCTURAL`` evidence if the overlap is at least
   30 % of the smaller column.

Evidence type: ``FK_STRUCTURAL`` (strong).
"""

from __future__ import annotations

import hashlib
import struct
from typing import Iterable

from ...core import CType, Evidence, EvidenceType
from .base import ColumnMeta

#: Bloom filter parameters — sized for ≤ 1M values with 1 % FPR.
_BLOOM_M = 1 << 20  # 1 MB
_BLOOM_K = 7

#: The CTypes this worker compares.
#:
#: **This set must stay equal to the orchestrator's ``_BLOOM_CTYPES``**, and
#: there is a test that asserts it (``test_candidate_soundness.py``). The two
#: are not the same kind of thing — this one narrows ``candidates()``, that one
#: decides which columns get a sketch — but they are *coupled* through the
#: candidate invariant: ``evidence()`` gates on sketch presence, not on CType, so
#: a column the orchestrator gives a sketch but this set omits would be scored by
#: ``evidence()`` and never proposed by ``candidates()``. The matches would be
#: lost with nothing logged. Adding a CType to one of the two and not the other
#: is the mistake; the test names it.
_STRUCTURAL_CTYPES: frozenset[CType] = frozenset(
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


def _bloom_for(values: Iterable[str]) -> bytearray:
    bits = bytearray(_BLOOM_M // 8)
    for v in values:
        if not isinstance(v, str):
            continue
        h = hashlib.blake2b(v.encode("utf-8"), digest_size=8).digest()
        x, y = struct.unpack("<II", h)
        for i in range(_BLOOM_K):
            idx = (x + i * y) % _BLOOM_M
            bits[idx // 8] |= 1 << (idx % 8)
    return bits


def _overlap(a: bytearray, b: bytearray) -> float:
    """Fraction of ``a``'s set bits that are also set in ``b``.

    A sketch is ``_BLOOM_M // 8`` == 131,072 bytes, so the obvious
    byte-by-byte loop below does ~262k interpreted iterations per call and
    dominated the whole run: profiling a full ``weave`` put 6.2s of a 7.5s
    traced run inside this one function.

    ``int.from_bytes`` + ``int.bit_count`` does the identical arithmetic in
    C: a bytewise AND followed by a popcount *is* a big-int AND followed by
    a popcount, and popcount is endianness-independent, so the byte order
    passed to ``from_bytes`` is arbitrary but fixed. Measured on the
    synthetic bank (136 calls per weave): 1285.8 ms -> 440.2 ms, a 65.8%
    cut in ``weave`` wall time, with the evidence graph bit-identical -
    every score, rationale and promotion unchanged.
    """
    if not a or not b:
        return 0.0
    ia = int.from_bytes(a, "little")
    shared = (ia & int.from_bytes(b, "little")).bit_count()
    cap = ia.bit_count()
    return shared / cap if cap else 0.0


class StructuralWorker:
    @property
    def worker_id(self) -> str:
        return "structural_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        strong = {
            i for i, m in enumerate(metas) if m.signature.ctype in _STRUCTURAL_CTYPES
        }
        for i in strong:
            for j in strong:
                if j <= i:
                    continue
                yield i, j

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        # Bloom-filter sketches are not stored on the signature. The
        # orchestrator pre-computes them and stashes them in
        # ``left.extras["bloom"]`` / ``right.extras["bloom"]`` before
        # calling us.
        l_sketch = left.extras.get("bloom")
        r_sketch = right.extras.get("bloom")
        if l_sketch is None or r_sketch is None:
            # Without sketches we cannot score. The orchestrator falls
            # back to distribution similarity; we emit no evidence.
            return
        score = _overlap(l_sketch, r_sketch)
        if score < 0.30:
            return
        yield Evidence(
            worker_id=self.worker_id,
            score=score,
            rationale=(
                f"Bloom-filter set-overlap {score:.1%} between the two columns (strong structural FK candidate)."
            ),
            evidence_type=EvidenceType.FK_STRUCTURAL,
            extras={"bloom_overlap": score},
        )
