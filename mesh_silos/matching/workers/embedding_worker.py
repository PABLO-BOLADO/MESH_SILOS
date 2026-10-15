"""EmbeddingWorker — inert without a backend, real with one.

This module scores two columns by the cosine of their centroid embeddings. It
does not embed anything itself: it consumes vectors from the backend installed
through :func:`mesh_silos.embeddings.set_backend`, and with none installed it
emits nothing and proposes nothing.

## What it used to claim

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
worse. ``EvidenceType.EMBEDDING`` is in ``MEDIUM_EVIDENCE``, and
:meth:`CandidatePair.promotion` treats ``medium_count >= 2`` as
``CANDIDATE_LIKELY`` — counting **records**, not distinct types. A record
that re-reports ``VALUE_OVERLAP`` under a second name is therefore a
second medium record for a fact already established, and it moves pairs
across a threshold. Twenty-three of the old worker's twenty-four records
were exactly that. An audit trail that shows more agreement than the
evidence contains is the one failure this project cannot ship.

So the decision was to stop producing it: **off by default.**
``candidates()`` yields nothing without a backend, so the orchestrator
never scores a pair and the worker costs ~0.

## Restoring it honestly

Only when a real embedding model is actually installed and loaded, which means
the caller installs one through :func:`mesh_silos.embeddings.set_backend`. This
module no longer contains a scoring path of its own: it consumes vectors and
nothing else, so there is no fake left to mistake for a model. The SHA-256
"backend" that used to live here is deleted rather than gated, because a
plausible-looking implementation behind a `return False` is one edit away from
being believed again.

## The declared evidence type, and why it is allowed to stay

``EvidenceType.EMBEDDING`` is declared in ``core.py``, grouped into
``MEDIUM_EVIDENCE``, and ``medium_count`` counts records in that set toward the
``CANDIDATE_LIKELY`` threshold — so a type that is declared but cannot fire is
the defect those two lines are supposed to prevent, not a harmless decoration.
Until v0.8.65 the opposite of the declaration was true: the old
``_embed_backend()`` returned ``False`` unconditionally, so the type was
unreachable by construction and the only code that could have emitted it was the
deleted SHA-256 fingerprint. ``LATERAL_2HOP`` was removed in v0.7.5 for exactly
this — a declared signal that can never fire is worse than an absent one.

The type stays because the path is **reachable and tested**: install a backend
and this worker emits it, with the backend's own ``name`` and ``model`` on the
record. ``tests/unit/test_embedding_worker.py`` asserts both halves — nothing
without a backend, a real record with one — so the declaration cannot go stale
again silently. If that test is ever deleted, the type has to go with it.
"""

from __future__ import annotations

import math
from typing import Iterable

from ...core import Evidence, EvidenceType
from ...embeddings import get_backend
from .base import ColumnMeta

#: How many sampled values per column go into the centroid. The profiler keeps at
#: most 256; 32 is enough for a stable centroid and bounds the model's cost, which
#: is the dominant one once a real backend is installed.
_CENTROID_SAMPLES = 32


class EmbeddingWorker:
    """Inert while no backend is installed. Real when one is.

    ``candidates()`` yields nothing without a backend, so the worker costs
    nothing in the default configuration — no pair is submitted, and the
    orchestrator never schedules a scoring task for it.
    """

    @property
    def worker_id(self) -> str:
        return "embedding_worker_v1"

    @property
    def enabled(self) -> bool:
        """Whether a backend is installed *right now*.

        Read live from the seam rather than captured at construction: a backend
        installed after the pipeline was built is a legitimate ordering (a
        launcher may wire it in an application startup hook), and a cached answer
        would make the worker's behaviour depend on import order.
        """
        return get_backend() is not None

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        """Every pair, but only when there is something to score with.

        All-pairs is honest here in a way it is not for the other workers: cosine
        similarity is not gated by CType, type or shape, so there is no
        single-column property to invert on. The cost is why the worker is
        opt-in and why ``_CENTROID_SAMPLES`` is bounded.
        """
        if not self.enabled:
            return
        for i in range(len(metas)):
            for j in range(i + 1, len(metas)):
                yield i, j

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        backend = get_backend()
        if backend is None:
            return

        l_vec = self._centroid(backend, left)
        r_vec = self._centroid(backend, right)
        if l_vec is None or r_vec is None:
            return
        if len(l_vec) != len(r_vec):
            raise ValueError(
                f"Embedding backend {backend.name!r} returned {len(l_vec)} dimensions "
                f"for {self._ref(left)} and {len(r_vec)} for {self._ref(right)}. "
                f"Similarity is only defined between vectors of one width; a backend "
                f"that varies its width would have its output silently truncated."
            )

        cos = sum(x * y for x, y in zip(self._norm(l_vec), self._norm(r_vec)))
        if cos < 0.5:
            return

        yield Evidence(
            worker_id=self.worker_id,
            score=float(cos),
            # Names the weights that produced the number, because a similarity
            # nobody can attribute to a model is not evidence.
            rationale=(
                f"Cosine similarity {cos:.3f} between column centroids from "
                f"{backend.name!r} ({backend.model!r}), over "
                f"{_CENTROID_SAMPLES} sampled values per column. This measures "
                f"what the named model encodes, which is not the same claim as "
                f"shared values — prefer VALUE_OVERLAP where values actually "
                f"overlap, and read this as corroboration only."
            ),
            evidence_type=EvidenceType.EMBEDDING,
            extras={
                "cos": cos,
                "backend": backend.name,
                "model": backend.model,
                "samples_per_column": _CENTROID_SAMPLES,
            },
        )

    # ------------------------------------------------------------------
    # Internals.
    # ------------------------------------------------------------------

    @staticmethod
    def _ref(m: ColumnMeta) -> str:
        return f"{m.asset.silo}.{m.asset.name}.{m.column}"

    @staticmethod
    def _samples(meta: ColumnMeta) -> list[str]:
        return [str(s) for s in meta.signature.sample_values[:_CENTROID_SAMPLES] if s]

    @classmethod
    def _centroid(cls, backend, meta: ColumnMeta) -> tuple[float, ...] | None:
        """The mean vector of one column's sampled values.

        ``None`` when the column has nothing to embed, so the caller skips the
        pair instead of comparing a zero vector against a real one — which would
        score 0.0 and look like a considered verdict.
        """
        samples = cls._samples(meta)
        if not samples:
            return None
        vectors = backend.embed(samples)
        if not vectors:
            return None
        width = len(vectors[0])
        if width == 0:
            return None
        total = [0.0] * width
        for v in vectors:
            if len(v) != width:
                raise ValueError(
                    f"Embedding backend returned vectors of differing width "
                    f"({width} then {len(v)}) within one call."
                )
            for i, x in enumerate(v):
                total[i] += float(x)
        n = float(len(vectors))
        return tuple(x / n for x in total)

    @staticmethod
    def _norm(v: tuple[float, ...]) -> tuple[float, ...]:
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return tuple(x / n for x in v)


__all__ = ["EmbeddingWorker"]