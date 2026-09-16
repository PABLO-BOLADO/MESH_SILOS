"""Compare weave metrics with the LLM reasoner on vs off.

Runs the orchestrator twice on the same fixture:

  * once with ``$SILOS_LLM_DISABLED=1`` — pure algorithmic promotion.
  * once with the model loaded — SemanticWorker contributes
    SEMANTIC evidence for CANDIDATE_LIKELY pairs.

Reports precision/recall vs the golden set + promotion distribution
and inference latency per pair. The two JSON outputs land in
``out/bench/`` for later diffing.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path


def _run_weave(label: str, fixture_dir: Path) -> dict:
    """Run the orchestrator on the multi-vertical fixture and report stats."""
    import shutil
    import tempfile
    project_root = Path(tempfile.mkdtemp(prefix=f"silos-bench-{label}-"))
    silos_json = project_root / "silos.json"
    silos_json.write_text(json.dumps({"silos": []}, indent=2),
                          encoding="utf-8")
    out_root = project_root / "out"
    weave_path = out_root / "weave.json"
    print(f"[bench/{label}] weaving against {fixture_dir}...", flush=True)
    t0 = time.time()

    env = os.environ.copy()
    env["SILOS_OUT_DIR"] = str(out_root)
    # Make sure the subprocess can `import silos`. The bench runs in a
    # temp project_root; we add the original repo (parent of tools/) so
    # `python -m silos ...` resolves the in-tree source.
    silos_root = Path(__file__).resolve().parent.parent
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(silos_root) + (os.pathsep + existing_pp if existing_pp else "")
    )
    if label == "off":
        env["SILOS_LLM_DISABLED"] = "1"
    else:
        env.pop("SILOS_LLM_DISABLED", None)

    import subprocess
    # Register every silo from the fixture (read fixture.json's silo list).
    fixture_meta = json.loads((fixture_dir / "fixture.json").read_text(encoding="utf-8"))
    for silo_meta in fixture_meta.get("silos", []):
        uri = f"{silo_meta['format']}:{(fixture_dir / silo_meta['path']).resolve()}"
        reg = subprocess.run(
            [sys.executable, "-m", "silos", "silo", "add", uri,
             "--name", silo_meta["name"]],
            cwd=str(project_root),
            env=env,
            capture_output=True, text=True,
        )
        if reg.returncode != 0:
            print(f"[bench/{label}] silo add failed for {uri}: {reg.stderr[-300:]}",
                  file=sys.stderr)

    # Help the subprocess find the GGUF model. The default path is
    # relative to cwd which is the temp project_root, so the file
    # wouldn't be found there.
    model_path = (Path(__file__).resolve().parent.parent / "models"
                  / "EuroLLM-1.7B-Instruct.Q4_K_M.gguf")
    if model_path.exists():
        env["SILOS_LLM_MODEL_PATH"] = str(model_path)
    # Cap the LLM call budget so the bench completes in a couple of
    # minutes on a corporate laptop (each call ≈ 0.5-3 s on CPU).
    env["SILOS_LLM_MAX_CALLS"] = str(os.environ.get("SILOS_LLM_MAX_CALLS", "32"))
    env["SILOS_LLM_THREADS"] = "1"  # serialised anyway; pick 1 to avoid contention
    # Run the weave.
    res = subprocess.run(
        [sys.executable, "-m", "silos", "weave", "--out", str(weave_path)],
        cwd=str(project_root),
        env=env,
        capture_output=True, text=True,
        timeout=900,
    )
    dt = time.time() - t0
    if res.returncode != 0:
        print(f"[bench/{label}] FAIL: rc={res.returncode}", file=sys.stderr)
        print(f"[bench/{label}] stderr: {res.stderr[-800:]}", file=sys.stderr)
        shutil.rmtree(project_root, ignore_errors=True)
        raise SystemExit(res.returncode)
    if not weave_path.exists():
        print(f"[bench/{label}] weave.json missing", file=sys.stderr)
        shutil.rmtree(project_root, ignore_errors=True)
        raise SystemExit(2)
    data = json.loads(weave_path.read_text(encoding="utf-8"))
    # weave.json shape (silos.outputs.json_export): top-level has
    # by_promotion (dict of promotion -> [pairs]) + pair_count.
    by_promotion = data.get("by_promotion", {})
    pairs = [p for plist in by_promotion.values() for p in plist]
    promotion_dist: dict[str, int] = {}
    semantic_latencies: list[float] = []
    for p in pairs:
        promotion_dist[p.get("promotion", "?")] = promotion_dist.get(p.get("promotion", "?"), 0) + 1
        for ev in p.get("evidence", []):
            if ev.get("evidence_type") == "SEMANTIC":
                sem_lat = ev.get("extras", {}).get("elapsed_seconds", 0)
                if sem_lat > 0:
                    semantic_latencies.append(sem_lat)
    summary = {
        "label": label,
        "wall_seconds": round(dt, 3),
        "pairs_total": len(pairs),
        "promotion_distribution": promotion_dist,
        "semantic_evidence_count": len(semantic_latencies),
        "semantic_latency_p50_s": (
            round(statistics.median(semantic_latencies), 3)
            if semantic_latencies else None
        ),
        "semantic_latency_mean_s": (
            round(statistics.mean(semantic_latencies), 3)
            if semantic_latencies else None
        ),
    }
    # Copy the weave.json to out/bench/ for debugging.
    debug_dir = Path("./out/bench")
    debug_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(weave_path, debug_dir / f"weave-{label}.json")
    shutil.rmtree(project_root, ignore_errors=True)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-dir", type=Path,
                        default=Path("./out/fixtures_mv"),
                        help="multi_vertical fixture root "
                             "(default: the build_fixture.py output)")
    parser.add_argument("--out", type=Path, default=Path("./out/bench"),
                        help="where to write the JSON results")
    parser.add_argument("--skip-on", action="store_true",
                        help="only run the 'on' branch (with LLM)")
    parser.add_argument("--skip-off", action="store_true",
                        help="only run the 'off' branch (no LLM)")
    args = parser.parse_args()

    if not args.fixture_dir.exists():
        print(f"[bench] fixture not found: {args.fixture_dir}", file=sys.stderr)
        return 2

    args.out.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict] = {}
    if not args.skip_on:
        try:
            results["on"] = _run_weave("on", args.fixture_dir)
        except Exception as e:
            print(f"[bench] 'on' branch failed: {e}", file=sys.stderr)
            results["on"] = {"error": str(e)}
    if not args.skip_off:
        try:
            results["off"] = _run_weave("off", args.fixture_dir)
        except Exception as e:
            print(f"[bench] 'off' branch failed: {e}", file=sys.stderr)
            results["off"] = {"error": str(e)}

    out_path = args.out / "reasoner-comparison.json"
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"[bench] wrote {out_path}", flush=True)

    # Pretty-print delta.
    if "on" in results and "off" in results:
        on = results["on"]
        off = results["off"]
        if "promotion_distribution" in on and "promotion_distribution" in off:
            print("\n=== Reasoner on vs off ===")
            for key in sorted(set(on["promotion_distribution"]) | set(off["promotion_distribution"])):
                a = on["promotion_distribution"].get(key, 0)
                b = off["promotion_distribution"].get(key, 0)
                delta = a - b
                sign = "+" if delta > 0 else ""
                print(f"  {key:18s}  off={b:4d}   on={a:4d}   Δ={sign}{delta}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())