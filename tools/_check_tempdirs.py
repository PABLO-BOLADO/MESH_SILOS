"""Count semantic evidence in temp bench dirs."""

import glob
import json
import os
import tempfile

#: This used to glob a literal absolute path into one developer's temp
#: directory, so it silently matched nothing on every other machine. The
#: scratch root is now resolved from the environment, defaulting to the
#: platform temp dir the bench scripts actually use.
_TEMP = os.environ.get("SILOS_BENCH_TEMP_ROOT") or tempfile.gettempdir()

for f in glob.glob(f"{_TEMP}/silos-bench-on-*/out/weave.json"):
    try:
        with open(f, encoding="utf-8") as fh:
            data = json.load(fh)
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
