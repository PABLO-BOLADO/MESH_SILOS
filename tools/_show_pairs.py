"""Print the actual promoted + vetoed pairs from a weave report."""
import json
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "out/golden/join_20k.weave.json"
w = json.load(open(path, encoding="utf-8"))
pairs = [p for plist in w["by_promotion"].values() for p in plist]

print("=== MATCH promoted ===")
for p in pairs:
    if p["promotion"] != "MATCH":
        continue
    vo = next((e for e in p["evidence"]
               if e["evidence_type"] == "VALUE_OVERLAP"), None)
    j = vo["extras"]["jaccard"] if vo else "-"
    left = f'{p["left"]["silo"]}.{p["left"]["column"]}'
    right = f'{p["right"]["silo"]}.{p["right"]["column"]}'
    types = sorted({e["evidence_type"] for e in p["evidence"]})
    print(f"  {left:34s} -> {right:34s} jaccard={j}  {types}")

print()
print("=== vetoed by VALUE_DISJOINT (first 6) ===")
n = 0
for p in pairs:
    vd = next((e for e in p["evidence"]
               if e["evidence_type"] == "VALUE_DISJOINT"), None)
    if not vd or n >= 6:
        continue
    n += 1
    left = f'{p["left"]["silo"]}.{p["left"]["column"]}'
    right = f'{p["right"]["silo"]}.{p["right"]["column"]}'
    reason = vd["extras"].get("reason", "disjoint_enums")
    print(f"  {left:34s} -> {right:34s} promo={p['promotion']:16s} {reason}")