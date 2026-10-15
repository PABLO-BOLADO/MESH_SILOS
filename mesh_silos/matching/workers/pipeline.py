"""The canonical worker pipeline.

v0.7.3. This tuple used to be defined twice: once in
``mesh_silos.matching.orchestrator`` with eight workers, and once in
``mesh_silos.matching.workers`` with two. Anything importing the latter got
a pipeline with no distribution, temporal, lateral, structural,
embedding or semantic worker — a materially different product
depending on the import path, which is the kind of bug that only shows
up in a reproduction and never in the test suite.

Both names now resolve to this one definition. It lives *inside* the
workers package because that is where every worker already is, so no
cross-package import is needed and no cycle can form: ``workers`` never
imports from ``matching``, and ``matching.orchestrator`` imports from
here one way only.
"""

from __future__ import annotations

from typing import Optional

from .base import Worker
from .distribution_worker import DistributionWorker
from .embedding_worker import EmbeddingWorker  # noqa: F401 - re-exported for the opt-in wiring below
from .framework_worker import FrameworkWorker
from .identifier_worker import IdentifierWorker
from .lateral_worker import LateralWorker
from .semantic_worker import SemanticWorker
from .structural_worker import StructuralWorker
from .temporal_worker import TemporalWorker
from .value_overlap_worker import ValueOverlapWorker

#: The nine-worker pipeline. Order matters only for readability; the
#: orchestrator runs them concurrently and combines their evidence.
#:
#: **SemanticWorker is in this tuple but is inert by default.** Listing
#: it here declares that the capability exists; it does *not* switch it
#: on. A bare ``SemanticWorker()`` resolves :func:`mesh_silos.slm.reasoner.llm_opted_in`,
#: which is False unless the operator set ``MESH_LLM_ENABLED=1`` or
#: passed ``--with-llm``, so the same tuple yields a rules-only run on a
#: machine with a GGUF and on one without. This used to be the other way
#: round - the worker scanned the disk for a model and loaded it - which
#: made the disk decide the product: 23 MATCH in 3.8 s with no model,
#: 143 MATCH in ~13 min with one. See :func:`default_workers`, which
#: makes the opt-in explicit at the wiring point rather than implicit in
#: the constructor.
#:
#: **FrameworkWorker is context, not a decision.** It emits nothing when
#: there is no Knowledge Framework at ``data/intake/framework.yml``, so
#: a project that never ran the intake behaves exactly as before.
DEFAULT_WORKERS: tuple[type[Worker], ...] = (
    IdentifierWorker,
    ValueOverlapWorker,
    FrameworkWorker,
    DistributionWorker,
    TemporalWorker,
    LateralWorker,
    StructuralWorker,
    # EmbeddingWorker is NOT here, deliberately, for two reasons that
    # survive v0.8.65.
    #
    # Its old content was a fake: it hashed each string with sha256 and
    # called the cosine "semantic similarity", so on a real weave 22 of
    # 24 records were pairs holding *identical value sets* — a strict
    # duplicate of ValueOverlapWorker, computed worse, at 84% of the
    # run. Measured cost of removing it: 0.574 s -> 0.203 s median, and
    # zero verdict changes. That implementation is deleted, not gated.
    #
    # What replaces it is a worker that embeds nothing itself and reads
    # vectors from a backend the caller installs. With no backend — every
    # shipped configuration, since no embedding runtime is in any extra
    # — candidates() yields nothing and the cost is zero. With one, the
    # decision to spend model time on *every* pair is the operator's, so
    # it stays opt-in by construction rather than by a flag that could
    # default to on. Wire it explicitly:
    #
    #     workers=DEFAULT_WORKERS + (EmbeddingWorker,)
    #
    # The import is live (not `noqa: F401` decoration) because the test
    # suite exercises the reachable path through it.
    SemanticWorker,
)


def default_workers(
    *,
    with_llm: Optional[bool] = None,
    workers: Optional[tuple[type[Worker], ...]] = None,
) -> tuple[Worker, ...]:
    """Instantiate :data:`DEFAULT_WORKERS`, binding the LLM opt-in.

    ``with_llm`` is tri-state so the three callers mean different
    things:

    * ``True``  — the operator asked for it (``--with-llm``).
    * ``False`` — the operator refused it; overrides the environment.
    * ``None``  — no explicit instruction, defer to ``MESH_LLM_ENABLED``.

    Only :class:`SemanticWorker` is parameterised; the other seven are
    constructed with their own defaults and are fully deterministic.
    """
    from ...slm.reasoner import llm_opted_in

    enabled = llm_opted_in() if with_llm is None else bool(with_llm)
    out: list[Worker] = []
    for w in (workers if workers is not None else DEFAULT_WORKERS):
        out.append(SemanticWorker(enabled=enabled) if w is SemanticWorker else w())
    return tuple(out)


__all__ = ["DEFAULT_WORKERS", "Worker", "default_workers"]