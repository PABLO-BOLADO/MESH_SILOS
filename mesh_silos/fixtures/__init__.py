"""Synthetic fixtures that ship with the package.

v0.7.1. The fixture builders used to live under ``tests/fixtures/``,
which is not part of the distribution — so ``mesh_silos verify`` and
``mesh_silos fixtures`` failed with ``ModuleNotFoundError: No module named
'tests'`` on any wheel install. The product's own acceptance command
did not work once installed.

They now live here, inside the package, and the old test paths import
from this location. Adding ``tests`` to ``packages`` would have been
the quick fix and the wrong one: a top-level ``tests`` package in
site-packages shadows every other project's test tree under pytest.
"""