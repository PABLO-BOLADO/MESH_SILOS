"""A8: every route, provoked — does it distinguish empty from unreadable? (BACK-B5)

Run: ``python tools/_audit_route_failures.py``

## The question this answers

The audit's own thesis, stated in the plan: *a route that answers ``[]`` when it
could not read is a P1*. This tool provokes the failure for every read route in
``mesh_silos/backend/app.py`` and records the status and the body, so the answer
is a measurement rather than an opinion about the code.

## Method

A real woven project (through the CLI, not a hand-written ``weave.json``), then
each route is asked four questions in turn:

1. **happy** — everything present;
2. **corrupt** — ``weave.json`` / ``candidates.json`` replaced with ``{`` ;
3. **absent** — the file deleted;
4. **unknown** — a slug or name that was never registered;
5. **traversal** — a name with ``..`` in it.

The three verdicts a route can earn, and all three are answers:

* ``distinguishes`` — a typed error, or a field that separates the cases.
* ``cannot-fail`` — the state is in memory; there is no read to fail.
* ``AMBIGUOUS`` — ``[]``/``{}``/``null`` indistinguishable from "there is none".
  These go to the report's P1 list.

## Why the corpus is a real weave

A hand-written manifest produces an empty graph, an empty graph makes every route
return its empty answer, and every route then looks ambiguous for the same
reason — the fixture, not the product. BACK-B3 lost a contract test to exactly
that and left the note in ``test_graph_contract.py``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]


def _build(root: Path) -> dict[str, Path]:
    """A real two-silo weave through the CLI, plus the out directory."""
    data, project = root / "data", root / "project"
    data.mkdir(parents=True, exist_ok=True)
    project.mkdir(parents=True, exist_ok=True)
    dnis = [f"{i:08d}A" for i in range(1, 21)]
    (data / "clientes.csv").write_text(
        "dni,nombre\n" + "\n".join(f"{d},Cliente {i}" for i, d in enumerate(dnis, 1)) + "\n",
        encoding="utf-8")
    (data / "crm.csv").write_text(
        "dni,segmento\n"
        + "\n".join(f"{d},{'premium' if i % 2 else 'basico'}" for i, d in enumerate(dnis, 1))
        + "\n",
        encoding="utf-8")

    env = {**os.environ, "MESH_LLM_DISABLED": "1", "MESH_DATA_ROOT": str(data),
           "MESH_DATA_ROOTS": str(data)}
    for name in ("clientes", "crm"):
        done = subprocess.run(
            [sys.executable, "-m", "mesh_silos", "silo", "add", str(data / f"{name}.csv"),
             "--name", name, "--project", str(project)],
            cwd=str(REPO), env=env, capture_output=True, text=True, timeout=600)
        assert done.returncode == 0, done.stdout + done.stderr
    out = project / "out"
    done = subprocess.run(
        [sys.executable, "-m", "mesh_silos", "weave", "--project", str(project),
         "--out", str(out / "weave.json")],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, done.stdout + done.stderr
    done = subprocess.run(
        [sys.executable, "-m", "mesh_silos", "export", "--project", str(project),
         "--from", str(out / "weave.json"), "--out-dir", str(out)],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, done.stdout + done.stderr
    return {"data": data, "project": project, "out": out}


def run() -> dict[str, Any]:
    root = Path(tempfile.mkdtemp(prefix="b5-routes-"))
    for key in [k for k in os.environ if k.startswith("MESH_")]:
        os.environ.pop(key)
    os.environ.update({
        "MESH_AUTH_MODE": "local",
        "MESH_AUTH_RATELIMIT_DISABLE": "1",
        "MESH_API_SECRET": "b5-routes-secret-not-for-production",
        "MESH_LLM_DISABLED": "1",
        "MESH_CSRF_DISABLE": "1",
        "MESH_BOOTSTRAP_USER": "",
        "MESH_BOOTSTRAP_PASSWORD": "",
    })
    project = _build(root)
    os.environ.update({
        "MESH_DATA_ROOT": str(project["data"]),
        "MESH_DATA_ROOTS": str(project["data"]),
        "MESH_PROJECT_ROOT": str(project["project"]),
        "MESH_OUT_DIR": str(project["out"]),
        "MESH_AUTH_DB": str(root / "auth.sqlite"),
        "MESH_INTAKE_DIR": str(root / "intake"),
        "MESH_API_AUDIT_LOG": str(root / ".silos" / "api-audit.jsonl"),
    })

    from fastapi.testclient import TestClient

    import mesh_silos.backend.app as app_mod

    app_mod.hydrate_project_state()
    store = app_mod._user_store
    try:
        store.create_user("b5_routes", "b5-routes-pw-01", "steward")
    except Exception:  # noqa: BLE001
        pass
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/api/auth/token", json={"username": "b5_routes",
                                        "password": "b5-routes-pw-01"})
    assert r.status_code == 200, (r.status_code, r.text)
    auth = {"Authorization": "Bearer " + r.json()["access_token"]}

    out = project["out"]
    weave = out / "weave.json"
    candidates = out / "candidates.json"
    saved = {p: p.read_bytes() for p in (weave, candidates) if p.is_file()}

    def get(path: str, **kwargs) -> dict[str, Any]:
        resp = c.get(path, headers=auth, **kwargs)
        body = resp.text
        # Two routes carry the *explanation* of the others' failure modes, so
        # their payloads are kept whole: truncating them to 300 characters cut
        # the very rows the question is about (`/api/health/routes`) and the keys
        # whose presence or absence is the answer (`/api/compliance`).
        keep = 8000 if path in (
            "/api/health/routes", "/api/compliance", "/api/artifacts",
        ) else 300
        return {"status": resp.status_code, "body": body[:keep],
                "len": len(resp.content)}

    findings: dict[str, Any] = {"routes": {}}

    read_routes = [
        "/api/overview", "/api/silos", "/api/silos/no-such-silo/assets",
        "/api/pairs", "/api/graph", "/api/audit", "/api/jobs",
        "/api/jobs/no-such-job", "/api/compliance", "/api/artifacts",
        "/api/health/routes", "/api/intake/capabilities", "/air-gap",
        "/version", "/healthz", "/api/auth/users",
        "/api/artifacts/../../../etc/passwd",
        "/api/compliance/dpia.md",
    ]

    findings["routes"]["happy"] = {p: get(p) for p in read_routes}

    # --- corrupt: valid JSON replaced with an unparseable byte.
    for path in (weave, candidates):
        if path.is_file():
            path.write_text("{", encoding="utf-8")
    app_mod.hydrate_project_state()
    findings["routes"]["corrupt_json"] = {
        p: get(p) for p in ("/api/overview", "/api/silos", "/api/pairs",
                            "/api/graph", "/api/artifacts", "/api/health/routes")
    }

    # --- absent: both files deleted, and the whole out/ directory with them.
    for path in (weave, candidates):
        path.unlink(missing_ok=True)
    app_mod.hydrate_project_state()
    findings["routes"]["absent_files"] = {
        p: get(p) for p in ("/api/overview", "/api/silos", "/api/pairs",
                            "/api/graph", "/api/artifacts", "/api/health/routes")
    }

    shutil.rmtree(out, ignore_errors=True)
    app_mod.hydrate_project_state()
    findings["routes"]["absent_out_dir"] = {
        p: get(p) for p in ("/api/overview", "/api/artifacts", "/api/compliance",
                            "/api/compliance/DPIA.md", "/api/health/routes")
    }

    # restore
    out.mkdir(parents=True, exist_ok=True)
    for path, blob in saved.items():
        path.write_bytes(blob)
    app_mod.hydrate_project_state()

    # --- the write routes' refusals, so the table has both directions.
    findings["writes"] = {
        "review_bad_pair_key": c.post("/api/review",
            json={"pair_key": "nope", "decision": "accept"}, headers=auth).status_code,
        "review_bad_decision": c.post("/api/review",
            json={"pair_key": "a<->b", "decision": "maybe"}, headers=auth).status_code,
        "direction_bad_value": c.post("/api/pairs/direction",
            json={"pair_key": "a<->b", "direction": "many"},
            headers=auth).status_code,
        "silo_bad_scheme": c.post("/api/silos",
            json={"name": "x", "uri": "ftp://elsewhere/x"}, headers=auth).status_code,
        "silo_outside_root": c.post("/api/silos",
            json={"name": "y", "uri": "csv:/etc/passwd"}, headers=auth).status_code,
    }
    return findings


def report(findings: dict[str, Any]) -> None:
    print("=" * 78)
    print("A8  every read route, provoked")
    print("=" * 78)
    for scenario, rows in findings["routes"].items():
        print(f"\n-- {scenario} " + "-" * (60 - len(scenario)))
        for path, result in rows.items():
            print(f"  {path:42s} {result['status']:3d}  {result['len']:6d}B  "
                  f"{result['body'][:70]!r}")
    print("\n-- write routes: refusals " + "-" * 40)
    for name, status in findings["writes"].items():
        print(f"  {name:42s} {status:3d}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    findings = run()
    if args.json:
        print(json.dumps(findings, indent=2, default=str))
    else:
        report(findings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
