"""Embedding backends — the seam ``EmbeddingWorker`` scores through.

## What this package used to be

A three-line placeholder that said "the BGE-M3 embedding worker is scheduled for
Sprint 2". Sprint 2 shipped years of versions ago (the repo calls 0.2 ancient
history) and no embedding model ever arrived. A promise of a capability, in a
package that was in the wheel's ``packages`` list, is the same defect shape this
project keeps deleting elsewhere: it tells a reader the tool does something it
does not.

## What it is now

One protocol and one injection point. Nothing more, and deliberately so.

:class:`EmbeddingBackend` is what an embedder has to look like: a ``name``, the
``model`` it is showing, and an ``embed`` that turns strings into vectors.
:func:`set_backend` installs one; :func:`get_backend` reads it.

**There is no auto-detection, and that is the point.** The obvious next step is a
``detect_backend()`` that tries ``sentence_transformers``, then ``fastembed``,
then ``llama_cpp`` and builds a backend from whichever imports. That would add
three code paths for three runtimes, none of which can be exercised on this
machine — a connector that is *implemented, not verified*, which is exactly the
debt this project already carries for the cloud warehouses and has decided to
stop accruing. Loading a model is deployment-specific (which weights, which
device, which dtype); the caller who owns that decision installs the backend,
and this package only consumes vectors.

## Wiring a real backend

```python
from mesh_silos.embeddings import set_backend

class MyModel:
    name = "sentence-transformers"
    model = "BAAI/bge-m3"

    def embed(self, texts):
        return [tuple(v) for v in self._model.encode(list(texts))]

set_backend(MyModel())
```

Then instantiate the worker and pass it explicitly, because it stays out of
``DEFAULT_WORKERS``:

```python
from mesh_silos.matching.workers.pipeline import DEFAULT_WORKERS
from mesh_silos.matching.workers.embedding_worker import EmbeddingWorker

weave(connectors, workers=DEFAULT_WORKERS + (EmbeddingWorker,))
```

**Why it is not in the default tuple.** In v0.8.36 the worker's *old* content — a
SHA-256 value-set fingerprint calling itself semantic similarity — was measured at
24 records for 595 scored pairs, 23 of them cosine exactly 1.0, 22 of those on
pairs holding literally identical sampled value sets. It was a duplicate of
``VALUE_OVERLAP`` computed worse, and it cost 84% of the run. With a real backend
that reasoning expires, but the *decision* to spend model time on every pair is
the operator's, so the worker is opt-in by construction rather than by a flag
that could default to on.

## The vector contract

``embed`` takes strings and returns one vector per input, **in the same order**.
Lengths must agree across calls — ``EmbeddingWorker.evidence`` compares vectors
from two different calls, so a backend that returns 1024 floats for one column
and 768 for another must be refused rather than silently truncated. A similarity
computed over an arbitrary prefix of the embedding is a number nobody can
defend.
"""

from __future__ import annotations

from typing import Protocol, Sequence, runtime_checkable

__all__ = ["EmbeddingBackend", "get_backend", "set_backend"]

#: One embedding. A plain tuple rather than a numpy array: the worker only needs
#: ``zip`` and a dot product, and requiring numpy would make the protocol's cost
#: a dependency for every caller that already has vectors somewhere else.
Vector = tuple[float, ...]


@runtime_checkable
class EmbeddingBackend(Protocol):
    """What an embedder must provide to be scored by ``EmbeddingWorker``.

    ``name`` and ``model`` are reported into the evidence record, so an auditor
    reading ``weave.json`` can tell which weights produced a similarity. An
    anonymous similarity is not defensible, which is the whole product claim.
    """

    #: The runtime, e.g. ``"sentence-transformers"`` or ``"llama.cpp"``.
    name: str
    #: The weights, e.g. ``"BAAI/bge-m3"`` or a GGUF path.
    model: str

    def embed(self, texts: Sequence[str]) -> list[Vector]:
        """Embed ``texts``, one vector each, in order, all the same length."""
        ...


#: The installed backend, or ``None``. Module-level because a weave is one
#: process-wide job and a backend holds a loaded model: re-detecting or
#: re-loading per worker instance would reload weights once per silo.
_BACKEND: EmbeddingBackend | None = None


def set_backend(backend: EmbeddingBackend | None) -> None:
    """Install the backend ``EmbeddingWorker`` will score through.

    ``None`` uninstalls it and returns the worker to its inert default. Used by a
    deployment that owns a model, and by the test suite to prove the reachable
    path — the alternative, shipping a fake embedder in the product so the code
    path has something to run against, is the defect this module replaced.
    """
    global _BACKEND
    if backend is not None:
        # Fail here, at installation, rather than inside a weave: a backend
        # without the two attributes produces evidence a reader cannot
        # attribute to any weights.
        missing = [a for a in ("name", "model") if not getattr(backend, a, None)]
        if missing:
            raise ValueError(
                f"EmbeddingBackend must declare {', '.join(missing)}; the evidence "
                f"record names the weights that produced the similarity, and an "
                f"anonymous similarity is not defensible."
            )
        if not callable(getattr(backend, "embed", None)):
            raise ValueError("EmbeddingBackend must implement embed(texts) -> list[Vector].")
    _BACKEND = backend


def get_backend() -> EmbeddingBackend | None:
    """The installed backend, or ``None`` when there is none.

    ``None`` is the normal state: no embedding runtime ships with MESH_SILOS and
    none is installed by any extra. Every caller must handle it, which is why it
    is the documented default rather than an exception.
    """
    return _BACKEND
