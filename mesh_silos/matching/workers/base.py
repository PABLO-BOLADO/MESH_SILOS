"""Worker protocol."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from heapq import merge
from typing import Hashable, Iterable, Protocol, Sequence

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
    #: True when the signature came from the profile cache rather than from
    #: re-reading the source. Reported by ``weave(cache_stats=...)`` so an
    #: incremental run can be *shown* to have been incremental — the cache was
    #: off for its whole life precisely because nothing observed it working.
    from_cache: bool = False


class Worker(Protocol):
    """Protocol every matching worker implements."""

    @property
    def worker_id(self) -> str: ...

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        """Yield *promising* index pairs ``(i, j)`` into ``metas``.

        The orchestrator calls this first to know which column pairs
        are even worth scoring. Returning nothing is fine — it means
        "I have no opinions on this column set."

        **A candidate list is a sound over-approximation, never a
        decision.** ``evidence()`` decides. So ``candidates`` may skip a
        pair only when some property of the pair *provably* makes
        ``evidence()`` return nothing — never because the pair looks
        unpromising. Narrowing on a heuristic is how a matcher silently
        loses recall while every test still passes, which is why the
        helpers below are written to encode only necessary conditions
        and why each one names the reason it is sound.
        """
        ...

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        """Yield 0..N :class:`Evidence` records for a single pair."""
        ...


# ---------------------------------------------------------------------------
# Candidate generation at scale.
#
# Every worker used to enumerate its eligible columns and then take all
# unordered pairs of them: ``for a in range(n): for b in range(a+1, n)``. On a
# two-silo fixture that is thousands of pairs and honest; on a warehouse where
# one silo holds a few thousand tables it is tens of millions of pairs and the
# run does not finish. The cost is not the scoring — it is *enumerating pairs
# that could not possibly score*, and the fix is to invert on the property the
# worker's own gate already requires.
#
# ``pairs_with_equal_key`` covers the workers whose gate requires two columns to
# share an **exact per-column attribute** — a CType. That is a sound partition:
# the attribute is a property of a single column, so two columns in different
# buckets cannot pass the gate and skipping them loses nothing.
#
# ## What is deliberately NOT here
#
# A token-overlap index (``token -> [column]``, proposing pairs that share a
# token) was written for ``DistributionWorker`` on the argument that two columns
# whose sampled values share no first character have a Jensen-Shannon divergence
# of 1.0 and therefore cannot score. **The argument was wrong**, and the suite
# disproved it: that worker emits evidence when ``score = 1 - (jsd + ljsd)/2 >=
# 0.5``, so ``jsd = 1.0`` with ``ljsd = 0.0`` gives exactly **0.5** and is
# emitted. Disjoint-support pairs are real candidates. The index silently
# emptied the synthetic fixture's graph, which is the only reason it was caught.
#
# So there is no token index, and the reasoning is recorded here rather than in
# the worker it would have broken. Two rules follow, and they are the rules this
# module exists to state:
#
#   1. A candidate filter may encode only a property of a **single column** that
#      the gate *requires*. Anything derived from a pair — a divergence, a
#      similarity, a tolerance — belongs in ``evidence``, once.
#   2. "The score cannot reach the threshold" is an arithmetic claim about the
#      scoring rule, and implementing it in a second place makes two sources of
#      truth for the rule. Do not.
#
# ``ValueOverlapWorker`` is the sharper case of rule 1: its gate is *negative*
# (it must see pairs sharing nothing, in order to report `VALUE_DISJOINT`, which
# vetoes promotion elsewhere). Indexing it on shared sampled values would delete
# the veto and let false MATCHes through — a recall fix that becomes a
# precision bug.
# ---------------------------------------------------------------------------


def pairs_with_equal_key(keys: Sequence[Hashable]) -> Iterable[tuple[int, int]]:
    """Every ``i < j`` whose ``keys`` are equal, in ``(i, j)`` order.

    Sound only when the worker's evidence gate *requires* the key to match. The
    caller is responsible for that, and every call site names the gate.

    The pairs come out in the **same order the old all-pairs loop produced
    them** — ascending ``i``, then ascending ``j``. That is deliberate: the
    candidate stream feeds ``evidence_graph``, whose insertion order reaches
    ``weave.json``, so reordering it would rewrite every artefact for no
    reason. The per-bucket streams are already sorted, so a k-way merge
    restores the global order without materialising the pair set (which at
    warehouse scale is the memory the index exists to avoid).
    """
    buckets: dict[Hashable, list[int]] = defaultdict(list)
    for i, key in enumerate(keys):
        buckets[key].append(i)

    def _stream(indices: list[int]) -> Iterable[tuple[int, int]]:
        """Pairs inside one bucket, ``(i, j)`` ascending.

        A named function rather than an inline generator expression, because
        the expression would close over the loop variable and every stream
        would then enumerate the *last* bucket — a bug that yields plausible
        pairs and passes a smoke test. (It did: two buckets of two columns
        produced nothing at all, and the first workers to use this helper
        silently stopped proposing.)
        """
        for a in range(len(indices)):
            for b in range(a + 1, len(indices)):
                yield indices[a], indices[b]

    streams = [_stream(indices) for indices in buckets.values() if len(indices) > 1]
    return merge(*streams) if streams else iter(())

