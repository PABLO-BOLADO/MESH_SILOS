"""MESH_SILOS matching workers — each one produces Evidence records.

The orchestrator is rule-based and parallel; workers are stateless
functions. They receive:

    (left_signature, right_signature, left_meta, right_meta)

and yield ``Evidence`` records. They never write to user data.

**Two workers are inert by default and say so here rather than only in
their own module.** :class:`~mesh_silos.matching.workers.semantic_worker.SemanticWorker`
resolves :func:`mesh_silos.slm.reasoner.llm_opted_in` and emits nothing unless
the operator opted in. :class:`~mesh_silos.matching.workers.embedding_worker.EmbeddingWorker`
emits nothing, ever, as shipped: it has no embedding model and no embedding
runtime is installed, and measurement showed its SHA-256 value-set fingerprint
changed no verdict in any run while costing most of the run time — see its
module docstring. A worker that fires and says nothing is worse than no
worker, so listing it in ``DEFAULT_WORKERS`` declares a capability the code
does not have.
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