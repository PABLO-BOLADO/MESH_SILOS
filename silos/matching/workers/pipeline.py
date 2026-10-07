"""The canonical worker pipeline.

v0.7.3. This tuple used to be defined twice: once in
``silos.matching.orchestrator`` with eight workers, and once in
``silos.matching.workers`` with two. Anything importing the latter got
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

from .base import Worker
from .distribution_worker import DistributionWorker
from .embedding_worker import EmbeddingWorker
from .identifier_worker import IdentifierWorker
from .lateral_worker import LateralWorker
from .semantic_worker import SemanticWorker
from .structural_worker import StructuralWorker
from .temporal_worker import TemporalWorker
from .value_overlap_worker import ValueOverlapWorker

#: The eight-worker pipeline. Order matters only for readability; the
#: orchestrator runs them concurrently and combines their evidence.
DEFAULT_WORKERS: tuple[type[Worker], ...] = (
    IdentifierWorker,
    ValueOverlapWorker,
    DistributionWorker,
    TemporalWorker,
    LateralWorker,
    StructuralWorker,
    EmbeddingWorker,
    SemanticWorker,
)

__all__ = ["DEFAULT_WORKERS", "Worker"]