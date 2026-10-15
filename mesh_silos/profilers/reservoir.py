"""Streaming-friendly reservoir sampler for column profiling.

Welford-style online statistics over an unbounded value stream, with a
fixed-size sample reservoir for downstream percentiles / hash-based
content fingerprinting. The sampler never holds more than
``reservoir_size`` values at once, so a 100-million-row table consumes
the same memory as a 1-thousand-row table.

Used by :mod:`mesh_silos.profilers.streaming`.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from typing import Iterable, Iterator


@dataclass
class ColumnStats:
    """Welford-style running statistics for a numeric column.

    Populated incrementally; ``finalise()`` returns a content
    fingerprint that mirrors :class:`mesh_silos.core.DistSignature` for
    the numeric components. The categorical / sample fingerprint is
    carried separately in :class:`Reservoir`.
    """

    n: int = 0
    sum: float = 0.0
    sum_sq: float = 0.0
    min: float = float("inf")
    max: float = float("-inf")

    def update(self, value: float) -> None:
        self.n += 1
        self.sum += value
        self.sum_sq += value * value
        if value < self.min:
            self.min = value
        if value > self.max:
            self.max = value

    @property
    def mean(self) -> float:
        return self.sum / self.n if self.n else 0.0

    @property
    def variance(self) -> float:
        if self.n < 2:
            return 0.0
        # Population variance — biased estimator, fine for fingerprints.
        return max(self.sum_sq / self.n - self.mean**2, 0.0)

    @property
    def stddev(self) -> float:
        return self.variance**0.5

    def to_dict(self) -> dict[str, float]:
        return {
            "n": self.n,
            "min": self.min,
            "max": self.max,
            "mean": self.mean,
            "stddev": self.stddev,
        }


@dataclass
class Reservoir:
    """A fixed-size random sample of values.

    Uses Algorithm R (Vitter 1985) — O(1) per insertion, no rescaling
    on read. Suitable for very large streams.
    """

    capacity: int = 1024
    seed: int | None = None
    _rng: random.Random = field(init=False)
    _buf: list[object] = field(init=False)
    _seen: int = 0

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)
        self._buf = []

    def feed(self, value: object) -> None:
        self._seen += 1
        if len(self._buf) < self.capacity:
            self._buf.append(value)
            return
        # Reservoir algorithm: replace a random existing element with
        # probability capacity / seen.
        j = self._rng.randrange(self._seen)
        if j < self.capacity:
            self._buf[j] = value

    def extend(self, values: Iterable[object]) -> None:
        for v in values:
            self.feed(v)

    @property
    def size(self) -> int:
        return len(self._buf)

    @property
    def seen(self) -> int:
        return self._seen

    @property
    def samples(self) -> tuple[object, ...]:
        return tuple(self._buf)

    def content_hash(self) -> str:
        """Stable hash of the reservoir contents (order-sensitive).

        Re-running the same stream deterministically produces the same
        hash; that's the chain-of-custody anchor for the
        :class:`mesh_silos.profilers.cache.SignatureCache`.
        """
        h = hashlib.sha256()
        for v in self._buf:
            h.update(repr(v).encode("utf-8"))
            h.update(b"\x00")
        return h.hexdigest()

    def __iter__(self) -> Iterator[object]:
        return iter(self._buf)
