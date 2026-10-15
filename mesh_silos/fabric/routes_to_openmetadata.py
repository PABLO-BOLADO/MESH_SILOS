"""OpenMetadata exporter — catalog the crosswalk as metadata.

Two artefacts, because OpenMetadata has two surfaces and one JSON
format cannot span both
---------------------------------------------------------
1. ``openmetadata_ingest.json`` — an **IngestionPipeline payload**. The
   document's shape is the ``IngestionPipeline`` entity's: ``sourceConfig``
   at the top level, ``sinks`` as a *list*, and an optional ``workflow``
   block. Each entry in ``sinks`` carries its own ``type`` and ``config``;
   there is no single shared ``config`` envelope, because the entity schema
   has no such field.

   .. warning::
      This is the **entity** form, posted to
      ``POST /api/v1/ingestionPipelines`` (or imported by the Ingestion
      UI). It is *not* the ``metadata ingest -c`` CLI document, which
      spells the same pipeline as ``source:`` / ``sinks:``. Neither form
      is accepted by the other; this exporter emits the entity form only.

2. ``openmetadata_entities.json`` — **OpenMetadata REST API v1 entity
   payloads**: a ``Table`` per silo relation and a ``Table`` for the
   crosswalk itself, each with its columns, plus the promoted pairs as
   ``joins``. A CSV/file ingest cannot express a join — OpenMetadata only
   infers those from foreign keys on a physical source, and MESH_SILOS has no
   physical source, it has a crosswalk. Pushing the entities through
   ``PUT /api/v1/tables`` is what actually gets the ``Join`` relations
   into the lineage graph.

Shipping the joins inside the ingest file would break its schema: the
ingest config rejects unknown keys. So they ship as a sibling file, and
this docstring is where that is recorded.

The ingest source is the real ``file`` connector pointing at the CSVs
this exporter writes, so the pipeline runs unmodified against a
self-hosted instance with no database credentials.

What is verified, and what is not
---------------------------------
No OpenMetadata instance is reachable from this repository (the project is
air-gapped), so **nothing here has been validated against a running
OpenMetadata**. ``tests/unit/test_fabric_openmetadata.py`` asserts the
structural invariants of the two documents — the key sets, ``joinTable``
being a string, ``sinks`` being a list, and that every FQN a join or a
column points at is an entity this module emits. It does not prove
OpenMetadata accepts the result.

Target: OpenMetadata >= 1.3 (REST API v1, ``Table.joins`` /
``TableJoin``).
"""

from __future__ import annotations

import csv as csv_mod
import json
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..core import CandidatePair
from ._crosswalk import (
    CROSSWALK_COLUMNS,
    RELATION_COLUMNS,
    Crosswalk,
    JoinEdge,
    build_crosswalk,
    crosswalk_rows,
    relation_rows,
    slug,
)
from .identifiers import quote_qualified

__all__ = [
    "write_openmetadata_ingest",
    "write_openmetadata_entities",
    "write_openmetadata_model",
    "build_ingest_config",
    "build_entities",
    "CROSSWALK_TABLE",
    "SERVICE_NAME",
    "SERVICE_TYPE",
]

#: Fully-qualified name of the crosswalk table inside OpenMetadata.
CROSSWALK_TABLE = "mesh_silos_crosswalk"

#: The database service these tables live under. Matches the
#: ``serviceName`` / ``serviceType`` in the ingest ``workflow``, so the
#: ingest registers the service the entity payloads then extend.
SERVICE_NAME = "mesh_silos_files"
SERVICE_TYPE = "file"

#: A component OpenMetadata can resolve as-is: letters, digits,
#: underscores and spaces. A space is allowed because a table really is
#: called ``accounts 2024``; the separator, a quote and anything with a
#: statement-terminating or structural meaning in it are not, because an
#: FQN built from those cannot be resolved by anything.
_FQN_SAFE = re.compile(r"[A-Za-z0-9_ ]")


def _fqn_part(name: str) -> str:
    """Render one untrusted name as a single OpenMetadata FQN component.

    Most customer names pass through untouched — quoting is not available
    in an FQN, so folding is the only way to keep a hostile name from
    reading as extra components. Concretely, a column called ``user.name``
    would otherwise produce ``...tbl.user.name``, which OpenMetadata reads
    as table ``user`` in schema ``name``: an FQN pointing at something that
    does not exist.

    The original survives verbatim in ``name`` and ``displayName``, so
    nothing about the customer's table is lost; only the *reference* is
    folded. A folded component is unique per (service, table) here because
    the table FQN is unique and the columns live under it.
    """
    if name and all(_FQN_SAFE.match(ch) for ch in name):
        return name
    return slug(name)


def _fqn(service: str, database: str, schema: str, table: str) -> str:
    """OpenMetadata FQN: ``<service>.<database>.<schema>.<table>``.

    Each part is folded through :func:`_fqn_part`, so a hostile
    ``service``/``database``/``schema`` cannot smuggle an extra component
    into every FQN in the document.
    """
    return ".".join(
        _fqn_part(p) for p in (service, database, schema, table)
    )


def _column_fqn(table_fqn: str, column: str) -> str:
    return f"{table_fqn}.{_fqn_part(column)}"


def _column_entity(table_fqn: str, name: str, data_type: str, description: str,
                   pii: str | None, ctype: str | None) -> dict[str, Any]:
    column: dict[str, Any] = {
        "name": name,
        "dataTypeDisplay": data_type,
        "dataType": _om_data_type(data_type),
        "description": description,
        "fullyQualifiedName": _column_fqn(table_fqn, name),
    }
    # OpenMetadata has no field for "the profiler detected this", so it
    # goes in tags — which is where a data steward will look for it.
    tags = []
    if ctype:
        tags.append({"tagFQN": f"string:type/silos.ctype-{slug(ctype)}", "source": "Classification"})
    if pii:
        tags.append(
            {"tagFQN": f"string:Classification/silos.pii-{slug(pii)}", "source": "Classification"}
        )
    if tags:
        column["tags"] = tags
    return column


def _om_data_type(data_type: str) -> str:
    """TMSL-ish type name -> OpenMetadata's ``DataType`` enum value."""
    return {
        "string": "STRING",
        "int64": "BIGINT",
        "double": "DOUBLE",
        "boolean": "BOOLEAN",
        "dateTime": "TIMESTAMP",
    }.get(data_type, "STRING")


def _join_condition(edge: JoinEdge) -> str:
    """The ``TableJoin.condition`` SQL for one promoted pair.

    Both operands go through :func:`mesh_silos.fabric.identifiers.quote_qualified`,
    so an asset whose real name is ``crm"; DROP TABLE users; --`` is one
    quoted identifier (``"crm""; DROP TABLE users; --"``) and cannot end
    the condition it sits in. Quoting is also what makes the condition
    *correct* rather than merely safe: a file silo's asset is literally
    called ``crm_export.csv``, and unquoted ``crm_export.crm_export.csv``
    reads as four qualified names.
    """
    left = quote_qualified([edge.left.silo, edge.left.asset, edge.left.column])
    right = quote_qualified([edge.right.silo, edge.right.asset, edge.right.column])
    return f"{left} = {right}"


def build_entities(cw: Crosswalk, *, service: str, database: str,
                   schema: str) -> dict[str, Any]:
    """Build the OpenMetadata v1 entity payloads for the crosswalk."""
    tables: list[dict[str, Any]] = []
    #: Table FQN -> the entity dict, so a join finds the entity it
    #: attaches to without scanning the list.
    entity_by_fqn: dict[str, dict[str, Any]] = {}
    #: ``(relation key, column name)`` -> column FQN, so every join can
    #: name real columns of the tables it links.
    column_fqn: dict[tuple[str, str], str] = {}

    def add_table(fqn: str, entity: dict[str, Any]) -> None:
        tables.append({"entity": entity})
        entity_by_fqn[fqn] = entity

    # The three FQN parts every table below shares. OpenMetadata resolves
    # a table by its fully-qualified name, so these are what make the
    # `service` / `database` / `databaseSchema` fields agree with it.
    service_part = _fqn_part(service)
    database_part = _fqn_part(database)
    schema_part = _fqn_part(schema)

    # -- the crosswalk itself -------------------------------------------
    cw_fqn = _fqn(service, database, schema, CROSSWALK_TABLE)
    add_table(
        cw_fqn,
        {
            "name": CROSSWALK_TABLE,
            "displayName": "mesh_silos crosswalk",
            "fullyQualifiedName": cw_fqn,
            "tableType": "Table",
            "service": service_part,
            "database": database_part,
            "databaseSchema": schema_part,
            "description": (
                "One row per promoted crosswalk pair, as decided by the silos "
                "master prompt §6 algorithm. Generated by silos; no user data."
            ),
            "columns": [
                _column_entity(cw_fqn, name, dax_type, description, None, None)
                for name, dax_type, description in CROSSWALK_COLUMNS
            ],
            "tags": [
                {"tagFQN": "string:Classification/silos.generated", "source": "Classification"},
            ],
        },
    )

    # -- one table per silo relation ------------------------------------
    # These describe the *real* silo table: one OpenMetadata column per
    # column the crosswalk promoted, named as the silo names it. The
    # catalogue columns (column_fqn, best_score, ...) are deliberately
    # absent — they describe the crosswalk export, not the silo, and the
    # joins below reference real column names.
    table_fqn: dict[str, str] = {}
    for rel in cw.relations:
        fqn = _fqn(service, database, schema, rel.name)
        table_fqn[rel.key] = fqn
        add_table(
            fqn,
            {
                "name": rel.name,
                "displayName": rel.qualified,
                "fullyQualifiedName": fqn,
                "tableType": "Table",
                "service": service_part,
                "database": database_part,
                "databaseSchema": schema_part,
                "description": (
                    f"Columns of {rel.qualified} that the mesh_silos crosswalk promoted, "
                    "with the content-detected ctype and PII level. MESH_SILOS never "
                    "moves data: this is a description of a table that already "
                    "exists on the operator's side, and it lists only the columns "
                    "the crosswalk reached — not the full schema."
                ),
                "columns": [
                    _column_entity(
                        fqn,
                        col.column,
                        _om_tmsl_type(col.ctype),
                        (
                            f"{col.promotion} via the mesh_silos crosswalk "
                            f"(best_score={col.best_score:.3f}, "
                            f"{col.pair_count} pair(s))"
                        ),
                        col.pii,
                        col.ctype,
                    )
                    for col in rel.columns
                ],
                "tags": [
                    {"tagFQN": f"string:Classification/silos.silo-{slug(rel.silo)}",
                     "source": "Classification"},
                ],
            },
        )
        for col in rel.columns:
            column_fqn[(rel.key, col.column)] = _column_fqn(fqn, col.column)

    # -- the promoted pairs, as Join relations --------------------------
    for edge in cw.join_edges:
        left_fqn = table_fqn.get(edge.left.table)
        right_fqn = table_fqn.get(edge.right.table)
        if not left_fqn or not right_fqn:
            continue
        # OpenMetadata attaches a Join to the "from" side.
        entity = entity_by_fqn[left_fqn]
        table_join: dict[str, Any] = {
            "joinType": "Inner",
            "condition": _join_condition(edge),
        }
        # The two column FQNs are only emitted when both sides are real
        # columns of tables this document emits, so a join can never
        # point at something that is not there.
        source_column = column_fqn.get((edge.left.table, edge.left.column))
        target_column = column_fqn.get((edge.right.table, edge.right.column))
        if source_column and target_column:
            table_join["sourceColumn"] = {"type": "Column", "fqn": source_column}
            table_join["targetColumn"] = {"type": "Column", "fqn": target_column}
        entity.setdefault("joins", []).append(
            {
                # A join names exactly one other table: `joinTable` is a
                # fully-qualified *string* in the Table schema, not a
                # list. A list here fails validation.
                "joinTable": right_fqn,
                "tableJoin": table_join,
                "description": (
                    f"mesh_silos crosswalk {edge.promotion}, best_score="
                    f"{edge.best_score:.3f}"
                ),
            }
        )

    return {
        "api_version": "v1",
        "entities": {"tables": tables},
    }


def _om_tmsl_type(ctype: str | None) -> str:
    return {
        "amount": "double",
        "numeric": "double",
        "datetime": "dateTime",
        "date": "dateTime",
        "boolean": "boolean",
    }.get(ctype or "", "string")


def build_ingest_config(
    *,
    source_path: Path,
    host_port: str = "http://localhost:8585",
    database: str = "mesh_silos",
    schema: str = "mesh_silos",
) -> dict[str, Any]:
    """Build the OpenMetadata ``IngestionPipeline`` payload.

    ``source_path`` is the directory holding the CSVs this exporter
    writes. The ``file`` connector needs no database credentials, so the
    pipeline runs against a stock self-hosted instance unchanged.

    The document is the ``IngestionPipeline`` entity's shape, which is
    why it has no ``version`` or ``config`` envelope:

    * ``sourceConfig`` — the reader, with its own ``config``;
    * ``sinks`` — a **list**, so a deployment can push to more than one
      destination (and add a file sink for the ingestion output) without
      the structure changing. Every entry carries its own ``config``;
    * ``workflow`` — where the metadata is stored, i.e. the service /
      database / schema the entity payloads in the sibling file extend.
    """
    return {
        "sourceConfig": {
            "type": "file",
            "config": {
                "sourcePath": str(source_path),
                "format": {"formatName": "csv"},
                "csv": {
                    "header": True,
                    "delimiter": ",",
                    "quoteChar": '"',
                    "escapeQuote": '"',
                    "valueSeparator": "",
                },
                "connection": {"config": {}},
            },
        },
        "sinks": [
            {
                "type": "rest",
                "config": {
                    "apiVersion": "v1",
                    "hostPort": host_port,
                    "authProvider": {"type": "noAuth"},
                },
            }
        ],
        "workflow": {
            "type": "metadata",
            "config": {
                "store": {
                    "database": {
                        "serviceName": _fqn_part(SERVICE_NAME),
                        "serviceType": SERVICE_TYPE,
                        "databaseName": _fqn_part(database),
                        "databaseSchema": _fqn_part(schema),
                    }
                }
            },
        },
    }


def write_openmetadata_ingest(config: dict[str, Any], out_path: Path) -> Path:
    """Write ``openmetadata_ingest.json``."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out_path


def write_openmetadata_entities(entities: dict[str, Any], out_path: Path) -> Path:
    """Write ``openmetadata_entities.json``."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(entities, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out_path


def write_openmetadata_model(
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    host_port: str = "http://localhost:8585",
    database: str = "mesh_silos",
    schema: str = "mesh_silos",
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
) -> dict[str, Path]:
    """Build the OpenMetadata deliverable under ``out_dir/openmetadata``.

    Writes the ingest pipeline config, the v1 entity payloads, and the
    CSV extracts the ingest ``file`` source reads.
    """
    out_dir = Path(out_dir)
    om_dir = out_dir / "openmetadata"
    data_dir = om_dir / "data"
    om_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    cw = build_crosswalk(pairs, include=include)

    with (data_dir / f"{CROSSWALK_TABLE}.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv_mod.DictWriter(fh, fieldnames=[c[0] for c in CROSSWALK_COLUMNS])
        writer.writeheader()
        writer.writerows(crosswalk_rows(cw))
    for rel in cw.relations:
        with (data_dir / f"{rel.name}.csv").open("w", encoding="utf-8", newline="") as fh:
            writer = csv_mod.DictWriter(fh, fieldnames=[c[0] for c in RELATION_COLUMNS])
            writer.writeheader()
            writer.writerows(relation_rows(rel))

    ingest = write_openmetadata_ingest(
        build_ingest_config(
            source_path=data_dir, host_port=host_port, database=database, schema=schema
        ),
        om_dir / "openmetadata_ingest.json",
    )
    entities_doc = build_entities(
        cw, service=SERVICE_NAME, database=database, schema=schema
    )
    entities = write_openmetadata_entities(entities_doc, om_dir / "openmetadata_entities.json")

    n_joins = sum(
        len(t["entity"].get("joins", [])) for t in entities_doc["entities"]["tables"]
    )
    readme = om_dir / "README.md"
    readme.write_text(
        "\n".join(
            [
                "# MESH_SILOS → OpenMetadata",
                "",
                f"Target: OpenMetadata >= 1.3, self-hosted ({host_port}).",
                "",
                "## 1. Register the ingestion pipeline",
                "",
                "`openmetadata_ingest.json` is an `IngestionPipeline` payload:",
                "top-level `sourceConfig`, `sinks` (a list) and `workflow`.",
                "",
                "```",
                f"POST {host_port}/api/v1/ingestionPipelines   "
                "# or the Ingestion UI's 'Import pipeline' JSON",
                "```",
                "",
                "The `file` source needs no database credentials. It reads `data/` and",
                f"registers {len(cw.relations) + 1} table(s).",
                "",
                "Note: the `metadata ingest -c` CLI reads a *different* document for the",
                "same pipeline (`source:` / `sinks:` at the top level). That form is not",
                "generated here; the two forms are not interchangeable.",
                "",
                "## 2. Push the crosswalk as entities",
                "",
                "The ingest above cannot produce joins: OpenMetadata only infers those",
                "from foreign keys on a physical source, and a crosswalk has none. The",
                "pairs ship as v1 `Table` entities carrying a `joins` block instead.",
                "",
                "```",
                f"for t in openmetadata_entities.json's tables: PUT {host_port}/api/v1/tables",
                "```",
                "",
                f"{n_joins} join(s) across {len(cw.relations)} table(s), plus the crosswalk",
                "table itself. Crosswalk summary: " + json.dumps(cw.summary()),
                "",
                "## What has NOT been checked",
                "",
                "No OpenMetadata instance was available when these files were generated,",
                "so neither document has been submitted to a server. What the test suite",
                "asserts is structural: the key sets, `joinTable` being a string, `sinks`",
                "being a list, and that every FQN a join or a column names is an entity",
                "these files emit. It cannot tell you OpenMetadata will accept them.",
                "",
                "## Source of truth",
                "",
                "MESH_SILOS never moves data. These are descriptions of tables that already",
                "exist on the operator's side; the CSV extracts here hold crosswalk",
                "metadata only, no user data.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return {
        "ingest": ingest,
        "entities": entities,
        "readme": readme,
        "dir": om_dir,
    }