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
  * **the SQLAlchemy connector — always, and without a server.** The fixture's
    ``erp.sqlite`` is registered a second time as
    ``sqlalchemy+sqlite:///…``, so DSN parsing, ``create_engine``, Inspector
    reflection, the read-only guard and the schema enumeration all run against a
    real database. Its scope is stated where it is registered and again in the
    summary: it proves the **connector**, not the **SQL** — the statements that
    reach the wire are the SQLite dialect's, so PostgreSQL/MySQL syntax is
    still unproven without those servers.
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
        self.unreadable: dict[str, str] = {}
        self.notes: list[str] = []

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        print(f"  [{'OK ' if ok else 'FAIL'}] {label}")
        if not ok:
            if detail:
                print(f"         {detail.strip()[:300]}")
            self.failures.append(label)
        return ok

    def note(self, text: str) -> None:
        """Something true that neither passes nor fails the sweep.

        Printed **at the point of the check it qualifies**, not in a document
        read separately: a caveat that lives somewhere else is a caveat nobody
        reads next to the green.
        """
        print(f"  [NOTE] {text}")
        self.notes.append(text)

    def absent(self, name: str, reason: str) -> None:
        print(f"  [MISSING] {name}: {reason}")
        self.missing[name] = reason

    def partial(self, name: str, reason: str) -> None:
        """A catalogue that was read only in part.

        **Not** ``[MISSING]`` and **not** green. ``[MISSING]`` means "the tool
        could not reach this engine, so a known limitation stands"; this means
        "the engine answered, and what it answered with is incomplete". The
        first is a skip you can live with; the second is a defect, so it counts
        as a failure and the sweep exits 1 rather than 3.
        """
        print(f"  [PARTIAL] {name}: {reason}")
        self.failures.append(f"{name}: partial catalogue")
        self.unreadable[name] = reason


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
        if engine == "duckdb":
            # **The engine label is not always the URI scheme we send.** csv,
            # parquet and sqlite are registered under exactly those names, so
            # ``f"{engine}:{filename}"`` opens them. DuckDB is the exception,
            # and this branch keeps the form the documentation gives an
            # operator — ``sqlalchemy+duckdb:///…`` — so the URI the sweep
            # measures is the documented one.
            #
            # That form lands on the **native** connector
            # (``mesh_silos/connectors/duckdb_connector.py``), not on
            # SQLAlchemy's DuckDB emulation: the registry matches an exact
            # scheme before its ``sqlalchemy+`` fallback, and
            # ``sqlalchemy+duckdb`` is registered exactly. Plain ``duckdb:``
            # works too — same class, same catalogue query. Both routes, and
            # the class each one produces, are asserted in
            # ``tests/unit/test_duckdb_connector.py::TestRouting`` so this
            # comment cannot drift from the behaviour again: until BACK-B2 it
            # claimed there was no native connector at all, four lines above
            # the registration that had just been added.
            #
            # The three slashes are load-bearing: DuckDB resolves an absolute
            # path, and a relative ``duckdb:name.duckdb`` is not one.
            #
            # Measured, and this is why the branch exists: before the ``duckdb``
            # extra was installed the builder emitted three engines and this
            # line could not run. The moment ``import duckdb`` started
            # succeeding, the sweep went red with ``Scheme 'duckdb' not
            # allowed`` — a defect that had been invisible for exactly as long
            # as the driver was absent `[M]`.
            uri = "sqlalchemy+duckdb:///" + (data / filename).as_posix()
        else:
            uri = f"{engine}:{filename}"
        silos.append({"name": f"{engine}_file", "uri": uri, "engine": engine})

    # ---- the SQLAlchemy connector, exercised without a server --------------
    #
    # `erp.sqlite` is registered a **second** time through
    # `sqlalchemy+sqlite:///`, so the same tables are reached by SQLAlchemy's
    # reflection instead of by sqlite3. No daemon, no credentials, no Internet —
    # and it is the same connector class that talks to PostgreSQL, MySQL, MSSQL,
    # Oracle, Trino and DuckDB. So every part of that path that is not
    # dialect-specific does run here: the `sqlalchemy+` prefix strip, the DSN
    # parse, `create_engine`, Inspector reflection, the read-only
    # `before_cursor_execute` guard, and the schema enumeration that keeps
    # SQLite's `main`/`temp` out of the asset list.
    #
    # **Scope, declared because the label cannot show it.** This proves
    # *structure and schema enumeration* plus a real read through SQLAlchemy.
    # It does **not** prove that the SQL this product emits is valid for
    # PostgreSQL or MySQL — the statements are the SQLite dialect's. That claim
    # needs `postgres_live` / `mysql_live`, and with no server they stay
    # `[MISSING]` by the honesty rule at the top of this module.
    #
    # Its engine label is `sqlite` — the same label the native `sqlite:` silo
    # gets — and that is correct rather than a collision: `_silo_engine()` names
    # the *database*, and both really are SQLite. So the summary reports this
    # path by **silo name**, which is the only thing that can distinguish them.
    sqlalchemy_uri = "sqlalchemy+sqlite:///" + (data / manifest["files"]["sqlite"]).as_posix()
    silos.append(
        {"name": "sqlalchemy_sqlite_file", "uri": sqlalchemy_uri, "engine": "sqlite"}
    )

    live: list[dict[str, str]] = []
    missing: dict[str, str] = {}
    for name, cfg in LIVE_ENGINES.items():
        seeder = _SEEDERS[name]
        reason = seeder(cfg["admin_url"])
        if reason is not None:
            missing[name] = reason
            continue
        live.append({"name": f"{name}_live", "uri": cfg["mesh_silos_uri"], "engine": cfg["engine"]})

    # ---- a file engine that enumerates nothing is a MISSING engine ---------
    #
    # The honesty rule at the top of this module was only ever applied to live
    # *servers*. A file engine could be "registered" and contribute nothing, and
    # the summary would still count it. That is not hypothetical: with the
    # `duckdb` extra installed, `sqlalchemy+duckdb:///…` opens, returns
    # **0 assets**, and raises nothing `[M]` — so the summary read
    # "engines registered: csv, duckdb, parquet, sqlite" while the DuckDB silo
    # held no tables at all.
    #
    # Asserted **after the weave, on the graph**, and not by opening each silo
    # here: a native `csv:clientes.csv` is resolved against the server's data
    # root, so probing it from this process raises `FileNotFoundError` for a
    # fixture that the server reads perfectly well `[M]`. The graph is the one
    # place that already used the real resolution.
    return {
        "manifest": manifest,
        "file_silos": silos,
        "live_silos": live,
        "live_missing": missing,
        "sqlalchemy_silo": "sqlalchemy_sqlite_file",
    }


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

    # --- a registered silo that reached the graph with no tables is MISSING --
    #
    # The honesty rule at the top of this module was only ever applied to live
    # *servers*. A file engine could register, contribute nothing, and still be
    # counted in "engines registered". That is not hypothetical: with the
    # `duckdb` extra installed, `sqlalchemy+duckdb:///…` returns **0 assets** and
    # raises nothing `[M]`, so the summary read "csv, duckdb, parquet, sqlite"
    # while the DuckDB silo held no tables.
    #
    # Asserted here, on the graph, and not by opening each silo in this process:
    # a native `csv:clientes.csv` is resolved against the *server's* data root,
    # so probing it from here raises `FileNotFoundError` for a fixture the server
    # reads perfectly well `[M]`. The graph is the one place that already used
    # the real resolution, so it is the only honest place to ask.
    in_graph = {n["silo"] for n in graph["nodes"]}
    empty = [s for s in registered if s["name"] not in in_graph]
    for silo in empty:
        report.absent(
            silo["name"],
            f"registered from `{silo['uri'][:60]}` but the graph has no table for "
            "it: the connector opened and enumerated nothing, and reported no error",
        )
    if empty:
        registered = [s for s in registered if s["name"] in in_graph]
        engines_registered = sorted({s["engine"] for s in registered})

    # --- a partial catalogue is a defect, not a skip -----------------------
    #
    # B1 made the connector report what it could not read. This is the other
    # half of that change: nothing turns the report into a verdict on its own,
    # so a silo that enumerated 12 of 15 tables would still have shipped green.
    # Asked of `/api/silos`, which is the summary an operator reads.
    catalogue = client.get("/api/silos?limit=1000").json()
    for entry in catalogue.get("items") or []:
        count = int(entry.get("unreadable_count") or 0)
        if count <= 0:
            continue
        detail = client.get(f"/api/silos/{entry['name']}/assets").json()
        reasons = "; ".join(
            f"{u.get('kind')}[{u.get('asset') or u.get('schema') or '-'}]: {u.get('reason')}"
            for u in (detail.get("unreadable") or [])[:3]
        )
        report.partial(
            str(entry["name"]),
            f"{count} catalogue read(s) failed, so this silo's table count is a "
            f"lower bound: {reasons}",
        )
    report.check(
        "every silo's catalogue was read whole",
        not report.unreadable,
        "a partial catalogue proves less than it appears to: see [PARTIAL] above",
    )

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

    # --- the SQLAlchemy connector actually read the database ---------------
    #
    # Asserted on the **pairs**, not on the registration: a silo can register and
    # then fail to enumerate, which is the failure this file exists to catch. A
    # pair carrying the SQLAlchemy silo in either side means the connector
    # opened, reflected, enumerated and got profiled.
    sqlalchemy_silo = fixture["sqlalchemy_silo"]
    sqlalchemy_pairs = sum(
        1
        for item in items
        if sqlalchemy_silo in (item.get("left", {}).get("silo"), item.get("right", {}).get("silo"))
    )
    report.check(
        f"SQLAlchemy connector enumerated and profiled ({sqlalchemy_silo})",
        sqlalchemy_pairs > 0,
        "no candidate pair named that silo, so it registered but never produced a "
        "column: reflection or enumeration failed silently",
    )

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

    # --- the same set, measured the way the API measures it -----------------
    #
    # D-07 recorded a disagreement and left it in a document: this tool counts
    # *the writer created the entry*, and `/api/artifacts` counts *the entry has
    # an artefact in it*. Both were right for their own question, so neither was
    # "fixed" — but a manual gate that prints `[OK]` about a folder the product's
    # own API calls missing is a gate that certifies the wrong thing at the moment
    # somebody reads it. Both conditions are now named, and the empty ones are
    # printed as a `[NOTE]` **next to the `[OK]`** rather than in a document.
    declared = [name for name in produced if name.endswith("/")]
    hollow = [
        name for name in declared
        if _artefact_present(out_dir, name) and not _artefact_has_content(out_dir, name)
    ]
    for name in hollow:
        report.note(
            f"{len(produced)} entries declared; {name} present but empty — "
            "/api/artifacts reports it as missing, and the API is the one a screen reads"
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
    print(f"  partial catalogues : {len(report.unreadable)} silo(s) with unreadable tables")
    print(f"  SQLAlchemy path    : {sqlalchemy_pairs} pair(s) via {sqlalchemy_silo} (label 'sqlite',")
    print("                       same as the native silo: the label names the database, not the connector)")
    print("                       scope: connector + schema enumeration + a real read; NOT postgres/mysql SQL")
    print(f"  silos              : {len(registered)}")
    print(f"  candidate pairs    : {pairs['total']}")
    print(f"  graph nodes/edges  : {len(graph['nodes'])} / {len(graph['edges'])}")
    print(f"  cross-engine edges : {cross}")
    print(f"  bridges            : {len(graph['bridges'])}")
    print(f"  artefact entries   : {len(produced)}")
    print(f"  declared but empty : {len(hollow)} ({', '.join(hollow) or 'none'})")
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


def _artefact_has_content(out_dir: Path, name: str) -> bool:
    """Whether a declared directory artefact holds at least one artefact.

    The second half of D-07. ``_artefact_present`` answers *did the writer create
    the entry*, which is what the declared-set check needs; this answers *is
    there anything in it to show an operator*, which is the rule `/api/artifacts`
    applies and the reason it reports an empty ``translation_tables/`` as a
    missing group. Two questions, two answers, both printed.
    """
    if not name.endswith("/"):
        return (out_dir / name).is_file()
    directory = out_dir / name.rstrip("/")
    if not directory.is_dir():
        return False
    return any(entry.is_file() for entry in directory.iterdir())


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
