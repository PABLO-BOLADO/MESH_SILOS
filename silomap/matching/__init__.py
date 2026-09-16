"""silomap matching — deterministic orchestrator + content-evidence workers."""

from .orchestrator import weave, DEFAULT_WORKERS
from .evidence_graph import EvidenceGraph

__all__ = ["weave", "DEFAULT_WORKERS", "EvidenceGraph"]