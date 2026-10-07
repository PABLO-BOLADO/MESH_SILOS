"""Count semantic evidence in temp bench dirs."""

import glob
import json

for f in glob.glob(r"C:/Users/josep/AppData/Local/Temp/silos-bench-on-*/out/weave.json"):
    try:
        data = json.load(open(f))
    except Exception as e:
        print(f"{f} -> error: {e}")
        continue
    n_sem = 0
    pairs_with_sem = []
    for promo, plist in data.get("by_promotion", {}).items():
        for p in plist:
            for ev in p.get("evidences", []):
                if ev.get("type") == "SEMANTIC":
                    n_sem += 1
                    if len(pairs_with_sem) < 3:
                        pairs_with_sem.append(
                            (
                                promo,
                                p.get("left", {}).get("column"),
                                p.get("right", {}).get("column"),
                                ev.get("extras", {}),
                            )
                        )
    print(f"{f} -> {n_sem} SEMANTIC")
    for p in pairs_with_sem:
        print(f"   {p}")
