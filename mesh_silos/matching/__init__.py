"""MESH_SILOS matching — deterministic orchestrator + content-evidence workers.

v0.7.3: the worker pipeline has a single definition, in
``mesh_silos.matching.workers.pipeline``, re-exported from both the workers
package and the orchestrator. It used to be spelled out twice with
different contents.
"""

from .evidence_graph import EvidenceGraph
from .orchestrator import OrchestratorConfig, weave
from .workers.pipeline import DEFAULT_WORKERS

__all__ = ["weave", "OrchestratorConfig", "DEFAULT_WORKERS", "EvidenceGraph"]