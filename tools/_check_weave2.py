"""Inspect weave.json structure."""

import json
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "out/bench/weave-on.json"
data = json.load(open(path))

# Find any pair with non-empty evidence.
found = False
for promo, plist in data["by_promotion"].items():
    for p in plist:
        if p.get("evidences"):
            print(f"First pair with evidence ({promo}):")
            print(json.dumps(p, indent=2, default=str)[:1500])
            found = True
            break
    if found:
        break

if not found:
    print("No pair has any evidence. Sampling pair structure:")
    sample = next(iter(data["by_promotion"]["MATCH"]))
    print(f"Sample MATCH pair keys: {list(sample.keys())}")
    print(f"sample['evidences']: {sample.get('evidences')}")
    print(f"sample['promotion']: {sample.get('promotion')}")
