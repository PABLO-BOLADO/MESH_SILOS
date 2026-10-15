"""Declarative registry of the silos fabric exporters.

Why a registry and not a chain of imports
----------------------------------------
Six exporters, written by different hands, each of which can fail on its
own (a missing optional dependency, a schema drift in a tool's format).
Importing them eagerly from one place means the first one that raises
takes the whole registry down with it — a Power BI syntax error would
stop a user from writing a Soda file. So every entry is stored as a
*module path and attribute name*, and the module is imported only when
that specific exporter is invoked.

That also keeps this module free of the SQL/dbt/Cypher exporters: the
registry below lists only the consumption exporters this file owns. An
exporter implemented by someone else can be added by appending an
:class:`ExporterSpec`; nothing here needs to change for that to work.

Usage from the CLI
------------------
::

    from mesh_silos.fabric.registry import iter_exporters, run_exporter

    for spec in iter_exporters():
        print(spec.name, "-", spec.description)

    # run everything into one directory, isolating failures:
    results = run_exporter_all(pairs, out_dir)

:func:`run_exporter_all` never raises. It returns one
:class:`ExportResult` per exporter with ``ok`` and, on failure, the
exception, so a caller can report "Tableau export failed, the other five
wrote fine" instead of dying.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..core import CandidatePair

__all__ = [
    "ExporterSpec",
    "ExportResult",
    "EXPORTERS",
    "iter_exporters",
    "get_exporter",
    "load_exporter",
    "run_exporter",
    "run_exporter_all",
]


@dataclass(frozen=True)
class ExporterSpec:
    """One exporter, described without importing it."""

    name: str
    module: str
    attr: str
    description: str
    #: File name, relative to the caller's ``out_dir``, the exporter's
    #: headline artefact is expected at. Used for reporting; the exporter
    #: itself decides where files actually land.
    produces: tuple[str, ...] = ()
    #: What tool opens it. ``None`` when the tool cannot be named.
    tool: str | None = None

    def load(self) -> Callable[..., dict[str, Any]]:
        """Import the module and return the exporter function."""
        module = importlib.import_module(self.module)
        return getattr(module, self.attr)


@dataclass(frozen=True)
class ExportResult:
    """Outcome of running one exporter."""

    name: str
    ok: bool
    outputs: dict[str, Any] = field(default_factory=dict)
    error: BaseException | None = None

    @property
    def summary(self) -> str:
        if self.ok:
            keys = ", ".join(sorted(self.outputs)) or "-"
            return f"{self.name}: OK ({keys})"
        return f"{self.name}: FAILED {type(self.error).__name__}: {self.error}"


#: The exporters this registry owns. Append-only: someone else's
#: `routes_to_sql` / `routes_to_dbt` / `routes_to_cypher` can be added
#: here as entries without any change to this file's logic.
EXPORTERS: tuple[ExporterSpec, ...] = (
    ExporterSpec(
        name="powerbi",
        module="mesh_silos.fabric.routes_to_powerbi",
        attr="write_powerbi_model",
        description=(
            "Power BI Tabular model: TMDL folder (Power BI Desktop 2024-07+) plus "
            "a TMSL model.bim for TOM/Tabular Editor, and the CSV extracts both read."
        ),
        produces=("model/", "model.bim", "model/data/"),
        tool="Power BI Desktop 2024-07+ / Tabular Editor 2-3",
    ),
    ExporterSpec(
        name="tableau",
        module="mesh_silos.fabric.routes_to_tableau",
        attr="write_tableau_model",
        description=(
            "Tableau workbook (.twb) with the logical layer built: relations, one "
            "joined relation per promoted pair, and the field list with "
            "content-detected types. No sheets; physical connections are "
            "documented placeholders."
        ),
        produces=("tableau/mesh_silos_crosswalk.twb", "tableau/manifest.json"),
        tool="Tableau Desktop 2020.4+",
    ),
    ExporterSpec(
        name="looker",
        module="mesh_silos.fabric.routes_to_looker",
        attr="write_lookml_project",
        description=(
            "LookML project: one view per silo asset, a crosswalk base view, "
            "join_one per promoted pair on both sides, one explore per view, and "
            "a connection file. Every .lkml is yaml.safe_load-able."
        ),
        produces=("looker/silos.project.lkml", "looker/views/", "looker/explores/"),
        tool="Looker >= 7.x",
    ),
    ExporterSpec(
        name="openmetadata",
        module="mesh_silos.fabric.routes_to_openmetadata",
        attr="write_openmetadata_model",
        description=(
            "OpenMetadata ingest pipeline config (file source, REST sink) plus v1 "
            "Table entity payloads carrying the promoted pairs as joins."
        ),
        produces=(
            "openmetadata/openmetadata_ingest.json",
            "openmetadata/openmetadata_entities.json",
        ),
        tool="OpenMetadata >= 1.3 (self-hosted)",
    ),
    ExporterSpec(
        name="great_expectations",
        module="mesh_silos.fabric.routes_to_data_quality",
        attr="write_great_expectations",
        description=(
            "Great Expectations JSON suites encoding the crosswalk rules: key "
            "uniqueness on profiler-detected identifiers, not-null on every "
            "promoted column, a fixed-syntax regex where the profiler detected a "
            "ctype, and the compound pair identity."
        ),
        produces=("great_expectations/expectations/*.json",),
        tool="Great Expectations 0.18",
    ),
    ExporterSpec(
        name="soda",
        module="mesh_silos.fabric.routes_to_data_quality",
        attr="write_soda",
        description=(
            "SodaCL checks.yaml carrying the same rules as the GE suites, scoped "
            "per silo data source and per asset table."
        ),
        produces=("soda/checks.yaml",),
        tool="Soda Core 3.x",
    ),
)


def iter_exporters() -> Iterable[ExporterSpec]:
    """Yield every registered exporter, in registration order."""
    return EXPORTERS


def get_exporter(name: str) -> ExporterSpec:
    """Look up one exporter by name.

    Raises ``KeyError`` with the available names — a bare ``KeyError``
    from a tuple lookup is not an answer an operator can act on.
    """
    for spec in EXPORTERS:
        if spec.name == name:
            return spec
    raise KeyError(f"unknown fabric exporter {name!r}; have {[s.name for s in EXPORTERS]}")


def load_exporter(name: str) -> Callable[..., Any]:
    """Import and return the exporter function for ``name``."""
    return get_exporter(name).load()


def run_exporter(
    name: str,
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
) -> ExportResult:
    """Run one exporter. Never raises; failures come back in the result."""
    spec = get_exporter(name)
    out_dir = Path(out_dir)
    try:
        fn = spec.load()
    except Exception as exc:  # noqa: BLE001 - a broken module must not kill the run
        return ExportResult(name=spec.name, ok=False, error=exc)
    try:
        outputs = fn(list(pairs), out_dir, include=include)
    except Exception as exc:  # noqa: BLE001 - one exporter must not kill the run
        return ExportResult(name=spec.name, ok=False, error=exc)
    return ExportResult(name=spec.name, ok=True, outputs=dict(outputs or {}))


def run_exporter_all(
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
    only: Sequence[str] | None = None,
) -> list[ExportResult]:
    """Run every registered exporter into ``out_dir``, isolating failures.

    ``only`` restricts the run to a subset by name. The result list has
    one :class:`ExportResult` per exporter that was *attempted*, in
    registration order, so a caller can always tell what was skipped.
    """
    pairs = list(pairs)
    specs = [s for s in EXPORTERS if only is None or s.name in set(only)]
    return [run_exporter(s.name, pairs, out_dir, include=include) for s in specs]