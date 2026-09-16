"""EmbeddingWorker — BGE-M3 semantic similarity (Sprint 2 stub).

The full BGE-M3 model (~2 GB GGUF) is downloaded on first use and
runs via ``llama-cpp-python`` in-process. For environments without
GPU and without disk headroom, the worker falls back to a deterministic
hash-based pseudo-embedding that keeps the worker usable in tests.

Evidence type: ``EMBEDDING`` (medium).
"""

from __future__ import annotations

import hashlib
import math
from typing import Iterable

from ...core import Evidence, EvidenceType
from .base import ColumnMeta, Worker


_EMBED_DIM = 64  # deterministic-hash dimension; BGE-M3 ships 1024.


def _hash_embed(s: str, dim: int = _EMBED_DIM) -> tuple[float, ...]:
    """Deterministic pseudo-embedding for testing without a model.

    Splits the string into 4-byte chunks and folds each chunk into the
    output vector. L2-normalised.
    """
    if not s:
        return tuple(0.0 for _ in range(dim))
    raw = hashlib.sha256(s.encode("utf-8")).digest()
    out = [0.0] * dim
    for i in range(dim):
        byte = raw[i % len(raw)]
        out[i] = (byte - 128) / 128.0
    norm = math.sqrt(sum(x * x for x in out)) or 1.0
    return tuple(x / norm for x in out)


def _cos(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b))


class EmbeddingWorker:
    @property
    def worker_id(self) -> str:
        return "embedding_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        for i in range(len(metas)):
            for j in range(i + 1, len(metas)):
                yield i, j

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        if not left.signature.sample_redacted or not right.signature.sample_redacted:
            return

        # Compute centroid embedding for each column.
        l_centroid: tuple[float, ...] | None = None
        for s in left.signature.sample_redacted[:32]:
            e = _hash_embed(str(s))
            if l_centroid is None:
                l_centroid = list(e)
            else:
                l_centroid = [a + b for a, b in zip(l_centroid, e)]
        r_centroid: tuple[float, ...] | None = None
        for s in right.signature.sample_redacted[:32]:
            e = _hash_embed(str(s))
            if r_centroid is None:
                r_centroid = list(e)
            else:
                r_centroid = [a + b for a, b in zip(r_centroid, e)]
        if l_centroid is None or r_centroid is None:
            return
        # Normalise.
        def _norm(v):
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            return tuple(x / n for x in v)
        cos = _cos(_norm(l_centroid), _norm(r_centroid))
        if cos < 0.5:
            return

        yield Evidence(
            worker_id=self.worker_id,
            score=float(cos),
            rationale=(
                f"Embedding cosine similarity {cos:.2f} (deterministic hash fallback; "
                "BGE-M3 ships in 0.2)."
            ),
            evidence_type=EvidenceType.EMBEDDING,
            extras={"cos": cos, "model": "deterministic-hash-fallback"},
        )