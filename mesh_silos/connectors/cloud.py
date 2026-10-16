"""Cloud warehouse connectors — Snowflake, BigQuery, Databricks, Redshift.

**Implemented, not verified.** Each connector opens a real connection
through the vendor SDK and reflects real tables; none of them is a stub.
What they have *not* had is a run against a live warehouse — their tests
drive them with a fake cursor — so treat a first real read as unproven.
`docs/ARCHITECTURE.md` §8.11 and `docs/USER_GUIDE.md` say the same.

Each connector is **lazily imported** — only the packages the user
explicitly installs are required. The connector class is only loaded
when the user invokes ``mesh_silos silo add snowflake://...``.

All connectors follow the read-only contract from
:class:`mesh_silos.connectors.base.Connector`. None of them execute
writes; they cannot.

Auth
----
* **Snowflake** — key-pair auth preferred (Air-gap-friendly); falls
  back to user/password + externalbrowser for dev.
* **BigQuery** — service account JSON file path passed in the URI;
  never inline the JSON.
* **Databricks** — Databricks personal access token. A DSN has one
  place to put one, so the token may sit in the userinfo
  (``databricks://<token>@host``) or after the colon
  (``databricks://token:<token>@host``); see
  :func:`_databricks_connect_kwargs`.
* **Redshift** — same as Postgres (uses ``sqlalchemy+postgresql`` driver).
  There is **no** ``redshift://`` scheme: the DSN is written
  ``sqlalchemy+postgresql://user:pwd@host:5439/db``. An earlier version
  of this docstring showed ``redshift://`` as an example and it raised
  ``ValueError: No connector registered for scheme='redshift'``.

DSN format examples::

    snowflake://user@account/db/schema?warehouse=COMPUTE_WH&role=ANALYST&private_key_path=/keys/p8.key
    bigquery://project-id/dataset?credentials_path=/secrets/sa.json
    databricks://dapi123…@workspace.cloud.databricks.com/sql/1.0/warehouses/abc123

There is deliberately **no** ``redshift://`` example here. Redshift
speaks the Postgres wire protocol and is reached through the SQLAlchemy
connector, so the form that works is::

    sqlalchemy+postgresql://user:pwd@host:5439/db

An earlier revision of this file listed ``redshift://`` in the copyable
examples above and it raised ``ValueError: No connector registered for
scheme='redshift'``. The other three schemes listed are registered; that
one never was, and no connector was added for it.

``snowflake://user@account/db`` — a database and no schema — is legal
and is what most operators type; the driver's own default schema then
applies.
"""

from __future__ import annotations

import logging
import urllib.parse
from typing import Any, Iterator

from .base import Connector, SiloAsset

logger = logging.getLogger(__name__)


class WarehouseUnreachable(TimeoutError):
    """A warehouse did not answer within the connect deadline.

    Distinct from every driver error on purpose. For an operator in an
    air-gapped network the failure mode that matters is not the driver's
    message -- it is that the product **stops responding at all**. Before
    this existed, pointing MESH_SILOS at an unreachable warehouse hung the
    process indefinitely: measured in the Docker image, over ten minutes
    with no error and no timeout.

    The driver cannot fix it. ``socket_timeout`` and
    ``_socket_timeout`` were both tried and neither bounds the *initial*
    connect -- hostname resolution alone can block, and that goes through
    the ``socket.gethostbyname`` family which ``UNGUARDED_ENTRY_POINTS``
    declares uncovered. So the wait is bounded here instead.
    """


#: Seconds to wait for a warehouse to answer before giving up on it.
DEFAULT_CONNECT_DEADLINE = 30


def _connect_deadline(parsed: urllib.parse.ParseResult) -> int:
    """``?connect_deadline=N`` from the DSN, or the module default.

    Non-numeric or non-positive values fall back rather than being passed
    through: a deadline of 0 would make every warehouse unreachable, and
    a nonsense value should not silently become that.
    """
    raw = urllib.parse.parse_qs(parsed.query or "").get("connect_deadline", [None])[0]
    if raw is None:
        return DEFAULT_CONNECT_DEADLINE
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_CONNECT_DEADLINE
    return value if value > 0 else DEFAULT_CONNECT_DEADLINE


def _open_within_deadline(open_call: Any, deadline: int, uri: str, silo: str) -> Any:
    """Run ``open_call()`` on a worker and wait at most ``deadline``.

    A plain daemon thread, and that is not incidental. The first attempt
    used ``ThreadPoolExecutor`` as a context manager, which calls
    ``shutdown(wait=True)`` on exit -- so it waited out the full 60 s even
    after the timeout fired. Worse, ``concurrent.futures`` registers its
    threads with an ``atexit`` hook that joins them, so the *process*
    would not exit either. For a CLI whose whole point is giving the
    operator their error back, neither is acceptable.

    A daemon thread is released by the interpreter regardless of what it
    is doing. The honest cost: on a genuinely hanging driver one thread
    is abandoned, still blocked inside the driver, and will die with the
    process. That is a good trade against a product that never comes
    back, and the exception message says so.
    """
    import threading

    box: dict[str, Any] = {}
    done = threading.Event()

    def worker() -> None:
        try:
            box["value"] = open_call()
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            box["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=worker, name="silos-connect", daemon=True)
    thread.start()
    if not done.wait(deadline):
        raise WarehouseUnreachable(
            f"silo {silo!r} did not answer within {deadline}s: {uri!r}. "
            f"The connection is still running on a daemon thread that the "
            f"process can exit without waiting for; only the wait was "
            f"bounded, the driver was not cancelled."
        )
    if "error" in box:
        raise box["error"]
    return box.get("value")


class CloudConnectorBase:
    """Shared scaffolding for warehouse connectors.

    Subclasses implement ``_open()`` and ``_list_tables()``. The base
    handles SQL composition, asset enumeration and ``values()``
    streaming, and bounds how long ``_open()`` may take.
    """

    def __init__(self, uri: str, silo_name: str) -> None:
        parsed = urllib.parse.urlparse(uri)
        self._parsed = parsed
        self._silo = silo_name
        self._uri = uri
        self._deadline = _connect_deadline(parsed)
        self._conn = _open_within_deadline(self._open, self._deadline, uri, silo_name)

    # ---- subclasses implement these -------------------------------------

    def _open(self) -> Any:
        raise NotImplementedError

    def _list_tables(self) -> list[str]:
        raise NotImplementedError

    def _columns_of(self, table: str) -> list[str]:
        raise NotImplementedError

    def _count_of(self, table: str) -> int:
        return -1

    def _namespace(self) -> tuple[str, str]:
        """``(catalog, schema)`` this connection is scoped to.

        Overridden per vendor. Empty strings mean "no catalog / schema",
        which is what a source with no namespace reports; the base never
        guesses one.
        """
        return "", ""

    def _execute(self, sql: str) -> Iterator[tuple]:
        raise NotImplementedError

    # ---- generic surface -----------------------------------------------

    def assets(self) -> list[SiloAsset]:
        catalog, schema = self._namespace()
        out: list[SiloAsset] = []
        for t in self._list_tables():
            # v0.6.1 security: one unreadable table must not cost the
            # operator the whole silo. An identifier we cannot safely
            # quote is skipped and logged; the safe tables register.
            try:
                cols = tuple(self._columns_of(t))
                count = self._count_of(t)
            except ValueError as e:
                logger.warning(
                    "MESH_SILOS cloud silo %r: skipping table %r — %s",
                    self._silo, t, e,
                )
                continue
            out.append(
                SiloAsset(
                    silo=self._silo,
                    name=t,
                    kind="table",
                    columns=cols,
                    location=self._uri,
                    row_count=count,
                    schema=schema,
                    catalog=catalog,
                )
            )
        return out

    def iter_rows(
        self,
        asset: str,
        *,
        schema: str = "",
        catalog: str = "",
        chunk_size: int = 10_000,
    ) -> Iterator[dict[str, Any]]:
        if not _safe(asset):
            raise ValueError(asset)
        # v0.6.1 bug fix, two defects in one method:
        #  * ``_COL_NAMES_FROM_BATCH`` is an empty tuple that nothing
        #    ever populated, so ``zip`` produced ``{}`` for every row —
        #    warehouse tables silently profiled as empty. Ask the
        #    subclass for the column names instead.
        #  * ``_execute`` is declared as yielding rows, but Snowflake
        #    and Databricks yielded *batches*, so a 10k-row batch was
        #    zipped against the column names as if it were one row.
        cols: tuple[str, ...] = _COL_NAMES_FROM_BATCH or tuple(self._columns_of(asset))
        for row in self._execute(f'SELECT * FROM "{asset}"'):
            yield dict(zip(cols, row))

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator[Any]:
        if not _safe(asset) or not _safe(column):
            raise ValueError((asset, column))
        for row in self._execute(f'SELECT "{column}" FROM "{asset}"'):
            yield row[0]

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    @property
    def silo_name(self) -> str:
        return self._silo


# Optional override: a subclass that already knows its column names can
# set this to skip the ``_columns_of`` round-trip in ``iter_rows``.
_COL_NAMES_FROM_BATCH: tuple[str, ...] = ()


def _safe(name: str) -> bool:
    return bool(name) and name.replace("_", "").isalnum()


# ---------------------------------------------------------------------------
# What these URIs name on local disk.
#
# A warehouse DSN addresses a server, but two of these connectors are
# handed a *local file* by the caller and really do read it:
# ``private_key_path`` goes to the driver as ``private_key_file``, and
# ``credentials_path`` goes to ``from_service_account_file``. The old
# data-root boundary classified the whole module as remote on the
# reasoning that "there is no local file for a data root to govern",
# which is not true — it let
# ``bigquery://proj?credentials_path=C:\\...`` name a file anywhere on
# the server's disk.
#
# So the parameters are declared here, in the module that reads them,
# and ``mesh_silos.backend.app`` governs exactly what this table names (see
# ``mesh_silos.backend.app._remote_local_files``). This is not documentation: a
# parameter read from a query string and absent from this table is a
# parameter the boundary does not check, and
# ``tests/integration/test_cloud_local_path_boundary.py`` fails.
# ---------------------------------------------------------------------------

#: scheme -> query parameters that connector reads as a local file.
#: ``databricks`` is listed with none, deliberately: an absent scheme
#: would be indistinguishable from an undeclared module.
LOCAL_FILE_PARAMS: dict[str, tuple[str, ...]] = {
    "snowflake": ("private_key_path",),
    "bigquery": ("credentials_path",),
    "databricks": (),
}


# ---------------------------------------------------------------------------
# DSN -> driver kwargs.
#
# Kept as pure functions of a parsed URL so the mapping can be checked
# against the *real* drivers without a warehouse: ``connect()`` opens a
# socket on the way in, so anything asserted after it is only observable
# against a server, and anything asserted before it is observable here.
# ---------------------------------------------------------------------------


def _snowflake_connect_kwargs(parsed: urllib.parse.ParseResult) -> dict[str, Any]:
    """The ``snowflake.connector.connect`` kwargs for a parsed DSN.

    ``snowflake://user@account/db/schema`` names a database and a
    schema; the path is *not* required to have two segments. This used
    to index ``split("/")[1]`` unconditionally, so the ordinary DSN
    ``snowflake://user@account/db`` — which the driver itself accepts,
    and which most operators type — raised ``IndexError: list index out
    of range`` at ``_open`` before ``connect()`` was ever reached. A
    missing segment now yields ``None``, which is what the driver's own
    default is: the session then uses the account's default schema.
    """
    q = urllib.parse.parse_qs(parsed.query or "")
    segments = (parsed.path or "").lstrip("/").split("/")
    return {
        "user": parsed.username,
        "account": parsed.hostname,
        "database": (segments[0] if segments else None) or None,
        "schema": (segments[1] if len(segments) > 1 else None) or None,
        "warehouse": q.get("warehouse", [None])[0],
        "role": q.get("role", [None])[0],
        "private_key_file": q.get("private_key_path", [None])[0],
        "password": parsed.password if not q.get("private_key_path") else None,
    }


def _databricks_connect_kwargs(parsed: urllib.parse.ParseResult) -> dict[str, Any]:
    """The ``databricks.sql.connect`` kwargs for a parsed DSN.

    The driver authenticates with one ``access_token`` and a DSN has
    one place to put one, so the userinfo *is* the credential. This read
    only ``parsed.password``, which for the documented
    ``databricks://<token>@host/...`` form is ``None``: the real driver
    was handed ``access_token=None`` and fell through to whatever
    credential source the operator's machine happened to carry, so a
    token pasted into the documented DSN silently did not authenticate.
    The colon form is still accepted for a token that contains one.
    """
    host = parsed.hostname
    if host is not None and not host.startswith("https://"):
        host = "https://" + host
    return {
        "server_hostname": host,
        "http_path": parsed.path,
        "access_token": parsed.password or parsed.username,
    }


# ---------------------------------------------------------------------------
# Snowflake.
# ---------------------------------------------------------------------------


class SnowflakeConnector(CloudConnectorBase):
    def _open(self) -> Any:
        try:
            import snowflake.connector
        except ImportError as exc:
            raise SystemExit(
                "snowflake-connector-python is required for the Snowflake connector. "
                "Install with `uv pip install snowflake-connector-python`."
            ) from exc
        return snowflake.connector.connect(**_snowflake_connect_kwargs(self._parsed))

    def _list_tables(self) -> list[str]:
        cur = self._conn.cursor()
        cur.execute("SHOW TABLES IN SCHEMA IDENTIFIER(?)", (f"{self._conn.database}.{self._conn.schema}",))
        return [r[1] for r in cur.fetchall()]

    def _namespace(self) -> tuple[str, str]:
        return getattr(self._conn, "database", "") or "", getattr(self._conn, "schema", "") or ""

    def _columns_of(self, table: str) -> list[str]:
        # v0.6.1 security: the table name comes from SHOW TABLES on a
        # warehouse we do not control, so it is untrusted input and the
        # Snowflake driver cannot bind identifiers. Validate before it
        # reaches any interpolated statement.
        if not _safe(table):
            raise ValueError(
                f"Refusing table name {table!r}; identifier must be "
                "alphanumeric/_"
            )
        cur = self._conn.cursor()
        cur.execute(f'DESCRIBE TABLE "{table}"')
        return [r[0] for r in cur.fetchall()]

    def _count_of(self, table: str) -> int:
        if not _safe(table):
            raise ValueError(
                f"Refusing table name {table!r}; identifier must be "
                "alphanumeric/_"
            )
        cur = self._conn.cursor()
        cur.execute(f'SELECT COUNT(*) FROM "{table}"')
        return int(cur.fetchone()[0])

    def _execute(self, sql: str) -> Iterator[tuple]:
        cur = self._conn.cursor()
        cur.execute(sql)
        # snowflake-connector-python already streams via fetchmany, but we
        # use the SDK's ``fetch_pandas_batches`` API where available.
        # Yield rows, not batches: the base class declares Iterator[tuple].
        while True:
            batch = cur.fetchmany(10_000)
            if not batch:
                break
            for row in batch:
                yield row


# ---------------------------------------------------------------------------
# BigQuery.
# ---------------------------------------------------------------------------


class BigQueryConnector(CloudConnectorBase):
    def _open(self) -> Any:
        try:
            from google.cloud import bigquery
            from google.oauth2 import service_account
        except ImportError as exc:
            raise SystemExit(
                "google-cloud-bigquery is required for the BigQuery connector. "
                "Install with `uv pip install google-cloud-bigquery`."
            ) from exc
        q = urllib.parse.parse_qs(self._parsed.query or "")
        creds_path = q.get("credentials_path", [None])[0]
        creds = service_account.Credentials.from_service_account_file(creds_path) if creds_path else None
        project = self._parsed.hostname
        dataset = (self._parsed.path or "").lstrip("/").split("/")[0]
        client = bigquery.Client(project=project, credentials=creds)
        self._dataset = dataset
        return client

    def _list_tables(self) -> list[str]:
        return [t.table_id for t in self._conn.list_tables(self._dataset)]

    def _namespace(self) -> tuple[str, str]:
        return getattr(self._parsed, "hostname", "") or "", self._dataset

    def _columns_of(self, table: str) -> list[str]:
        t = self._conn.get_table(f"{self._dataset}.{table}")
        return [s.name for s in t.schema]

    def _count_of(self, table: str) -> int:
        # v0.6.1 security: BigQuery talks to the SDK, but this method
        # still emits SQL text, so the remote table name reached the
        # query unquoted-and-unvalidated. A name containing a backtick
        # closed the identifier and appended its own SQL. Validate
        # before interpolating, exactly like Snowflake and Databricks.
        if not _safe(table):
            raise ValueError(
                f"Refusing table name {table!r}; identifier must be "
                "alphanumeric/_"
            )
        job = self._conn.query(f"SELECT COUNT(*) FROM `{self._dataset}.{table}`")
        # The answer is one row of one column, and ``result()`` is
        # already a one-shot iterator over rows. This used to read it as
        # ``result().to_dataframe().iloc[0, 0]``, which makes *every row
        # count on this connector* require pandas **and** db-dtypes:
        # ``RowIterator.to_dataframe`` calls
        # ``_pandas_helpers.verify_pandas_imports`` and raises
        # ``ValueError`` ("Please install the 'pandas' package to use
        # this function." / "...'db-dtypes' package...") when either is
        # missing. MESH_SILOS declares neither — not in ``dependencies``, not
        # in the ``all`` extra — so on the install MESH_SILOS actually
        # documents, ``assets()`` raised on the first table of every
        # BigQuery silo. Measured against google-cloud-bigquery 3.46.1
        # installed with exactly MESH_SILOS's own extras.
        for row in job.result():
            return int(row[0])
        # Unreachable for ``SELECT COUNT(*)``, which always returns a
        # row; -1 is this module's "count unknown" convention rather
        # than a wrong number.
        return -1

    def _execute(self, sql: str) -> Iterator[tuple]:
        job = self._conn.query(sql)
        # BigQuery's QueryJob.result() is a one-shot iterator over rows.
        for row in job.result():
            yield tuple(row.values())


# ---------------------------------------------------------------------------
# Databricks.
# ---------------------------------------------------------------------------


class DatabricksConnector(CloudConnectorBase):
    def _open(self) -> Any:
        try:
            from databricks import sql as dbsql
        except ImportError as exc:
            raise SystemExit(
                "databricks-sql-connector is required for the Databricks connector. "
                "Install with `uv pip install databricks-sql-connector`."
            ) from exc
        return dbsql.connect(**_databricks_connect_kwargs(self._parsed))

    def _list_tables(self) -> list[str]:
        cur = self._conn.cursor()
        cur.tables(schema_name="default")
        return [r.TABLE_NAME for r in cur.fetchall()]

    def _namespace(self) -> tuple[str, str]:
        return "", "default"

    def _columns_of(self, table: str) -> list[str]:
        cur = self._conn.cursor()
        cur.columns(schema_name="default", table_name=table)
        return [r.COLUMN_NAME for r in cur.fetchall()]

    def _count_of(self, table: str) -> int:
        # v0.6.1 security: this statement had no quoting at all, so a
        # table name came straight from a remote catalog into the SQL
        # text. Validate before interpolating.
        if not _safe(table):
            raise ValueError(
                f"Refusing table name {table!r}; identifier must be "
                "alphanumeric/_"
            )
        cur = self._conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        return int(cur.fetchone()[0])

    def _execute(self, sql: str) -> Iterator[tuple]:
        cur = self._conn.cursor()
        cur.execute(sql)
        # Yield rows, not batches: the base class declares Iterator[tuple].
        while True:
            batch = cur.fetchmany(10_000)
            if not batch:
                break
            for row in batch:
                yield row


# ---------------------------------------------------------------------------
# Redshift — same as Postgres via the SQLAlchemy connector.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Registry.
# ---------------------------------------------------------------------------


from .registry import register as _register  # noqa: E402


def _factory_snowflake(uri: str, name: str) -> Connector:
    return SnowflakeConnector(uri, name)


def _factory_bigquery(uri: str, name: str) -> Connector:
    return BigQueryConnector(uri, name)


def _factory_databricks(uri: str, name: str) -> Connector:
    return DatabricksConnector(uri, name)


_register("snowflake", _factory_snowflake)
_register("bigquery", _factory_bigquery)
_register("databricks", _factory_databricks)
# Redshift piggybacks on the SQLAlchemy factory (same Postgres wire protocol).
