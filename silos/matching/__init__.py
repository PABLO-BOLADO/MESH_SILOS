"""silos matching — deterministic orchestrator + content-evidence workers."""

from .evidence_graph import EvidenceGraph
from .orchestrator import DEFAULT_WORKERS, weave

__all__ = ["weave", "DEFAULT_WORKERS", "EvidenceGraph"]
