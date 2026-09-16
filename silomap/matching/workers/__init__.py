"""silomap matching workers — each one produces Evidence records.

The orchestrator is rule-based and parallel; workers are stateless
functions. They receive:

    (left_signature, right_signature, left_meta, right_meta)

and yield ``Evidence`` records. They never write to user data.
"""

from .identifier_worker import IdentifierWorker
from .base import Worker

DEFAULT_WORKERS = (IdentifierWorker,)

__all__ = ["IdentifierWorker", "Worker", "DEFAULT_WORKERS"]