"""Two contracts the frontend depends on and nothing was pinning.

Both defects these cover shipped in 0.8.58 and were invisible to the whole
suite, because the frontend is developed against fixtures in
`frontend/lib/fixtures.ts` and those always have the right shape and the right
units.

1. **`/api/audit` is paged.** It answers `{items, total, offset, limit, …}`.
   `frontend/lib/api.ts` declared it as a bare `AuditEntry[]`, so two callers
   did `entries.filter(...)` on an object and the Audit page died with
   `TypeError: g.filter is not a function` — a blank screen, with the real error
   only in the browser console. This test asserts the key set **in both
   directions**, so a field added on one side and not the other fails here.

2. **Timestamps are epoch SECONDS.** Python's `time.time()` returns seconds;
   JavaScript's `Date` constructor takes milliseconds. `new Date(1792058029.68)`
   is 21 January 1970, which is what every clock in the interface rendered. No
   type checker can see it — both are `number`. A range assertion can.

## Why this module is named `test_zz_…`

Not style. There is a real, documented ordering hazard in this directory, and
this file has to be on the right side of it.

`tests/integration/test_api_decision_custody.py` explains it: whoever imports
`mesh_silos.backend.app` **first** decides the environment that instance binds to, because
the user store, the data roots and the out-dir are resolved at import time from
`os.environ`. Several siblings use `os.environ.setdefault(...)` and then import
at module level without ever reloading, so they silently depend on being early.

This module was called `test_audit_and_time_contract.py`, which sorted before
all of them. It won the race, bound the app to its own temporary sandbox, and
`test_f7_exposure.py` then failed 14 tests with
`login failed: 401 {"code":"MESH_E004"}` — because the store it was logging
into was not the one it had configured. Measured, then fixed by moving this
module *after* every other importer rather than by changing them.

The `zz` prefix is the mechanism; the reload in the fixture below is the
belt-and-braces half, so this module is also correct if the ordering ever
changes again.
"""

from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# In-process TestClient, so no socket is opened. Same setting and same
# reasoning as test_backend.py and test_api_decision_custody.py: it must be set
# at import time because `mesh_silos/backend/app.py` installs the air-gap guard when the
# hatch is unset, and that guard patches `socket.create_connection` for the
# life of the process.
os.environ["MESH_ALLOW_NETWORK"] = "1"

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

#: The keys `/api/audit` must return — the contract as the frontend declares it
#: in `frontend/lib/api.ts::AuditPage`. Kept as a literal rather than parsed out
#: of the TypeScript: a test that reads its expectation from the thing under
#: test cannot detect that thing changing.
EXPECTED_AUDIT_KEYS = {
    "items",                # the page itself
    "total",
    "offset",
    "limit",
    "order",                # which end of the retained window this page is from
    "scope",                # what the mirror is, in words
    "durable",              # how many entries also reached the signed chain
    "path",
    "anchored",
    "mirror_cap",
    "evicted_from_mirror",
}

#: Sane epoch-seconds window: 2001-09-09 .. 2286-11-20. A millisecond value
#: (1.79e12) and a monotonic clock reading (small) both land outside it.
SECONDS_FLOOR = 1_000_000_000
SECONDS_CEILING = 10_000_000_000

ADMIN = ("contract_admin", "contract-admin-pw-1")

_MANAGED_ENV = (
    "MESH_CSRF_DISABLE",
    "MESH_AUTH_RATELIMIT_DISABLE",
    "MESH_DATA_ROOT",
    "MESH_DATA_ROOTS",
    "MESH_INTAKE_DIR",
    "MESH_OUT_DIR",
    "MESH_API_SECRET",
    "MESH_API_AUDIT_LOG",
    "MESH_BOOTSTRAP_USER",
    "MESH_BOOTSTRAP_PASSWORD",
)


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory) -> dict:
    """A data root with one real CSV silo, and a bootstrapped admin.

    A registered silo is what puts `durable` entries on the signed chain, so
    `/api/audit` returns real rows — an empty page would let the key assertions
    pass while proving nothing.
    """
    root = tmp_path_factory.mktemp("silos-contract")

    # The environment is saved and restored, and the app is reloaded on both
    # sides of that, so this module leaves `mesh_silos.backend.app` exactly as it found it.
    saved = {k: os.environ.get(k) for k in _MANAGED_ENV}
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "clientes.csv").write_text(
        "id,dni,email\n1,12345678Z,a@example.invalid\n2,87654321X,b@example.invalid\n",
        encoding="utf-8",
    )

    os.environ["MESH_CSRF_DISABLE"] = "1"
    os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
    os.environ["MESH_API_SECRET"] = "contract-secret-not-for-production"
    os.environ["MESH_DATA_ROOT"] = str(data)
    os.environ["MESH_DATA_ROOTS"] = str(data)
    os.environ["MESH_INTAKE_DIR"] = str(root / "intake")
    os.environ["MESH_OUT_DIR"] = str(root / "out")
    os.environ["MESH_API_AUDIT_LOG"] = str(root / "api-audit.jsonl")
    os.environ["MESH_BOOTSTRAP_USER"] = ADMIN[0]
    os.environ["MESH_BOOTSTRAP_PASSWORD"] = ADMIN[1]

    import mesh_silos.backend.app as app_mod

    # Reloaded with the environment above in place, so this module owns the
    # instance it tests no matter who imported the app first.
    app_mod = importlib.reload(app_mod)

    store = app_mod._user_store
    try:
        store.create_user(ADMIN[0], ADMIN[1], "steward")
    except Exception:
        pass

    try:
        yield {"root": root, "csv": data / "clientes.csv", "app": app_mod}
    finally:
        try:
            with store._lock, store._conn() as c:
                c.execute("DELETE FROM users WHERE username = ?", (ADMIN[0],))
        except Exception:
            pass
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        # Put the rest of the session back where it was. Without this the app
        # would stay bound to a temporary directory that is about to be
        # deleted, which is how a test that passes alone breaks its neighbour.
        importlib.reload(app_mod)


@pytest.fixture
def client(sandbox) -> TestClient:
    sandbox["app"]._state.reset()
    with TestClient(sandbox["app"].app) as c:
        yield c
        sandbox["app"]._state.reset()


def _login(c: TestClient) -> dict:
    r = c.post("/api/auth/token", json={"username": ADMIN[0], "password": ADMIN[1]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def authed(sandbox, client) -> tuple[TestClient, dict]:
    headers = _login(client)
    uri = "csv:" + str(sandbox["csv"]).replace("\\", "/")
    r = client.post("/api/silos", json={"name": "clientes", "uri": uri}, headers=headers)
    assert r.status_code == 201, r.text
    return client, headers


@pytest.fixture
def several_entries(sandbox, client) -> tuple[TestClient, dict]:
    """At least four durable audit entries.

    `authed` registers one silo, which lands one entry on the chain — not
    enough for the two orders to be distinguishable, and a test that asserts
    `a >= b` over a single element passes without testing anything.
    """
    headers = _login(client)
    uri = "csv:" + str(sandbox["csv"]).replace("\\", "/")
    for name in ("clientes", "crm", "cuentas"):
        r = client.post("/api/silos", json={"name": name, "uri": uri}, headers=headers)
        assert r.status_code == 201, r.text
    body = client.get("/api/audit?limit=1", headers=headers).json()
    assert body["total"] >= 2, f"only {body['total']} audit entries to compare"
    return client, headers


# ---------------------------------------------------------------------------
# Contract 1: /api/audit is a page, not an array.
# ---------------------------------------------------------------------------


def test_audit_returns_exactly_the_keys_the_frontend_declares(authed):
    """Both directions. A missing key breaks the page; an unexpected one means
    the contract moved and the frontend was not told."""
    c, headers = authed
    body = c.get("/api/audit", headers=headers).json()
    assert set(body) == EXPECTED_AUDIT_KEYS, (
        "the /api/audit response shape moved. Update "
        "frontend/lib/api.ts::AuditPage and this set together:\n"
        f"  only in API:      {sorted(set(body) - EXPECTED_AUDIT_KEYS)}\n"
        f"  only in expected: {sorted(EXPECTED_AUDIT_KEYS - set(body))}"
    )


def test_audit_items_is_a_list_of_entries(authed):
    """The exact shape that broke: `.items` must be iterable, and every entry
    must carry the fields `app/audit/page.tsx` reads."""
    c, headers = authed
    body = c.get("/api/audit", headers=headers).json()
    items = body["items"]
    assert isinstance(items, list), f"items must be a list, got {type(items).__name__}"
    assert items, "no audit entries — the assertions below would prove nothing"
    for entry in items:
        assert isinstance(entry["ts"], (int, float)), "ts must be a number"
        assert isinstance(entry["kind"], str) and entry["kind"]
        assert isinstance(entry["payload"], dict)
        assert isinstance(entry["durable"], bool), "durable drives the custody badge"


def test_audit_paging_fields_are_consistent(authed):
    """`total` is the unpaged count, so a pager can be built from it."""
    c, headers = authed
    body = c.get("/api/audit?limit=1", headers=headers).json()
    assert body["limit"] == 1
    assert body["offset"] == 0
    assert len(body["items"]) <= 1
    assert body["total"] >= len(body["items"])


def test_a_narrower_limit_returns_no_more_than_the_wider_one(authed):
    """Cheap invariant: the query parameter actually narrows the page."""
    c, headers = authed
    wide = c.get("/api/audit?limit=1000", headers=headers).json()
    narrow = c.get("/api/audit?limit=1", headers=headers).json()
    assert narrow["total"] == wide["total"]
    assert len(narrow["items"]) <= len(wide["items"])


# ---------------------------------------------------------------------------
# Contract 1b: the audit page can reach the tail of the chain.
#
# The mirror is bounded and evicts from the FRONT, so it retains the most
# recent entries. Paging from offset 0 in insertion order therefore hands back
# the oldest surviving events, and `app/audit/page.tsx` used to call the
# endpoint with no arguments at all — one page of 100, from the wrong end,
# labelled "N entries". An operator who had just signed a decision through the
# review queue could not find it: it sat on the last page of a log the screen
# never paged past.
# ---------------------------------------------------------------------------


def test_audit_order_newest_puts_the_most_recent_first(several_entries):
    c, headers = several_entries
    newest = c.get("/api/audit?order=newest&limit=1", headers=headers).json()
    oldest = c.get("/api/audit?order=oldest&limit=1", headers=headers).json()
    assert newest["order"] == "newest"
    assert oldest["order"] == "oldest"
    assert newest["total"] == oldest["total"] >= 2, (
        "need at least two entries for the two orders to differ"
    )
    assert newest["items"][0]["ts"] >= oldest["items"][0]["ts"], (
        "order=newest did not reverse the page"
    )


def test_audit_order_newest_is_the_reverse_of_oldest(several_entries):
    """The two orders must partition the same set, not two different ones."""
    c, headers = several_entries
    total = c.get("/api/audit?limit=1", headers=headers).json()["total"]
    oldest = [
        e["id"]
        for e in c.get(f"/api/audit?limit={total}", headers=headers).json()["items"]
    ]
    newest = [
        e["id"]
        for e in c.get(
            f"/api/audit?order=newest&limit={total}", headers=headers
        ).json()["items"]
    ]
    assert len(oldest) == total, "the page did not cover the whole mirror"
    assert newest == list(reversed(oldest))


def test_audit_rejects_an_order_it_does_not_implement(authed):
    """An unrecognised order is refused, not silently ignored.

    Silently defaulting is how the screen came to show the wrong end of the
    log: the request looked successful and the answer was plausible.
    """
    c, headers = authed
    r = c.get("/api/audit?order=sideways", headers=headers)
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "MESH_E011"


# ---------------------------------------------------------------------------
# Contract 2: timestamps are epoch seconds.
# ---------------------------------------------------------------------------


def _assert_seconds(value, label):
    assert isinstance(value, (int, float)), f"{label} must be numeric, got {value!r}"
    assert SECONDS_FLOOR <= value <= SECONDS_CEILING, (
        f"{label} = {value!r} is not an epoch value in SECONDS. "
        "A millisecond timestamp renders as 1970 in the browser: "
        "`new Date(seconds)` is not the date it looks like. See "
        "frontend/lib/time.ts."
    )


def test_audit_timestamps_are_seconds(authed):
    c, headers = authed
    for entry in c.get("/api/audit", headers=headers).json()["items"]:
        _assert_seconds(entry["ts"], f"audit entry ts (kind={entry['kind']})")


def test_overview_last_run_is_seconds(authed):
    """`last_run_at` is null before a weave, and seconds after one."""
    c, headers = authed
    body = c.get("/api/overview", headers=headers).json()
    if body.get("last_run_at") is not None:
        _assert_seconds(body["last_run_at"], "overview.last_run_at")


def test_job_timestamps_are_seconds(authed):
    """`started_at`/`finished_at` feed every duration in the UI. A unit slip
    here produces a negative or absurd duration, not an error."""
    c, headers = authed
    jobs = c.get("/api/jobs", headers=headers).json()
    if not jobs:
        pytest.skip("no weave job in this sandbox; the audit clock is covered above")
    for job in jobs:
        _assert_seconds(job["started_at"], f"job {job['id']}.started_at")
        if job.get("finished_at") is not None:
            _assert_seconds(job["finished_at"], f"job {job['id']}.finished_at")
            assert job["finished_at"] >= job["started_at"], "a job finished before it started"


def test_compliance_carries_the_custody_fields_the_ui_reads(authed):
    """The Audit page's integrity card reads these three. Missing one renders
    the card as "Unavailable" and nobody notices, because it looks like a
    legitimately unknown state."""
    c, headers = authed
    body = c.get("/api/compliance", headers=headers).json()
    for field in ("audit_log_chain_intact", "audit_log_anchored", "audit_log_signed_entries"):
        assert field in body, f"/api/compliance no longer carries {field}"
    assert isinstance(body["audit_log_chain_intact"], bool)
    assert isinstance(body["audit_log_anchored"], bool)
    assert isinstance(body["audit_log_signed_entries"], int)
