"""Smoke test every connector against the synthetic_bank + public_data fixtures.

For each connector we:
  1. Open the asset (the URI matches the registry factory scheme).
  2. Enumerate assets, then columns.
  3. Read the first 3 rows of every column.
  4. Report rows×columns, sample values, and any error.

This is NOT an audit — it's a fast green/red check that the
in-process connector stack still recognises the file shapes we
generated. Output is JSON-friendly (also pretty on stdout).

Run after regenerating fixtures to verify nothing in the connector
stack regressed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Make `silos` importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Connector factories self-register on import — pull them in so
# ``open_silo`` knows how to build a ``csv:`` or ``xlsx:`` URI.
import silos.connectors.csv_connector  # noqa: E402, F401
import silos.connectors.json_connector  # noqa: E402, F401
import silos.connectors.sqlite_connector  # noqa: E402, F401
import silos.connectors.parquet_connector  # noqa: E402, F401
import silos.connectors.xlsx_connector  # noqa: E402, F401

from silos.connectors.registry import open_silo  # noqa: E402


FIXTURES = [
    # synthetic_bank
    ("sqlite", r"{root}\synthetic_bank\customers_es.sqlite", "customers_es (synth)"),
    ("sqlite", r"{root}\synthetic_bank\customers_pt.sqlite", "clientes_pt (synth)"),
    ("csv",    r"{root}\synthetic_bank\crm_export.csv",     "crm_export (synth)"),
    ("csv",    r"{root}\synthetic_bank\branches.csv",       "branches (synth)"),
    ("json",   r"{root}\synthetic_bank\kyc_records.json",   "kyc_records (synth)"),
    ("parquet",r"{root}\synthetic_bank\accounts.parquet",   "accounts (synth)"),
    # public_data
    ("xlsx",   r"{root}\public_data\hospitales.xlsx",       "hospitales (public)"),
    ("xlsx",   r"{root}\public_data\ine_poblacion.xlsx",    "ine_poblacion (public)"),
    ("csv",    r"{root}\public_data\aeat_declaraciones.csv", "aeat_declaraciones (public)"),
    ("json",   r"{root}\public_data\aemet_observaciones.json", "aemet_observaciones (public)"),
    ("sqlite", r"{root}\public_data\ine_censo.sqlite",      "ine_censo (public)"),
    ("parquet",r"{root}\public_data\uci_bank_marketing.parquet", "uci_bank_marketing (public)"),
]


def _probe(label: str, uri: str, fmt: str) -> dict:
    out = {"label": label, "uri": uri, "format": fmt, "status": "unknown"}
    try:
        c = open_silo(uri, name=label)
    except Exception as e:
        out["status"] = "open_failed"
        out["error"] = f"{type(e).__name__}: {e}"
        return out
    try:
        assets = list(c.assets())
        asset_summary = []
        for asset in assets:
            cols = list(asset.columns)
            samples = {}
            for col in cols:
                vals = list(c.values(asset.name, col))
                samples[col] = [str(v)[:32] for v in vals[:3]]
            asset_summary.append({
                "name": asset.name,
                "columns": cols,
                "first_3_samples": samples,
            })
        out["status"] = "ok"
        out["assets"] = asset_summary
        out["n_assets"] = len(assets)
    except Exception as e:
        out["status"] = "probe_failed"
        out["error"] = f"{type(e).__name__}: {e}"
    finally:
        try:
            c.close()
        except Exception:
            pass
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path,
                        default=Path("./out"))
    parser.add_argument("--out", type=Path,
                        default=Path("./out/connector-smoke.json"))
    args = parser.parse_args()
    root = args.root.resolve()

    results = []
    for fmt, template, label in FIXTURES:
        uri = template.format(root=root)
        # On Windows, registry factories expect a URI like "csv:...".
        full = f"{fmt}:{uri}"
        results.append(_probe(label, full, fmt))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2, ensure_ascii=False),
                        encoding="utf-8")

    # Pretty-print summary table to stdout.
    print(f"{'status':10s}  {'format':8s}  {'assets':6s}  {'columns':7s}  label")
    print("-" * 70)
    n_ok = 0
    for r in results:
        st = r["status"]
        if st == "ok":
            n_ok += 1
            n_assets = r.get("n_assets", 0)
            n_cols = sum(len(a["columns"]) for a in r.get("assets", []))
            print(f"{st:10s}  {r['format']:8s}  {n_assets:6d}  {n_cols:7d}  {r['label']}")
        else:
            print(f"{st:10s}  {r['format']:8s}  {'?':6s}  {'?':7s}  {r['label']}  err={r.get('error', '?')[-80:]}")
    print(f"\n{n_ok}/{len(results)} connectors passed")
    print(f"detailed JSON: {args.out}")
    return 0 if n_ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
