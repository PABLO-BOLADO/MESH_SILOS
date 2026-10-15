"""Declared keys: the constraints a source states about itself.

``fk_candidates.csv`` lists pairs the *profiler* believes may be a foreign key.
That is a hypothesis, and until now the product had nothing else — while the
database next to the profiler had the constraints written down in its own
catalogue. The audit recorded it as "PK/FK are still not read, so
``fk_candidates.csv`` is derived from evidence, not from declared constraints.
Nothing consumes declared FKs yet."

These tests cover both halves: reading the keys, and *consuming* them so the FK
artefact says which of its rows is a fact and which is a guess.

The distinction the code has to keep is not "has keys" vs "has none" — it is
"the source was asked and answered" vs "the source has no constraints to ask
about". A CSV and an unkeyed table both produce an empty key list, and reporting
them as the same thing would be a claim the product cannot support.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

import pytest

from mesh_silos.connectors import open_silo
from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.outputs.real_artefacts import (
    DECLARED_KEY_COLUMNS,
    declared_fk_set,
    declared_keys_rows,
    write_declared_key_rows,
    write_declared_keys_csv,
    write_declared_keys_json,
    write_fk_candidates_csv,
)


def _evidence(kind: EvidenceType = EvidenceType.FK_STRUCTURAL) -> tuple[Evidence, ...]:
    return (Evidence("structural_worker_v1", 0.9, "bloom overlap", kind),)


def _pair(ls: str, la: str, lc: str, rs: str, ra: str, rc: str, *, l_schema: str = "", r_schema: str = "") -> CandidatePair:
    return CandidatePair(
        left=ColumnRef(silo=ls, asset=la, column=lc, schema=l_schema),
        right=ColumnRef(silo=rs, asset=ra, column=rc, schema=r_schema),
        evidence=_evidence(),
    )


@pytest.fixture
def shop_db(tmp_path: Path) -> Path:
    """A real SQLite schema that declares both kinds of key."""
    path = tmp_path / "shop.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            email TEXT UNIQUE
        );
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER REFERENCES customers(id),
            total REAL
        );
        CREATE TABLE unkeyed (a TEXT, b TEXT);
        CREATE VIEW v_orders AS SELECT * FROM orders;
        """
    )
    conn.commit()
    conn.close()
    return path


# --------------------------------------------------------------------------
# The model
# --------------------------------------------------------------------------


class TestTheAssetCarriesTheKeys:
    def test_a_plain_asset_declares_nothing_and_says_it_was_not_asked(self):
        asset = SiloAsset(silo="s", name="t", kind="csv", columns=("a",))
        assert asset.primary_key == ()
        assert asset.foreign_keys == ()
        assert asset.has_declared_keys is False

    def test_an_asset_that_was_reflected_says_so_even_with_no_keys(self):
        """"No keys" and "no way to know" are different answers.

        A relational table with no primary key and a CSV both have an empty key
        list; only one of them was asked. ``has_declared_keys`` is that
        difference, and without it a consumer would report "no primary key
        declared" for a source that has no constraints to declare.
        """
        asset = SiloAsset(
            silo="s", name="t", kind="table", columns=("a",), extras={"keys_reflected": True}
        )
        assert asset.primary_key == ()
        assert asset.has_declared_keys is True

    def test_to_dict_emits_both_key_fields_in_the_documented_shape(self):
        asset = SiloAsset(
            silo="s",
            name="t",
            kind="table",
            columns=("a", "b"),
            primary_key=("a",),
            foreign_keys=(((  "b",), "", "other", ("id",)),),
            extras={"keys_reflected": True},
        )
        payload = asset.to_dict()
        assert payload["primary_key"] == ["a"]
        assert payload["foreign_keys"] == [
            {"columns": ["b"], "ref_schema": "", "ref_table": "other", "ref_columns": ["id"]}
        ]


class TestTheConnectorReadsThem:
    def test_primary_and_foreign_keys_are_reflected(self, shop_db: Path):
        conn = open_silo(f"sqlalchemy+sqlite:///{shop_db}")
        try:
            by_name = {a.name: a for a in conn.assets()}
        finally:
            conn.close()

        assert by_name["customers"].primary_key == ("id",)
        assert by_name["orders"].primary_key == ("id",)
        assert by_name["orders"].foreign_keys == ((("customer_id",), "", "customers", ("id",)),)
        assert by_name["unkeyed"].primary_key == ()
        assert by_name["unkeyed"].has_declared_keys is True

    def test_a_view_has_no_keys_but_was_still_asked(self, shop_db: Path):
        conn = open_silo(f"sqlalchemy+sqlite:///{shop_db}")
        try:
            view = next(a for a in conn.assets() if a.name == "v_orders")
        finally:
            conn.close()
        assert view.kind == "view"
        assert view.primary_key == ()
        assert view.foreign_keys == ()
        assert view.has_declared_keys is True, "reflecting a view still answers the question"

    def test_the_silo_metadata_survives_the_api_shape(self, shop_db: Path):
        """``to_dict`` is what the API and ``silo add`` persist, so the keys
        have to survive it or the capability stops at the connector."""
        conn = open_silo(f"sqlalchemy+sqlite:///{shop_db}")
        try:
            payload = json.loads(json.dumps([a.to_dict() for a in conn.assets()]))
        finally:
            conn.close()
        orders = next(a for a in payload if a["name"] == "orders")
        assert orders["primary_key"] == ["id"]
        assert orders["foreign_keys"][0]["ref_table"] == "customers"

    def test_a_file_silo_declares_nothing_and_says_it_was_not_asked(self, tmp_path: Path):
        csv_path = tmp_path / "t.csv"
        csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
        conn = open_silo(f"csv:{csv_path}")
        try:
            asset = conn.assets()[0]
        finally:
            conn.close()
        assert asset.primary_key == ()
        assert asset.has_declared_keys is False


# --------------------------------------------------------------------------
# The artefact
# --------------------------------------------------------------------------


class TestDeclaredKeysArtefact:
    def _assets(self) -> list[SiloAsset]:
        return [
            SiloAsset(
                silo="shop",
                name="orders",
                kind="table",
                columns=("id", "customer_id"),
                primary_key=("id",),
                foreign_keys=((("customer_id",), "", "customers", ("id",)),),
                extras={"keys_reflected": True},
            ),
            SiloAsset(
                silo="exports",
                name="crm_export.csv",
                kind="csv",
                columns=("code",),
                extras={},
            ),
        ]

    def test_rows_one_per_key_with_the_type(self):
        rows = declared_keys_rows(self._assets())
        assert len(rows) == 2
        kinds = {row[4] for row in rows}
        assert kinds == {"primary", "foreign"}
        foreign = next(r for r in rows if r[4] == "foreign")
        assert foreign[DECLARED_KEY_COLUMNS.index("ref_table")] == "customers"

    def test_a_file_silo_contributes_nothing(self):
        rows = declared_keys_rows(self._assets())
        assert all(row[0] != "exports" for row in rows)

    def test_the_csv_round_trips_through_the_json_sidecar(self, tmp_path: Path):
        assets = self._assets()
        json_path = write_declared_keys_json(assets, tmp_path / "declared_keys.json")
        payload = json.loads(json_path.read_text(encoding="utf-8"))

        # The export path writes from the sidecar's rows instead of re-deriving
        # them, so both writers must produce the same file.
        from_assets = write_declared_keys_csv(assets, tmp_path / "a")
        from_rows = write_declared_key_rows(payload["rows"], tmp_path / "b")
        assert from_assets.read_text(encoding="utf-8") == from_rows.read_text(encoding="utf-8")

        with from_rows.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        assert rows[0] == list(DECLARED_KEY_COLUMNS)
        assert len(rows) == 3  # header + 2 keys


# --------------------------------------------------------------------------
# Consuming them: the FK artefact stops presenting a guess as a fact
# --------------------------------------------------------------------------


class TestFkCandidatesLabelling:
    def _pairs(self) -> list[CandidatePair]:
        return [
            # The pair the database actually declares (intra-silo).
            _pair("shop", "orders", "customer_id", "shop", "customers", "id"),
            # A plausible-looking cross-silo pair. It can never be "declared":
            # a foreign key names a table in its own database.
            _pair("shop", "orders", "customer_id", "crm", "customers", "id"),
            # Intra-silo, but nothing declares it.
            _pair("shop", "orders", "total", "shop", "customers", "id"),
        ]

    def _declared(self) -> dict:
        return {
            "columns": list(DECLARED_KEY_COLUMNS),
            "rows": [
                [
                    "shop",
                    "",
                    "orders",
                    "table",
                    "foreign",
                    "customer_id",
                    "",
                    "customers",
                    "id",
                ]
            ],
        }

    def test_without_declared_keys_the_previous_columns_are_reproduced(self, tmp_path: Path):
        """A caller with no key information must not relabel anything."""
        out = write_fk_candidates_csv(self._pairs(), tmp_path)
        with out.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        assert rows[0] == [
            "evidence_type",
            "score",
            "left_silo",
            "left_asset",
            "left_column",
            "right_silo",
            "right_asset",
            "right_column",
        ]
        assert all(len(r) == 8 for r in rows)

    def test_with_declared_keys_the_matching_row_is_marked_declared(self, tmp_path: Path):
        out = write_fk_candidates_csv(self._pairs(), tmp_path, declared_keys=self._declared())
        with out.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        assert rows[0][-1] == "declared"
        by_key = {(r[2], r[4], r[5], r[7]): r[-1] for r in rows[1:]}
        assert by_key[("shop", "customer_id", "shop", "id")] == "declared"
        assert by_key[("shop", "customer_id", "crm", "id")] == "inferred"
        assert by_key[("shop", "total", "shop", "id")] == "inferred"

    def test_a_cross_silo_pair_is_never_declared(self, tmp_path: Path):
        """The rule that keeps the label honest: an FK is intra-database."""
        declared = {
            "columns": list(DECLARED_KEY_COLUMNS),
            "rows": [
                ["shop", "", "orders", "table", "foreign", "customer_id", "", "customers", "id"]
            ],
        }
        out = write_fk_candidates_csv(
            [_pair("shop", "orders", "customer_id", "crm", "customers", "id")],
            tmp_path,
            declared_keys=declared,
        )
        with out.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        assert rows[1][-1] == "inferred"

    def test_a_primary_key_row_never_marks_anything(self):
        """Only *foreign* keys describe a relationship, so only they can label."""
        declared = {
            "columns": list(DECLARED_KEY_COLUMNS),
            "rows": [["shop", "", "orders", "table", "primary", "id", "", "", ""]],
        }
        assert declared_fk_set(declared) == set()

    def test_an_empty_or_absent_payload_is_an_empty_index(self):
        assert declared_fk_set(None) == set()
        assert declared_fk_set({}) == set()
        assert declared_fk_set({"rows": []}) == set()
        assert declared_fk_set({"columns": [], "rows": [["x"]]}) == set()

    def test_the_index_expands_a_composite_key_into_its_pairs(self):
        declared = {
            "columns": list(DECLARED_KEY_COLUMNS),
            "rows": [
                [
                    "shop",
                    "",
                    "orders",
                    "table",
                    "foreign",
                    "tenant_id, order_id",
                    "",
                    "invoices",
                    "tenant, invoice_id",
                ]
            ],
        }
        index = declared_fk_set(declared)
        assert ("shop", "orders", "tenant_id", "invoices", "tenant", "") in index
        assert ("shop", "orders", "order_id", "invoices", "invoice_id", "") in index
        assert len(index) == 4
