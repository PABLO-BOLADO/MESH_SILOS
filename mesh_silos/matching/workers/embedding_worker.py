"""EmbeddingWorker — **suppressed**. It was never an embedding model.

## What this used to claim

The module docstring said "BGE-M3 semantic similarity" and every
rationale it emitted promised that BGE-M3 would arrive in the 0.2
release. No embedding model was ever loaded, and none ships in any
release of this project. The only
model on any contributor's disk is a *generative* GGUF for
``SemanticWorker``, and no embedding runtime is installed —
``sentence_transformers``, ``llama_cpp`` and ``fastembed`` are all absent.
The claim was false in a repo already at 0.8.

## What it actually computed

:func:`_hash_embed` SHA-256-hashes each sampled string into 64 floats. The
worker averaged those per column and took the cosine of the two
centroids. SHA-256 is a cryptographic digest with no notion of meaning,
so the result cannot be semantic similarity. Worse, it was not a signal
of anything: measured on the six-silo bank fixture at 0.8.35
(``out/probe_embedding.py``, ``out/probe_why.py``):

* 595 ``evidence()`` calls produced **24 records, of which 23 were
  ``1.000000`` exactly**, across only **2 distinct values in 24 records**.
* **22 of those 24 (92%) were pairs whose sampled value sets were
  literally identical.** Cosine 1.0 here just means "these two columns
  hold the same strings" — a fact
  :class:`~mesh_silos.matching.workers.value_overlap_worker.ValueOverlapWorker`
  already computes *exactly*, as Jaccard on the same samples, and reports
  as the **strong** ``VALUE_OVERLAP``.
* The one record that was not a duplicate (``country_residence`` vs
  ``country_iso``, cos 0.86) is on a pair that
  ``ValueOverlapWorker`` deliberately **vetoes** as
  ``shared_dimension_not_identity`` — the embedding worker was the only
  signal in the run arguing *for* a pair the better worker rejects.
* Suppressing it changed **no verdict at all**: 23 MATCH / 5
  CANDIDATE_LIKELY / 335 NO either way, and every other evidence-type
  count identical (``VALUE_OVERLAP`` 23 → 23, ``VALUE_DISJOINT``
  274 → 274).

So it was a strict duplicate of a stronger signal, it manufactured the
appearance of a second independent corroboration for facts already
established exactly, and it cost the most of any worker.

## Why it is off rather than relabelled

Keeping it with an honest rationale was the alternative, and it is
worse. ``EvidenceType.EMBEDDING`` is in ``MEDIUM_EVIDENCE``: a pair's
promotion counts distinct medium types, so a record that re-reports
``VALUE_OVERLAP`` under a second name inflates apparent agreement.
Twenty-four records saying "medium corroboration" for twenty-three pairs
that already matched on shared values is how an audit trail starts
looking better than the evidence warrants. This project's premise is
that its claims are true; a signal that cannot discriminate must not
sit in the evidence graph pretending to.

Hence: **off by default, and cheap when off.** ``candidates()`` yields
nothing, so the orchestrator never scores a pair and the worker costs
~0. Removing it from :data:`DEFAULT_WORKERS` is the remaining half of
this fix (see ``mesh_silos/matching/workers/pipeline.py``).

## Restoring it honestly

Only when a real embedding model is actually installed and loaded.
:func:`_embed_backend` is the seam: return real vectors there and the
scoring below becomes meaningful. Do not re-enable the hash path as
"semantic" — it is a value-set fingerprint, and
``ValueOverlapWorker`` already reports that fact properly and with a
stronger evidence type.
"""

from __future__ import annotations

import hashlib
import math
from typing import Iterable

from ...core import Evidence, EvidenceType
from .base import ColumnMeta

_EMBED_DIM = 64  # digest width; BGE-M3 would be 1024.


def _hash_embed(s: str, dim: int = _EMBED_DIM) -> tuple[float, ...]:
    """SHA-256 pseudo-embedding: a *string* fingerprint, not meaning.

    Folds each byte of the digest into the output vector, L2-normalised.
    Two strings share a high cosine only if they are the same string (or
    their column centroids happen to coincide), so this measures value-set
    identity. ``ValueOverlapWorker`` does that exactly and more cheaply.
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


def _embed_backend() -> bool:
    """Whether a real embedding model is available to score with.

    ``False`` everywhere in 0.8: no embedding runtime is installed and no
    embedding model ships with MESH_SILOS. Kept as the single seam to wire a
    genuine backend into, so the day one exists this module has exactly
    one honest place to change.
    """
    return False


class EmbeddingWorker:
    """Inert by default. ``evidence()`` emits nothing; ``candidates()`` yields nothing.

    Set ``enabled=True`` **only** alongside a real backend in
    :func:`_embed_backend`; see the module docstring for the measurement
    that justifies the default.
    """

    def __init__(self, *, enabled: bool = False) -> None:
        self._enabled = bool(enabled) and _embed_backend()

    @property
    def worker_id(self) -> str:
        return "embedding_worker_v1"

    @property
    def enabled(self) -> bool:
        return self._enabled

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        """No candidates while inert, so the worker costs nothing."""
        if not self._enabled:
            return
        for i in range(len(metas)):
            for j in range(i + 1, len(metas)):
                yield i, j

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        if not self._enabled:
            return
        if not left.signature.sample_values or not right.signature.sample_values:
            return

        # Centroid embedding per column, over the profiled samples.
        l_centroid: list[float] | None = None
        for s in left.signature.sample_values[:32]:
            e = _hash_embed(str(s))
            if l_centroid is None:
                l_centroid = list(e)
            else:
                l_centroid = [a + b for a, b in zip(l_centroid, e)]
        r_centroid: list[float] | None = None
        for s in right.signature.sample_values[:32]:
            e = _hash_embed(str(s))
            if r_centroid is None:
                r_centroid = list(e)
            else:
                r_centroid = [a + b for a, b in zip(r_centroid, e)]
        if l_centroid is None or r_centroid is None:
            return

        def _norm(v: list[float]) -> tuple[float, ...]:
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            return tuple(x / n for x in v)

        cos = sum(x * y for x, y in zip(_norm(l_centroid), _norm(r_centroid)))
        if cos < 0.5:
            return

        # Names the only thing that produced the number. The old text
        # promised a model that does not exist; this states what ran.
        yield Evidence(
            worker_id=self.worker_id,
            score=float(cos),
            rationale=(
                f"Structural fingerprint cosine {cos:.2f} over SHA-256 "
                "digests of sampled values. This is string/value-set "
                "identity, NOT semantic similarity — no embedding model "
                "is loaded, and none ships with MESH_SILOS. For shared values "
                "prefer VALUE_OVERLAP, which computes Jaccard exactly."
            ),
            evidence_type=EvidenceType.EMBEDDING,
            extras={
                "cos": cos,
                "model": "none",
                "scored_by": "sha256-value-set-fingerprint",
                "semantic": False,
            },
        )


__all__ = ["EmbeddingWorker"]