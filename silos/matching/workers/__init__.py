"""silos matching workers — each one produces Evidence records.

The orchestrator is rule-based and parallel; workers are stateless
functions. They receive:

    (left_signature, right_signature, left_meta, right_meta)

and yield ``Evidence`` records. They never write to user data.
"""

from .base import Worker
from .identifier_worker import IdentifierWorker
from .value_overlap_worker import ValueOverlapWorker

DEFAULT_WORKERS = (IdentifierWorker, ValueOverlapWorker)

__all__ = ["IdentifierWorker", "ValueOverlapWorker", "Worker",
           "DEFAULT_WORKERS"]