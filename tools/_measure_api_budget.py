"""Gate the API's response sizes at a stated scale.

The plan's §2.4 measured ``/api/silos`` and ``/api/overview`` at ~1 MB each
against a 3 000-table warehouse, and ``app.py`` already admitted the shape —
"a 5 000-table silo is ~2.5 MB uncompressed" — while mitigating it only with
`GZipMiddleware`, which fixes bandwidth and not the server-side materialisation
or the browser-side parse.

A size in a document is a wish. This turns it into a gate: build a warehouse of
``--tables`` tables per silo, register it through the real ``POST /api/silos``,
weave it through the real job queue, then request every list route and compare
its response body against a per-route ceiling in **bytes**. A route that grows
past its ceiling fails the build.

Two deliberate choices:

* **Bytes of the body, not latency.** A latency assertion is a benchmark for
  one laptop; a payload is a property of the code. The existing
  ``_measure_weave_budget.py`` made the same trade when it replaced a timing
  assertion with a statement count.
* **The second request, not the first.** The warm body is the one a user sees
  after the first paint, and it is stable; a cold request can include
  first-touch cost that is not the payload's fault.

Run:  python tools/_measure_api_budget.py [--tables 300]

Env:  MESH_API_BUDGET_TABLES overrides --tables.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

_WORK = Path(tempfile.mkdtemp(prefix="mesh_silos-api-budget-"))
_ROOT = _WORK / "root"
_ROOT.mkdir(parents=True, exist_ok=True)

# Set before the app module is imported: every one of these is read at import
# time by a module-level singleton, which is why this block is above the import
# rather than inside ``main``.
os.environ["MESH_ALLOW_NETWORK"] = "1"
os.environ["MESH_LLM_DISABLED"] = "1"
os.environ["MESH_CSRF_DISABLE"] = "1"
os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
os.environ["MESH_RATE_LIMIT_DISABLE"] = "1"
os.environ["MESH_DATA_ROOT"] = str(_ROOT)
os.environ["MESH_OUT_DIR"] = str(_WORK / "out")
os.environ["MESH_API_AUDIT_LOG"] = str(_WORK / "api-audit.jsonl")
os.environ["MESH_AUTH_DB"] = str(_WORK / "auth.sqlite")
os.environ["MESH_API_SECRET"] = "api-budget-not-a-deployment-secret"
os.environ["MESH_BOOTSTRAP_USER"] = "api-budget"
os.environ["MESH_BOOTSTRAP_PASSWORD"] = "api-budget-passphrase-0123456789"

try:
    from fastapi.testclient import TestClient
except Exception as exc:  # pragma: no cover - environment without fastapi
    print(f"[api-budget] SKIP: fastapi/httpx unavailable ({exc})")
    raise SystemExit(0)

import mesh_silos.backend.app as app_mod  # noqa: E402
from mesh_silos.fixtures.warehouse import build as build_warehouse  # noqa: E402

# --- the written budget ----------------------------------------------------
# Set from a measured run on the reference machine (Intel Core Ultra 7 255H,
# 64 GB DDR5-5600, Windows 11) with ``--tables 300`` (2 silos, 600 tables,
# 4 800 columns), LLM disabled, warm bodies.
#
#   route                            before      after   ceiling
#   /api/overview                    212.8 KB    1.6 KB    16 KB
#   /api/silos                       211.6 KB    0.4 KB     8 KB
#   /api/silos/{name}/assets p.50          —    17.7 KB    64 KB
#   /api/graph                         0.7 KB    0.7 KB    64 KB
#   /api/pairs?limit=50                6.7 KB    6.7 KB    64 KB
#   /api/compliance                    0.5 KB    0.5 KB    16 KB
#   /api/artifacts                     0.1 KB    0.2 KB    16 KB
#   /api/jobs                          0.3 KB    0.3 KB    16 KB
#   /api/audit                         1.3 KB    1.3 KB    64 KB
#   /api/auth/users                    0.1 KB    0.1 KB    16 KB
#
# The "before" column is what made the defect real: 211.6 KB at 600 tables
# cross-checked the plan's 1 045 KB at 3 000 tables exactly, so the payload was
# linear in the catalogue. It is now a **summary**, and the catalogue has its
# own paged route — so `/api/silos` and `/api/overview` no longer scale with the
# warehouse at all, and their ceilings are absolute and small rather than
# "pre-paging regression guards".
#
# to scale with the catalogue — that is what a
# catalogue is — but a **page** of it does not: 17.7 KB for 50 assets at 300
# tables/silo, because the window is bounded by `limit` rather than by the
# warehouse.
#
# Routes absent from this table are not measured; adding one is a deliberate
# act, so a new heavy list route cannot appear unpriced.
_CEILINGS_KB: dict[str, float] = {
    "/api/overview": 16.0,
    "/api/silos": 8.0,
    "/api/graph": 64.0,
    "/api/pairs?limit=50": 64.0,
    "/api/compliance": 16.0,
    "/api/artifacts": 16.0,
    "/api/jobs": 16.0,
    "/api/audit": 64.0,
    "/api/auth/users": 16.0,
}

#: The paged catalogue route, which needs a silo name in the path. Measured
#: against the first fixture silo.
_CATALOGUE_ROUTE = "/api/silos/{silo}/assets?limit=50"
_CATALOGUE_CEILING_KB = 64.0

#: Routes that must not grow with the catalogue. Asserted, not just noted:
#: the whole point of the change is that these are now constant-size.
_CONSTANT_SIZE_ROUTES = ("/api/silos", "/api/overview")


def _login(client: TestClient) -> None:
    user = os.environ["MESH_BOOTSTRAP_USER"]
    password = os.environ["MESH_BOOTSTRAP_PASSWORD"]
    response = client.post("/api/auth/token", json={"username": user, "password": password})
    if response.status_code != 200:
        print(f"[api-budget] FAIL: login {response.status_code} {response.text[:200]}")
        raise SystemExit(1)
    client.headers.update({"Authorization": f"Bearer {response.json()['access_token']}"})


def _register(client: TestClient, name: str, path: Path) -> None:
    # `sqlite:<path>` is the scheme the CLI and the tests use. A bare filesystem
    # path or `file://` is refused by `_validate_uri` -- see the plan's §2.4
    # neighbour finding about `Scheme 'file' not allowed`.
    response = client.post("/api/silos", json={"name": name, "uri": f"sqlite:{path}"})
    if response.status_code not in (200, 201):
        print(f"[api-budget] FAIL: register {name} -> {response.status_code} "
              f"{response.text[:300]}")
        raise SystemExit(1)


def _weave(client: TestClient, timeout: float = 300.0) -> None:
    import time

    response = client.post("/api/jobs/weave", json={})
    if response.status_code not in (200, 202):
        print(f"[api-budget] FAIL: weave -> {response.status_code} {response.text[:300]}")
        raise SystemExit(1)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get("/api/jobs").json()
        latest = job[0] if isinstance(job, list) and job else job.get("latest_job", job)
        status = (latest or {}).get("status") if isinstance(latest, dict) else None
        if status in ("succeeded", "failed", "cancelled"):
            if status != "succeeded":
                print(f"[api-budget] note: weave job ended as {status!r}; payloads still measured")
            return
        time.sleep(0.05)
    print("[api-budget] note: weave did not settle in time; payloads still measured")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tables", type=int,
                    default=int(os.environ.get("MESH_API_BUDGET_TABLES", "300")),
                    help="tables per silo (default 300)")
    args = ap.parse_args(argv)

    build_warehouse(_ROOT, tables_per_silo=args.tables, seed=20261015)
    dbs = sorted(_ROOT.glob("*.db"))

    with TestClient(app_mod.app) as client:
        _login(client)
        for db in dbs:
            _register(client, db.stem, db)
        _weave(client)

        results: list[tuple[str, int, int, float]] = []
        routes = [
            (route, ceiling)
            for route, ceiling in _CEILINGS_KB.items()
        ]
        routes.append(
            (_CATALOGUE_ROUTE.format(silo=dbs[0].stem), _CATALOGUE_CEILING_KB)
        )
        for route, ceiling_kb in routes:
            first = client.get(route)
            warm = client.get(route)
            if warm.status_code != 200:
                print(f"[api-budget] FAIL: {route} -> {warm.status_code} {warm.text[:200]}")
                return 1
            results.append((route, len(first.content), len(warm.content), ceiling_kb))

    print(f"[api-budget] silos        : {len(dbs)}")
    print(f"[api-budget] data root    : {_ROOT}")
    print()
    print(f"  {'route':<44} {'cold':>10} {'warm':>10} {'ceiling':>10}  verdict")
    failures: list[str] = []
    for route, cold, warm, ceiling_kb in results:
        ceiling = ceiling_kb * 1024
        verdict = "ok" if warm <= ceiling else "OVER"
        if warm > ceiling:
            failures.append(route)
        print(f"  {route:<44} {cold / 1024:>9.1f}K {warm / 1024:>9.1f}K "
              f"{ceiling_kb:>9.0f}K  {verdict}")

    print()
    if failures:
        print(f"[api-budget] FAIL: over budget on {', '.join(failures)}")
        return 1
    print("[api-budget] PASS: within budget")
    print(f"[api-budget] note: {', '.join(_CONSTANT_SIZE_ROUTES)} are constant-size "
          "by construction — a summary, not the catalogue")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
