"""Warehouse-scale synthetic fixture — many tables, not many rows.

See :mod:`mesh_silos.fixtures.warehouse.build_warehouse`. Unlike the other
fixture packages this one is imported by a *tool* rather than by the test suite:
building 3,000 tables inside a unit test would make the suite slower than the
thing it measures.
"""

from .build_warehouse import COLUMNS_PER_TABLE, LINKED_EVERY, TABLES_PER_SILO, build

__all__ = ["build", "TABLES_PER_SILO", "COLUMNS_PER_TABLE", "LINKED_EVERY"]
