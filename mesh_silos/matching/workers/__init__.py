"""MESH_SILOS matching workers — each one produces Evidence records.

The orchestrator is rule-based and parallel; workers are stateless
functions. They receive:

    (left_signature, right_signature, left_meta, right_meta)

and yield ``Evidence`` records. They never write to user data.

**Two workers are inert by default and say so here rather than only in
their own module.** :class:`~mesh_silos.matching.workers.semantic_worker.SemanticWorker`
resolves :func:`mesh_silos.slm.reasoner.llm_opted_in` and emits nothing unless
the operator opted in. :class:`~mesh_silos.matching.workers.embedding_worker.EmbeddingWorker`
emits nothing while no embedding backend is installed, which is every
configuration that ships: no embedding runtime is in any extra. It is real code
behind that condition, not a promise — installing a backend through
:func:`mesh_silos.embeddings.set_backend` makes it emit, and
``tests/unit/test_embedding_worker.py`` exercises that path. Both stay out of
:data:`DEFAULT_WORKERS`: a worker that is wired in but silent declares a
capability the default run does not have, and a worker that is wired in *and*
fires changes every verdict in the product.
"""

from .base import Worker
from .identifier_worker import IdentifierWorker
from .pipeline import DEFAULT_WORKERS
from .value_overlap_worker import ValueOverlapWorker

__all__ = [
    "IdentifierWorker",
    "ValueOverlapWorker",
    "Worker",
    "DEFAULT_WORKERS",
]