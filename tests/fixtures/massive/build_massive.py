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


def _write_bank_a(path: Path, n: int, rng: random.Random,
                  dnis: list[str] | None = None) -> None:
    """Bank A — Spanish IDs, IBAN, full address.

    v0.6.0: accepts a pre-generated DNI pool so several silos can model
    the *same* customers. Without a shared pool every silo invents its
    own DNIs, there is nothing to join, and the fixture cannot measure
    recall — only that nothing crashes.
    """
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id_cliente", "dni", "nombre", "email", "iban",
                    "importe_mensual", "fecha_alta", "ciudad", "cp", "segmento"])
        for i in range(n):
            dni = dnis[i] if dnis else _es_dni(rng)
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


def _write_bank_b(path: Path, n: int, rng: random.Random,
                  dnis: list[str] | None = None) -> None:
    """Bank B — same customers, dotted DNI format (harder join key).

    With a shared ``dnis`` pool this column is genuinely joinable to
    ``bank_a.dni``; the dotted formatting makes the match non-trivial.
    """
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["customer_id", "dni_dot", "iban_b", "phone", "monthly_fee"])
        for i in range(n):
            dni = dnis[i] if dnis else _es_dni(rng)
            dni_dot = f"{dni[:2]}.{dni[2:5]}.{dni[5:]}"  # 12.345.678-A
            w.writerow([
                5000 + i,
                dni_dot,
                _iban(rng),
                f"+34 6{rng.randint(10, 99)} {rng.randint(100, 999)} {rng.randint(100, 999)}",
                f"{rng.uniform(50, 4500):.2f}",
            ])


def _write_insurance(path: Path, n: int, rng: random.Random,
                     dnis: list[str] | None = None) -> None:
    """Insurance — Spanish, foreign key = dotted DNI."""
    ramos = ["auto", "hogar", "salud", "vida", "decenal"]
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["policy_ref", "dni_titular", "ramo", "prima_anual",
                    "fecha_alta", "estado"])
        for i in range(n):
            dni = dnis[i] if dnis else _es_dni(rng)
            dni_dot = f"{dni[:2]}.{dni[2:5]}.{dni[5:]}"
            w.writerow([
                f"POL-{rng.randint(2015, 2025)}-{i:07d}",
                dni_dot,
                rng.choice(ramos),
                f"{rng.uniform(120, 4200):.2f}",
                _iso_date(rng),
                rng.choice(["activa", "activa", "activa", "suspendida", "vencida"]),
            ])


def _write_customers_xlsx(path: Path, n: int, rng: random.Random,
                          dnis: list[str] | None = None) -> None:
    """Excel customers across 3 sheets.

    v0.6.0: uses ``openpyxl.Workbook(write_only=True)``. The normal
    (non-streaming) builder keeps every cell in an in-memory object
    graph, which made a 1M-row sheet take ~20 minutes and gigabytes of
    RAM. ``write_only`` appends rows to disk as they are produced, so
    the same 1M-row sheet builds in roughly a minute with flat memory
    usage.
    """
    import openpyxl

    wb = openpyxl.Workbook(write_only=True)

    sheets = {
        "customers": ["dni", "nombre", "email", "phone", "ciudad", "importe"],
        "orders": ["order_id", "customer_dni", "amount", "created_at"],
        "claims": ["claim_id", "policy_ref", "amount", "status"],
    }
    for name, cols in sheets.items():
        ws = wb.create_sheet(name)
        # write_only worksheets need an explicit header append.
        ws.append(cols)
        if name == "customers":
            for i in range(n):
                ws.append([
                    dnis[i] if dnis else _es_dni(rng),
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
                    dnis[i] if dnis else _es_dni(rng),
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


def build(out_dir: Path, *, rows: int = 1_000_000, seed: int = SEED,
          shared_entities: bool = True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    # v0.6.0: a single DNI pool shared by every silo. This is what makes
    # the fixture a *joinability* benchmark rather than a crash test:
    # with shared entities, ``bank_a.dni`` and ``bank_b.dni_dot`` hold
    # the same values, so a working matcher must find them and recall
    # becomes measurable.
    pool_size = rows if shared_entities else 0
    dnis = [_es_dni(rng) for _ in range(pool_size)] if pool_size else None
    if dnis:
        print(f"[massive] shared DNI pool: {pool_size:,} customers",
              flush=True)
    print(f"[massive] writing 4 silos x {rows:,} rows to {out_dir}", flush=True)
    _write_bank_a(out_dir / "bank_a.csv", rows, rng, dnis)
    print(f"  bank_a.csv   : {rows:,} rows", flush=True)
    _write_bank_b(out_dir / "bank_b.csv", rows, rng, dnis)
    print(f"  bank_b.csv   : {rows:,} rows", flush=True)
    _write_insurance(out_dir / "insurance.csv", rows, rng, dnis)
    print(f"  insurance.csv: {rows:,} rows", flush=True)
    _write_customers_xlsx(out_dir / "customers.xlsx", rows, rng, dnis)
    print(f"  customers.xlsx: 3 sheets x {rows:,} rows", flush=True)
    sizes = {p.name: p.stat().st_size for p in out_dir.iterdir() if p.is_file()}
    return {
        "rows": rows,
        "silos": 4,
        "shared_entities": shared_entities,
        "files": sizes,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build massive synthetic fixtures.")
    ap.add_argument("--out-dir", default="./out/fixtures_massive", type=Path)
    ap.add_argument("--rows", type=int, default=1_000_000,
                    help="Number of rows per silo (default 1,000,000)")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--no-shared-entities", action="store_true",
                    help="legacy behaviour: every silo invents its own "
                         "identifiers, so nothing is joinable")
    args = ap.parse_args(argv)
    summary = build(args.out_dir, rows=args.rows, seed=args.seed,
                    shared_entities=not args.no_shared_entities)
    print(f"[massive] done: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())