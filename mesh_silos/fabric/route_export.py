"""Route exporter orchestration — the ``--emit`` surface for SQL / dbt / Cypher.

Master prompt §9 asks for the crosswalk to be translated into what a
data team actually consumes. This module is the entry point the CLI
calls; each exporter lives in its own module and is imported directly
here rather than through :mod:`mesh_silos.fabric`'s package ``__init__``,
which another exporter family also uses. Keeping the imports concrete
means adding or removing an exporter elsewhere in the package cannot
break this one.

=========================  ==============================================
exporter                   artefact
=========================  ==============================================
``sql``                    ``federated_<dialect>.sql`` — one view per
                           identifier concept, dialect-aware
``dbt``                    a dbt project: sources, staging models,
                           ``{{ ref() }}`` route models, and the
                           crosswalk restated as dbt tests
``cypher``                 ``neo4j.cypher`` — a node per column and a
                           ``[:SAME_ENTITY]`` edge per promoted pair
=========================  ==============================================

All three read the same :func:`mesh_silos.fabric.route_model.build_route_model`,
so they cannot disagree about what the crosswalk says.
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from ..core import CandidatePair
from .route_model import build_route_model
from .routes_to_cypher import write_cypher
from .routes_to_dbt import write_dbt_project
from .routes_to_sql import write_sql_bundle

__all__ = ["ROUTE_EXPORTERS", "describe_route_exporters", "run_route_exporters"]

#: ``--emit`` name -> one-line description. The CLI's help text is built
#: from this dict, so the list cannot drift from what actually runs.
ROUTE_EXPORTERS: dict[str, str] = {
    "sql": "federated_<dialect>.sql — one view per identifier concept",
    "dbt": "dbt project — sources, staging, {{ ref() }} route models, tests",
    "cypher": "neo4j.cypher — column graph, [:SAME_ENTITY] per promoted pair",
}


def describe_route_exporters() -> str:
    """Human-readable list of the route ``--emit`` targets."""
    return "\n".join(f"  {name:<8} {desc}" for name, desc in ROUTE_EXPORTERS.items())


def run_route_exporters(
    pairs: Sequence[CandidatePair],
    out_dir: Path,
    emitters: Sequence[str],
    *,
    dialect: str = "postgresql",
    sources: dict[str, list[str]] | None = None,
    materialized: bool = False,
    prefix: str = "mesh_silos",
    subdir: str = "dbt_project",
) -> list[Path]:
    """Run the named route exporters over ``pairs``.

    ``pairs`` is the *full* crosswalk, not the promoted subset: the
    route model does its own filtering, and the artefact headers report
    how many pairs were excluded. Handing it a pre-filtered list would
    print "0 non-promoted pairs excluded", which reads as "the crosswalk
    had no rejects" and is not what happened.

    ``dialect`` / ``sources`` / ``materialized`` apply to the SQL
    exporter; ``sources`` also feeds the dbt ``source()`` blocks;
    ``subdir`` is where the dbt project lands. Returns the paths
    written, in the order they ran.
    """
    out_dir = Path(out_dir)
    unknown = [e for e in emitters if e not in ROUTE_EXPORTERS]
    if unknown:
        raise ValueError(
            f"unknown route exporter(s) {unknown}; known: {sorted(ROUTE_EXPORTERS)}"
        )

    written: list[Path] = []
    for name in emitters:
        if name == "sql":
            written.append(
                write_sql_bundle(
                    pairs,
                    out_dir,
                    dialect=dialect,
                    sources=sources,
                    materialized=materialized,
                    view_prefix=prefix,
                )
            )
        elif name == "dbt":
            written.append(
                write_dbt_project(pairs, out_dir, prefix=prefix, subdir=subdir)
            )
        elif name == "cypher":
            written.append(write_cypher(pairs, out_dir))
    return written


def route_model_of(pairs: Sequence[CandidatePair]):
    """Convenience for the CLI banner; same model the exporters use."""
    return build_route_model(pairs)