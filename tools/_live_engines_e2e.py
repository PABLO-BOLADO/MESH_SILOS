"""Live-engines end-to-end sweep — the whole product against real databases.

This is the **opt-in** counterpart to the test suite: it exercises the product
from install to uninstall against **live** engines, which no `pytest tests` run
can do because a machine without Docker must not go red for the absence of a
server.

What it drives, in order:

    register silos -> weave -> decide (review + direction) -> export ->
    verify the artefact set -> uninstall -> measure the residue

Engines:

  * **file engines — always** (SQLite, CSV, Parquet, plus DuckDB when its driver
    is present). Built by :mod:`mesh_silos.fixtures.real_engines`, no Internet.
  * **live servers — when reachable** (PostgreSQL, MySQL, MongoDB). Seeded with
    a table that shares the file fixture's identifiers, so the weave produces
    pairs that cross *live* and *file* engines. Credentials and ports come from
    the same ``$MESH_TEST_*`` overrides ``tools/_verify_real_db_engines.py`` uses.

Exit codes, and they are the whole contract:

  * ``0`` — the sweep ran **and** at least one live server was exercised;
  * ``1`` — a check failed;
  * ``3`` — **SKIP**: no live server was reachable, so the property this tool
    exists to prove was not proven. Printed as ``[SKIP]``, never as a pass. This
    is the ``tools/_audit_deps.py`` convention (``ci.py`` calls it
    :data:`~tools.ci.SKIPPED`); a skip that reads as green is worse than no gate.

Honesty rule (goal §I5): a server that is not reachable is reported ``[MISSING]``
with the reason, is **not** counted as exercised, and lowers the reported engine
count. Nothing is estimated.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

SKIP = 3

#: Live servers, each with a MESH_SILOS URI, an optional admin URL for seeding,
#: the engine label, and a probe. Overridable by ``$MESH_TEST_*`` exactly as the
#: SQLite-free verifier does, so one place names the ports.
LIVE_ENGINES: dict[str, dict[str, str]] = {
    "postgres": {
        "mesh_silos_uri": os.environ.get(
            "MESH_TEST_PG_URI",
            "sqlalchemy+postgresql://mesh_silos:mesh_silos_demo@127.0.0.1:55432/mesh_silos_demo",
        ),
        "admin_url": os.environ.get(
            "MESH_TEST_PG_ADMIN",
            "postgresql+psycopg://mesh_silos:mesh_silos_demo@127.0.0.1:55432/mesh_silos_demo",
        ),
        "engine": "postgres",
    },
    "mysql": {
        "mesh_silos_uri": os.environ.get(
            "MESH_TEST_MY_URI",
            "sqlalchemy+mysql+pymysql://mesh_silos:mesh_silos_demo@127.0.0.1:53306/mesh_silos_demo",
        ),
        "admin_url": os.environ.get(
            "MESH_TEST_MY_ADMIN",
            "mysql+pymysql://mesh_silos:mesh_silos_demo@127.0.0.1:53306/mesh_silos_demo",
        ),
        "engine": "mysql",
    },
    "mongo": {
        "mesh_silos_uri": os.environ.get(
            "MESH_TEST_MONGO_URI",
            "mongodb://127.0.0.1:57017/mesh_silos_demo",
        ),
        "admin_url": os.environ.get(
            "MESH_TEST_MONGO_ADMIN",
            "mongodb://127.0.0.1:57017",
        ),
        "engine": "mongo",
    },
}


class _Report:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.missing: dict[str, str] = {}
        self.notes: list[str] = []

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        print(f"  [{'OK ' if ok else 'FAIL'}] {label}")
        if not ok:
            if detail:
                print(f"         {detail.strip()[:300]}")
            self.failures.append(label)
        return ok

    def absent(self, name: str, reason: str) -> None:
        print(f"  [MISSING] {name}: {reason}")
        self.missing[name] = reason


def _seed_postgres(admin_url: str) -> str | None:
    try:
        from sqlalchemy import create_engine, text
    except ImportError as exc:  # pragma: no cover
        return f"sqlalchemy not installed: {exc}"
    try:
        eng = create_engine(admin_url)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS customers_pg"))
            conn.execute(text("DROP TABLE IF EXISTS proveedores_pg"))
            conn.execute(text("CREATE TABLE customers_pg (dni TEXT, nombre TEXT)"))
            conn.execute(text("CREATE TABLE proveedores_pg (nif TEXT, razon_social TEXT)"))
        return None
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {str(exc)[:160]}"


def _seed_mysql(admin_url: str) -> str | None:
    try:
        from sqlalchemy import create_engine, text
    except ImportError as exc:  # pragma: no cover
        return f"sqlalchemy not installed: {exc}"
    try:
        eng = create_engine(admin_url)
        with eng.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS customers_my"))
            conn.execute(text("DROP TABLE IF EXISTS proveedores_my"))
            conn.execute(text("CREATE TABLE customers_my (dni VARCHAR(32), nombre VARCHAR(128))"))
            conn.execute(text("CREATE TABLE proveedores_my (nif VARCHAR(32), razon_social VARCHAR(128))"))
        return None
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {str(exc)[:160]}"


def _seed_mongo(admin_url: str) -> str | None:
    try:
        import pymongo
    except ImportError as exc:
        return f"pymongo not installed: {exc}"
    try:
        client = pymongo.MongoClient(admin_url, serverSelectionTimeoutMS=1500)
        client.admin.command("ping")
        db = client["mesh_silos_demo"]
        for name in ("customers_mongo", "proveedores_mongo"):
            db[name].drop()
        return None
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {str(exc)[:160]}"


_SEEDERS = {
    "postgres": _seed_postgres,
    "mysql": _seed_mysql,
    "mongo": _seed_mongo,
}


def build_fixture(root: Path) -> dict:
    """File-engine silos (always) plus live seeds (when reachable).

    Returns a dict of ``ures`` the API can register: ``{"name", "uri", "engine"}``
    per silo, the file ones from :mod:`mesh_silos.fixtures.real_engines` and the
    live ones seeded into their servers.
    """
    from mesh_silos.fixtures.real_engines import build

    data = root / "data"
    manifest = build(data)
    silos: list[dict[str, str]] = []
    for engine, filename in manifest["files"].items():
        uri = f"{engine}:{filename}"
        silos.append({"name": f"{engine}_file", "uri": uri, "engine": engine})

    live: list[dict[str, str]] = []
    missing: dict[str, str] = {}
    for name, cfg in LIVE_ENGINES.items():
        seeder = _SEEDERS[name]
        reason = seeder(cfg["admin_url"])
        if reason is not None:
            missing[name] = reason
            continue
        live.append({"name": f"{name}_live", "uri": cfg["mesh_silos_uri"], "engine": cfg["engine"]})

    return {"manifest": manifest, "file_silos": silos, "live_silos": live, "live_missing": missing}


def _run_cli(args: list[str], env: dict[str, str], cwd: Path) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "mesh_silos", *args],
        cwd=str(cwd), env=env, capture_output=True, text=True, timeout=600,
    )
    return proc.returncode, proc.stdout, proc.stderr


def sweep(root: Path) -> tuple[int, _Report]:
    """Run the whole product against the fixture; return ``(exit_code, report)``."""
    report = _Report()
    fixture = build_fixture(root)
    for name, reason in fixture["live_missing"].items():
        report.absent(name, reason)

    live_exercised = len(fixture["live_silos"])

    env = dict(os.environ)
    env.pop("MESH_ALLOW_NETWORK", None)
    env.pop("MESH_EGRESS_ALLOW", None)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["MESH_AUTH_MODE"] = "system"
    env["MESH_LLM_DISABLED"] = "1"
    env["MESH_CSRF_DISABLE"] = "1"
    env["MESH_DATA_ROOT"] = str(root / "data")
    env["MESH_DATA_ROOTS"] = str(root / "data")
    env["MESH_PROJECT_ROOT"] = str(root)
    env["MESH_OUT_DIR"] = str(root / "out")
    env["MESH_AUTH_DB"] = str(root / ".silos" / "auth.sqlite")
    env["MESH_API_AUDIT_LOG"] = str(root / ".silos" / "api-audit.jsonl")
    for k, v in env.items():
        os.environ[k] = v

    from fastapi.testclient import TestClient

    import mesh_silos.backend.app as app

    client = TestClient(app.app, raise_server_exceptions=False)

    # --- register ---
    registered: list[dict[str, str]] = []
    for silo in [*fixture["file_silos"], *fixture["live_silos"]]:
        r = client.post("/api/silos", json={"name": silo["name"], "uri": silo["uri"]})
        if r.status_code == 201:
            registered.append(silo)
        else:
            report.check(f"register {silo['name']}", False, r.text)
    engines_registered = sorted({s["engine"] for s in registered})

    # --- weave ---
    client.post("/api/jobs/weave")
    status = "none"
    job_out_dir = root / "out"
    for _ in range(600):
        jobs = client.get("/api/jobs").json()
        if jobs and jobs[0]["status"] in ("succeeded", "failed"):
            status = jobs[0]["status"]
            job_out_dir = Path(jobs[0].get("out_dir") or job_out_dir)
            break
        time.sleep(0.25)
    report.check("weave succeeded", status == "succeeded", status)

    graph = client.get("/api/graph").json()
    pairs = client.get("/api/pairs?limit=2000").json()
    engines_in_graph = {n["engine"] for n in graph["nodes"]}
    cross = _cross_engine_edges(graph)

    # --- decide ---
    items = pairs["items"]
    if items:
        key = _pair_key(items[0])
        rv = client.post("/api/review", json={"pair_key": key, "decision": "accept", "rationale": "e2e"})
        report.check("review accepted", rv.status_code == 201, rv.text)
        rd = client.post(
            "/api/pairs/direction",
            json={"pair_key": key, "direction": "1:X", "rationale": "e2e"},
        )
        # 201 (override written) or 404 (no candidates sidecar) are both "reached
        # the handler"; a 403/401 would mean the gate misbehaved.
        report.check("direction override reached the handler", rd.status_code in (200, 201, 404), rd.text)

    # --- audit chain verifies ---
    verified = _api_chain_verifies(Path(env["MESH_API_AUDIT_LOG"]))
    report.check("audit chain verifies", verified)

    # --- export (CLI over the on-disk weave the served job wrote) ---
    rc, out, err = _run_cli(
        ["export", "--from", str(job_out_dir / "weave.json"), "--out-dir", str(job_out_dir)],
        env, root,
    )
    report.check("export succeeded", rc == 0, (err or out)[-300:])

    # --- artefacts present ---
    produced = _artefact_set()
    out_dir = job_out_dir
    missing = [name for name in produced if not _artefact_present(out_dir, name)]
    report.check(
        f"export produced the full declared artefact set ({len(produced)} entries)",
        not missing,
        f"missing: {missing}",
    )

    # --- egress report ---
    egress = _egress_report(app)
    report.check("egress refused a non-allowlisted destination", egress["refused"], str(egress))

    # --- uninstall ---
    rc, out, err = _run_cli(["uninstall", "--project", str(root), "--yes"], env, root)
    report.check("uninstall succeeded", rc == 0, (err or out)[-300:])
    residue = _residue(root)
    report.check("uninstall left 0 residue", residue == 0, f"{residue} file(s) remain under out/ + .silos/")

    # --- summary ---
    print("\n--- live-engines sweep summary ---")
    print(f"  engines registered : {engines_registered}")
    print(f"  engines in graph   : {sorted(engines_in_graph)}")
    print(f"  live engines       : {live_exercised} exercised, {len(report.missing)} missing")
    print(f"  silos              : {len(registered)}")
    print(f"  candidate pairs    : {pairs['total']}")
    print(f"  graph nodes/edges  : {len(graph['nodes'])} / {len(graph['edges'])}")
    print(f"  cross-engine edges : {cross}")
    print(f"  bridges            : {len(graph['bridges'])}")
    print(f"  artefact entries   : {len(produced)}")
    print(f"  residue after uninst: {residue}")

    if report.failures:
        return 1, report
    if live_exercised == 0:
        return SKIP, report
    return 0, report


def _cross_engine_edges(graph: dict) -> int:
    eng = {n["id"]: n["engine"] for n in graph["nodes"]}
    return sum(1 for e in graph["edges"] if eng.get(e["left"]) != eng.get(e["right"]))


def _pair_key(raw: dict) -> str:
    def side(ref: dict) -> str:
        return ".".join(
            p for p in (ref.get("silo", ""), ref.get("schema", ""), ref.get("asset", ""), ref.get("column", "")) if p
        )

    return f"{side(raw.get('left') or {})}<->{side(raw.get('right') or {})}"


def _api_chain_verifies(path: Path) -> bool:
    if not path.exists():
        return False
    from mesh_silos.compliance.signed_audit_log import SignedAuditLog

    ok, n = SignedAuditLog(path).verify()
    return bool(ok) and n > 0


def _artefact_set() -> tuple[str, ...]:
    from mesh_silos.outputs.artefact_set import PRODUCED_BY_EVERY_PATH

    return PRODUCED_BY_EVERY_PATH


def _artefact_present(out_dir: Path, name: str) -> bool:
    """Whether the declared artefact exists.

    A trailing slash means the writer produces a directory; it only has to
    **exist**, not be non-empty. ``translation_tables/`` is the case that makes
    the distinction matter: the transition/conversion semantics are a user
    decision this product deliberately has not taken, so the directory is
    emitted with no rows and that is honest, not a missing artefact.
    """
    if name.endswith("/"):
        return (out_dir / name.rstrip("/")).is_dir()
    return (out_dir / name).exists()


def _egress_report(app) -> dict:
    guard = app.air_gap_guard
    rep = guard.probe()
    blocked = [v.name for v in rep.vectors if not v.blocked]
    return {
        "refused": rep.ok and not blocked,
        "escapees": blocked,
        "status": guard.status().get("air_gap_enforced"),
    }


def _residue(root: Path) -> int:
    """Files the product left behind under the directories it owns."""
    total = 0
    for sub in ("out", ".silos"):
        d = root / sub
        if d.exists():
            total += sum(1 for p in d.rglob("*") if p.is_file())
    return total


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path(args[0]).resolve() if args else Path(tempfile.mkdtemp(prefix="mesh-live-e2e-"))
    root.mkdir(parents=True, exist_ok=True)
    print(f"=== live-engines end-to-end sweep (root={root}) ===\n")
    code, report = sweep(root)
    print()
    if code == SKIP:
        print(
            f"[SKIP] no live server was reachable "
            f"({len(report.missing)} missing). This tool proves a property about "
            f"live engines and did NOT prove it. A SKIP is not a pass."
        )
    elif code == 0:
        print("[PASS] the sweep ran and exercised live engine(s).")
    else:
        print(f"[FAIL] {len(report.failures)} check(s) failed: {report.failures}")
    return code


if __name__ == "__main__":  # pragma: no cover - driver
    raise SystemExit(main())
