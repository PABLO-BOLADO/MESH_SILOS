"""Worker protocol."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Protocol

from ...connectors.base import SiloAsset
from ...core import DistSignature, Evidence


@dataclass(frozen=True)
class ColumnMeta:
    """Asset + column identifiers + header context.

    Headers are part of the meta but NOT the type decision - the
    signature already carries the content-derived CType.

    ``extras`` is a free-form, mutable dict workers can use to attach
    pre-computed artefacts (e.g. Bloom sketches) without forcing every
    caller to re-derive them. The dict is mutable in place even though
    the dataclass is frozen — that is the standard escape hatch.
    """

    asset: SiloAsset
    column: str
    header: str
    signature: DistSignature
    extras: dict = field(default_factory=dict)


class Worker(Protocol):
    """Protocol every matching worker implements."""

    @property
    def worker_id(self) -> str: ...

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        """Yield *promising* index pairs ``(i, j)`` into ``metas``.

        The orchestrator calls this first to know which column pairs
        are even worth scoring. Returning nothing is fine — it means
        "I have no opinions on this column set."
        """
        ...

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        """Yield 0..N :class:`Evidence` records for a single pair."""
        ...
