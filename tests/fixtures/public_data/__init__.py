"""Shim — the builder now ships inside the package.

v0.7.1: this builder lived only under ``tests/``, which is not part of
the distribution, so ``mesh_silos verify`` failed on a wheel install with
``ModuleNotFoundError: No module named 'tests'``. The code moved to
``mesh_silos.fixtures.public_data.build_public_data``; this module re-exports it so the tracked test files that
import from here are unchanged.
"""

from mesh_silos.fixtures.public_data.build_public_data import *  # noqa: F401,F403
from mesh_silos.fixtures.public_data.build_public_data import build  # noqa: F401
