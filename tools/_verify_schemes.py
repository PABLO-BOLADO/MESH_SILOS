"""Every registered scheme must open a real file of that shape.

v0.7.9. The registry advertised 22 schemes; four of them —
``tsv``, ``jsonl``, ``ndjson``, ``pq`` — could not open anything,
because each connector's ``_strip`` only removed its own prefix and
the alias leaked into the path (``FileNotFoundError: tsv:C:\\a.csv``).

This writes a real file per alias and opens it through the registry.
"""
import csv
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")
import silos_mesh.connectors  # noqa: F401,E402  - registers every scheme
from silos_mesh.connectors import open_silo  # noqa: E402

td = Path(tempfile.mkdtemp(prefix="alias-"))
fails = []


def check(label, cond, detail=""):
    print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
    if not cond:
        if detail:
            print(f"         {detail}")
        fails.append(label)


# A .tsv
tsv = td / "a.tsv"
with tsv.open("w", encoding="utf-8", newline="") as f:
    w = csv.writer(f, delimiter="\t")
    w.writerow(["nif", "nombre"])
    w.writerow(["12345678A", "ana"])

# A .jsonl / .ndjson
for name in ("a.jsonl", "a.ndjson"):
    p = td / name
    p.write_text(
        json.dumps({"nif": "12345678A", "nombre": "ana"}) + "\n"
        + json.dumps({"nif": "23456789B", "nombre": "luis"}) + "\n",
        encoding="utf-8")

# A .csv and a .json for the canonical prefixes
csvp = td / "a.csv"
with csvp.open("w", encoding="utf-8", newline="") as f:
    w = csv.writer(f)
    w.writerow(["nif", "nombre"])
    w.writerow(["12345678A", "ana"])

jsonp = td / "a.json"
jsonp.write_text(json.dumps([{"nif": "12345678A", "nombre": "ana"}]),
                 encoding="utf-8")

# A .parquet and a .pq
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

table = pa.table({"nif": ["12345678A"], "nombre": ["ana"]})
parq = td / "a.parquet"
pq.write_table(table, parq)
pqp = td / "a.pq"
pq.write_table(table, pqp)

CASES = [
    ("tsv", tsv, "nif"),
    ("csv", csvp, "nif"),
    ("file+csv", csvp, "nif"),
    ("jsonl", td / "a.jsonl", "nif"),
    ("ndjson", td / "a.ndjson", "nif"),
    ("json", jsonp, "nif"),
    ("parquet", parq, "nif"),
    ("pq", pqp, "nif"),
]

for scheme, path, col in CASES:
    try:
        c = open_silo(f"{scheme}:{path}", "alias")
        assets = c.assets()
        cols = list(assets[0].columns)
        vals = list(c.values(assets[0].name, col)) if col in cols else []
        c.close()
        check(f"{scheme}: opens a {path.suffix} file",
              bool(assets) and bool(vals),
              f"assets={len(assets)} cols={cols} vals={vals}")
    except Exception as e:
        check(f"{scheme}: opens a {path.suffix} file", False,
              f"{type(e).__name__}: {e}")

print()
if fails:
    print("FAILURES: " + ", ".join(fails))
    raise SystemExit(1)
print("EVERY REGISTERED SCHEME OPENS ITS FILE")