"""silomap connectors — read-only adapters for the supported silo formats.

All connectors implement :class:`silomap.connectors.base.Connector`.
They MUST be read-only. The whole point of silomap is that it never
writes back to user data — only to artefacts the user *chooses* to
deploy.

The protocol is intentionally small (three methods) so that adding a
new backend is a 30-line job.
"""

from .base import Connector, SiloAsset, ReadOnlyError
from .registry import open_silo, register

__all__ = ["Connector", "SiloAsset", "ReadOnlyError", "open_silo", "register"]