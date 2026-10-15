"""Tableau exporter — the crosswalk as a TWB datasource.

What is generated, and why only that
------------------------------------
A ``.twb`` workbook XML is written with the **logical layer fully built
and zero worksheets**:

- one named-connection per silo asset,
- one ``<relation>`` per asset, and one *joined* ``<relation>`` per
  promoted crosswalk pair, with the two join columns named in the
  ``<columns>`` block — that *is* the crosswalk in Tableau's vocabulary,
- a ``<metadata-record>`` per column carrying the content-detected ctype
  and PII level, so the field list is populated before anything is
  queried,
- the crosswalk itself as its own relation, so a steward can see *why*
  a join exists, not just that it does.

No worksheets and no dashboards are generated, on purpose. A crosswalk
carries no measures, no layout and no colour. Inventing those would be
the plausible-looking-but-fabricated output the rest of silos refuses to
produce. Tableau Desktop opens a workbook with datasources and no
sheets: you get the Data pane, every field, and every join, and you
drag your own sheets.

The physical connection layer is a stub, and is labelled as one in the
file. MESH_SILOS does not move data and never dials a database, so it does
not know your server, DSN or credentials. Each ``named-connection`` gets
the Tableau connect class implied by the asset's file extension and
empty server/dbname; Tableau shows those fields greyed out until an
operator points them at the real silo. Everything above the physical
layer — relations, joins, field list, types — is real and complete.

Target: Tableau Desktop 2020.4+ (the ``version='18.1'`` workbook
format), which Tableau 2021.1 through 2025.x all read.
"""

from __future__ import annotations

import csv as csv_mod
import json
from pathlib import Path
from typing import Iterable, Sequence

from ..core import CandidatePair
from ._crosswalk import (
    CROSSWALK_COLUMNS,
    RELATION_COLUMNS,
    Crosswalk,
    build_crosswalk,
    crosswalk_rows,
    relation_rows,
    xml_attr,
    xml_comment,
    xml_text,
)

__all__ = ["write_tableau_twb", "write_tableau_model", "write_crosswalk_csv"]

#: Tableau remote-type codes (OLE DB types) for a content-detected ctype.
#: ``129`` = WSTR, ``5`` = R8 (double), ``7`` = DATE, ``11`` = BOOL,
#: ``20`` = I8 (bigint). Tableau reads these to type a field before the
#: source is queried.
_REMOTE_TYPE: dict[str, tuple[int, str]] = {
    "amount": (5, "R8"),
    "numeric": (5, "R8"),
    "datetime": (7, "DATE"),
    "date": (7, "DATE"),
    "boolean": (11, "BOOL"),
    "integer": (20, "I8"),
}
_DEFAULT_REMOTE = (129, "WSTR")

#: The relation name the crosswalk itself is exposed under.
CROSSWALK_RELATION = "mesh_silos_crosswalk"


def _remote_type(ctype: str | None) -> tuple[int, str]:
    return _REMOTE_TYPE.get(ctype or "", _DEFAULT_REMOTE)


def _connect_class(asset: str) -> str:
    """Tableau physical-connection class for an asset, from its extension.

    A guess, and labelled one. MESH_SILOS never opened the silo over the
    network, so it knows the file shape but not the server. These are
    Tableau's documented per-protocol class names.
    """
    lowered = asset.lower()
    if lowered.endswith((".csv", ".tsv", ".txt")):
        return "textscan"
    if lowered.endswith((".xlsx", ".xls")):
        return "excel-direct"
    return "sql"


def _metadata_record(parent: str, ordinal: int, column: str, ctype: str | None,
                     pii: str | None) -> str:
    remote_code, debug_type = _remote_type(ctype)
    local_type = "string" if remote_code == 129 else "real"
    profile = debug_type
    if ctype:
        profile += f" :: silos.ctype={ctype}"
    if pii:
        profile += f" :: silos.pii={pii}"
    return "\n".join(
        [
            "\t\t\t\t\t<metadata-record class='column'>",
            f"\t\t\t\t\t\t<remote-name>{xml_text(column)}</remote-name>",
            f"\t\t\t\t\t\t<remote-type>{remote_code}</remote-type>",
            f"\t\t\t\t\t\t<local-name>[{xml_text(column)}]</local-name>",
            f"\t\t\t\t\t\t<parent-name>[{xml_text(parent)}]</parent-name>",
            f"\t\t\t\t\t\t<remote-alias>{xml_text(column)}</remote-alias>",
            f"\t\t\t\t\t\t<ordinal>{ordinal}</ordinal>",
            f"\t\t\t\t\t\t<family>{xml_text(parent)}</family>",
            f"\t\t\t\t\t\t<local-type>{local_type}</local-type>",
            "\t\t\t\t\t\t<aggregation>Count</aggregation>",
            "\t\t\t\t\t\t<contains-null>true</contains-null>",
            "\t\t\t\t\t\t<attributes>",
            f"\t\t\t\t\t\t\t<attribute datatype='string' name='DebugRemoteType'>"
            f"&quot;{debug_type}&quot;</attribute>",
            "\t\t\t\t\t\t\t<attribute datatype='string' name='DebugWrapperType'>"
            "&quot;none&quot;</attribute>",
            f"\t\t\t\t\t\t\t<attribute datatype='string' name='silos.profiled'>"
            f"{xml_text(profile)}</attribute>",
            "\t\t\t\t\t\t</attributes>",
            f"\t\t\t\t\t\t<object-id>[{xml_text(parent)}]</object-id>",
            "\t\t\t\t\t</metadata-record>",
        ]
    )


def _joined_relation(rel, side: str) -> str:
    """A joined relation resolving one side of the crosswalk to a silo table.

    Tableau expresses a join by nesting a relation under its parent: a
    relation carrying a ``join`` attribute is joined onto the relation
    named there, and its ``<columns>`` block lists the key columns in
    order. Here the parent is the crosswalk and the join column is
    ``column_fqn`` — the catalogue's primary key — matched against the
    crosswalk's ``left_/right_column_fqn``.

    Joining the two *silo* tables on the pair's two column names instead
    would name columns the catalogue tables do not have: a catalogue has
    one row per silo column, not one column per silo column.
    """
    parent = CROSSWALK_RELATION
    join_name = f"{parent}__{rel.key}__{side}"
    return "\n".join(
        [
            f"\t\t\t\t<relation name='{xml_attr(join_name)}' join='{xml_attr(parent)}' "
            f"table='[{xml_attr(rel.key)}]' type='table'>",
            "\t\t\t\t\t<columns>",
            f"\t\t\t\t\t\t<column datatype='string' name='{side}_column_fqn' ordinal='0'/>",
            "\t\t\t\t\t\t<column datatype='string' name='column_fqn' ordinal='1'/>",
            "\t\t\t\t\t</columns>",
            "\t\t\t\t\t<metadata-records>",
            f"\t\t\t\t\t\t<!-- silos: the crosswalk {side} column resolves to "
            f"{xml_comment(rel.qualified)}; MATCH pairs only -->",
            _metadata_record(
                rel.key, 0, "column_fqn", None, None
            ),
            "\t\t\t\t\t</metadata-records>",
            "\t\t\t\t</relation>",
        ]
    )


def _named_connections(cw: Crosswalk) -> list[str]:
    blocks = []
    for rel in cw.relations:
        blocks.append(
            "\n".join(
                [
                    "\t\t\t\t\t<!-- PLACEHOLDER connection: class chosen from the asset "
                    "extension, server/dbname unknown to silos. -->",
                    f"\t\t\t\t\t<named-connection caption='{xml_attr(rel.qualified)}' "
                    f"name='{xml_attr(rel.key)}'>",
                    f"\t\t\t\t\t\t<connection class='{_connect_class(rel.asset)}' "
                    "dbname='' server='' />",
                    "\t\t\t\t\t</named-connection>",
                ]
            )
        )
    blocks.append(
        "\n".join(
            [
                "\t\t\t\t\t<!-- The promoted crosswalk, exported next to this workbook -->",
                f"\t\t\t\t\t<named-connection caption='{CROSSWALK_RELATION}' "
                f"name='{CROSSWALK_RELATION}'>",
                f"\t\t\t\t\t\t<connection class='textscan' "
                f"dbname='{CROSSWALK_RELATION}.csv' server='' />",
                "\t\t\t\t\t</named-connection>",
            ]
        )
    )
    return blocks


def _relations(cw: Crosswalk) -> list[str]:
    rels = [
        f"\t\t\t\t<relation name='{xml_attr(rel.key)}' table='[{xml_attr(rel.key)}]' "
        "type='table' />"
        for rel in cw.relations
    ]
    rels.append(
        f"\t\t\t\t<relation name='{CROSSWALK_RELATION}' "
        f"table='[{CROSSWALK_RELATION}.csv].[{CROSSWALK_RELATION}.csv]' type='table' />"
    )
    joined_relations = {edge.left.table for edge in cw.join_edges} | {
        edge.right.table for edge in cw.join_edges
    }
    for rel in cw.relations:
        if rel.key not in joined_relations:
            continue
        for side in ("left", "right"):
            rels.append(_joined_relation(rel, side))
    return rels


def _metadata_records(cw: Crosswalk) -> list[str]:
    records = [
        _metadata_record(CROSSWALK_RELATION, ordinal, name, None, None)
        for ordinal, (name, _t, _d) in enumerate(CROSSWALK_COLUMNS)
    ]
    for rel in cw.relations:
        for ordinal, (name, _t, _d) in enumerate(RELATION_COLUMNS):
            records.append(_metadata_record(rel.key, ordinal, name, None, None))
    for rel in cw.relations:
        for ordinal, col in enumerate(rel.columns):
            records.append(
                _metadata_record(rel.key, 100 + ordinal, col.column, col.ctype, col.pii)
            )
    return records


def write_crosswalk_csv(cw: Crosswalk, path: Path) -> Path:
    """Write the promoted crosswalk as CSV (the datasource's backing data)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv_mod.DictWriter(fh, fieldnames=[c[0] for c in CROSSWALK_COLUMNS])
        writer.writeheader()
        writer.writerows(crosswalk_rows(cw))
    return path


def write_tableau_twb(cw: Crosswalk, out_path: Path) -> Path:
    """Render the datasource-only Tableau workbook. Returns the path."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    xml = "\n".join(
        [
            "<?xml version='1.0' encoding='utf-8' ?>",
            "",
            "<!-- Generated by silos (master prompt \u00a79).",
            "     Datasource-only workbook: the logical layer carries the crosswalk",
            "     (relations, joins, field list, content-detected types).",
            "     The physical connections are PLACEHOLDERS - silos never moves data",
            "     and never dials a silo, so server/dbname are unknown. Point each",
            "     named-connection at the real silo before querying.",
            "     No worksheets: a crosswalk has no measures or layout to carry. -->",
            "",
            "<workbook original-version='18.1' "
            "source-build='2021.1.0 (20211.21.0214.1449)' source-platform='win' "
            "version='18.1' xmlns:user='http://www.tableausoftware.com/xml/user'>",
            "  <repository-location derived-from='http://localhost:8080' "
            "id='silos-crosswalk' path='/workbooks' revision='' />",
            "  <datasources>",
            "    <datasource caption='mesh_silos_crosswalk' inline='true' "
            "name='silos.crosswalk.federated' version='18.1'>",
            "      <connection class='federated'>",
            "        <named-connections>",
            *_named_connections(cw),
            "        </named-connections>",
            *_relations(cw),
            "        <metadata-records>",
            *_metadata_records(cw),
            "        </metadata-records>",
            "      </connection>",
            "      <aliases enabled='yes' />",
            "      <layout dim-ordering='alphabetic' dim-percentage='0.5' "
            "measure-ordering='alphabetic' measure-percentage='0.4' "
            "show-structure='true' />",
            "    </datasource>",
            "  </datasources>",
            "  <worksheets />",
            "  <dashboards />",
            "  <windows source-height='30' />",
            "</workbook>",
            "",
        ]
    )
    out_path.write_text(xml, encoding="utf-8")
    return out_path


def write_tableau_model(
    pairs: Iterable[CandidatePair],
    out_dir: Path,
    *,
    include: Sequence[str] = ("MATCH", "CANDIDATE_LIKELY"),
) -> dict[str, Path]:
    """Build the Tableau deliverable.

    ``out_dir`` receives ``tableau/mesh_silos_crosswalk.twb``, the CSV
    extracts it references, and a ``manifest.json`` stating exactly what
    was and was not generated.
    """
    out_dir = Path(out_dir)
    twb_dir = out_dir / "tableau"
    twb_dir.mkdir(parents=True, exist_ok=True)
    cw = build_crosswalk(pairs, include=include)

    write_crosswalk_csv(cw, twb_dir / f"{CROSSWALK_RELATION}.csv")
    for rel in cw.relations:
        path = twb_dir / f"{rel.name}.csv"
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv_mod.DictWriter(fh, fieldnames=[c[0] for c in RELATION_COLUMNS])
            writer.writeheader()
            writer.writerows(relation_rows(rel))

    twb = write_tableau_twb(cw, twb_dir / "mesh_silos_crosswalk.twb")
    manifest = twb_dir / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "generator": "mesh_silos.fabric.routes_to_tableau",
                "tool": "Tableau Desktop 2020.4+ (workbook version 18.1)",
                "workbook": twb.name,
                "relations": len(cw.relations) + 1,
                "joins": len([e for e in cw.edges if not e.is_self]),
                "self_pairs_skipped": len([e for e in cw.edges if e.is_self]),
                "sheets_generated": 0,
                "sheet_reason": (
                    "A crosswalk has no measures, layout or colour. The logical "
                    "layer is complete; the operator adds their own sheets."
                ),
                "physical_connections": "placeholder",
                "physical_connections_reason": (
                    "MESH_SILOS never opens a silo over the network, so server/dbname "
                    "are unknown. The connect class is chosen from the asset file "
                    "extension."
                ),
                "crosswalk": cw.summary(),
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return {"twb": twb, "manifest": manifest, "dir": twb_dir}