"""Realistic probe — run weave on/off against the multi_vertical fixture.

This script:
  1. Registers every silo from out/fixtures_mv
  2. Runs the weaver twice (with model on, then off)
  3. Reports how many SEMANTIC evidence entries actually land
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

#: Repository root, derived rather than hard-coded. This used to be a
#: literal absolute path into one developer's home directory, which broke
#: the moment anyone else cloned it.
PROJECT = Path(__file__).resolve().parents[1]
os.chdir(PROJECT)
sys.path.insert(0, str(PROJECT))
os.environ.setdefault("MESH_AUTH_RATELIMIT_DISABLE", "1")
os.environ.setdefault("MESH_CSRF_DISABLE", "1")
os.environ.setdefault("PYTHONPATH", str(PROJECT))
os.environ.setdefault("MESH_LLM_MODEL_PATH", str(PROJECT / "models" / "EuroLLM-1.7B-Instruct.Q4_K_M.gguf"))
os.environ.setdefault("MESH_LLM_MAX_CALLS", "4")

PY = str(PROJECT / ".venv" / "Scripts" / "python.exe")
FIX = (PROJECT / "out" / "fixtures_mv").resolve()


def run(label: str) -> int:
    """Launch mesh_silos weave in a temp project and return SEMANTIC evidence count."""
    project = Path(tempfile.mkdtemp(prefix=f"probe-{label}-"))
    (project / "mesh_silos.json").write_text('{"silos": []}', encoding="utf-8")
    # Register every silo.
    fixture_meta = json.loads((FIX / "fixture.json").read_text(encoding="utf-8"))
    for s in fixture_meta["silos"]:
        uri = f"{s['format']}:{FIX / s['path']}"
        subprocess.run(
            [PY, "-m", "mesh_silos", "silo", "add", uri, "--name", s["name"]],
            cwd=str(project),
            check=True,
            capture_output=True,
        )
    weave_path = project / "out" / "weave.json"
    env = {**os.environ}
    if label == "off":
        env["MESH_LLM_DISABLED"] = "1"
    else:
        env.pop("MESH_LLM_DISABLED", None)
    res = subprocess.run(
        [PY, "-m", "mesh_silos", "weave", "--out", str(weave_path)],
        cwd=str(project),
        env=env,
        capture_output=True,
        text=True,
    )
    print(f"[{label}] rc={res.returncode}")
    if res.returncode != 0:
        print(res.stderr[-400:])
        return -1
    data = json.loads(weave_path.read_text(encoding="utf-8"))
    sem = 0
    for promo, plist in data["by_promotion"].items():
        for p in plist:
            for ev in p.get("evidence", []):
                if ev.get("type") == "SEMANTIC":
                    sem += 1
    total = sum(len(v) for v in data["by_promotion"].values())
    return total, sem


print("=== OFF ===")
print(run("off"))
print("\n=== ON (max_calls=4) ===")
print(run("on"))
