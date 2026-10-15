"""Synthetic bank fixture for MESH_SILOS Sprint 1.

Six silos, all referring to the same fictional retail customers across
ES + PT:

  1. customers_es      — SQLite   (primary source of truth)
  2. customers_pt      — SQLite   (PT sibling, different columns)
  3. crm_export        — CSV      (CRM dump)
  4. kyc_records       — JSON     (KYC provider export)
  5. accounts          — Parquet  (core banking)
  6. branches          — CSV      (branch directory)

The fixture is DETERMINISTIC. Re-running this script yields bit-for-bit
identical artefacts so the demo, the tests and the audit log stay
stable across machines.

Identifiers shared across silos:

  * email      — 5 silos overlap on customer emails
  * phone      — 3 silos overlap on customer phones
  * dni / nif  — 4 silos overlap on national IDs (NIF_ES ↔ NIF_PT)
  * iban       — 2 silos overlap on IBANs (customer ↔ account)
  * branch_id  — 2 silos overlap on branch identifiers

No payroll columns, no GDPR Art. 9 columns, no synthetic text
containing real personal data. All PII is clearly fictional.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import string
from pathlib import Path
from random import Random

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "pyarrow is required to build the synthetic fixture. "
        "Install with `uv pip install pyarrow` or run `make fixtures`."
    ) from exc


# ---------------------------------------------------------------------------
# Deterministic data generation. No randomness that can drift across runs.
# ---------------------------------------------------------------------------

SEED = 20260116
N_CUSTOMERS = 60
N_BRANCHES = 8


_FIRSTS = [
    "Ana", "Bruno", "Carla", "Diego", "Eva", "Filipe", "Gala", "Helena",
    "Ivan", "Joana", "Kiko", "Lara", "Mateo", "Nora", "Olga", "Pedro",
    "Quino", "Rita", "Sofia", "Tomas", "Uxia", "Vera", "Xurxo", "Yara",
    "Zoe", "Aaron", "Belen", "Cesar", "Dora", "Eloy",
]
_LASTS = [
    "Alonso", "Barros", "Carvalho", "Dominguez", "Esteves", "Ferreira",
    "Goncalves", "Henriques", "Iglesias", "Jimenez", "Kowalski", "Loureiro",
    "Marques", "Nogueira", "Oliveira", "Pereira", "Queiros", "Ribeiro",
    "Santos", "Teixeira", "Urbano", "Vieira", "Xavier", "Yanez", "Zamora",
]
_BRANCH_CITIES = [
    ("MAD", "Madrid",   "ES"),
    ("BCN", "Barcelona","ES"),
    ("VLC", "Valencia", "ES"),
    ("SVQ", "Sevilla",  "ES"),
    ("OPO", "Porto",    "PT"),
    ("LIS", "Lisboa",   "PT"),
    ("FNC", "Funchal",  "PT"),
    ("VGO", "Vigo",     "ES"),
]
_SEGMENTS = ["retail", "premium", "wealth", "smb"]


def _dni_es(rng: Random) -> str:
    """8 digits + 1 letter (NIF_ES). Letters follow the official table
    but we don't enforce checksum here — this is a fixture, not a real
    tax authority."""
    digits = "".join(str(rng.randint(0, 9)) for _ in range(8))
    letter = string.ascii_uppercase[rng.randint(0, 22)]
    return f"{digits}{letter}"


def _nif_pt(rng: Random) -> str:
    """9 digits, optionally ending in a check-letter; we keep digits only."""
    return "".join(str(rng.randint(0, 9)) for _ in range(9))


def _iban_es(rng: Random) -> str:
    body = "".join(str(rng.randint(0, 9)) for _ in range(20))
    return f"ES{body}"


def _iban_es_for(rng: Random, n: int) -> list[str]:
    return [_iban_es(rng) for _ in range(n)]


def _phone(rng: Random) -> str:
    """E.164 with +34 prefix; +351 also valid for PT but we keep +34 for
    simplicity. Sample must remain above 80% numeric and ≤16 chars."""
    body = "".join(str(rng.randint(0, 9)) for _ in range(9))
    return f"+34{body}"


def _email(rng: Random, first: str, last: str) -> str:
    domain = rng.choice(["example-bank.example", "synthetic-bank.example"])
    return f"{first.lower()}.{last.lower()}@{domain}"


def _fixture_path(root: Path, *parts: str) -> Path:
    p = root.joinpath(*parts)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------
# Build.
# ---------------------------------------------------------------------------


def build(out_dir: Path) -> dict[str, list[str]]:
    """Build the six silos under ``out_dir``. Returns the asset list."""

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    rng = Random(SEED)

    # ---- shared universe -------------------------------------------------
    customers: list[dict[str, str]] = []
    for i in range(N_CUSTOMERS):
        first = _FIRSTS[i % len(_FIRSTS)]
        last = _LASTS[(i * 7) % len(_LASTS)]
        dni = _dni_es(rng)
        nif_pt = _nif_pt(rng)
        phone = _phone(rng)
        email = _email(rng, first, last)
        iban = _iban_es(rng)
        branch = _BRANCH_CITIES[i % N_BRANCHES][0]
        customers.append({
            "first": first, "last": last,
            "dni": dni, "nif_pt": nif_pt,
            "phone": phone, "email": email,
            "iban": iban, "branch": branch,
        })

    # ---- 1. customers_es (SQLite) ---------------------------------------
    es_path = _fixture_path(out_dir, "customers_es.sqlite")
    if es_path.exists():
        es_path.unlink()
    es_conn = sqlite3.connect(es_path)
    es_conn.execute(
        """
        CREATE TABLE customers_es (
            id            TEXT PRIMARY KEY,
            dni           TEXT NOT NULL,
            nombre        TEXT NOT NULL,
            email         TEXT NOT NULL,
            telefono      TEXT NOT NULL,
            iban          TEXT NOT NULL,
            fecha_alta    TEXT NOT NULL,
            segmento      TEXT NOT NULL,
            sucursal      TEXT NOT NULL
        )
        """
    )
    for idx, c in enumerate(customers):
        es_conn.execute(
            "INSERT INTO customers_es VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"ES-{idx:05d}",
                c["dni"],
                f"{c['first']} {c['last']}",
                c["email"],
                c["phone"],
                c["iban"],
                f"20{rng.randint(15, 24):02d}-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}",
                rng.choice(_SEGMENTS),
                c["branch"],
            ),
        )
    es_conn.commit()
    es_conn.close()

    # ---- 2. customers_pt (SQLite, sibling) -------------------------------
    pt_path = _fixture_path(out_dir, "customers_pt.sqlite")
    if pt_path.exists():
        pt_path.unlink()
    pt_conn = sqlite3.connect(pt_path)
    pt_conn.execute(
        """
        CREATE TABLE clientes_pt (
            id_cliente    TEXT PRIMARY KEY,
            nif           TEXT NOT NULL,
            nome          TEXT NOT NULL,
            email         TEXT NOT NULL,
            telefone      TEXT NOT NULL,
            iban          TEXT NOT NULL,
            data_registo  TEXT NOT NULL
        )
        """
    )
    for idx, c in enumerate(customers):
        pt_conn.execute(
            "INSERT INTO clientes_pt VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                f"PT-{idx:05d}",
                c["nif_pt"],
                f"{c['first']} {c['last']}",
                c["email"],
                c["phone"],
                c["iban"],
                f"20{rng.randint(15, 24):02d}-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}",
            ),
        )
    pt_conn.commit()
    pt_conn.close()

    # ---- 3. crm_export (CSV) ---------------------------------------------
    crm_path = _fixture_path(out_dir, "crm_export.csv")
    with crm_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["customer_code", "contact_email", "contact_phone", "contact_nif"])
        for idx, c in enumerate(customers):
            w.writerow([
                f"CRM-{idx:05d}",
                c["email"],
                c["phone"],
                c["dni"],
            ])

    # ---- 4. kyc_records (JSON) -------------------------------------------
    kyc_path = _fixture_path(out_dir, "kyc_records.json")
    kyc_payload = {
        "version": 1,
        "records": [
            {
                "subject_id": f"KYC-{idx:05d}",
                "doc_number": c["dni"],
                "email_contact": c["email"],
                "phone_e164": c["phone"],
                "country_residence": "ES",
                "pep_flag": False,
            }
            for idx, c in enumerate(customers)
        ],
    }
    kyc_path.write_text(json.dumps(kyc_payload, indent=2), encoding="utf-8")

    # ---- 5. accounts (Parquet) -------------------------------------------
    ac_path = _fixture_path(out_dir, "accounts.parquet")
    table = pa.table({
        "account_id": pa.array([f"ACCT-{idx:05d}" for idx in range(N_CUSTOMERS)], type=pa.string()),
        "customer_dni": pa.array([c["dni"] for c in customers], type=pa.string()),
        "iban": pa.array([c["iban"] for c in customers], type=pa.string()),
        "balance_eur": pa.array(
            [round(rng.uniform(100.0, 50000.0), 2) for _ in range(N_CUSTOMERS)],
            type=pa.float64(),
        ),
        "open_date": pa.array(
            [f"20{rng.randint(15, 24):02d}-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}"
             for _ in range(N_CUSTOMERS)],
            type=pa.string(),
        ),
    })
    pq.write_table(table, ac_path)

    # ---- 6. branches (CSV) -----------------------------------------------
    br_path = _fixture_path(out_dir, "branches.csv")
    with br_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["branch_id", "branch_name", "country_iso", "manager_email"])
        for code, name, country in _BRANCH_CITIES:
            w.writerow([
                code,
                f"{name} Branch",
                country,
                f"manager.{code.lower()}@synthetic-bank.example",
            ])

    # v0.8.21: this used to be a hand-written dict that listed five files
    # while six were on disk -- `customers_pt.sqlite` was built and never
    # reported, so a consumer reading the manifest would silently skip a
    # whole silo. The manifest is now derived from what was actually
    # written, so it cannot drift again.
    by_format: dict[str, list[str]] = {}
    for path in sorted(out_dir.iterdir()):
        if not path.is_file():
            continue
        fmt = path.suffix.lstrip(".").lower()
        by_format.setdefault(fmt, []).append(path.name)
    return by_format


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = build(args.out_dir)
    print(json.dumps({"out_dir": str(args.out_dir), "assets": manifest}, indent=2))


if __name__ == "__main__":
    main()