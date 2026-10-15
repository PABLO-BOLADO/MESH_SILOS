"""Reproduce the SLM-dataset integration test's exact flow and report
why the UNCERTAIN label disappeared."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tests.fixtures.multi_vertical.build_fixture import build  # noqa: E402

td = Path(tempfile.mkdtemp(prefix="mesh_silos-mv-"))
fx = td / "fx"
man = build(fx)

pr = td / "proj"
pr.mkdir()
(pr / "mesh_silos.json").write_text(json.dumps({"silos": []}, indent=2), encoding="utf-8")

env = {**os.environ, "PYTHONPATH": str(REPO), "MESH_OUT_DIR": str(pr / "out"), "MESH_LLM_DISABLED": "1"}

for s in man["silos"]:
    uri = f"{s['format']}:{(fx / s['path']).resolve()}"
    r = subprocess.run(
        [sys.executable, "-m", "mesh_silos", "silo", "add", uri, "--name", s["name"]],
        cwd=str(pr),
        env=env,
        capture_output=True,
        text=True,
    )
    if r.returncode:
        print("silo add FAILED:", s["name"], r.stderr[-300:])

r = subprocess.run(
    [sys.executable, "-m", "mesh_silos", "weave", "--out", str(pr / "out" / "weave.json")],
    cwd=str(pr),
    env=env,
    capture_output=True,
    text=True,
)
print("weave rc:", r.returncode)
if r.returncode:
    print(r.stderr[-600:])
    raise SystemExit(1)

w = json.loads((pr / "out" / "weave.json").read_text(encoding="utf-8"))
print("promotion:", {k: len(v) for k, v in w["by_promotion"].items()})

from collections import Counter  # noqa: E402

c = Counter()
vetoed_candidate = 0
for plist in w["by_promotion"].values():
    for p in plist:
        types = {e["evidence_type"] for e in p.get("evidence", [])}
        for e in p.get("evidence", []):
            c[e["evidence_type"]] += 1
        if "VALUE_DISJOINT" in types and p["promotion"] == "NO":
            vetoed_candidate += 1
print("evidence types:", dict(c))
print("pairs vetoed to NO:", vetoed_candidate)

train = td / "train"
r = subprocess.run(
    [
        sys.executable,
        "-m",
        "mesh_silos",
        "train",
        "dataset",
        "--weave",
        str(pr / "out" / "weave.json"),
        "--out",
        str(train),
        "--per-label",
        "100",
    ],
    env=env,
    capture_output=True,
    text=True,
    cwd=str(REPO),
)
print("train rc:", r.returncode, r.stderr[-300:] if r.returncode else "")
mf = train / "manifest.json"
if mf.exists():
    m = json.loads(mf.read_text())
    print("manifest per_label:", m.get("per_label"))
    print("manifest total:", m.get("total"))
