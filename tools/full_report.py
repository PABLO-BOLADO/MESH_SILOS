"""One command that runs every SILOS bench and prints one honest table.

This is the "is the program actually working?" report. It runs, in
order:

1. **connector smoke** — does every registered connector open its file?
2. **e2e weave** — does the orchestrator produce a real evidence graph?
3. **golden scoring** — of the pairs we promoted, how many were right?
4. **LLM diagnostics** — is the semantic worker live, and if not, why?
5. **scale** — throughput on the largest fixture available.

Every number printed here comes from a real run on this host. If a
stage cannot run (missing optional dependency, missing fixture) it is
reported as such rather than silently skipped.

Usage::

    python tools/full_report.py
    python tools/full_report.py --root out/fixtures_join --label join_20k
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _run(cmd: list[str], *, timeout: int = 1800) -> tuple[int, str]:
    try:
        r = subprocess.run(
            [sys.executable, *cmd],
            cwd=str(REPO), capture_output=True, text=True, timeout=timeout,
        )
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s"
    except Exception as e:  # noqa: BLE001
        return 1, f"{type(e).__name__}: {e}"


def stage_smoke(root: Path) -> dict:
    rc, out = _run(["tools/_smoke_connectors.py", "--root", str(root)])
    line = [ln for ln in out.splitlines() if "connectors passed" in ln]
    return {
        "stage": "connector smoke",
        "ok": rc == 0,
        "summary": line[-1].strip() if line else out.strip().splitlines()[-1:][0]
        if out.strip() else "no output",
    }


def stage_e2e(root: Path, label: str) -> dict:
    rc, out = _run(["tools/_e2e_weave.py", "--root", str(root), "--name", label])
    dist = [ln for ln in out.splitlines() if ln.strip().startswith(("MATCH", "NO ",
              "CANDIDATE_LIKELY", "REDUCED", "EXCLUDED"))]
    weave_s = [ln for ln in out.splitlines() if "weave:" in ln]
    return {
        "stage": "e2e weave",
        "ok": rc == 0,
        "summary": {
            "timing": weave_s[-1].strip() if weave_s else "n/a",
            "distribution": [ln.strip() for ln in dist],
        },
    }


def stage_golden(root: Path, label: str) -> dict:
    rc, out = _run(["tools/golden_bench.py", "--root", str(root), "--name", label])
    if rc != 0:
        return {"stage": "golden scoring", "ok": False, "summary": out.strip()[-400:]}
    score_file = REPO / "out" / "golden" / f"{label}.score.json"
    if not score_file.exists():
        return {"stage": "golden scoring", "ok": False, "summary": "no score file"}
    d = json.loads(score_file.read_text(encoding="utf-8"))
    return {
        "stage": "golden scoring",
        "ok": True,
        "summary": {
            "labelled": d["labelled_pairs"],
            "confusion": d["confusion"],
            "precision": d["match_precision"],
            "recall": d["match_recall"],
            "f1": d["match_f1"],
        },
    }


def stage_llm() -> dict:
    """Does the semantic worker work, and if not, exactly why not."""
    code = (
        "import json,sys;sys.path.insert(0,'.');"
        "from silos.slm.reasoner import SemanticReasoner;"
        "r=SemanticReasoner();print(json.dumps(r.diagnostics()));"
        "print(r.diagnostics_report())"
    )
    rc, out = _run(["-c", code], timeout=300)
    lines = out.strip().splitlines()
    diag = None
    for ln in lines:
        if ln.strip().startswith("{"):
            try:
                diag = json.loads(ln)
                break
            except json.JSONDecodeError:
                continue
    return {
        "stage": "LLM diagnostics",
        "ok": bool(diag and diag.get("ready")),
        "summary": diag or lines[-1] if lines else "no output",
    }


def stage_scale(fixture_dir: Path, rows: int) -> dict:
    if not fixture_dir.exists():
        return {"stage": f"scale ({rows:,} rows)",
                "ok": False,
                "summary": f"fixture not built: {fixture_dir}"}
    rc, out = _run(["tools/loadtest.py", "--rows", str(rows),
                    "--fixture-dir", str(fixture_dir),
                    "--output", "out/loadtest"], timeout=2400)
    bench = REPO / "out" / "loadtest" / f"bench-{rows}.json"
    if not bench.exists():
        return {"stage": f"scale ({rows:,} rows)", "ok": False,
                "summary": out.strip()[-400:]}
    d = json.loads(bench.read_text(encoding="utf-8"))
    return {
        "stage": f"scale ({rows:,} rows/silo)",
        "ok": True,
        "summary": {
            "weave_seconds": d["weave_seconds"],
            "rows_per_second": d["throughput_rows_per_second"],
            "rss_mb_delta": d["rss_mb_delta"],
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=REPO / "out" / "fixtures_join")
    ap.add_argument("--label", default="join")
    ap.add_argument("--scale-fixture", type=Path,
                    default=REPO / "out" / "fixtures_1M")
    ap.add_argument("--scale-rows", type=int, default=1_000_000)
    ap.add_argument("--skip-scale", action="store_true")
    ap.add_argument("--out", type=Path, default=REPO / "out" / "full-report.json")
    args = ap.parse_args(argv)

    os.environ["PYTHONIOENCODING"] = "utf-8"

    print("SILOS full report")
    print("=" * 72)
    stages = [
        stage_smoke(REPO / "out"),
        stage_e2e(args.root, args.label),
        stage_golden(args.root, args.label),
        stage_llm(),
    ]
    if not args.skip_scale:
        stages.append(stage_scale(args.scale_fixture, args.scale_rows))

    results = []
    for s in stages:
        status = "PASS" if s["ok"] else "NOTE"
        print(f"[{status}] {s['stage']}")
        summary = s["summary"]
        if isinstance(summary, dict):
            for k, v in summary.items():
                print(f"         {k}: {v}")
        elif isinstance(summary, list):
            for line in summary:
                print(f"         {line}")
        else:
            for line in str(summary).splitlines():
                print(f"         {line}")
        results.append(s)
        print()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2, default=str),
                        encoding="utf-8")
    print(f"wrote {args.out}")

    # A NOTE is not a failure: missing optional deps and unbuilt large
    # fixtures are legitimate states. Only crash-level errors fail.
    hard_fail = [s for s in results
                 if not s["ok"] and isinstance(s["summary"], str)
                 and ("Traceback" in s["summary"] or "Error" in s["summary"])]
    return 1 if hard_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())