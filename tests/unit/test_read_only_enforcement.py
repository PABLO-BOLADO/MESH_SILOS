"""Read-only enforcement, asserted on BYTES rather than on intentions.

Why this file exists
--------------------
The DPIA claims, for the ``read_only_silos`` control:

    "Read-only is enforced by the driver, not by a guard function ...
    SQL-backed silos go through a ``before_cursor_execute`` hook that
    raises ``ReadOnlyViolationError`` on any statement the write
    classifier matches."

Two things made that sentence false, and neither was visible from the
outside of the process:

1. The hook's PRAGMA allow-list was not a list of harmless reads. It
   contained ``journal_mode`` and ``user_version``, and SQLite persists
   both *into the database file*. ``PRAGMA journal_mode=WAL`` through the
   connector rewrote the customer's silo header and put ``-wal``/``-shm``
   sidecars next to it; ``PRAGMA user_version=42`` rewrote it again.
2. On the SQLite connector, ``mode=ro`` covers only the *main* database.
   ``ATTACH`` a second path on that same handle and CREATE/INSERT/COMMIT
   writes a brand-new database file — proven here by ``escape.sqlite``.

What this file asserts, and why that way
----------------------------------------
A compliance test that only checks "the INSERT raised" is an assertion
about the exception, not about the customer. Every persistence test here
therefore asserts on the sha256 of the silo file *and* on the absence of
``-wal`` / ``-shm`` / ``-journal`` sidecars, against a fresh temp
directory per test. A statement can be "allowed" and still leave a mark
on disk; that is the bug, and it is the only thing that matters.
"""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

# SQLAlchemy is a hard dependency in pyproject, but it is imported by a
# defensive loader; skip loudly rather than passing in false.
import pytest

sqlalchemy = pytest.importorskip(
    "sqlalchemy",
    reason=(
        "SQLAlchemy>=2.0 is a hard dependency of silos; these are real "
        "connector tests and cannot be faked with mocks"
    ),
)

from sqlalchemy import text  # noqa: E402

from mesh_silos.connectors import sqlite_connector as sqlite_mod  # noqa: E402
from mesh_silos.connectors.sqlalchemy_connector import (  # noqa: E402
    _READ_ONLY_PRAGMAS,
    ReadOnlyViolationError,
    SQLAlchemyConnector,
    _is_write,
)
from mesh_silos.connectors.sqlite_connector import SQLiteConnector  # noqa: E402

#: SQLite's write-ahead-log / rollback-journal sidecars. Their presence
#: next to a customer's silo is itself a mutation of that silo, even when
#: the main file's bytes happen to round-trip to the same value.
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")

#: PRAGMAs that SQLite can persist into the database file. Hand-pinned
#: here and asserted equal to the module's own inventory, so the
#: "refused set" is explicit and tested rather than an implication of
#: an allow-list quietly shrinking.
WRITE_CAPABLE_PRAGMAS = (
    # Proven to rewrite the silo file by this test file:
    "journal_mode", "user_version",
    # Same header-writing family: settable, persisted in page 1.
    "application_id", "schema_version",
    "auto_vacuum", "page_size", "max_page_count",
    # Change how pages are written / how the file is locked.
    "secure_delete", "locking_mode",
    # Already refused before this change; kept so the set is complete.
    "writable_schema",
)

#: Names that were in the old allow-list and are now refused outright.
#: All are connection *settings* rather than introspection, so issuing
#: them through a read-only handle meant letting a caller change how
#: MESH_SILOS' own connection behaves.
REMOVED_FROM_ALLOW_LIST = (
    "cache_size", "mmap_size", "synchronous", "foreign_keys", "query_only",
    "auto_vacuum", "page_size", "max_page_count", "secure_delete",
    "locking_mode", "case_sensitive_like", "cell_size_check",
    "defer_foreign_keys", "legacy_alter_table", "recursive_triggers",
    "read_uncommitted",
)

#: Read form of each surviving allow-listed PRAGMA. Each is exercised
#: against a real file and must leave it byte-identical. The last four
#: are header fields that SQLite can also *write*: they stay here for
#: the read form only, and the assignment rule refuses the write form.
READ_FORMS = {
    "table_info": 'PRAGMA table_info("customers")',
    "table_xinfo": 'PRAGMA table_xinfo("customers")',
    "index_list": 'PRAGMA index_list("customers")',
    "index_info": 'PRAGMA index_info("ix_customers_name")',
    "foreign_key_list": 'PRAGMA foreign_key_list("customers")',
    "database_list": "PRAGMA database_list",
    "table_list": "PRAGMA table_list",
    "collation_list": "PRAGMA collation_list",
    "function_list": "PRAGMA function_list",
    "compile_options": "PRAGMA compile_options",
    "page_count": "PRAGMA page_count",
    "freelist_count": "PRAGMA freelist_count",
    "encoding": "PRAGMA encoding",
    "integrity_check": "PRAGMA integrity_check",
    "quick_check": "PRAGMA quick_check",
    "data_version": "PRAGMA data_version",
    "journal_mode": "PRAGMA journal_mode",
    "user_version": "PRAGMA user_version",
    "application_id": "PRAGMA application_id",
    "schema_version": "PRAGMA schema_version",
}


def _build_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT)"
        )
        conn.executemany(
            "INSERT INTO customers (name, city) VALUES (?, ?)",
            [("Ada", "London"), ("Grace", "NYC"), ("Alan", "Cambridge")],
        )
        conn.execute("CREATE INDEX ix_customers_name ON customers(name)")
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, total REAL)")
        conn.executemany("INSERT INTO orders (total) VALUES (?)", [(10.5,), (99.9,)])
        conn.commit()
    finally:
        conn.close()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sidecars(db: Path) -> list[str]:
    return [
        f"{db.name}{suffix}"
        for suffix in SIDECAR_SUFFIXES
        if Path(f"{db}{suffix}").exists()
    ]


class _SiloCase(unittest.TestCase):
    """A fresh temp dir and a real database per test. Never shared."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)
        self.db = self.dir / "silo.sqlite"
        _build_db(self.db)
        self.addCleanup(self._assert_untouched, "setUp")

    def _assert_untouched(self, stage: str) -> None:
        """Final check that the silo itself never moved.

        Registered as a cleanup so it runs even when a test fails
        half-way through: a test that aborts early must not be able to
        hide the fact that it already wrote.
        """
        leftovers = _sidecars(self.db)
        self.assertEqual(
            leftovers, [],
            f"a WAL/rollback sidecar was left next to the customer silo "
            f"after {stage}: {leftovers}",
        )

    def before(self) -> str:
        return _sha256(self.db)

    def assert_unchanged(self, before: str, stage: str) -> None:
        self.assertEqual(
            _sidecars(self.db), [],
            f"{stage} created a sidecar next to the customer silo",
        )
        after = _sha256(self.db)
        self.assertEqual(
            before, after,
            f"{stage} changed the bytes of the customer silo "
            f"(sha256 {before[:16]} -> {after[:16]})",
        )

    def open_sqlalchemy(self) -> SQLAlchemyConnector:
        c = SQLAlchemyConnector(f"sqlite:///{self.db.as_posix()}", "demo")
        self.addCleanup(c.close)
        return c

    def open_sqlite(self) -> SQLiteConnector:
        c = SQLiteConnector(f"sqlite:{self.db}", "demo")
        self.addCleanup(c.close)
        return c


# ---------------------------------------------------------------------------
# 1. THE REGRESSION: a permitted statement must not touch the file.
# ---------------------------------------------------------------------------

class TestPermittedStatementsAreActuallyReadOnly(_SiloCase):
    """The test that would have caught the bug.

    Every statement the connector still permits is executed against a
    real on-disk silo, and the silo's sha256 plus its neighbourhood are
    compared before and after. "Permitted" is not the assertion; "left
    no mark" is.
    """

    def test_each_allow_listed_pragma_leaves_the_file_byte_identical(self):
        c = self.open_sqlalchemy()
        for name, stmt in sorted(READ_FORMS.items()):
            with self.subTest(pragma=name):
                self.assertIn(
                    name, _READ_ONLY_PRAGMAS,
                    f"{name!r} has no read form under test",
                )
                before = self.before()
                with c._engine.connect() as conn:
                    conn.execute(text(stmt)).fetchall()
                    # Checked *inside* the transaction too: SQLAlchemy
                    # returns the DBAPI connection to the pool on exit,
                    # and a close checkpoints and removes -wal/-shm,
                    # which would hide a transient sidecar.
                    self.assertEqual(
                        _sidecars(self.db), [],
                        f"{stmt!r} created a sidecar while still open",
                    )
                self.assert_unchanged(before, stmt)

    def test_every_allow_listed_pragma_has_a_read_form_under_test(self):
        """The allow-list and the test's read forms must not drift apart.

        An allow-listed PRAGMA that this file never executes is an
        unproven entry, which is exactly the shape of the original
        defect.
        """
        self.assertEqual(
            set(_READ_ONLY_PRAGMAS),
            set(READ_FORMS),
            "the allow-list and the executed read forms diverged",
        )

    def test_the_full_read_pipeline_leaves_the_file_byte_identical(self):
        """assets(), row_count, values() and iter_rows() must not write."""
        c = self.open_sqlalchemy()
        before = self.before()
        c.assets()
        list(c.iter_rows("customers"))
        list(c.iter_rows("orders", chunk_size=1))
        list(c.values("orders", "total"))
        self.assert_unchanged(before, "the SQLAlchemy read pipeline")

    def test_the_sqlite_read_pipeline_leaves_the_file_byte_identical(self):
        c = self.open_sqlite()
        before = self.before()
        c.assets()
        list(c.iter_rows("customers"))
        list(c.values("orders", "total"))
        self.assert_unchanged(before, "the SQLite read pipeline")


# ---------------------------------------------------------------------------
# 2. THE ALLOW-LIST IS JUSTIFIED, ENTRY BY ENTRY.
# ---------------------------------------------------------------------------

class TestThePragmaAllowListIsJustified(_SiloCase):
    """Two rules, each checkable by reading one line of code.

    * A PRAGMA that assigns a value is refused, whatever its name.
    * A PRAGMA that does not assign must be introspection-only.
    """

    def test_the_write_capable_inventory_is_explicit_and_pinned(self):
        """The refused set is a named, tested inventory.

        The original defect was an allow-list that read as harmless
        introspection and was not. Keeping the write-capable names in
        the module, asserted equal to the list above, is what stops
        that being invisible the next time.
        """
        self.assertEqual(
            set(sqlite_mod._WRITE_CAPABLE_PRAGMAS),
            set(WRITE_CAPABLE_PRAGMAS),
            "the module's write-capable PRAGMA inventory drifted from "
            "the one this file has proven",
        )

    def test_the_connection_setting_pragmas_were_removed_outright(self):
        """16 names left the allow-list; pin each one."""
        for name in REMOVED_FROM_ALLOW_LIST:
            with self.subTest(pragma=name):
                self.assertNotIn(
                    name, _READ_ONLY_PRAGMAS,
                    f"{name!r} is a connection setting, not introspection",
                )

    def test_every_write_capable_pragma_is_refused_in_its_write_form(self):
        for name in WRITE_CAPABLE_PRAGMAS:
            with self.subTest(pragma=name):
                self.assertIsNotNone(
                    _is_write(f"PRAGMA {name}=1"),
                    f"PRAGMA {name}=1 was classified as a read",
                )

    def test_the_reported_proof_cases_are_refused_and_do_not_write(self):
        """journal_mode and user_version, the two proven by sha256."""
        cases = (
            "PRAGMA journal_mode=WAL",
            "PRAGMA journal_mode=DELETE",
            "PRAGMA user_version=42",
            "PRAGMA application_id=7",
            "PRAGMA schema_version=9",
        )
        for stmt in cases:
            with self.subTest(stmt=stmt):
                self.assertIsNotNone(
                    _is_write(stmt),
                    f"{stmt!r} was classified as a read",
                )
                c = self.open_sqlalchemy()
                before = self.before()
                with self.assertRaises(ReadOnlyViolationError):
                    with c._engine.begin() as conn:
                        conn.execute(text(stmt))
                self.assert_unchanged(before, stmt)

    def test_no_pragma_assignment_is_permitted_whatever_its_name(self):
        """The general rule behind the two proof cases.

        Refusing on the ``=`` rather than on a name means a PRAGMA added
        to the allow-list in future cannot silently re-open the hole.
        """
        for name in sorted(_READ_ONLY_PRAGMAS):
            with self.subTest(pragma=name):
                self.assertIsNotNone(
                    _is_write(f"PRAGMA {name}=1"),
                    f"PRAGMA {name}=1 was classified as a read",
                )

    def test_an_allow_listed_read_is_still_classified_as_a_read(self):
        """Over-refusing would break the operator's silo, so pin it."""
        for name, stmt in sorted(READ_FORMS.items()):
            with self.subTest(pragma=name):
                self.assertIsNone(
                    _is_write(stmt),
                    f"introspection {stmt!r} must stay permitted",
                )


# ---------------------------------------------------------------------------
# 3. ATTACH AND FRIENDS ON THE SQLITE HANDLE.
# ---------------------------------------------------------------------------

class TestAttachCannotEscapeTheSilo(_SiloCase):
    """``mode=ro`` covers the *main* database only.

    On a connection opened ``mode=ro``, ``ATTACH`` opens a second
    database with ordinary read-write permissions, and CREATE/INSERT/
    COMMIT against it writes a new file. The attached path is resolved
    by SQLite, so a relative name lands wherever the process happens to
    be running — not necessarily near the silo.
    """

    def _attempt(self, statements: list[str]) -> None:
        conn = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True)
        try:
            for stmt in statements:
                conn.execute(stmt)
            conn.commit()
        finally:
            conn.close()

    def test_attach_cannot_create_a_file_outside_the_silo(self):
        """The ``escape.sqlite`` regression.

        Before the fix this created an 8192-byte database holding one
        row, ``('exfiltrated',)``, from the connector's own handle.
        """
        c = self.open_sqlite()
        escape = self.dir / "escape.sqlite"
        with self.assertRaises(ReadOnlyViolationError):
            c._conn.execute(f"ATTACH DATABASE '{escape.as_posix()}' AS esc")
        self.assertFalse(
            escape.exists(),
            "ATTACH still created a database file next to the customer silo",
        )

    def test_attach_cannot_create_a_file_at_a_relative_path(self):
        """The nastier variant: SQLite resolves the path, not us.

        A relative ATTACH target escapes the silo directory entirely —
        before the fix this left a 0-byte ``escape_relative.sqlite`` in
        the *process working directory*, which during the pre-fix run
        of this very test was the repository root.
        """
        c = self.open_sqlite()
        target = Path("escape_relative.sqlite")  # relative to the CWD
        if target.exists():
            target.unlink()
        self.addCleanup(lambda: target.exists() and target.unlink())
        with self.assertRaises(ReadOnlyViolationError):
            c._conn.execute(f"ATTACH DATABASE '{target.name}' AS esc")
        self.assertFalse(
            target.exists(),
            "ATTACH with a relative path created a file in the working "
            "directory, outside the silo directory",
        )

    def test_attach_of_an_in_memory_database_is_refused_too(self):
        """``:memory:`` attaches fire no authorizer callback.

        Measured, not assumed: ``set_authorizer`` denying
        ``SQLITE_ATTACH`` does not see ``ATTACH DATABASE ':memory:'``.
        An authorizer alone is therefore not a sufficient control here.
        """
        c = self.open_sqlite()
        with self.assertRaises(ReadOnlyViolationError):
            c._conn.execute("ATTACH DATABASE ':memory:' AS esc")

    def test_detach_is_refused_as_well(self):
        c = self.open_sqlite()
        with self.assertRaises(ReadOnlyViolationError):
            c._conn.execute("DETACH DATABASE main")

    def test_write_verbs_are_refused_on_the_raw_connector_handle(self):
        """Not just ATTACH — the connector's own handle refuses writes.

        Reaching these needs ``silo._conn``, which no MESH_SILOS code path
        uses. The control is supposed to hold anyway.
        """
        c = self.open_sqlite()
        before = self.before()
        statements = (
            "INSERT INTO customers (name, city) VALUES ('x', 'y')",
            "UPDATE customers SET name = 'x'",
            "DELETE FROM customers",
            "CREATE TABLE pwned (a INTEGER)",
            "DROP TABLE customers",
            "ALTER TABLE customers RENAME TO c2",
            "PRAGMA journal_mode=WAL",
            "PRAGMA user_version=42",
        )
        for stmt in statements:
            with self.subTest(stmt=stmt):
                with self.assertRaises(ReadOnlyViolationError):
                    c._conn.execute(stmt)
        self.assert_unchanged(before, "write attempts on the raw handle")
        self.assertFalse(
            (self.dir / "escape.sqlite").exists(),
            "a write escaped to a new file",
        )


# ---------------------------------------------------------------------------
# 4. READS STILL WORK. A control that breaks reading is not a control.
# ---------------------------------------------------------------------------

class TestReadsStillWork(_SiloCase):
    """Every read path that worked before the fix, still works."""

    def test_sqlalchemy_schema_introspection_and_counts(self):
        c = self.open_sqlalchemy()
        by_name = {a.name: a for a in c.assets()}
        self.assertEqual(set(by_name), {"customers", "orders"})
        self.assertEqual(by_name["customers"].columns, ("id", "name", "city"))
        self.assertEqual(by_name["customers"].row_count, 3)
        self.assertEqual(by_name["orders"].row_count, 2)

    def test_sqlalchemy_iter_rows_and_values(self):
        c = self.open_sqlalchemy()
        rows = list(c.iter_rows("customers"))
        # Order is not part of the contract (no ORDER BY), so compare
        # as a set: asserting insertion order would be a test about
        # SQLite's query planner rather than about read-only.
        self.assertEqual(
            {r["name"] for r in rows}, {"Ada", "Grace", "Alan"}
        )
        for row in rows:
            self.assertEqual(set(row), {"id", "name", "city"})
        self.assertEqual(sorted(c.values("orders", "total")), [10.5, 99.9])

    def test_sqlite_schema_introspection_and_counts(self):
        c = self.open_sqlite()
        by_name = {a.name: a for a in c.assets()}
        self.assertEqual(set(by_name), {"customers", "orders"})
        self.assertEqual(by_name["customers"].columns, ("id", "name", "city"))
        self.assertEqual(by_name["customers"].row_count, 3)
        self.assertEqual(by_name["orders"].row_count, 2)

    def test_sqlite_iter_rows_and_values(self):
        c = self.open_sqlite()
        rows = list(c.iter_rows("customers"))
        self.assertEqual(len(rows), 3)
        self.assertEqual({r["name"] for r in rows}, {"Ada", "Grace", "Alan"})
        for row in rows:
            self.assertEqual(set(row), {"id", "name", "city"})
        self.assertEqual(
            sorted(c.values("customers", "name")), ["Ada", "Alan", "Grace"]
        )
        self.assertEqual(sorted(c.values("orders", "total")), [10.5, 99.9])

    def test_the_sqlalchemy_sqlite_engine_is_read_only_at_the_driver(self):
        """The hook is a heuristic; the driver is the fact.

        The raw DBAPI connection skips the ``before_cursor_execute``
        hook, so the refusal below came from SQLite itself and not from
        MESH_SILOS. That distinction is the whole point: a
        ``ReadOnlyViolationError`` here would mean the hook caught it
        and the driver did not.
        """
        c = self.open_sqlalchemy()
        self.assertIn("mode=ro", str(c._engine.url))
        before = self.before()
        with self.assertRaises(sqlite3.OperationalError) as ctx:
            with c._engine.connect() as conn:
                conn.connection.driver_connection.execute(
                    "UPDATE customers SET name='x'"
                )
        self.assertIn("readonly", str(ctx.exception).lower().replace("-", ""))
        self.assert_unchanged(before, "a driver-level write refusal")

    def test_the_read_pipeline_still_works_on_a_mode_ro_engine(self):
        """Read-only must not cost the operator the silo."""
        c = self.open_sqlalchemy()
        by_name = {a.name: a for a in c.assets()}
        self.assertEqual(by_name["customers"].row_count, 3)
        self.assertEqual(
            {r["name"] for r in c.iter_rows("customers")},
            {"Ada", "Grace", "Alan"},
        )
        self.assertEqual(sorted(c.values("customers", "name")),
                         ["Ada", "Alan", "Grace"])

    def test_the_sqlite_handle_has_a_guard_and_a_read_only_driver(self):
        """Four layers on one handle, proved one at a time.

        ``mode=ro`` is cited in the DPIA as *the* control. It is real,
        but it was never sufficient on its own — ``ATTACH`` escapes it
        — so the handle also refuses the statement before SQLite parses
        it. Each layer is isolated here, because they otherwise mask
        one another: the authorizer denies a write before SQLite ever
        gets to complain that the database is read-only.
        """
        c = self.open_sqlite()
        # Layer 1 — the statement guard, before SQLite sees anything.
        with self.assertRaises(ReadOnlyViolationError):
            c._conn.execute("CREATE TABLE nope (a INTEGER)")
        # Layer 4 — the default-deny authorizer, guard bypassed.
        with self.assertRaises(sqlite3.DatabaseError) as ctx:
            sqlite3.Connection.execute(c._conn, "CREATE TABLE nope (a INTEGER)")
        self.assertIn("not authorized", str(ctx.exception).lower())
        # Layer 2 — the driver itself, with the authorizer removed.
        c._conn.set_authorizer(None)
        with self.assertRaises(sqlite3.OperationalError) as ctx:
            sqlite3.Connection.execute(c._conn, "CREATE TABLE nope (a INTEGER)")
        self.assertIn("readonly", str(ctx.exception).lower())

    def test_a_literal_containing_a_write_word_is_not_a_false_positive(self):
        """Over-refusing is a real cost to the operator; pin the boundary."""
        for stmt in (
            "SELECT 'DROP TABLE customers' AS note",
            "SELECT 'INSERT INTO t VALUES (1)' AS note",
            "SELECT 'a;b' AS note",
        ):
            with self.subTest(stmt=stmt):
                self.assertIsNone(
                    _is_write(stmt),
                    f"{stmt!r} is a legitimate read and must not be refused",
                )


# ---------------------------------------------------------------------------
# 5. THE CLASSIFIER, PROBED ADVERSARIALLY.
# ---------------------------------------------------------------------------

class TestClassifierAdversarial(_SiloCase):
    """The verb check was probed with the bypasses it was known to miss.

    Before the fix all three of these were classified as *reads*:
    ``/*x*/INSERT`` (a comment in front of the verb), ``--\\nUPDATE``
    (a line comment in front of the verb) and ``SeLeCt 1; DROP`` (a
    write hidden behind a read in a second statement).
    """

    def test_a_comment_cannot_hide_the_verb(self):
        cases = (
            "/*x*/INSERT INTO customers VALUES (1)",
            "/* a */ /* b */ DELETE FROM customers",
            "--\nUPDATE customers SET name='x'",
            "  -- comment\n  DROP TABLE customers",
            "# sqlite line comment\nCREATE TABLE t (a INT)",
        )
        for stmt in cases:
            with self.subTest(stmt=stmt):
                self.assertIsNotNone(
                    _is_write(stmt),
                    f"{stmt!r} was classified as a read — the comment "
                    f"prefix bypassed the verb check",
                )

    def test_a_write_behind_a_read_is_still_a_write(self):
        cases = (
            "SeLeCt 1; DROP TABLE customers",
            "SELECT 1 /* inline */ ; INSERT INTO customers VALUES (2)",
            "SELECT name FROM customers; UPDATE customers SET name='x'",
        )
        for stmt in cases:
            with self.subTest(stmt=stmt):
                self.assertIsNotNone(
                    _is_write(stmt),
                    f"{stmt!r} was classified as a read — a statement "
                    f"after the first was never examined",
                )

    def test_a_cte_carrying_a_write_is_refused(self):
        stmt = "WITH moved AS (SELECT * FROM customers) DELETE FROM customers"
        self.assertIsNotNone(_is_write(stmt))

    def test_the_refusal_names_the_verb(self):
        """The error must say what was refused, not just that something was."""
        self.assertEqual(_is_write("INSERT INTO customers VALUES (1)"), "INSERT")
        self.assertEqual(_is_write("drop table customers"), "DROP")
        self.assertEqual(_is_write("ATTACH DATABASE 'x' AS y"), "ATTACH")

    def test_the_whole_pipeline_still_uses_only_read_statements(self):
        """No regression against the statement-level audit."""
        from sqlalchemy import event

        c = self.open_sqlalchemy()
        seen: list[str] = []
        event.listen(
            c._engine,
            "before_cursor_execute",
            lambda conn, cursor, statement, parameters, context, executemany:
                seen.append(statement),
        )
        c.assets()
        list(c.iter_rows("customers"))
        list(c.values("orders", "total"))
        self.assertTrue(seen, "the audit hook never fired — proves nothing")
        writes = [
            s for s in seen
            if not s.lstrip().upper().startswith(("SELECT", "WITH", "PRAGMA"))
        ]
        self.assertEqual(writes, [], f"connector emitted a write: {writes}")


if __name__ == "__main__":
    unittest.main()