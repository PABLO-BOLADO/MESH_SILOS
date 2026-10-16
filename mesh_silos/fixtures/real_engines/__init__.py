"""Real-engine fixture — one table per engine *type*, crossing a shared key.

Unlike :mod:`mesh_silos.fixtures.synthetic_bank` (which is one fictional bank's
shape spread across file formats), this fixture exists to exercise the **engine
axis**: the same person identifier appears in a CSV, a Parquet file and a SQLite
database, so a weave over it produces pairs that **cross engines**, and a bridge
table links a person key to a company key so ``/api/graph`` can report a bridge.

It builds **without Internet** and **without servers**. The file engines are
always available; a DuckDB silo is added only when the ``duckdb`` package is
importable, and a live-server variant (Postgres / MySQL / Mongo) is the opt-in
``tools/ci.py live`` suite's job, not this builder's.

See :mod:`mesh_silos.fixtures.real_engines.build`.
"""

from .build import ENGINES, MANIFEST, build

__all__ = ["build", "ENGINES", "MANIFEST"]
