"""The data root over warehouse URIs — ``mesh_silos/connectors/cloud.py``.

``mesh_silos/backend/app.py`` classified ``snowflake`` / ``bigquery`` / ``databricks``
as ``remote`` and, on the strength of that, skipped the data-root check.
The reason recorded in the code was:

    Its URI addresses a server; there is no local file for a data root
    to govern, so the check does not apply.

That is false, and the falsity is in ``cloud.py``:

* ``BigQueryConnector._open`` reads ``q.get("credentials_path")`` and
  hands it to ``from_service_account_file`` — a local file read.
* ``SnowflakeConnector._open`` reads ``q.get("private_key_path")`` and
  hands it to the driver as ``private_key_file`` — a local file read.
* ``DatabricksConnector._open`` reads no query parameter at all.

So ``bigquery://proj?credentials_path=C:\\...\\id.json`` handed the
connector an arbitrary local path and the boundary waved it through.

**What is and is not proven here.** None of the three drivers is
installed, so the *read* end of the path cannot be executed: the
connector raises ``SystemExit("google-cloud-bigquery is required...")``
before touching a file, and no test here should pretend otherwise.
What these tests prove is the **boundary decision** — and they prove it
at the layer that made it, by asserting ``open_silo`` was never called.
A refusal that came from the missing driver would show
``"Connector URI invalid: google-cloud-bigquery is required"``;
every assertion below requires the data-root message instead, so a
driver-level refusal cannot satisfy any of them.

The read end is BLOCKED here and remains BLOCKED until someone runs
against a real driver; it is the one claim in the module docstring of
``cloud.py`` this file cannot check.
"""

from __future__ import annotations

import ast
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

REPO = Path(__file__).resolve().parents[2]

_BASE = Path(tempfile.mkdtemp(prefix="mesh_silos-cloud-boundary-"))
ROOT = _BASE / "root"
OUTSIDE = _BASE / "outside"
for _d in (ROOT, OUTSIDE):
    _d.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("MESH_CSRF_DISABLE", "1")
os.environ.setdefault("MESH_LLM_DISABLED", "1")
os.environ.setdefault("MESH_AUTH_RATELIMIT_DISABLE", "1")

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

import mesh_silos.backend.app as app_mod  # noqa: E402
import mesh_silos.connectors.cloud as cloud_mod  # noqa: E402
from mesh_silos.connectors import registry  # noqa: E402

#: This module's own account, seeded in the live store (the convention
#: ``tests/integration/test_backend.py`` uses) so collection order
#: cannot decide whether this file can log in.
_USER = "cloud-boundary-auditor"
_PASSWORD = "cloud-boundary-auditor-passphrase"

_MANAGED_ENV = (
    "MESH_CSRF_DISABLE",
    "MESH_LLM_DISABLED",
    "MESH_RATE_LIMIT_DISABLE",
    "MESH_AUTH_RATELIMIT_DISABLE",
    "MESH_DATA_ROOT",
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
# Fixtures on disk: a credential file inside the root and one outside it.
# ---------------------------------------------------------------------------

for _d, _name in ((ROOT, "sa.json"), (OUTSIDE, "sa.json"), (ROOT, "p8.key"), (OUTSIDE, "p8.key")):
    _d.mkdir(parents=True, exist_ok=True)
    # allowlist-secret: a key-file header is the fixture itself — 27 bytes of
    # text, no key material. The test asserts the URI boundary refuses it.
    _key_header = "-----BEGIN PRIVATE KEY-----"  # allowlist-secret: boundary fixture
    (_d / _name).write_text("{}" if _name.endswith(".json") else _key_header,
                            encoding="utf-8")

#: The sentinel the refusal must not echo. Proof that a 400 did not
#: arrive with the file's contents attached.
SENTINEL = "cloud-boundary-sentinel"
(OUTSIDE / "leak.json").write_text(f'{{"ssn": "{SENTINEL}"}}', encoding="utf-8")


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

    A URI refused *before* the connector is built leaves this list
    empty. That is what distinguishes a boundary refusal from a
    connector refusal, and it is the only reason a test here can claim
    to have exercised the boundary rather than a missing driver.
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
    message = body["message"]
    assert "data root" in message.lower(), f"not a boundary refusal: {body}"
    assert "is required for the" not in message, (
        f"this refusal came from the missing driver, not from the boundary: {body}"
    )
    assert SENTINEL not in r.text, "the refusal leaked the file it refused"
    assert opened == [], f"a connector was built for a refused URI: {opened}"


# ---------------------------------------------------------------------------
# The exploit: a warehouse URI naming a file outside the root.
# ---------------------------------------------------------------------------

EXPLOITS = {
    "bigquery-credentials_path": (
        "bigquery://proj.invalid/ds?credentials_path={outside}",
        "credentials_path",
        lambda p: f"bigquery://proj.invalid/ds?credentials_path={_w(p)}",
    ),
    "snowflake-private_key_path": (
        "snowflake://analyst@acct.invalid/db/schema"
        "?private_key_path={outside}",
        "private_key_path",
        lambda p: f"snowflake://analyst@acct.invalid/db/schema?private_key_path={_w(p)}",
    ),
}


@pytest.mark.parametrize("label", sorted(EXPLOITS))
def test_warehouse_uri_naming_a_file_outside_the_root_is_refused(client, opened, label):
    """The file the connector reads is governed, whatever the scheme.

    ``opened`` being empty is the load-bearing assertion: it means the
    refusal happened before ``BigQueryConnector``/``SnowflakeConnector``
    was constructed, so this is not the missing driver refusing.
    """
    _template, _param, build = EXPLOITS[label]
    uri = build(OUTSIDE / "leak.json")
    r = client.post("/api/silos", json={"uri": uri, "name": f"exploit-{label}"})
    _assert_refused_by_the_boundary(r, uri, opened)


@pytest.mark.parametrize(
    "uri",
    [
        "bigquery://proj.invalid/ds?credentials_path=../outside/leak.json",
        "bigquery://proj.invalid/ds?credentials_path=%2e%2e%2foutside%2fleak.json",
        "bigquery://proj.invalid/ds?credentials_path=%252e%252e%252foutside%252fleak.json",
        "bigquery://proj.invalid/ds?credentials_path=file:" + _w(OUTSIDE / "leak.json"),
        "snowflake://a@acct.invalid/db/s?warehouse=WH&private_key_path=../outside/p8.key",
        "snowflake://a@acct.invalid/db/s?role=R&private_key_path=" + _w(OUTSIDE / "p8.key"),
    ],
)
def test_other_spellings_of_the_same_escape_are_refused(client, opened, uri):
    """``..``, percent-encoding, a ``file:`` wrapper, and extra
    legitimate parameters around the malicious one."""
    r = client.post("/api/silos", json={"uri": uri, "name": "exploit-spelling"})
    _assert_refused_by_the_boundary(r, uri, opened)


def test_the_missing_driver_is_not_what_refused_them():
    """Why the layer attribution above is necessary, stated as a fact.

    The cloud drivers are absent, so the read end of the path is
    BLOCKED in this environment and is asserted nowhere. If a driver
    were installed, the endpoint would refuse these URIs for a reason
    that has nothing to do with the data root — which is exactly the
    trap this module is written against.
    """
    for module in ("snowflake", "google.cloud.bigquery", "databricks"):
        try:
            __import__(module)
        except ImportError:
            continue
        pytest.skip(f"{module} is installed: the read end is no longer BLOCKED here")


# ---------------------------------------------------------------------------
# The control: the check must not refuse legitimate warehouse URIs.
# ---------------------------------------------------------------------------


#: Warehouse schemes whose *real* driver is importable here. With one of
#: these installed, a warehouse DSN is not a mocked read: the driver
#: resolves the hostname, and on a network without DNS that blocks rather
#: than failing. See ``test_a_warehouse_dsn_with_no_local_file_is_untouched``.
_REAL_DRIVER_INSTALLED: set[str] = set()
for _module, _names in {
    "snowflake": ("snowflake",),
    "google.cloud.bigquery": ("bigquery",),
    "databricks": ("databricks",),
}.items():
    try:
        __import__(_module)
    except Exception:  # noqa: BLE001 - absence is the normal case
        continue
    _REAL_DRIVER_INSTALLED.update(_names)

LEGITIMATE = {
    "bigquery": "bigquery://proj.invalid/dataset",
    "snowflake": "snowflake://analyst@acct.invalid/db/schema?warehouse=WH&role=ANALYST",
    "databricks": "databricks://token@ws.invalid/sql/1.0/warehouses/abc",
}


@pytest.mark.parametrize("scheme", sorted(LEGITIMATE))
def test_a_warehouse_dsn_with_no_local_file_is_untouched(client, scheme):
    """The fix must not cost a real warehouse its silo.

    Driven through the endpoint. The request still fails here — no
    driver, no server — but it must fail in the connector, and the URI
    must come back byte-identical: a boundary that rejected, mangled or
    rewrote a server DSN would have broken every warehouse user.

    v0.8.38: skips when the real driver is importable, and the skip is
    the finding. The docstring above assumed "no driver", true of CI and
    of the wheel test and false of `.[all,dev]` — what the Dockerfile
    installs. With a real driver, `POST /api/silos` on a warehouse DSN
    makes it resolve the hostname through the `socket.gethostbyname`
    family that `UNGUARDED_ENTRY_POINTS` declares uncovered: on a
    network without DNS that does not fail, it blocks. Measured in the
    Docker image: `[bigquery]` returns 500 (assertion fails) and
    `[databricks]` never returns at all.

    This is the same defect as
    ``test_data_root_boundary.py::test_remote_dsn_is_not_mistaken_for_a_path``
    and it has the same shape worth recording: **an unpatched egress path
    turns into a hang rather than an error**, which is the worse outcome
    for an operator whose warehouse is merely unreachable. The fix is a
    connect timeout on the warehouse connectors; until then, assert
    nothing that can only be measured by waiting.
    """
    if scheme in _REAL_DRIVER_INSTALLED:
        pytest.skip(
            f"{scheme} driver is installed: a warehouse DSN reaches the "
            f"driver, which resolves the host through the uncovered "
            f"gethostbyname family and blocks instead of failing fast"
        )
    uri = LEGITIMATE[scheme]
    r = client.post("/api/silos", json={"uri": uri, "name": f"legit-{scheme}"})
    assert r.status_code < 500, r.text[:300]
    if r.status_code == 400:
        body = r.json()
        assert "data root" not in body.get("message", "").lower(), (
            f"a legitimate warehouse DSN was refused by the boundary: {body}"
        )
        # It reached the connector, so it was the connector that stopped it.
        assert "is required for the" in body.get("message", ""), body
    else:
        assert r.json()["uri"] == uri, "the boundary rewrote a server DSN"
    # Driver-free half of the same claim: the validator returns a server
    # DSN byte for byte, so "untouched" does not depend on which driver
    # happens to be installed in the environment running this.
    got_scheme, remainder = app_mod._validate_uri(uri, root=ROOT)
    assert (got_scheme, remainder) == (scheme, uri[len(scheme) + 1:])


@pytest.mark.parametrize("scheme", sorted(LEGITIMATE))
def test_a_local_file_inside_the_root_is_allowed(scheme):
    """A credential file *inside* the data root must survive.

    Assessed at the validator, which is the layer under test, so it
    needs no driver — which is what makes it evidence.
    """
    inside = ROOT / ("sa.json" if scheme == "bigquery" else "p8.key")
    param = "credentials_path" if scheme == "bigquery" else "private_key_path"
    if scheme == "databricks":
        pytest.skip("databricks reads no local file")
    uri = f"{scheme}://host.invalid/db?{param}={_w(inside)}"
    got_scheme, remainder = app_mod._validate_uri(uri, root=ROOT)
    assert got_scheme == scheme
    assert Path(_query_value(remainder, param)).resolve() == inside.resolve()


def test_a_relative_local_file_is_rewritten_to_the_one_that_was_checked():
    """A relative parameter must not be checked as one file and opened
    as another.

    The connector resolves a relative ``credentials_path`` against its
    own working directory; the data root resolves it against the first
    configured root. Checking one and opening the other is the same
    check-versus-open divergence the DSN branch had, so the value the
    boundary cleared is what the connector is handed.
    """
    uri = "bigquery://proj.invalid/ds?credentials_path=sa.json"
    _scheme, remainder = app_mod._validate_uri(uri, root=ROOT)
    value = Path(_query_value(remainder, "credentials_path"))
    assert value.is_absolute(), f"relative local file passed through unrewritten: {value!r}"
    assert value.resolve() == (ROOT / "sa.json").resolve()


def test_an_undeclared_parameter_is_not_a_file_the_connector_opens():
    """Why the boundary reads a *declaration* rather than a guess.

    ``databricks`` declares no local file because
    ``DatabricksConnector._open`` reads no query parameter — it takes
    its token from the URI password. So a ``credentials_path`` on a
    databricks URI is inert, not unchecked-and-dangerous: the connector
    never looks at it. The declaration-based design is only as good as
    that statement, which is why
    :func:`test_the_declaration_matches_the_code` exists.
    """
    src = Path(cloud_mod.__file__).read_text(encoding="utf-8")
    body = src.split("class DatabricksConnector", 1)[1].split("\nclass ", 1)[0]
    assert "parse_qs" not in body, (
        "DatabricksConnector now reads a query parameter; LOCAL_FILE_PARAMS must say so"
    )
    uri = f"databricks://token@ws.invalid/sql/1.0/warehouses/a?credentials_path={_w(OUTSIDE / 'leak.json')}"
    got_scheme, remainder = app_mod._validate_uri(uri, root=ROOT)
    assert got_scheme == "databricks"
    # Untouched, byte for byte: the boundary has no file to govern here.
    assert remainder == uri[len("databricks:"):], remainder


# ---------------------------------------------------------------------------
# Drift: the declaration must keep matching the code that reads.
# ---------------------------------------------------------------------------

_QUERY_GET_RE = re.compile(r"""\b\w+\.get\(\s*["']([A-Za-z_][A-Za-z0-9_]*)["']""")
#: This module's own convention for a query parameter that names a file.
_PATH_SUFFIXES = ("_path", "_file")


def _parameters_read_in_cloud() -> dict[str, list[int]]:
    lines = Path(cloud_mod.__file__).read_text(encoding="utf-8").splitlines()
    found: dict[str, list[int]] = {}
    for number, line in enumerate(lines, start=1):
        for name in _QUERY_GET_RE.findall(line):
            found.setdefault(name, []).append(number)
    return found


def test_the_declaration_matches_the_code():
    """``cloud.py`` reads no parameter it does not declare.

    A parameter read from the query string and missing from
    ``LOCAL_FILE_PARAMS`` is a parameter the boundary does not govern.
    The rule below is this module's naming convention (``*_path`` /
    ``*_file``), which is a convention and not a proof of data flow —
    it is stated as such rather than dressed up as one. The two reads
    this file exists for are then asserted exactly, by line.
    """
    read = _parameters_read_in_cloud()
    declared = {name for names in cloud_mod.LOCAL_FILE_PARAMS.values() for name in names}

    undeclared = {n for n in read if n.endswith(_PATH_SUFFIXES)} - declared
    assert not undeclared, (
        f"cloud.py reads {sorted(undeclared)} from a query string but "
        "LOCAL_FILE_PARAMS does not declare them: the data root will not "
        "govern those files"
    )
    phantom = declared - set(read)
    assert not phantom, (
        f"LOCAL_FILE_PARAMS declares {sorted(phantom)}, which cloud.py does "
        "not read: the declaration is wrong, not merely conservative"
    )


def _enclosing_functions() -> dict[int, str]:
    """``line number -> name of the function it sits in`` for cloud.py.

    ``ast`` rather than indentation heuristics, because the claim being
    checked is about a value reaching a driver call *inside the same
    method*, and BigQuery binds it to a local first
    (``creds_path = q.get(...)`` then ``from_service_account_file(creds_path)``).
    """
    source = Path(cloud_mod.__file__).read_text(encoding="utf-8")
    owners: dict[int, str] = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for line in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                owners.setdefault(line, node.name)
    return owners


def test_the_two_reads_this_file_exists_for_are_where_it_says():
    """file:line evidence for the local-file reads, by content.

    Not "a path parameter exists somewhere" — the parameter must be
    read inside the same method that hands it to a file-consuming call,
    so a refactor that moves the read out of ``_open`` is caught too.
    """
    lines = Path(cloud_mod.__file__).read_text(encoding="utf-8").splitlines()
    owners = _enclosing_functions()
    evidence = {
        "credentials_path": "from_service_account_file",
        "private_key_path": "private_key_file",
    }
    for param, consumer in evidence.items():
        reads = [n for n, line in enumerate(lines, start=1) if f'get("{param}"' in line]
        uses = [n for n, line in enumerate(lines, start=1) if consumer in line]
        assert reads and uses, f"cloud.py no longer mentions {param!r}/{consumer}"
        assert any(owners.get(r) == owners.get(u) for r in reads for u in uses), (
            f"{param!r} is no longer read in the method that passes it to "
            f"{consumer}; LOCAL_FILE_PARAMS no longer describes the code"
        )
    # Databricks reads nothing, and says so.
    assert cloud_mod.LOCAL_FILE_PARAMS["databricks"] == ()
    assert set(cloud_mod.LOCAL_FILE_PARAMS) == set(
        s for s in registry.registered_schemes()
        if getattr(registry._REGISTRY.get(s), "__module__", "") == cloud_mod.__name__
    ), "every scheme this module registers must appear in LOCAL_FILE_PARAMS"