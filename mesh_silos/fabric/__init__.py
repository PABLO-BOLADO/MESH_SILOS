"""MESH_SILOS fabric exporters — master prompt §9 consumption deliverables.

Each exporter turns the promoted crosswalk into something a data tool
opens without manual work:

=================  =====================================================
``powerbi``        TMDL folder + TMSL ``model.bim`` (Power BI / TOM)
``tableau``        ``.twb`` with the logical layer built (Tableau Desktop)
``looker``         LookML project (Looker >= 7.x)
``openmetadata``   ingest config + v1 ``Table`` entities with joins
``great_expectations``  GE JSON suites encoding the crosswalk rules
``soda``           the same rules as SodaCL ``checks.yaml``
=================  =====================================================

Nothing is imported eagerly. :mod:`mesh_silos.fabric.registry` holds the
declarative list and imports each module only when its exporter is run,
so one exporter failing cannot take the others with it.

The SQL / dbt / Cypher exporters live alongside this package but are
registered separately; they are not listed in :data:`registry.EXPORTERS`
and importing :mod:`mesh_silos.fabric` never touches them.
"""

from .registry import (
    EXPORTERS,
    ExporterSpec,
    ExportResult,
    get_exporter,
    iter_exporters,
    load_exporter,
    run_exporter,
    run_exporter_all,
)

__all__ = [
    "EXPORTERS",
    "ExportResult",
    "ExporterSpec",
    "get_exporter",
    "iter_exporters",
    "load_exporter",
    "run_exporter",
    "run_exporter_all",
]