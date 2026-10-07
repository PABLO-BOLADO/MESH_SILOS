"""Count by evidence_type."""

import json
import sys
from collections import Counter

path = sys.argv[1] if len(sys.argv) > 1 else "out/bench/weave-on.json"
data = json.load(open(path))

c = Counter()
total_pairs = 0
pairs_with_evidence = 0
for promo, plist in data["by_promotion"].items():
    for p in plist:
        total_pairs += 1
        ev = p.get("evidence", [])
        if ev:
            pairs_with_evidence += 1
        for e in ev:
            c[e.get("evidence_type", "?")] += 1

print(f"total pairs: {total_pairs}")
print(f"pairs with evidence: {pairs_with_evidence}")
print("evidence_type counts:")
for k, v in c.most_common():
    print(f"  {k}: {v}")

if c:
    sample = next(iter(data["by_promotion"].values()))[0]
    print(f"\nFirst pair evidence keys: {[list(e.keys()) for e in sample.get('evidence', [])][:2]}")
