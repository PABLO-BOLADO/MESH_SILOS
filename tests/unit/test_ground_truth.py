"""The declared fixture truth must agree with the fixture that gets built.

Two things are tested here, and the second is the one that matters.

**That the declaration is self-consistent.** ``GroundTruth`` refuses
contradictions at construction, so the tests below build deliberately broken
declarations and assert they are refused. Without that, a typo in a manifest
mislabel pairs quietly, and the benchmark reports a number over a wrong
reference — the same class of failure as the circular derived truth, arrived at
from the other direction.

**That the declaration describes the actual data.** Every group claims its
members hold one shared set of values; every declared disjoint pair claims they
hold no shared value. Both are checkable against the files the generator writes,
so they are checked here, by reading the built fixture back. A hand-written
truth is only worth what its verification is worth, and this is the verification.

The suite builds the six silos into a temporary directory. That takes about a
second and needs ``pyarrow``, which is a core dependency.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mesh_silos.fixtures.ground_truth import (
    ColumnKey,
    DisjointPair,
    GroundTruth,
    GroundTruthError,
    load_ground_truth,
)
from mesh_silos.fixtures.synthetic_bank.build_fixture import (
    GROUND_TRUTH,
    _SILO_ASSETS,
    build,
)


def _values(root: Path, filename: str, asset: str, column: str) -> list[str]:
    """Read one column's values straight out of the built fixture file.

    Deliberately independent of the connector layer: the connectors are what the
    matcher uses, and the truth is supposed to be checkable without them.
    """
    path = root / filename
    if path.suffix == ".sqlite":
        con = sqlite3.connect(path)
        try:
            rows = con.execute(f"SELECT [{column}] FROM [{asset}]").fetchall()  # noqa: S608 - fixture
        finally:
            con.close()
        return [str(r[0]) for r in rows if r[0] is not None]
    if path.suffix == ".csv":
        with path.open(newline="", encoding="utf-8") as fh:
            return [str(row[column]) for row in csv.DictReader(fh) if row.get(column)]
    if path.suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        return [str(r[column]) for r in payload["records"] if r.get(column) is not None]
    if path.suffix == ".parquet":
        import pyarrow.parquet as pq

        table = pq.read_table(path, columns=[column])
        return [str(v) for v in table.column(column).to_pylist() if v is not None]
    raise AssertionError(f"unhandled fixture suffix: {path.suffix}")


def _filename_of(key: ColumnKey) -> str:
    for filename, (silo, asset) in _SILO_ASSETS.items():
        if (silo, asset, key[2]) == key and key[0] == silo:
            return filename
    raise AssertionError(f"{key} is not one of the fixture's declared columns")


class TestGroundTruthIsSelfConsistent(unittest.TestCase):
    """Contradictory declarations are refused, not silently scored."""

    def test_a_column_cannot_be_in_two_groups(self):
        key: ColumnKey = ("s", "t", "c")
        with self.assertRaises(GroundTruthError) as ctx:
            GroundTruth(
                fixture="x",
                groups={
                    "a": frozenset({key, ("s", "t", "d")}),
                    "b": frozenset({key, ("s", "t", "e")}),
                },
                disjoint=(),
            )
        self.assertIn("only one of those groups can be true", str(ctx.exception))

    def test_a_group_of_one_is_refused(self):
        with self.assertRaises(GroundTruthError) as ctx:
            GroundTruth(fixture="x", groups={"a": frozenset({("s", "t", "c")})}, disjoint=())
        self.assertIn("declares no relationship", str(ctx.exception))

    def test_a_group_cannot_also_be_declared_disjoint(self):
        left: ColumnKey = ("s", "t", "c")
        right: ColumnKey = ("s", "t", "d")
        with self.assertRaises(GroundTruthError) as ctx:
            GroundTruth(
                fixture="x",
                groups={"a": frozenset({left, right})},
                disjoint=(DisjointPair(left, right, "contradiction"),),
            )
        self.assertIn("Contradictory truth cannot be scored", str(ctx.exception))

    def test_a_disjoint_pair_of_one_column_is_refused(self):
        key: ColumnKey = ("s", "t", "c")
        with self.assertRaises(GroundTruthError) as ctx:
            GroundTruth(
                fixture="x",
                groups={},
                disjoint=(DisjointPair(key, key, "self"),),
            )
        self.assertIn("lists one column twice", str(ctx.exception))

    def test_ambiguous_asset_and_column_is_refused(self):
        # The silo-name fallback keys off (asset, column); if two declarations
        # share one, resolution would have to guess.
        with self.assertRaises(GroundTruthError) as ctx:
            GroundTruth(
                fixture="x",
                groups={
                    "a": frozenset({("s1", "t", "c"), ("s1", "t", "d")}),
                    "b": frozenset({("s2", "t", "c"), ("s2", "t", "e")}),
                },
                disjoint=(),
            )
        self.assertIn("declares the same (asset, column) twice", str(ctx.exception))

    def test_the_shipped_declaration_constructs(self):
        # Its construction is the assertion: GroundTruth raises on any of the
        # contradictions above, so a declaration that exists has passed them.
        self.assertEqual(GROUND_TRUTH.fixture, "synthetic_bank")
        self.assertTrue(GROUND_TRUTH.groups)
        self.assertTrue(GROUND_TRUTH.disjoint)


class TestLabelSemantics(unittest.TestCase):
    def test_same_group_is_a_match(self):
        verdict = GROUND_TRUTH.label(
            ("customers_es", "customers_es", "dni"),
            ("kyc_records", "kyc_records.json", "doc_number"),
        )
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict[0], "match")

    def test_declared_pair_is_a_non_match(self):
        verdict = GROUND_TRUTH.label(
            ("customers_pt", "clientes_pt", "nif"),
            ("customers_es", "customers_es", "dni"),
        )
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict[0], "non_match")

    def test_the_pair_the_old_docstring_got_wrong_is_not_a_match(self):
        """The builder used to claim ES dni and PT nif overlap. They cannot.

        ``_dni_es`` writes 8 digits plus a letter and ``_nif_pt`` writes 9
        digits, so the two value sets are disjoint by construction. A manifest
        that called this a match would have been wrong before it was scored, and
        this is the assertion that keeps it from coming back.
        """
        verdict = GROUND_TRUTH.label(
            ("customers_es", "customers_es", "dni"),
            ("customers_pt", "clientes_pt", "nif"),
        )
        self.assertEqual(verdict[0], "non_match")

    def test_local_ids_are_not_matches_despite_matching_suffixes(self):
        verdict = GROUND_TRUTH.label(
            ("customers_es", "customers_es", "id"),
            ("accounts", "accounts.parquet", "account_id"),
        )
        self.assertEqual(verdict[0], "non_match")

    def test_unrelated_columns_are_unlabelled(self):
        # Neither column is declared, so the truth has no opinion. Labelling
        # this non_match would inflate precision with pairs nobody disputes.
        self.assertIsNone(
            GROUND_TRUTH.label(
                ("customers_es", "customers_es", "segmento"),
                ("branches", "branches.csv", "country_iso"),
            )
        )

    def test_the_branch_reference_is_left_unlabelled(self):
        # 1:many containment, not value identity: declaring it a match would ask
        # the relation to express something it does not model.
        self.assertIsNone(
            GROUND_TRUTH.label(
                ("customers_es", "customers_es", "sucursal"),
                ("branches", "branches.csv", "branch_id"),
            )
        )

    def test_the_silo_name_may_differ(self):
        # A run may open these files under any silo name; the asset name is not
        # the caller's choice, so it identifies the column on its own.
        verdict = GROUND_TRUTH.label(
            ("renamed_es", "customers_es", "dni"),
            ("renamed_kyc", "kyc_records.json", "doc_number"),
        )
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict[0], "match")

    def test_an_undeclared_silo_with_a_declared_asset_still_resolves(self):
        # The fallback is by (asset, column) only, so a wrong asset must not
        # silently resolve onto something else.
        self.assertIsNone(
            GROUND_TRUTH.label(
                ("nope", "something_else", "dni"),
                ("nope", "another_thing", "doc_number"),
            )
        )


class TestTheDeclarationMatchesTheBuiltFixture(unittest.TestCase):
    """Read the fixture back and check every claim against the real values."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        build(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_every_declared_file_was_built(self):
        for filename in _SILO_ASSETS:
            self.assertTrue((self.root / filename).is_file(), filename)

    def test_every_group_really_holds_one_shared_set_of_values(self):
        for group, members in GROUND_TRUTH.groups.items():
            sets: dict[ColumnKey, set[str]] = {}
            for key in members:
                filename = _filename_of(key)
                silo, asset, column = key
                sets[key] = set(_values(self.root, filename, asset, column))
            ordered = sorted(sets.items())
            first_key, first = ordered[0]
            for key, values in ordered[1:]:
                self.assertEqual(
                    first,
                    values,
                    msg=(
                        f"group {group!r} claims {first_key} and {key} hold the same "
                        f"values, but the built fixture disagrees: "
                        f"{len(first)} vs {len(values)} distinct values, "
                        f"{len(first & values)} shared. A declared group that is "
                        f"wrong mislabels every pair inside it."
                    ),
                )
            self.assertTrue(first, f"group {group!r} resolved to empty value sets")

    def test_every_declared_disjoint_pair_really_disagrees(self):
        for pair in GROUND_TRUTH.disjoint:
            left_file = _filename_of(pair.left)
            right_file = _filename_of(pair.right)
            left = set(_values(self.root, left_file, pair.left[1], pair.left[2]))
            right = set(_values(self.root, right_file, pair.right[1], pair.right[2]))
            shared = left & right
            self.assertEqual(
                shared,
                set(),
                msg=(
                    f"declared disjoint ({pair.reason}) but the built fixture has "
                    f"{len(shared)} shared values, e.g. {sorted(shared)[:3]}"
                ),
            )

    def test_groups_are_not_disjoint_from_each_other_by_accident(self):
        """Two groups must not share values, or the 'different groups' rule lies.

        ``label`` answers ``non_match`` for two columns in different declared
        groups. That inference is only sound if the generator really did write
        independent value sets into them.
        """
        by_group: dict[str, set[str]] = {}
        for group, members in GROUND_TRUTH.groups.items():
            merged: set[str] = set()
            for key in members:
                filename = _filename_of(key)
                merged |= set(_values(self.root, filename, key[1], key[2]))
            by_group[group] = merged
        names = sorted(by_group)
        for i, left in enumerate(names):
            for right in names[i + 1 :]:
                shared = by_group[left] & by_group[right]
                self.assertEqual(
                    shared,
                    set(),
                    msg=(
                        f"groups {left!r} and {right!r} share {len(shared)} values, "
                        f"but label() treats different groups as a non-match"
                    ),
                )

    def test_the_declared_columns_are_columns_the_fixture_actually_has(self):
        # Guards the connector-name mapping: a wrong asset name would make every
        # declared column unknown to a real weave, and the benchmark would score
        # an empty reference while printing a number.
        for key in GROUND_TRUTH.columns:
            filename = _filename_of(key)
            values = _values(self.root, filename, key[1], key[2])
            self.assertTrue(values, f"{key} read back empty from {filename}")


class TestSerialisation(unittest.TestCase):
    def test_round_trip_through_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "truth.json"
            path.write_text(
                json.dumps(GROUND_TRUTH.to_mapping()), encoding="utf-8"
            )
            loaded = load_ground_truth(path)
        self.assertEqual(loaded.groups, GROUND_TRUTH.groups)
        # Order-insensitive: the manifest sorts its pairs for a stable diff, and
        # `key()` is a frozenset, which has no order to compare against.
        self.assertEqual(
            {p.key() for p in loaded.disjoint},
            {p.key() for p in GROUND_TRUTH.disjoint},
        )

    def test_a_round_tripped_truth_labels_identically(self):
        restored = GroundTruth.from_mapping(GROUND_TRUTH.to_mapping())
        for pair in (
            (("customers_es", "customers_es", "dni"),
             ("kyc_records", "kyc_records.json", "doc_number")),
            (("customers_pt", "clientes_pt", "nif"),
             ("customers_es", "customers_es", "dni")),
            (("customers_es", "customers_es", "id"),
             ("accounts", "accounts.parquet", "account_id")),
        ):
            self.assertEqual(
                restored.label(*pair)[0],
                GROUND_TRUTH.label(*pair)[0],
            )


if __name__ == "__main__":
    unittest.main()
