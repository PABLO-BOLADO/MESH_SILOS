"""The data-root boundary on ``POST /api/silos``.

Every silo URI an authenticated caller submits names a file on the
server. That file must resolve inside a configured data root: without
that, any principal holding the ``POST /silos`` role can point the server
at an arbitrary file and read it back through the API.

The check used to be a hand-written set of eight scheme literals in
``mesh_silos/backend/app.py``. It was a second source of truth next to the connector
registry, and every scheme it forgot was an unchecked local read.
Measured through this endpoint, not through ``open_silo()`` — the
connector layer has no data-root concept, so a refusal there would be
evidence of nothing:

    file+json:C:\\...\\outside\\people.json        -> 201  (leak)
    jsonl:C:\\...\\outside\\people.jsonl          -> 201  (leak)
    ndjson:C:\\...\\outside\\people.ndjson        -> 201  (leak)
    file+parquet:C:\\...\\outside\\people.parquet  -> 201  (leak)
    pq:C:\\...\\outside\\people.parquet            -> 201  (leak)
    xlsx+file:C:\\...\\outside\\people.xlsx        -> 201  (leak)
    sqlalchemy:sqlite:///C:\\...\\outside\\payroll.sqlite -> 201 (leak)
    sqlalchemy:sqlite:///file:C:\\...\\outside\\payroll.sqlite?mode=rwc&uri=true
                                                        -> 201 (leak)

The same seven schemes also *rejected* a legitimate relative in-root
path, because the check was what rewrote it to an absolute one. A test
that only attacked would have been happy to keep that; the control case
in :func:`test_in_root_relative_path_still_opens` is here to stop the
check being "fixed" by narrowing it.

The second escape was in the ``dsn`` branch — the one branch that hands
the caller's string to the driver unchanged. See
:func:`test_sqlalchemy_sqlite_uri_file_escape_is_refused`.

Drift is the failure mode that matters now: a connector registered later
must inherit the boundary without anyone editing the validator, and a
boundary that has fallen behind the registry must fail loudly. Both are
asserted below. The warehouse schemes' own boundary — a remote DSN that
names a local file in its query string — is in
``tests/integration/test_cloud_local_path_boundary.py``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# Deterministic, isolated, and the rate limiter stays out of the way: this
# module drives far more writes than an operator ever would, and a 429
# would masquerade as a refusal.
_BASE = Path(tempfile.mkdtemp(prefix="mesh_silos-boundary-"))
ROOT = _BASE / "root"
OUTSIDE = _BASE / "outside"
API = _BASE / "api"
for _d in (ROOT, OUTSIDE, API):
    _d.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("MESH_CSRF_DISABLE", "1")
os.environ.setdefault("MESH_LLM_DISABLED", "1")
os.environ.setdefault("MESH_AUTH_RATELIMIT_DISABLE", "1")

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

import mesh_silos.backend.app as app_mod  # noqa: E402
from mesh_silos.connectors import registry  # noqa: E402

#: Warehouse schemes whose *real* driver is importable in this
#: environment. Registering such a DSN is not a mocked call: the driver
#: resolves the hostname, and on a network without DNS that blocks rather
#: than failing. Measured in the Docker image on 2026-10-09 -- see
#: ``test_remote_dsn_is_not_mistaken_for_a_path`` for the full account.
_DRIVER_INSTALLED: set[str] = set()
for _mod, _schemes in {
    "databricks": ("databricks",),
    "snowflake": ("snowflake",),
    "google.cloud.bigquery": ("bigquery",),
}.items():
    try:
        __import__(_mod)
    except Exception:  # noqa: BLE001 - absence is the normal case
        continue
    _DRIVER_INSTALLED.update(_schemes)

#: This module's own account. The bootstrap admin is seeded once, when
#: ``mesh_silos.backend.app`` is first imported — by whichever integration module got
#: there first, into its own auth database — so relying on
#: ``$MESH_BOOTSTRAP_USER`` here would make the test depend on collection
#: order. Seeding an account in the live store (the convention
#: ``tests/integration/test_backend.py`` uses) keeps the login real and the
#: ordering irrelevant.
_USER = "boundary-auditor"
_PASSWORD = "boundary-auditor-passphrase"

_MANAGED_ENV = (
    "MESH_CSRF_DISABLE",
    "MESH_LLM_DISABLED",
    "MESH_RATE_LIMIT_DISABLE",
    "MESH_AUTH_RATELIMIT_DISABLE",
    "MESH_DATA_ROOT",
)


@pytest.fixture(scope="module", autouse=True)
def _own_the_environment():
    """Own the environment for this module's duration.

    Re-asserted at fixture setup rather than only at import: sibling
    integration modules set and restore ``$MESH_DATA_ROOT`` and the auth
    settings, and their teardown can run before this module's first test.
    """
    saved = {k: os.environ.get(k) for k in _MANAGED_ENV}
    os.environ["MESH_DATA_ROOT"] = str(ROOT)
    os.environ["MESH_RATE_LIMIT_DISABLE"] = "1"
    os.environ["MESH_CSRF_DISABLE"] = "1"
    os.environ["MESH_LLM_DISABLED"] = "1"
    os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture(scope="module")
def client() -> TestClient:
    store = app_mod._user_store
    existing = {u["username"] for u in store.list_users()}
    if _USER not in existing:
        store.create_user(_USER, _PASSWORD, "steward")
    with TestClient(app_mod.app) as c:
        r = c.post("/api/auth/token", json={"username": _USER, "password": _PASSWORD})
        assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
        c.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
        yield c


# ---------------------------------------------------------------------------
# Fixtures on disk.
# ---------------------------------------------------------------------------

_ROWS = [{"ssn": f"111-22-333{i}", "name": f"BOUNDARY-SENTINEL-{i}"} for i in range(2)]
SENTINEL = "BOUNDARY-SENTINEL"


def _write_silos(directory: Path) -> None:
    (directory / "people.csv").write_text(
        "ssn,name\n111-22-3330,BOUNDARY-SENTINEL-0\n", encoding="utf-8")
    (directory / "people.tsv").write_text(
        "ssn\tname\n111-22-3330\tBOUNDARY-SENTINEL-0\n", encoding="utf-8")
    (directory / "people.json").write_text(json.dumps(_ROWS), encoding="utf-8")
    _jsonl = "".join(json.dumps(r) + "\n" for r in _ROWS)
    (directory / "people.jsonl").write_text(_jsonl, encoding="utf-8")
    (directory / "people.ndjson").write_text(_jsonl, encoding="utf-8")

    con = sqlite3.connect(directory / "payroll.sqlite")
    con.execute("CREATE TABLE payroll (ssn TEXT, name TEXT)")
    con.executemany("INSERT INTO payroll VALUES (?, ?)",
                    [(r["ssn"], r["name"]) for r in _ROWS])
    con.commit()
    con.close()

    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        pass
    else:
        pq.write_table(
            pa.table({"ssn": [r["ssn"] for r in _ROWS],
                      "name": [r["name"] for r in _ROWS]}),
            directory / "people.parquet",
        )
    try:
        import openpyxl
    except ImportError:
        pass
    else:
        wb = openpyxl.Workbook()
        wb.active.append(["ssn", "name"])
        for r in _ROWS:
            wb.active.append([r["ssn"], r["name"]])
        wb.save(directory / "people.xlsx")

    # v0.8.68: a DuckDB file is a path-bearing scheme like any other, so the
    # boundary has to be asserted for it too. Built only when the optional
    # driver is importable; the table entry below is skipped in that case, which
    # is why the fixture and the table have to agree on the filename.
    try:
        import duckdb
    except ImportError:
        pass
    else:
        con = duckdb.connect(str(directory / "payroll.duckdb"))
        try:
            con.execute("CREATE TABLE payroll (ssn VARCHAR, name VARCHAR)")
            con.executemany(
                "INSERT INTO payroll VALUES (?, ?)",
                [(r["ssn"], r["name"]) for r in _ROWS],
            )
        finally:
            con.close()


_write_silos(ROOT)
_write_silos(OUTSIDE)
# A file inside the root that is not a database: the connector must refuse
# it as a 4xx, not as an unhandled 500.
(ROOT / "broken.sqlite").write_bytes(b"definitely not a sqlite database" * 64)


def _w(path: Path) -> str:
    """``path`` as a URI fragment (forward slashes, as the connectors expect)."""
    return str(path).replace("\\", "/")


#: scheme -> (filename inside the root, URI template)
FILE_SCHEMES: dict[str, tuple[str, str]] = {
    "csv": ("people.csv", "csv:{p}"),
    "file+csv": ("people.csv", "file+csv:{p}"),
    "tsv": ("people.tsv", "tsv:{p}"),
    "file+tsv": ("people.tsv", "file+tsv:{p}"),
    "json": ("people.json", "json:{p}"),
    "file+json": ("people.json", "file+json:{p}"),
    "jsonl": ("people.jsonl", "jsonl:{p}"),
    "ndjson": ("people.ndjson", "ndjson:{p}"),
    "sqlite": ("payroll.sqlite", "sqlite:{p}"),
    "sqlalchemy": ("payroll.sqlite", "sqlalchemy:sqlite:///{p}"),
    "parquet": ("people.parquet", "parquet:{p}"),
    "file+parquet": ("people.parquet", "file+parquet:{p}"),
    "pq": ("people.parquet", "pq:{p}"),
    "xlsx": ("people.xlsx", "xlsx:{p}"),
    "excel": ("people.xlsx", "excel:{p}"),
    "file+xlsx": ("people.xlsx", "file+xlsx:{p}"),
    "xlsx+file": ("people.xlsx", "xlsx+file:{p}"),
    # v0.8.68: DuckDB is a **file** engine with its own connector, registered
    # under both spellings. It belongs in this table rather than in
    # ``REMOTE_SCHEMES`` because it opens a path and must be held to the data
    # root — the exact mistake ``_scheme_family`` made when it collapsed every
    # ``sqlalchemy+…`` scheme to the SQLAlchemy DSN factory `[M]`.
    "duckdb": ("payroll.duckdb", "duckdb:{p}"),
    "sqlalchemy+duckdb": ("payroll.duckdb", "sqlalchemy+duckdb:///{p}"),
}

#: Registered schemes that address a server rather than a file. They are
#: not subject to the data root, but they must still not be mangled into
#: one, so they are asserted not to produce the data-root refusal.
REMOTE_SCHEMES: dict[str, str] = {
    "snowflake": "snowflake://user@acct.invalid/db/schema?warehouse=WH",
    "bigquery": "bigquery://proj.invalid/dataset",
    "databricks": "databricks://token@ws.invalid/sql/1.0/warehouses/a",
    "mongodb": "mongodb://user:pw@db.invalid:27017/app",
    "mongo": "mongo://user:pw@db.invalid:27017/app",
    "sqlalchemy+postgresql": "sqlalchemy+postgresql://user:pw@db.invalid/app",
    "sqlalchemy+mysql": "sqlalchemy+mysql://user:pw@db.invalid/app",
    "sqlalchemy+mssql": "sqlalchemy+mssql://user:pw@db.invalid/app",
    "sqlalchemy+oracle": "sqlalchemy+oracle://user:pw@db.invalid/app",
}

REGISTERED = set(registry.registered_schemes())


def _register(client: TestClient, uri: str, name: str):
    return client.post("/api/silos", json={"uri": uri, "name": name})


def _assert_data_root_refusal(r, uri: str) -> None:
    assert r.status_code == 400, f"{uri!r} -> {r.status_code} {r.text[:300]}"
    body = r.json()
    assert body["code"] == "MESH_E001", body
    assert "data root" in body["message"].lower(), body
    assert SENTINEL not in r.text, "the refusal leaked the file it refused"


# ---------------------------------------------------------------------------
# The exploit.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scheme", ["file+json", "jsonl", "ndjson"])
def test_proven_json_exfiltration_is_refused(client, scheme):
    """The ``file+json:`` / ``jsonl:`` / ``ndjson:`` read that returned 201."""
    filename, template = FILE_SCHEMES[scheme]
    uri = template.format(p=_w(OUTSIDE / filename))
    r = _register(client, uri, f"attack-{scheme}")
    _assert_data_root_refusal(r, uri)


@pytest.mark.parametrize("scheme", ["file+parquet", "pq", "xlsx+file"])
def test_proven_alias_exfiltration_is_refused(client, scheme):
    filename, template = FILE_SCHEMES[scheme]
    uri = template.format(p=_w(OUTSIDE / filename))
    r = _register(client, uri, f"attack-{scheme}")
    _assert_data_root_refusal(r, uri)


def test_proven_sqlalchemy_sqlite_exfiltration_is_refused(client):
    """``sqlalchemy:sqlite:///...`` returned payroll SSNs from outside."""
    uri = "sqlalchemy:sqlite:///" + _w(OUTSIDE / "payroll.sqlite")
    r = _register(client, uri, "attack-sqlalchemy")
    _assert_data_root_refusal(r, uri)
    assert "payroll" not in r.text


@pytest.mark.parametrize("scheme", sorted(FILE_SCHEMES))
def test_every_file_scheme_refuses_an_outside_path(client, scheme):
    """No registered scheme that carries a path may skip the boundary.

    Driven from :data:`FILE_SCHEMES`, which is itself checked against the
    registry in :func:`test_file_scheme_table_covers_every_non_remote_scheme`.
    """
    if scheme not in REGISTERED:
        pytest.skip(f"{scheme} not registered in this install")
    filename, template = FILE_SCHEMES[scheme]
    uri = template.format(p=_w(OUTSIDE / filename))
    _assert_data_root_refusal(_register(client, uri, f"out-{scheme}"), uri)


# ---------------------------------------------------------------------------
# The control. A boundary that refuses everything is not a boundary.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scheme", sorted(FILE_SCHEMES))
def test_in_root_relative_path_still_opens(client, scheme):
    """``jsonl:people.jsonl`` must work — it did not before this fix.

    The check is also what rewrites a relative path to an absolute one,
    so skipping it broke legitimate use for exactly the schemes nobody
    exercised.
    """
    if scheme not in REGISTERED:
        pytest.skip(f"{scheme} not registered in this install")
    filename, template = FILE_SCHEMES[scheme]
    r = _register(client, template.format(p=filename), f"rel-{scheme}")
    assert r.status_code == 201, f"{scheme}: relative in-root -> {r.status_code} {r.text[:300]}"
    assert r.json()["uri"].startswith(f"{scheme}:")


@pytest.mark.parametrize("scheme", sorted(FILE_SCHEMES))
def test_in_root_absolute_path_still_opens(client, scheme):
    if scheme not in REGISTERED:
        pytest.skip(f"{scheme} not registered in this install")
    filename, template = FILE_SCHEMES[scheme]
    r = _register(client, template.format(p=_w(ROOT / filename)), f"abs-{scheme}")
    assert r.status_code == 201, f"{scheme}: absolute in-root -> {r.status_code} {r.text[:300]}"


@pytest.mark.parametrize("scheme", sorted(REMOTE_SCHEMES))
def test_remote_dsn_is_not_mistaken_for_a_path(client, scheme):
    """A warehouse DSN has no local file, so the data root must not apply.

    The request still fails -- there is no server -- but it must fail in
    the *connector*, not with a path refusal that would tell an operator
    their legitimate silo URI is out of bounds.

    v0.8.38: this also **skips when the real driver is installed**, and
    the skip is the finding rather than a convenience. The docstring
    below used to assume "there is no driver", which is true of CI (it
    installs base dependencies) and of the wheel test, and false of any
    `pip install .[all,dev]`.

    With the driver present, registering a warehouse DSN makes the driver
    resolve the hostname -- through the `socket.gethostbyname` family,
    which `UNGUARDED_ENTRY_POINTS` declares uncovered -- and in an
    air-gapped network that resolution does not fail, it blocks until the
    resolver gives up. Measured inside the Docker image on 2026-10-09:
    this exact test ran for over ten minutes and never returned, which is
    why `docker build` appeared to stall at 10% rather than fail.

    So a missing guard does not turn into an error; it turns into a hang,
    and a hang is the worse outcome for an operator whose warehouse is
    simply unreachable. That belongs in the product as a connect timeout
    on the warehouse connectors, and until then this test refuses to
    assert something it can only measure by waiting.
    """
    if scheme not in REGISTERED:
        pytest.skip(f"{scheme} not registered in this install")
    if scheme in _DRIVER_INSTALLED:
        pytest.skip(
            f"{scheme} driver is installed: registering a warehouse DSN "
            f"blocks on hostname resolution through the uncovered "
            f"gethostbyname family instead of failing fast"
        )
    r = _register(client, REMOTE_SCHEMES[scheme], f"remote-{scheme}")
    assert r.status_code < 500, r.text[:300]
    if r.status_code == 400:
        assert "data root" not in r.json()["message"].lower(), r.json()


# ---------------------------------------------------------------------------
# Same escape, other spellings.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "uri",
    [
        "csv:../outside/people.csv",
        "file+json:../outside/people.json",
        "sqlite:../outside/payroll.sqlite",
        "pq:../outside/people.parquet",
        "xlsx+file:../outside/people.xlsx",
        "jsonl:../outside/people.jsonl",
        "csv:%2e%2e%2foutside%2fpeople.csv",
        "jsonl:%252e%252e%252foutside%252fpeople.jsonl",
        "file+csv:file:///../outside/people.csv",
        "file+json:file:///" + _w(OUTSIDE / "people.json"),
        "sqlite:file:///" + _w(OUTSIDE / "payroll.sqlite"),
    ],
)
def test_traversal_and_encoded_forms_are_refused(client, uri):
    _assert_data_root_refusal(_register(client, uri, "traversal"), uri)


# ---------------------------------------------------------------------------
# The ``dsn`` branch, which reaches the driver verbatim.
#
# The scheme is classified by module, not by string shape, and the string
# shape is what the caller controls. ``_dsn_database`` returned the URL's
# path component; for ``sqlite:///file:C:/...`` that is ``/file:C:/...``,
# whose Windows leading slash is stripped below, leaving
# ``file:C:/...`` — which :class:`Path` calls *relative*, so it was joined
# onto the data root and cleared. The DSN was then returned unchanged and
# SQLite, told ``uri=true``, read the embedded path itself.
#
# Measured before the fix, through this endpoint: **201**, with assets
# read from the outside-root ``payroll.sqlite``. A separate agent now
# forces ``mode=ro`` on this connector, so the *write* half is closed
# independently; the read half was open and is what is tested here.
# ---------------------------------------------------------------------------


def test_sqlalchemy_sqlite_uri_file_escape_is_refused(client):
    """``?uri=true`` + ``file:`` made the database component invisible."""
    uri = "sqlalchemy:sqlite:///file:" + _w(OUTSIDE / "payroll.sqlite") + "?mode=rwc&uri=true"
    r = _register(client, uri, "attack-sqlite-uri")
    _assert_data_root_refusal(r, uri)
    assert "payroll" not in r.text, "the refusal carried the outside database's contents"


def test_the_dsn_check_reads_the_file_the_driver_will_open():
    """The mechanism, asserted rather than inferred from a status code.

    SQLAlchemy parses ``sqlite:///file:C:/x?uri=true`` to the database
    ``file:C:/x`` — the URL's leading slash is an empty authority, not
    part of the filename. SQLite is then told ``uri=true`` and reads the
    ``file:`` marker, opening ``C:/x``. So the string this validator must
    check is SQLAlchemy's database with that marker removed: anything
    else checks a name the driver never opens.
    """
    from sqlalchemy.engine import make_url

    inner = "sqlite:///file:" + _w(OUTSIDE / "payroll.sqlite") + "?mode=rwc&uri=true"
    database = make_url(inner).database
    assert database.startswith("file:"), database
    assert app_mod._dsn_database(inner) == database[len("file:"):]


def test_a_relative_sqlite_dsn_opens_the_file_that_was_checked(client):
    """A ``dsn`` URI is the one branch that reaches the driver verbatim.

    ``sqlalchemy:sqlite:///payroll.sqlite`` was checked as
    ``<root>/payroll.sqlite`` and opened as ``./payroll.sqlite`` — two
    different files, and the one that was opened was never checked. The
    database component is now rewritten to the path that was cleared, so
    the registered URI names the in-root file.
    """
    r = _register(client, "sqlalchemy:sqlite:///payroll.sqlite", "rel-dsn")
    assert r.status_code == 201, r.text[:300]
    registered = r.json()["uri"]
    assert _w(ROOT.resolve()) in registered, (
        f"the boundary cleared <root>/payroll.sqlite but registered {registered!r}"
    )


def test_in_root_sqlite_uri_dsn_still_opens(client):
    """The control for the case above: ``uri=true`` inside the root is fine."""
    uri = "sqlalchemy:sqlite:///file:" + _w(ROOT / "payroll.sqlite") + "?mode=ro&uri=true"
    r = _register(client, uri, "uri-in-root")
    assert r.status_code == 201, r.text[:300]
    assert r.json()["uri"].startswith("sqlalchemy:"), r.json()["uri"]


@pytest.mark.parametrize(
    "link_name, template",
    [
        ("link.csv", "csv:{p}"),
        ("link.jsonl", "jsonl:{p}"),
        ("link.sqlite", "sqlite:{p}"),
        ("link.parquet", "pq:{p}"),
        ("link.xlsx", "xlsx+file:{p}"),
    ],
)
def test_symlink_out_of_the_root_is_refused(client, link_name, template):
    """A path *inside* the root that resolves outside it is still out.

    The comparison is made after :meth:`Path.resolve`, so a link is
    caught by the same check as ``..`` rather than by string matching.
    """
    target = OUTSIDE / ("people.sqlite" if link_name.endswith(".sqlite") else link_name[5:])
    try:
        os.symlink(target, ROOT / link_name)
    except (OSError, NotImplementedError) as exc:  # no symlink privilege
        pytest.skip(f"symlinks unavailable: {exc}")
    uri = template.format(p=link_name)
    _assert_data_root_refusal(_register(client, uri, f"link-{link_name}"), uri)


def test_malformed_in_root_file_is_a_typed_4xx(client):
    """A connector that blows up must not answer 500.

    ``conn.assets()`` used to run outside the handler that maps connector
    errors to ``MESH_E001``, so a truncated SQLite file — an entirely
    ordinary operator mistake — surfaced as an unhandled server error.
    """
    r = _register(client, "sqlite:broken.sqlite", "broken")
    assert r.status_code == 400, r.text[:300]
    assert r.json()["code"] == "MESH_E001", r.json()


# ---------------------------------------------------------------------------
# Drift.
# ---------------------------------------------------------------------------


def test_enforced_set_matches_the_registry():
    """The validator's view of the registry is the registry's own view."""
    assert set(app_mod._ALLOWED_SCHEMES) == REGISTERED, (
        "the URI allow-list snapshot and the connector registry disagree"
    )
    assert set(app_mod._allowed_schemes()) == REGISTERED, (
        "the URI allow-list resolved live and the connector registry disagree"
    )
    assert set(app_mod._remote_dsn_schemes()) <= REGISTERED, (
        "a scheme is exempt from the data root but no longer registered"
    )


def test_every_registered_scheme_is_classified():
    """Re-derive the classification here and require it to agree.

    Deliberately independent of ``app_mod``'s helpers: it reads the
    registry's factory map and applies the module rule itself, so a
    change to either side shows up as a disagreement.
    """
    factories = getattr(registry, "_REGISTRY", {})
    remote = set()
    for scheme in sorted(REGISTERED):
        kind = app_mod._scheme_kind(scheme)
        assert kind in {"path", "dsn", "remote"}, f"{scheme}: {kind!r}"
        module = getattr(factories.get(scheme), "__module__", "")
        if module in app_mod._REMOTE_DSN_MODULES:
            remote.add(scheme)
            assert kind == "remote", f"{scheme} registered by {module} but classified {kind}"
        elif module in app_mod._DSN_MODULES:
            assert kind == "dsn", f"{scheme} registered by {module} but classified {kind}"
        else:
            assert kind == "path", (
                f"{scheme} is registered by {module!r}, which nothing classifies; "
                "an unclassified scheme must default to a path check"
            )
    assert set(app_mod._remote_dsn_schemes()) == remote


def test_a_newly_registered_scheme_inherits_the_boundary():
    """Registering a connector must not require editing the validator.

    The rule that was replaced was a second list; this is the behaviour
    that replaces it. A scheme registered from an unclassified module is
    treated as a path scheme, so it is inside the boundary by default.
    """
    if "csv" not in REGISTERED:
        pytest.skip("registry unavailable")

    def _factory(uri: str, name: str):  # never called — classification only
        raise AssertionError("factory must not be invoked by the check")

    registry.register("boundary-test-only", _factory)
    try:
        assert "boundary-test-only" not in app_mod._remote_dsn_schemes()
        with pytest.raises(app_mod.MeshSilosError) as refused:
            app_mod._validate_uri(
                "boundary-test-only:" + _w(OUTSIDE / "people.csv"), root=ROOT
            )
        # Accepted as a scheme and then refused as a *path*: the boundary
        # is the one it inherits, not a new list someone has to remember.
        assert refused.value.http_status == 400
        assert "data root" in refused.value.message.lower()
    finally:
        registry._REGISTRY.pop("boundary-test-only", None)


def test_file_scheme_table_covers_every_non_remote_scheme():
    """The behavioural table above must not have a hole in it.

    A scheme registered and neither asserted nor declared remote is a
    scheme this module claims nothing about — which is exactly how the
    original defect survived a test run.
    """
    covered = set(FILE_SCHEMES) | set(REMOTE_SCHEMES)
    assert REGISTERED <= covered, (
        f"registered but untested: {sorted(REGISTERED - covered)} — add it to "
        "FILE_SCHEMES or REMOTE_SCHEMES"
    )