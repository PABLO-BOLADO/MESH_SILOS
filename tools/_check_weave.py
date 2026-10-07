"""Count SEMANTIC evidence in a saved weave.json."""

import json
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "out/bench/weave-on.json"
data = json.load(open(path))
n_sem = 0
total_ev = 0
keys_seen = set()
for promo, plist in data.get("by_promotion", {}).items():
    for p in plist:
        for ev in p.get("evidence", []):
            keys_seen.update(ev.keys())
            if ev.get("evidence_type") == "SEMANTIC":
                n_sem += 1
                if n_sem <= 5:
                    print(
                        f"  {p['left']['column']}<->{p['right']['column']}: "
                        f"verdict={ev['extras']['verdict']} "
                        f"conf={ev['extras']['confidence']} "
                        f"t={ev['extras']['elapsed_seconds']}s"
                    )
            total_ev += 1
print(f"total SEMANTIC: {n_sem}")
print(f"total evidence records: {total_ev}")
print(f"total pairs: {sum(len(v) for v in data['by_promotion'].values())}")
print("promotion_distribution: {k: len(v) for k, v in data['by_promotion'].items()}")
print(f"evidence keys seen: {sorted(keys_seen)}")
