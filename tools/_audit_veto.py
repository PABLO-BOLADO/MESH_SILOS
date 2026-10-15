"""Audit which pairs the VALUE_DISJOINT veto touches on a fixture."""

import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

td = Path(tempfile.mkdtemp(prefix="veto-audit-"))
env = {**os.environ, "PYTHONPATH": str(REPO)}
r = subprocess.run(
    [sys.executable, "-m", "mesh_silos", "verify", "--out-dir", str(td / "run")],
    cwd=str(REPO),
    env=env,
    capture_output=True,
    text=True,
)
print("verify rc:", r.returncode)

w = json.loads((td / "run" / "weave.json").read_text(encoding="utf-8"))
pairs = [p for plist in w["by_promotion"].values() for p in plist]

reasons = Counter()
would_be_candidate = []
for p in pairs:
    types = {e["evidence_type"] for e in p.get("evidence", [])}
    vd = next((e for e in p.get("evidence", []) if e["evidence_type"] == "VALUE_DISJOINT"), None)
    if not vd:
        continue
    reason = vd["extras"].get("reason", "disjoint_enums")
    reasons[reason] += 1
    # How many mediums did this pair have besides the veto?
    mediums = [
        e["evidence_type"]
        for e in p.get("evidence", [])
        if e["evidence_type"] in ("DISTRIBUTION", "PATTERN", "TEMPORAL", "EMBEDDING")
    ]
    if len(mediums) >= 2:
        would_be_candidate.append(
            {
                "left": f"{p['left']['silo']}.{p['left']['asset']}.{p['left']['column']}",
                "right": f"{p['right']['silo']}.{p['right']['asset']}.{p['right']['column']}",
                "promotion": p["promotion"],
                "mediums": mediums,
                "reason": reason,
                "cardinality": (vd["extras"].get("left_cardinality"), vd["extras"].get("right_cardinality")),
            }
        )

print("\nveto reasons:", dict(reasons))
print(f"\npairs vetoed that had >=2 mediums (would have been CANDIDATE_LIKELY): {len(would_be_candidate)}")
for x in would_be_candidate[:15]:
    print(f"  {x['left']:44s} -> {x['right']:44s}")
    print(f"      mediums={x['mediums']} reason={x['reason']} card={x['cardinality']}")

# Also show what the veto-free pipeline would have produced.
print("\n--- promotion without the veto (recomputed) ---")
dist = Counter()
for p in pairs:
    evs = p.get("evidence", [])
    types = [e["evidence_type"] for e in evs]
    if "EXCLUSION" in types:
        promo = "EXCLUDED"
    elif "SPECIAL" in types:
        promo = "REDUCED"
    elif any(t in ("IDENTIFIER", "LATERAL_2HOP", "FRAMEWORK_GUIDED", "FK_STRUCTURAL", "VALUE_OVERLAP") for t in types):
        promo = "MATCH"
    elif sum(1 for t in types if t in ("DISTRIBUTION", "EMBEDDING", "TEMPORAL", "PATTERN")) >= 2:
        promo = "CANDIDATE_LIKELY"
    else:
        promo = "NO"
    dist[promo] += 1
print(dict(dist))
