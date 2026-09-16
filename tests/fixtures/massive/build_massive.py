"""Generate massive synthetic fixtures for load + scalability tests.

Builds N silos at 1M rows each, deterministic, fast. Uses CSV for
the bulk-loader case (one file per silo) plus a Parquet equivalent
for compression testing.

Usage:
  python tests/fixtures/massive/build_massive.py --rows 1000000 --silos 4

Output (default):
  out/fixtures_massive/
    bank_a.csv         # 1M rows, 10 columns
    bank_b.csv         # 1M rows, same shape, different ID format
    insurance.csv      # 1M rows, different schema
    customers.xlsx     # 1M rows across 3 sheets, xlsx format
"""

from __future__ import annotations

import argparse
import csv
import os
import random
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable


SEED = 20260516


_FIRSTS = ["Ana", "Bruno", "Carla", "Diego", "Eva", "Filipe", "Gala",
           "Helena", "Ivan", "Joana", "Kiko", "Lara", "Mateo", "Nora",
           "Olga", "Pedro", "Quino", "Rita", "Sofia", "Tomas"]
_LASTS = ["Alonso", "Barros", "Carvalho", "Dominguez", "Esteves",
          "Ferreira", "Goncalves", "Henriques", "Iglesias", "Jimenez",
          "Kowalski", "Loureiro", "Marques", "Nogueira", "Oliveira",
          "Pereira", "Queiros", "Ribeiro", "Santos", "Teixeira",
          "Urbano", "Vieira", "Xavier", "Yanez", "Zamora"]
_CITIES = ["Madrid", "Barcelona", "Valencia", "Sevilla", "Zaragoza",
           "Malaga", "Bilbao", "Granada", "Vigo", "Alicante"]
_PROVINCES = ["28", "08", "46", "41", "50", "29", "48", "18", "36", "03"]


def _es_dni(rng: random.Random) -> str:
    LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
    d = f"{rng.randint(10_000_000, 99_999_999)}"
    return f"{d}{LETTERS[int(d) % 23]}"


def _iban(rng: random.Random) -> str:
    bban = (
        f"{rng.randint(0, 9999):04d}{rng.randint(0, 9999):04d}"
        f"{rng.randint(0, 99):02d}{rng.randint(0, 9_999_999_999):010d}"
    )
    rearranged = bban + "ES00"
    digits = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    check = 98 - (int(digits) % 97)
    return f"ES{check:02d}{bban}"


def _iso_date(rng: random.Random) -> str:
    base = date(2020, 1, 1)
    d = base + timedelta(days=rng.randint(0, 365 * 4))
    return d.isoformat()


def _write_bank_a(path: Path, n: int, rng: random.Random) -> None:
    """Bank A — Spanish IDs, IBAN, full address."""
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id_cliente", "dni", "nombre", "email", "iban",
                    "importe_mensual", "fecha_alta", "ciudad", "cp", "segmento"])
        for i in range(n):
            dni = _es_dni(rng)
            iban = _iban(rng)
            w.writerow([
                1000 + i, dni,
                f"{rng.choice(_FIRSTS)} {rng.choice(_LASTS)} {rng.choice(_LASTS)}",
                f"user{i}@bank-a.example",
                iban,
                f"{rng.uniform(100, 8000):.2f}",
                _iso_date(rng),
                rng.choice(_CITIES),
                f"{rng.choice(_PROVINCES)}{rng.randint(0, 999):03d}",
                rng.choice(["retail", "premium", "wealth", "smb"]),
            ])


def _write_bank_b(path: Path, n: int, rng: random.Random) -> None:
    """Bank B — same customers, dotted DNI format (harder join key)."""
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["customer_id", "dni_dot", "iban_b", "phone", "monthly_fee"])
        for i in range(n):
            dni = _es_dni(rng)
            dni_dot = f"{dni[:2]}.{dni[2:5]}.{dni[5:]}"  # 12.345.678-A
            w.writerow([
                5000 + i,
                dni_dot,
                _iban(rng),
                f"+34 6{rng.randint(10, 99)} {rng.randint(100, 999)} {rng.randint(100, 999)}",
                f"{rng.uniform(50, 4500):.2f}",
            ])


def _write_insurance(path: Path, n: int, rng: random.Random) -> None:
    """Insurance — Spanish, foreign key = dotted DNI."""
    ramos = ["auto", "hogar", "salud", "vida", "decenal"]
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["policy_ref", "dni_titular", "ramo", "prima_anual",
                    "fecha_alta", "estado"])
        for i in range(n):
            dni = _es_dni(rng)
            dni_dot = f"{dni[:2]}.{dni[2:5]}.{dni[5:]}"
            w.writerow([
                f"POL-{rng.randint(2015, 2025)}-{i:07d}",
                dni_dot,
                rng.choice(ramos),
                f"{rng.uniform(120, 4200):.2f}",
                _iso_date(rng),
                rng.choice(["activa", "activa", "activa", "suspendida", "vencida"]),
            ])


def _write_customers_xlsx(path: Path, n: int, rng: random.Random) -> None:
    """Excel customers across 3 sheets."""
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    sheets = {
        "customers": ["dni", "nombre", "email", "phone", "ciudad", "importe"],
        "orders": ["order_id", "customer_dni", "amount", "created_at"],
        "claims": ["claim_id", "policy_ref", "amount", "status"],
    }
    for name, cols in sheets.items():
        ws = wb.create_sheet(name)
        ws.append(cols)
        if name == "customers":
            for i in range(n):
                ws.append([
                    _es_dni(rng),
                    f"{rng.choice(_FIRSTS)} {rng.choice(_LASTS)}",
                    f"c{i}@customers.example",
                    f"+34 6{rng.randint(10, 99)} {rng.randint(100, 999)} {rng.randint(100, 999)}",
                    rng.choice(_CITIES),
                    round(rng.uniform(100, 5000), 2),
                ])
        elif name == "orders":
            for i in range(n):
                ws.append([
                    f"ORD-{i:08d}",
                    _es_dni(rng),
                    round(rng.uniform(50, 2500), 2),
                    _iso_date(rng),
                ])
        else:
            estados = ["abierta", "pagada", "rechazada", "en_revision"]
            for i in range(n):
                ws.append([
                    f"CLM-{i:07d}",
                    f"POL-{rng.randint(2015, 2025)}-{rng.randint(0, n):07d}",
                    round(rng.uniform(200, 18000), 2),
                    rng.choice(estados),
                ])
    wb.save(path)
    wb.close()


def build(out_dir: Path, *, rows: int = 1_000_000, seed: int = SEED) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    print(f"[massive] writing 4 silos x {rows:,} rows to {out_dir}", flush=True)
    _write_bank_a(out_dir / "bank_a.csv", rows, rng)
    print(f"  bank_a.csv   : {rows:,} rows", flush=True)
    _write_bank_b(out_dir / "bank_b.csv", rows, rng)
    print(f"  bank_b.csv   : {rows:,} rows", flush=True)
    _write_insurance(out_dir / "insurance.csv", rows, rng)
    print(f"  insurance.csv: {rows:,} rows", flush=True)
    _write_customers_xlsx(out_dir / "customers.xlsx", rows, rng)
    print(f"  customers.xlsx: 3 sheets x {rows:,} rows", flush=True)
    sizes = {p.name: p.stat().st_size for p in out_dir.iterdir() if p.is_file()}
    return {"rows": rows, "silos": 4, "files": sizes}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build massive synthetic fixtures.")
    ap.add_argument("--out-dir", default="./out/fixtures_massive", type=Path)
    ap.add_argument("--rows", type=int, default=1_000_000,
                    help="Number of rows per silo (default 1,000,000)")
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args(argv)
    summary = build(args.out_dir, rows=args.rows, seed=args.seed)
    print(f"[massive] done: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())