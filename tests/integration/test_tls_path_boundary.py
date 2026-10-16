"""The data root over a SQLAlchemy DSN's query string.

``mesh_silos/backend/app.py`` classifies ``sqlalchemy`` / ``sqlalchemy+<dialect>`` as
``dsn``, and the ``dsn`` branch checked exactly one thing: the URL's
*database* component, through :func:`mesh_silos.backend.app._dsn_database`. For
``sqlalchemy+postgresql://host/db`` that returns ``None`` — the DSN names a
server — so the branch returned it verbatim. The recorded reason, in the
code, was that a warehouse DSN has no local file in it.

That is true of the database component and false of the query string, and
the query string is the part SQLAlchemy does not examine. Every dialect
copies the caller's query parameters straight into the driver's
``connect()``:

* ``sqlalchemy/dialects/postgresql/_psycopg_common.py`` —
  ``opts.update(url.query)``, then ``psycopg2.connect(**opts)``.
* ``sqlalchemy/dialects/mysql/mysqldb.py`` — ``opts.update(url.query)``,
  lifting ``ssl_ca`` / ``ssl_cert`` / ``ssl_key`` / ``ssl_capath`` into the
  driver's ``ssl`` dict.
* ``sqlalchemy/connectors/pyodbc.py`` — ``opts.update(url.query)``, then the
  result is rendered as an ODBC connection string.
* ``sqlalchemy/dialects/oracle/cx_oracle.py`` — ``opts = dict(url.query)``.

So ``sqlalchemy+postgresql://host/db?sslkey=/home/user/client.key`` asks
psycopg2 to open a file outside the data root through the one branch that
was exempt from checking: the same shape as the ``credentials_path`` hole
closed for the cloud connectors, one layer down and in a different module.

**What is and is not proven here.** No DB driver is installed in this
environment, so the *read* end cannot be executed: the boundary decision
is proven, the ``connect()`` call is not. What is proven about the read end
is the mechanism — that SQLAlchemy passes the name to the driver unexamined
— and the fact that the declaration covers every parameter a driver accepts
rather than the three in the original report
(:func:`test_every_declared_parameter_is_reachable_through_the_driver` and
:func:`test_no_path_parameter_the_installed_sources_know_is_missing`).

**Which layer refuses is proven, not inferred.** No driver is installed, so
a pre-fix ``sqlalchemy+postgresql://...?sslkey=...`` is refused *by the
missing driver* — ``create_engine`` raises, ``register_silo`` answers 400
``Connector URI invalid``. A 400 is therefore not evidence of a fix.
:func:`test_the_driver_and_the_boundary_refuse_differently` asserts both
sides of that: with the declaration in place the refusal is the data root
and no connector is built; with the declaration removed the very same URI is
answered by the driver. Only the first is a boundary.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

REPO = Path(__file__).resolve().parents[2]

_BASE = Path(tempfile.mkdtemp(prefix="mesh_silos-tls-boundary-"))
ROOT = _BASE / "root"
OUTSIDE = _BASE / "outside"
#: A second root an operator would declare for a key directory outside the
#: default one. Proves the refusal is a boundary and not "TLS is banned".
OPERATOR_TLS = _BASE / "operator-tls"
for _d in (ROOT, OUTSIDE, OPERATOR_TLS):
    _d.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("MESH_CSRF_DISABLE", "1")
os.environ.setdefault("MESH_LLM_DISABLED", "1")
os.environ.setdefault("MESH_AUTH_RATELIMIT_DISABLE", "1")

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

import mesh_silos.backend.app as app_mod  # noqa: E402
import mesh_silos.connectors.sqlalchemy_connector as sa_mod  # noqa: E402
from mesh_silos.connectors import registry  # noqa: E402

_USER = "tls-boundary-auditor"
_PASSWORD = "tls-boundary-auditor-passphrase"

_MANAGED_ENV = (
    "MESH_CSRF_DISABLE",
    "MESH_LLM_DISABLED",
    "MESH_RATE_LIMIT_DISABLE",
    "MESH_AUTH_RATELIMIT_DISABLE",
    "MESH_DATA_ROOT",
    "MESH_DATA_ROOTS",
)


@pytest.fixture(scope="module", autouse=True)
def _own_the_environment():
    """Own the environment for this module's duration."""
    saved = {k: os.environ.get(k) for k in _MANAGED_ENV}
    os.environ["MESH_DATA_ROOT"] = str(ROOT)
    os.environ["MESH_RATE_LIMIT_DISABLE"] = "1"
    os.environ["MESH_CSRF_DISABLE"] = "1"
    os.environ["MESH_LLM_DISABLED"] = "1"
    os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
    os.environ.pop("MESH_DATA_ROOTS", None)
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture(scope="module")
def client() -> TestClient:
    store = app_mod._user_store
    if _USER not in {u["username"] for u in store.list_users()}:
        store.create_user(_USER, _PASSWORD, "steward")
    with TestClient(app_mod.app) as c:
        r = c.post("/api/auth/token", json={"username": _USER, "password": _PASSWORD})
        assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
        c.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
        yield c


# ---------------------------------------------------------------------------
# Fixtures on disk.
# ---------------------------------------------------------------------------

#: The sentinel the refusal must not echo. Proof that a 400 did not arrive
#: with the contents of the file it refused attached.
SENTINEL = "tls-boundary-sentinel"
# A 27-byte header with no key material: the fixture the boundary must refuse.
# allowlist-secret: fixture, not a credential.
_KEY_HEADER = "-----BEGIN PRIVATE KEY-----"  # allowlist-secret: boundary fixture
(OUTSIDE / "leak.key").write_text(
    f"{_KEY_HEADER}\n{SENTINEL}\n", encoding="utf-8"
)
(ROOT / "client.key").write_text(f"{_KEY_HEADER}\n", encoding="utf-8")
(OPERATOR_TLS / "client.key").write_text(f"{_KEY_HEADER}\n", encoding="utf-8")


def _w(path: Path) -> str:
    return str(path).replace("\\", "/")


def _query_value(remainder: str, param: str) -> str:
    return parse_qs(urlsplit(remainder).query or "").get(param, [""])[0]


# ---------------------------------------------------------------------------
# Layer attribution.
# ---------------------------------------------------------------------------


@pytest.fixture
def opened(monkeypatch):
    """Record every ``open_silo`` call ``POST /api/silos`` makes.

    A URI refused *before* the connector is built leaves this list empty.
    That is what distinguishes a boundary refusal from a missing-driver
    refusal, and it is the only reason a test here can claim to have
    exercised the boundary rather than the absence of psycopg2.
    """
    calls: list[str] = []

    def _spy(uri: str, name: str | None = None):
        calls.append(uri)
        raise AssertionError(
            f"the connector must not be built for a URI the boundary refuses: {uri!r}"
        )

    monkeypatch.setattr(app_mod, "open_silo", _spy)
    return calls


def _assert_refused_by_the_boundary(r, uri: str, opened: list[str]) -> None:
    assert r.status_code == 400, f"{uri!r} -> {r.status_code} {r.text[:300]}"
    body = r.json()
    assert body["code"] == "MESH_E001", body
    assert "data root" in body["message"].lower(), f"not a boundary refusal: {body}"
    assert "Connector URI invalid" not in body["message"], (
        f"this refusal came from the driver, not from the boundary: {body}"
    )
    assert SENTINEL not in r.text, "the refusal leaked the file it refused"
    assert opened == [], f"a connector was built for a refused URI: {opened}"


# ---------------------------------------------------------------------------
# The exploit: a DSN whose TLS parameter names a file outside the root.
# ---------------------------------------------------------------------------

#: Every parameter the connector declares, with the dialect that declares
#: it. Built from the declaration itself so a new entry is a new case here
#: automatically rather than a parameter this file forgot.
DECLARED: dict[str, tuple[str, ...]] = {
    "sqlalchemy+postgresql": sa_mod.LOCAL_FILE_PARAMS["postgresql"],
    "sqlalchemy+mysql": sa_mod.LOCAL_FILE_PARAMS["mysql"],
    "sqlalchemy+mssql": sa_mod.LOCAL_FILE_PARAMS["mssql"],
    "sqlalchemy+oracle": sa_mod.LOCAL_FILE_PARAMS["oracle"],
}

VECTORS: list[tuple[str, str, str]] = [
    (scheme, param, f"{scheme}://svc@warehouse.invalid/app?{param}=")
    for scheme, params in sorted(DECLARED.items())
    for param in params
]


@pytest.mark.parametrize("scheme,param,template", VECTORS,
                         ids=[f"{s}:{p}" for s, p, _ in VECTORS])
def test_a_tls_parameter_outside_the_root_is_refused(
    client, opened, scheme, param, template
):
    """Every declared parameter, refused through the real endpoint."""
    uri = template + _w(OUTSIDE / "leak.key")
    r = client.post("/api/silos", json={"uri": uri, "name": f"exploit-{param}"})
    _assert_refused_by_the_boundary(r, uri, opened)


def test_the_original_three_are_not_the_whole_set():
    """Why this file enumerates rather than copying the report.

    The report named ``sslrootcert``, ``sslcert`` and ``sslkey``. The
    declaration holds more than those, and the union — which is what a
    dialect nobody has written down is governed by — holds more still. A
    fix written against three names would leave the rest reading files
    outside the root while looking complete.

    ``mssql`` is deliberately *not* asserted to hold more than three: its
    entry is the least complete of the four, because the surface there is
    the ODBC attribute list rather than a set SQLAlchemy names, and that
    limit is stated in the connector's comment rather than papered over.
    """
    reported = {"sslrootcert", "sslcert", "sslkey"}
    assert reported <= set(sa_mod.LOCAL_FILE_PARAMS["postgresql"])
    assert len(sa_mod.TLS_LOCAL_FILE_PARAMS) > len(reported)
    for dialect in ("mysql", "mssql", "oracle"):
        assert sa_mod.LOCAL_FILE_PARAMS[dialect], dialect
    # A name from each of the other three dialects that the report did not
    # mention, so the growth is real and not one dialect padded.
    assert {"ssl_ca", "unix_socket"} <= set(sa_mod.LOCAL_FILE_PARAMS["mysql"])
    assert {"wallet_location", "config_dir"} <= set(sa_mod.LOCAL_FILE_PARAMS["oracle"])
    assert {"Certificate", "AttachDbFileName"} <= set(sa_mod.LOCAL_FILE_PARAMS["mssql"])


@pytest.mark.parametrize(
    "uri",
    [
        "sqlalchemy+postgresql://svc@w.invalid/app?sslkey=../outside/leak.key",
        "sqlalchemy+postgresql://svc@w.invalid/app"
        "?sslkey=%2e%2e%2foutside%2fleak.key",
        "sqlalchemy+postgresql://svc@w.invalid/app"
        "?sslkey=%252e%252e%252foutside%252fleak.key",
        "sqlalchemy+postgresql://svc@w.invalid/app"
        "?sslkey=file:" + _w(OUTSIDE / "leak.key"),
        # A legitimate parameter alongside the malicious one, and a repeated
        # value: both must not smuggle a second, unchecked occurrence.
        "sqlalchemy+postgresql://svc@w.invalid/app"
        "?sslmode=verify-full&sslrootcert=../outside/leak.key",
        "sqlalchemy+postgresql://svc@w.invalid/app?sslkey=../outside/leak.key"
        "&sslkey=client.key",
        # The ODBC spelling: the parameter name is capitalised and the driver
        # is chosen in the same query string.
        "sqlalchemy+mssql://svc@w.invalid/app?driver=ODBC+Driver+18"
        "&Certificate=../outside/leak.key",
        # Lower-case spelling of a capitalised ODBC attribute.
        "sqlalchemy+mssql://svc@w.invalid/app?certificate=../outside/leak.key",
    ],
)
def test_other_spellings_of_the_same_escape_are_refused(client, opened, uri):
    """``..``, percent-encoding (twice), a ``file:`` wrapper, a repeated
    value, a case-folded ODBC attribute and a driver named alongside."""
    r = client.post("/api/silos", json={"uri": uri, "name": "exploit-spelling"})
    _assert_refused_by_the_boundary(r, uri, opened)


def test_the_driver_and_the_boundary_refuse_differently(client, monkeypatch):
    """Which layer refuses, proven on both sides of the fix.

    No driver is installed, so a remote DSN is refused by the *driver*
    whatever the boundary says — ``create_engine`` cannot load
    ``psycopg2``. A 400 alone therefore proves nothing. This asserts the
    two refusals are distinguishable, and that the declaration is the
    difference between them.
    """
    uri = "sqlalchemy+postgresql://svc@w.invalid/app?sslkey=" + _w(
        OUTSIDE / "leak.key"
    )

    # Without the declaration this is what the endpoint did: the driver.
    monkeypatch.delattr(sa_mod, "LOCAL_FILE_PARAMS")
    monkeypatch.delattr(sa_mod, "TLS_LOCAL_FILE_PARAMS")
    r = client.post("/api/silos", json={"uri": uri, "name": "driver-layer"})
    assert r.status_code == 400, r.text[:300]
    driver_body = r.json()
    assert "Connector URI invalid" in driver_body["message"], (
        f"expected the missing driver to be what stops this: {driver_body}"
    )
    assert "data root" not in driver_body["message"].lower(), driver_body
    # And the validator, told the same thing, waved it through.
    assert app_mod._validate_uri(uri, root=ROOT)[0] == "sqlalchemy+postgresql"

    # With the declaration restored it is the boundary, before any connector
    # is built.
    monkeypatch.undo()
    r = client.post("/api/silos", json={"uri": uri, "name": "boundary-layer"})
    _assert_refused_by_the_boundary(r, uri, [])


def test_the_missing_driver_is_not_what_refused_them():
    """Why the layer attribution above is necessary, as a fact.

    If a driver were installed, a driver-level refusal could satisfy a
    status-code assertion. Skipping rather than pretending: the read end
    stays BLOCKED until someone runs this against a real driver.
    """
    for module in ("psycopg2", "psycopg", "pymysql", "MySQLdb", "pyodbc",
                   "oracledb", "cx_Oracle"):
        try:
            __import__(module)
        except ImportError:
            continue
        pytest.skip(f"{module} is installed: the read end is no longer BLOCKED here")


# ---------------------------------------------------------------------------
# Fail closed on a dialect nobody wrote down.
# ---------------------------------------------------------------------------


def test_a_dialect_the_declaration_does_not_list_is_governed(client, opened):
    """The bare ``sqlalchemy:`` scheme picks the dialect; the caller does.

    ``sqlalchemy:redshift://...`` is a registered, legitimate URI — the
    connector registers ``sqlalchemy`` and hands the remainder to
    ``create_engine`` — and redshift is not in the table. "Not in the table"
    is not evidence that no local file is read, so the union governs it.
    """
    uri = (
        "sqlalchemy:redshift+psycopg2://svc@cluster.invalid/dev"
        "?sslkey=../outside/leak.key"
    )
    r = client.post("/api/silos", json={"uri": uri, "name": "unlisted-dialect"})
    _assert_refused_by_the_boundary(r, uri, opened)


def test_an_unlisted_dialect_gets_the_union_not_an_empty_tuple():
    """The fail-closed rule, asserted at the layer that implements it."""
    assert app_mod._dsn_local_file_params(
        "sqlalchemy", "redshift+psycopg2://svc@cluster.invalid/dev"
    ) == sa_mod.TLS_LOCAL_FILE_PARAMS
    assert app_mod._dsn_local_file_params(
        "sqlalchemy", "postgresql://svc@db.invalid/app"
    ) == sa_mod.LOCAL_FILE_PARAMS["postgresql"]


# ---------------------------------------------------------------------------
# The control: a legitimate warehouse DSN must still connect.
# ---------------------------------------------------------------------------

LEGITIMATE = {
    "no-tls-at-all": "sqlalchemy+postgresql://svc:pw@warehouse.invalid/app",
    "sslmode-only": "sqlalchemy+postgresql://svc@warehouse.invalid/app"
    "?sslmode=verify-full&application_name=silos",
    "in-root-tls": "sqlalchemy+postgresql://svc@warehouse.invalid/app"
    "?sslrootcert=" + _w(ROOT / "client.key"),
    "in-root-client-key": "sqlalchemy+postgresql://svc@warehouse.invalid/app"
    "?sslmode=verify-full&sslkey=" + _w(ROOT / "client.key"),
    "relative-in-root": "sqlalchemy+postgresql://svc@warehouse.invalid/app"
    "?sslcert=client.key",
}


@pytest.mark.parametrize("label", sorted(LEGITIMATE))
def test_a_legitimate_dsn_reaches_the_connector(client, label):
    """A fix that breaks every warehouse connection is not a fix.

    The request still fails here — no driver, no server — but it must fail
    *in the connector*, which is the observable proof that the boundary
    let it through, and the URI must reach the connector with its TLS
    material pointing at the file that was checked.
    """
    uri = LEGITIMATE[label]
    calls: list[str] = []
    real_open = app_mod.open_silo

    def _record(u: str, name: str | None = None):
        calls.append(u)
        return real_open(u, name=name)

    client.app_module_open_silo_backup = getattr(  # keep the app untouched
        client, "app_module_open_silo_backup", None
    )
    app_mod.open_silo = _record
    try:
        r = client.post("/api/silos", json={"uri": uri, "name": f"legit-{label}"})
    finally:
        app_mod.open_silo = real_open

    assert r.status_code < 500, r.text[:300]
    if r.status_code == 400:
        body = r.json()
        assert "data root" not in body.get("message", "").lower(), (
            f"a legitimate DSN was refused by the boundary: {body}"
        )
        assert "Connector URI invalid" in body.get("message", ""), (
            f"the DSN did not reach the connector: {body}"
        )
    else:
        assert r.json()["uri"] == uri, "the boundary rewrote a legitimate DSN"
    assert calls, "the connector was never asked to open the DSN"
    assert calls[0].startswith("sqlalchemy+postgresql:"), calls[0]
    for param in sa_mod.LOCAL_FILE_PARAMS["postgresql"]:
        value = _query_value(calls[0].split(":", 1)[1], param)
        if value:
            assert Path(value).is_absolute(), (
                f"{param}={value!r} reached the driver unresolved"
            )
            assert Path(value).resolve() == (
                ROOT / Path(value).name
            ).resolve(), f"{param} does not name the file that was checked"


def test_a_relative_tls_parameter_is_rewritten_to_the_one_that_was_checked():
    """Checked as one file, opened as another is the same divergence.

    A relative ``sslcert`` resolves against the process working directory
    in the driver, not against the data root here, so the value the
    boundary cleared is the value the connector is handed.
    """
    _scheme, remainder = app_mod._validate_uri(
        "sqlalchemy+postgresql://svc@w.invalid/app?sslcert=client.key", root=ROOT
    )
    value = Path(_query_value(remainder, "sslcert"))
    assert value.is_absolute(), f"relative TLS parameter passed through: {value!r}"
    assert value.resolve() == (ROOT / "client.key").resolve()


def test_an_operator_declared_root_still_connects(monkeypatch):
    """The operator-facing answer, asserted rather than asserted-in-prose.

    ``MESH_DATA_ROOTS`` is the mechanism this product already has for
    "this directory is legitimately mine" — it is how a silo on a network
    share or mounted volume is placed. An operator who keeps a client key
    outside the default root declares that directory there, and the same
    DSN that was refused becomes a working one. No new exemption, no
    second configuration concept, and it stays operator-controlled: it is
    the server's environment, not a URI a caller can widen.
    """
    uri = "sqlalchemy+postgresql://svc@w.invalid/app?sslkey=" + _w(
        OPERATOR_TLS / "client.key"
    )
    with pytest.raises(app_mod.MeshSilosError):
        app_mod._validate_uri(uri, root=ROOT)

    monkeypatch.setenv("MESH_DATA_ROOTS", str(OPERATOR_TLS))
    monkeypatch.delenv("MESH_DATA_ROOT", raising=False)
    _scheme, remainder = app_mod._validate_uri(uri)
    value = Path(_query_value(remainder, "sslkey"))
    assert value.resolve() == (OPERATOR_TLS / "client.key").resolve(), remainder


def test_a_remote_dsn_with_no_local_file_is_byte_identical():
    """Nothing to govern, nothing to change."""
    uri = LEGITIMATE["no-tls-at-all"]
    assert app_mod._validate_uri(uri, root=ROOT) == (
        "sqlalchemy+postgresql",
        uri[len("sqlalchemy+postgresql:"):],
    )


# ---------------------------------------------------------------------------
# Drift: the declaration must keep matching what reaches the driver.
# ---------------------------------------------------------------------------


def test_every_declared_parameter_is_reachable_through_the_driver():
    """The declaration describes parameters the driver really receives.

    The cloud convention — a test that fails if the module reads a
    parameter it does not declare — has no literal analogue here, because
    this module does not read these parameters: it forwards the URL. The
    equivalent obligation is that every declared name reaches the driver
    unexamined, which is what makes declaring it necessary. That is
    asserted against the *installed* SQLAlchemy: its dialect sources copy
    ``url.query`` into ``connect()`` without validating it, so any name
    arrives.
    """
    import sqlalchemy

    root = Path(sqlalchemy.__file__).parent
    sources = list(root.glob("dialects/**/*.py")) + [
        root / "connectors" / "pyodbc.py"
    ]
    unexamined = []
    for path in sources:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "opts.update(url.query)" in text or "opts = dict(url.query)" in text:
            unexamined.append(path.name)
    assert unexamined, (
        "no installed dialect forwards url.query verbatim any more: the "
        "forwarding this declaration depends on has changed"
    )
    assert "pyodbc.py" in unexamined, (
        "pyodbc no longer forwards url.query into the connection string: "
        "the mssql entry names attributes SQLAlchemy no longer passes on"
    )


#: Path-shaped connect-argument names in the *installed* SQLAlchemy sources.
#: A convention, not a proof of data flow — stated as such, the same way
#: the cloud test states its ``*_path`` / ``*_file`` convention.
_PATHISH = re.compile(
    r"[\"']([A-Za-z_][A-Za-z0-9_]*"
    r"(?:path|_file|_dir|_key|_cert|_ca|_crl|_socket|_capath|passfile"
    r"|Certificate))[\"']"
)


def _pathish_names_in_installed_dialects() -> set[str]:
    import sqlalchemy

    root = Path(sqlalchemy.__file__).parent
    found: set[str] = set()
    for path in list(root.glob("dialects/**/*.py")) + [
        root / "connectors" / "pyodbc.py"
    ]:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            found.update(_PATHISH.findall(line))
    return found


def test_no_path_parameter_the_installed_sources_know_is_missing():
    """Coverage drift, against the sources rather than against memory.

    A parameter added to a dialect upstream and not added here is a file
    the data root stops governing. This is a convention-based scan, so it
    also flags names that are not connect arguments; the allow-list below
    is the list of those, each with the reason it is not one.
    """
    declared = {n.lower() for n in sa_mod.TLS_LOCAL_FILE_PARAMS}
    #: Installed-source names the scan flags that are not connect arguments
    #: of the kind this governs: a sqlite constraint name, a MySQL option
    #: name, and an ODBC boolean that happens to end in "Certificate".
    not_connect_args = {
        "bfile", "jsonpath", "confkey", "conkey", "indkey", "infile",
        "outfile", "some_key", "is_descending_key", "is_primary_key",
        "primary_key", "avg_data_blocks_per_key", "avg_leaf_blocks_per_key",
        "get_master_public_key", "ignore_search_path", "postgresql_ignore_search_path",
        "on_conflict_primary_key", "local_infile", "allow_local_infile",
        "master_ssl_verify_server_cert", "ssl_verify_cert", "ssl_cipher",
        "ssl_check_hostname", "lib_dir", "ssl", "ssl_verify_identity",
        "trustservercertificate",
    }
    undeclared = {
        n for n in _pathish_names_in_installed_dialects()
        if n.lower() not in declared and n.lower() not in not_connect_args
    }
    assert not undeclared, (
        f"the installed SQLAlchemy sources name {sorted(undeclared)} as "
        "path-bearing connect arguments and LOCAL_FILE_PARAMS does not: "
        "the data root will not govern those files"
    )


def test_the_declaration_matches_the_module_it_lives_in():
    """The declaration is next to the code that hands the URL over.

    ``LOCAL_FILE_PARAMS`` documents what the driver behind this module's
    DSNs reads, so it is meaningless anywhere else, and it is read from the
    module rather than duplicated in the backend: this asserts the backend
    resolves it through the same attribute name the cloud fix established.
    """
    assert set(sa_mod.LOCAL_FILE_PARAMS) >= {
        "postgresql", "mysql", "mssql", "oracle", "sqlite",
    }
    # Dialect-keyed, because the registered ``sqlalchemy:`` scheme takes the
    # dialect from the DSN remainder.
    assert app_mod._dsn_local_file_params(
        "sqlalchemy+mysql", "mysql+pymysql://svc@db.invalid/app"
    ) == sa_mod.LOCAL_FILE_PARAMS["mysql"]
    assert sa_mod.LOCAL_FILE_PARAMS["sqlite"] == ()
    assert app_mod._dsn_local_file_params(
        "sqlalchemy", "sqlite:///payroll.sqlite"
    ) == ()


def test_every_scheme_this_module_registers_uses_one_declaration():
    """The registered ``sqlalchemy`` schemes are all governed, and none
    of them can reach a dialect the table does not cover."""
    registered = {
        s for s in registry.registered_schemes()
        if getattr(registry._REGISTRY.get(s), "__module__", "") == sa_mod.__name__
    }
    assert {"sqlalchemy", "sqlalchemy+postgresql", "sqlalchemy+mysql",
            "sqlalchemy+mssql", "sqlalchemy+oracle"} <= registered
    for scheme in sorted(registered):
        assert app_mod._scheme_kind(scheme) == "dsn", scheme
        # An unlisted dialect falls back to the union, never to ().
        assert app_mod._dsn_local_file_params(scheme, "madeup://host/db") == (
            sa_mod.TLS_LOCAL_FILE_PARAMS
        )


def test_the_mysql_dialect_lifts_these_keys_itself():
    """The one entry the installed sources prove end to end.

    ``dialects/mysql/mysqldb.py`` reads ``ssl_ca``, ``ssl_key``,
    ``ssl_cert`` and ``ssl_capath`` out of the query and moves them into
    the driver's ``ssl`` dict by name. That is a read of a named parameter
    in the installed source, which is what the cloud test asserts for
    ``cloud.py`` — so the mysql entry is the one declaration claim backed
    by a read rather than by documentation.
    """
    import sqlalchemy

    source = (
        Path(sqlalchemy.__file__).parent / "dialects" / "mysql" / "mysqldb.py"
    ).read_text(encoding="utf-8")
    for param in ("ssl_ca", "ssl_key", "ssl_cert", "ssl_capath"):
        assert param in sa_mod.LOCAL_FILE_PARAMS["mysql"], param
        assert f'("{param}", str)' in source, (
            f"SQLAlchemy no longer lifts {param!r} into the ssl dict: the "
            "mysql declaration no longer describes the code"
        )
    source = (
        Path(sqlalchemy.__file__).parent / "dialects" / "postgresql"
        / "_psycopg_common.py"
    ).read_text(encoding="utf-8")
    assert "opts.update(url.query)" in source
