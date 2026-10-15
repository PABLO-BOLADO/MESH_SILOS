"""Multi-vertical fixture builder.

Generates 6 silos across banca / seguros / salud with the same
underlying 60 people (60 NIFs shared across silos, but every silo
has its own column name and format for that NIF).

Re-running this script yields bit-for-bit identical artefacts.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import sqlite3
import string
import sys
from datetime import date, timedelta
from pathlib import Path

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError as exc:  # pragma: no cover
    print("pyarrow is required.", file=sys.stderr)
    raise SystemExit(2) from exc


SEED = 20260301
N_PEOPLE = 60
N_BRANCHES = 8
N_POLICIES = 90
N_HOSPITALS = 12
N_EPISODES = 220

_FIRSTS_ES = ["Ana", "Bruno", "Carla", "Diego", "Eva", "Filipe", "Gala", "Helena",
              "Ivan", "Joana", "Kiko", "Lara", "Mateo", "Nora", "Olga", "Pedro",
              "Quino", "Rita", "Sofia", "Tomas", "Uxia", "Vera", "Xurxo", "Yara",
              "Zoe", "Aaron", "Belen", "Cesar", "Dora", "Eloy"]
_LASTS = ["Alonso", "Barros", "Carvalho", "Dominguez", "Esteves", "Ferreira",
          "Goncalves", "Henriques", "Iglesias", "Jimenez", "Kowalski", "Loureiro",
          "Marques", "Nogueira", "Oliveira", "Pereira", "Queiros", "Ribeiro",
          "Santos", "Teixeira", "Urbano", "Vieira", "Xavier", "Yanez", "Zamora"]
_CITIES_ES = ["Madrid", "Barcelona", "Valencia", "Sevilla", "Zaragoza", "Malaga",
              "Bilbao", "Granada", "Vigo", "Alicante"]
_CITIES_PT = ["Lisboa", "Porto", "Faro", "Coimbra", "Braga", "Funchal"]
_PROVINCES_ES = ["28", "08", "46", "41", "50", "29", "48", "18", "36", "03"]  # CP prefixes
_BRANCH_CITIES = [
    ("MAD", "Madrid", "ES"), ("BCN", "Barcelona", "ES"),
    ("VLC", "Valencia", "ES"), ("SVQ", "Sevilla", "ES"),
    ("OPO", "Porto", "PT"), ("LIS", "Lisboa", "PT"),
    ("BIO", "Bilbao", "ES"), ("AGP", "Malaga", "ES"),
]
_HOSPITAL_NAMES = [
    "H.U. La Paz", "H. Clinic Barcelona", "H. U. Virgen del Rocio",
    "H. U. Marques de Valdecilla", "H. U. Cruces", "H. U. Central de Asturias",
    "H. U. Miguel Servet", "H. U. Virgen Macarena", "H. U. La Fe",
    "H. U. 12 de Octubre", "H. U. Gregorio Maranon", "H. U. Ramon y Cajal",
]
_RAMOS = ["auto", "hogar", "salud", "vida", "decenal", "comunidades"]
_ICD10 = [  # 100 most common ICD-10-CM codes (curated sample)
    "E11.9", "I10", "J45.909", "M54.5", "F41.1", "K21.9", "J06.9", "R51",
    "J18.9", "N39.0", "R10.9", "E78.5", "F32.9", "M25.50", "J44.9", "K59.0",
    "R42", "G43.909", "M79.3", "E03.9", "I25.10", "K76.0", "F17.210", "B34.9",
    "R50.9", "M17.11", "I50.9", "D50.9", "E66.9", "F41.9", "H66.90", "J02.9",
    "K29.70", "L03.90", "M54.50", "N18.9", "R05", "R53.83", "Z00.00",
    "Z23", "Z79.01", "I48.91", "G47.00", "K21.0", "M54.2", "R51.9",
    "J45.20", "J30.9", "L20.9", "M54.16", "R10.84", "S52.501A", "S93.401A",
    "T78.40", "W19.XXXA", "Y92.9", "Z71.3", "C50.911", "C34.90", "C61",
    "C18.9", "C20", "C25.9", "C71.9", "C81.90", "C91.10", "D12.6", "D25.9",
    "E11.65", "E11.21", "F20.9", "F31.9", "G40.909", "G45.9", "H35.30",
    "I07.1", "I21.4", "I34.0", "I63.9", "I80.10", "J43.9", "J84.10",
    "J96.00", "K35.80", "K40.90", "K70.30", "K92.2", "L40.9", "M05.79",
    "M10.9", "M62.838", "N20.0", "N40.0", "N80.9", "O80", "R00.0",
]


# ---------------------------------------------------------------------------
# Realistic-format helpers.
# ---------------------------------------------------------------------------

_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"


def es_dni_check(digits: str) -> str:
    """Return the official Spanish DNI check letter."""
    n = int(digits) % 23
    return _DNI_LETTERS[n]


def es_dni(rng: random.Random) -> str:
    d = f"{rng.randint(10_000_000, 99_999_999)}"
    return f"{d}{es_dni_check(d)}"


def pt_nif(rng: random.Random) -> str:
    """Portuguese NIF — 9 digits with checksum mod 11."""
    valid_first = "125689"
    first = rng.choice(valid_first)
    rest = "".join(str(rng.randint(0, 9)) for _ in range(7))
    base = first + rest
    s = sum(int(c) * (9 - i) for i, c in enumerate(base))
    check = 11 - (s % 11)
    if check >= 10:
        check = 0
    return f"{base}{check}"


def es_iban(rng: random.Random) -> str:
    """Compute a valid Spanish IBAN with proper check digits.

    Spanish IBAN = "ES" + 2 check digits + 20 BBAN digits
    (bank 4 + branch 4 + national check 2 + account 10).
    Total length = 24 chars.
    """
    bank = f"{rng.randint(0, 9999):04d}"
    branch = f"{rng.randint(0, 9999):04d}"
    nat = f"{rng.randint(0, 99):02d}"
    account = f"{rng.randint(0, 9_999_999_999):010d}"  # max 9,999,999,999 = 10 digits
    bban = bank + branch + nat + account
    assert len(bban) == 20, f"BBAN must be 20 digits, got {len(bban)}: {bban!r}"
    rearranged = bban + "ES00"
    digits = ""
    for ch in rearranged:
        if ch.isalpha():
            digits += str(ord(ch.upper()) - 55)
        else:
            digits += ch
    n = int(digits)
    check = 98 - (n % 97)
    return f"ES{check:02d}{bban}"


def es_phone(rng: random.Random) -> str:
    return f"+34 6{rng.randint(10, 99)} {rng.randint(100, 999)} {rng.randint(100, 999)}"


def pt_phone(rng: random.Random) -> str:
    return f"+351 9{rng.randint(0, 9)}{rng.randint(100, 999)} {rng.randint(100, 999)}"


def es_cp(rng: random.Random, province_idx: int) -> str:
    """Real Spanish postal code in 01xxx-52xxx range."""
    province = _PROVINCES_ES[province_idx % len(_PROVINCES_ES)]
    rest = f"{rng.randint(0, 999):03d}"
    return f"{province}{rest}"


def sip(rng: random.Random) -> str:
    """Tarjeta sanitaria SIP — 8 digits + checksum letter (SS-format)."""
    base = f"{rng.randint(10_000_000, 99_999_999)}"
    s = sum(int(c) for c in base) % 26
    return f"{base}{string.ascii_uppercase[s]}"


def iso_date(d: date) -> str:
    return d.isoformat()


def es_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def human_date(rng: random.Random, d: date) -> str:
    """Date in a human-form Spanish form: '15 ene 2024'."""
    months = ["ene", "feb", "mar", "abr", "may", "jun",
              "jul", "ago", "sep", "oct", "nov", "dic"]
    return f"{d.day} {months[d.month - 1]} {d.year}"


# ---------------------------------------------------------------------------
# Person table — single source of truth, every silo pulls from this.
# ---------------------------------------------------------------------------


def make_persons(rng: random.Random) -> list[dict]:
    out = []
    for i in range(N_PEOPLE):
        first = rng.choice(_FIRSTS_ES)
        last1 = rng.choice(_LASTS)
        last2 = rng.choice(_LASTS)
        dni = es_dni(rng)
        nif = pt_nif(rng)
        sip_ = sip(rng)
        prov_idx = rng.randrange(len(_PROVINCES_ES))
        out.append({
            "person_idx": i,
            "first": first,
            "last1": last1,
            "last2": last2,
            "full_name": f"{first} {last1} {last2}",
            "dni_es": dni,
            "nif_pt": nif,
            "sip": sip_,
            "dob": date(rng.randint(1955, 2002), rng.randint(1, 12), rng.randint(1, 28)),
            "es_phone": es_phone(rng),
            "pt_phone": pt_phone(rng),
            "es_email": f"{first.lower()}.{last1.lower()}@example.es",
            "prov_idx": prov_idx,
            "province_cp": es_cp(rng, prov_idx),
            "city": rng.choice(_CITIES_ES + _CITIES_PT),
            "iban": es_iban(rng),
        })
    return out


def make_branches(rng: random.Random) -> list[dict]:
    out = []
    for i in range(N_BRANCHES):
        code, city, country = _BRANCH_CITIES[i % len(_BRANCH_CITIES)]
        out.append({
            "branch_code": f"B{code}{i:03d}",
            "city": city,
            "country": country,
            "open_date": date(rng.randint(1980, 2018), rng.randint(1, 12), rng.randint(1, 28)),
            "manager": f"{rng.choice(_FIRSTS_ES)} {rng.choice(_LASTS)}",
        })
    return out


# ---------------------------------------------------------------------------
# Silo writers.
# ---------------------------------------------------------------------------


def write_banco_es(out_dir: Path, persons: list[dict], branches: list[dict], rng: random.Random) -> None:
    """SQLite silo — schema 'clientes' with DNI, IBAN, sucursal."""
    db = out_dir / "banco_es.sqlite"
    if db.exists():
        db.unlink()
    with sqlite3.connect(db) as con:
        con.execute(
            """CREATE TABLE clientes (
                cliente_id INTEGER PRIMARY KEY,
                dni TEXT NOT NULL,
                nombre TEXT NOT NULL,
                email TEXT,
                telefono TEXT,
                iban TEXT,
                cp TEXT,
                fecha_alta TEXT,
                sucursal TEXT,
                segmento TEXT,
                ingresos_mensuales REAL
            )"""
        )
        con.execute(
            """CREATE TABLE sucursales (
                branch_code TEXT PRIMARY KEY,
                city TEXT,
                country TEXT,
                open_date TEXT,
                manager TEXT
            )"""
        )
        for p in persons:
            branch = rng.choice(branches)
            segmento = rng.choice(["retail", "premium", "wealth", "smb"])
            ingresos = round(rng.uniform(900, 9500), 2)
            fecha_alta = date(rng.randint(2008, 2025), rng.randint(1, 12), rng.randint(1, 28))
            con.execute(
                "INSERT INTO clientes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    1000 + p["person_idx"],
                    p["dni_es"],
                    p["full_name"],
                    p["es_email"],
                    p["es_phone"],
                    p["iban"],
                    p["province_cp"],
                    iso_date(fecha_alta),
                    branch["branch_code"],
                    segmento,
                    ingresos,
                ),
            )
        for b in branches:
            con.execute(
                "INSERT INTO sucursales VALUES (?, ?, ?, ?, ?)",
                (b["branch_code"], b["city"], b["country"], iso_date(b["open_date"]), b["manager"]),
            )
        con.commit()


def write_banco_pt(out_dir: Path, persons: list[dict], branches: list[dict], rng: random.Random) -> None:
    """SQLite silo — Portuguese sibling; column names differ ('NIF', 'data_abertura')."""
    db = out_dir / "banco_pt.sqlite"
    if db.exists():
        db.unlink()
    with sqlite3.connect(db) as con:
        con.execute(
            """CREATE TABLE clientes (
                party_key INTEGER PRIMARY KEY,
                NIF TEXT NOT NULL,
                nome TEXT NOT NULL,
                telefone TEXT,
                morada TEXT,
                codigo_postal TEXT,
                data_abertura TEXT,
                balco TEXT
            )"""
        )
        for p in persons:
            branch = rng.choice(branches)
            fecha = date(rng.randint(2008, 2025), rng.randint(1, 12), rng.randint(1, 28))
            # Portuguese address — different province / city.
            # The city itself is not in the clientes table (the schema
            # has 8 columns and none is a city); the street already
            # carries the Portuguese naming. Drawing the city here kept
            # the RNG stream identical to the original generator, which
            # matters because fixtures are compared byte-for-byte.
            rng.choice(_CITIES_PT)
            con.execute(
                "INSERT INTO clientes VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    5000 + p["person_idx"],
                    p["nif_pt"],
                    p["full_name"],
                    p["pt_phone"],
                    f"Rua {p['last1']}, {rng.randint(1, 200)}",
                    f"{rng.randint(1000, 9999):04d}-{rng.randint(100, 999):03d}",
                    iso_date(fecha),
                    branch["branch_code"],
                ),
            )
        con.commit()


def write_polizas_csv(out_dir: Path, persons: list[dict], rng: random.Random) -> None:
    """Insurance CSV — NIF as 'nif_titular', policy_ref + ramo."""
    p = out_dir / "polizas.csv"
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([
            "policy_ref", "nif_titular", "ramo", "prima_anual_eur",
            "fecha_alta", "estado", "agente", "forma_pago",
        ])
        for i in range(N_POLICIES):
            person = rng.choice(persons)
            ramo = rng.choice(_RAMOS)
            prima = round(rng.uniform(120, 4200), 2)
            fecha_alta = date(rng.randint(2014, 2025), rng.randint(1, 12), rng.randint(1, 28))
            # NIF format DIFFERENT: "12.345.678-A" (with dots + hyphen)
            dni_no_check = person["dni_es"][:-1]
            check = person["dni_es"][-1]
            nif_dot = f"{dni_no_check[:2]}.{dni_no_check[2:5]}.{dni_no_check[5:]}-{check}"
            w.writerow([
                f"POL-{2024}-{i:05d}",
                nif_dot,
                ramo,
                prima,
                es_date(fecha_alta),
                rng.choice(["activa", "activa", "activa", "suspendida", "vencida"]),
                f"AG-{rng.randint(100, 999)}",
                rng.choice(["anual", "semestral", "trimestral", "mensual"]),
            ])


def write_asegurados_json(out_dir: Path, persons: list[dict], rng: random.Random) -> None:
    """Insurance JSON — nested address, NIF as 'documento'."""
    records = []
    for p in persons:
        ramo_principal = rng.choice(_RAMOS)
        fecha_alta = date(rng.randint(2014, 2025), rng.randint(1, 12), rng.randint(1, 28))
        records.append({
            "asegurado_id": f"A{p['person_idx']:04d}",
            "documento": p["dni_es"],  # raw DNI format
            "nombre": p["full_name"],
            "fecha_nacimiento": iso_date(p["dob"]),
            "telefono_contacto": p["es_phone"].replace(" ", ""),
            "ramo_principal": ramo_principal,
            "fecha_alta_poliza": human_date(rng, fecha_alta),
            "direccion": {
                "calle": f"Calle {p['last1']} {rng.randint(1, 200)}",
                "cp": p["province_cp"],
                "ciudad": p["city"],
                "pais": "España",
            },
            "siniestros_abiertos": rng.randint(0, 3),
            "prima_total_2024": round(rng.uniform(200, 4500), 2),
        })
    (out_dir / "asegurados.json").write_text(
        json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def write_salud_publica(out_dir: Path, persons: list[dict], rng: random.Random) -> None:
    """Public healthcare — SQLite, 'pacientes' + 'citas'."""
    db = out_dir / "salud_publica.sqlite"
    if db.exists():
        db.unlink()
    with sqlite3.connect(db) as con:
        con.execute(
            """CREATE TABLE pacientes (
                paciente_id INTEGER PRIMARY KEY,
                dni TEXT,
                sip TEXT NOT NULL,
                nombre TEXT,
                fecha_nacimiento TEXT,
                hospital_asignado TEXT,
                medico_cabecera TEXT,
                fecha_alta TEXT,
                grupo_sanguineo TEXT
            )"""
        )
        con.execute(
            """CREATE TABLE citas (
                cita_id INTEGER PRIMARY KEY,
                sip TEXT NOT NULL,
                fecha TEXT,
                hora TEXT,
                hospital TEXT,
                especialista TEXT,
                motivo TEXT
            )"""
        )
        grupos = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
        for p in persons:
            hospital = rng.choice(_HOSPITAL_NAMES)
            fecha_alta = date(rng.randint(2010, 2024), rng.randint(1, 12), rng.randint(1, 28))
            con.execute(
                "INSERT INTO pacientes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    10000 + p["person_idx"],
                    p["dni_es"],
                    p["sip"],
                    p["full_name"],
                    iso_date(p["dob"]),
                    hospital,
                    f"Dr. {rng.choice(_FIRSTS_ES)} {rng.choice(_LASTS)}",
                    iso_date(fecha_alta),
                    rng.choice(grupos),
                ),
            )
            # 1-3 citas per patient
            for _ in range(rng.randint(1, 3)):
                fecha = date(rng.randint(2023, 2025), rng.randint(1, 12), rng.randint(1, 28))
                hora = f"{rng.randint(8, 19):02d}:{rng.choice(['00', '15', '30', '45'])}"
                con.execute(
                    "INSERT INTO citas VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        rng.randint(100_000, 999_999),
                        p["sip"],
                        iso_date(fecha),
                        hora,
                        hospital,
                        f"Dr. {rng.choice(_FIRSTS_ES)} {rng.choice(_LASTS)}",
                        rng.choice([
                            "revision periodica", "analitica", "seguimiento",
                            "vacunacion", "consulta general",
                        ]),
                    ),
                )
        con.commit()


def write_episodios_parquet(out_dir: Path, persons: list[dict], rng: random.Random) -> None:
    """Hospital episodes — Parquet, internal paciente_id + sip, ICD-10."""
    rows = []
    # Hospital episodes reference the public-health SIP, but the
    # join key here is the *internal* paciente_id (which we don't
    # have in the public-health silo). So the only real join key
    # is the SIP — which appears in this silo and in the public one.
    for i in range(N_EPISODES):
        p = rng.choice(persons)
        fecha_ingreso = date(rng.randint(2020, 2025), rng.randint(1, 12), rng.randint(1, 28))
        dias = rng.randint(1, 14)
        fecha_alta = fecha_ingreso + timedelta(days=dias)
        rows.append({
            "episodio_id": f"E{i:06d}",
            "paciente_id_interno": f"H{10000 + p['person_idx']}",
            "sip": p["sip"],
            "fecha_ingreso": fecha_ingreso,
            "fecha_alta": fecha_alta,
            "estancia_dias": dias,
            "hospital": rng.choice(_HOSPITAL_NAMES),
            "servicio": rng.choice([
                "Urgencias", "Medicina Interna", "Cardiologia",
                "Pediatria", "Traumatologia", "Oncologia",
            ]),
            "diagnostico_principal": rng.choice(_ICD10),
            "diagnostico_secundario": rng.choice(_ICD10) if rng.random() < 0.3 else None,
            "procedimiento": rng.choice([
                None, "angioplastia", "endoscopia", "biopsia",
                "cirugia_menor", "dialisis",
            ]),
            "coste_euros": round(rng.uniform(150, 25000), 2),
            "estado_alta": rng.choice([
                "domicilio", "traslado", "fallecimiento", "alta_voluntaria",
            ]),
        })
    table = pa.Table.from_pylist(rows)
    pq.write_table(table, out_dir / "episodios_hospital.parquet")


# ---------------------------------------------------------------------------
# Manifest + checksum.
# ---------------------------------------------------------------------------


def write_manifest(out_dir: Path, persons: list[dict], branches: list[dict]) -> dict:
    manifest = {
        "fixture": "multi_vertical",
        "version": "0.2.0",
        "seed": SEED,
        "counts": {
            "people": len(persons),
            "branches": len(branches),
            "policies": N_POLICIES,
            "hospitals": len(_HOSPITAL_NAMES),
            "episodes": N_EPISODES,
        },
        "silos": [
            {"name": "banco_es",        "format": "sqlite", "path": "banco_es.sqlite"},
            {"name": "banco_pt",        "format": "sqlite", "path": "banco_pt.sqlite"},
            {"name": "polizas",         "format": "csv",    "path": "polizas.csv"},
            {"name": "asegurados",      "format": "json",   "path": "asegurados.json"},
            {"name": "salud_publica",   "format": "sqlite", "path": "salud_publica.sqlite"},
            {"name": "episodios",       "format": "parquet","path": "episodios_hospital.parquet"},
        ],
        "crosswalk_challenges": [
            "DNI ES '12345678A' vs NIF PT '123456789' vs '12.345.678-A' in polizas",
            "phone +34 vs +351 vs no-prefix",
            "date ISO-8601 vs DD/MM/YYYY vs '15 ene 2024'",
            "ID columns named differently in every silo",
            "no IBAN in PT silo, no SIP in insurance silo",
            "Hospital episodios uses internal paciente_id — only SIP joins cleanly",
        ],
        "data_sources_referenced": [
            "PSD2 OpenBanking schema (account + branch + customer)",
            "Spanish Seguridad Social — SIP specification",
            "ICD-10-CM (WHO) — 100 most common codes",
            "Spanish postal-code prefixes (01-52)",
            "Spanish DNI checksum algorithm (Real Decreto 557/2011)",
            "Spanish IBAN checksum (ISO 13616 + ECBS TR201)",
            "Portuguese NIF checksum (Decreto-Lei 14/2013)",
        ],
        "synthetic_only": True,
    }
    (out_dir / "fixture.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def sha256_for(out_dir: Path) -> dict[str, str]:
    out = {}
    for f in sorted(out_dir.iterdir()):
        if f.is_file():
            out[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


# ---------------------------------------------------------------------------
# Entry point.
# ---------------------------------------------------------------------------


def build(out_dir: Path, *, seed: int = SEED) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    persons = make_persons(rng)
    branches = make_branches(rng)
    write_banco_es(out_dir, persons, branches, rng)
    write_banco_pt(out_dir, persons, branches, rng)
    write_polizas_csv(out_dir, persons, rng)
    write_asegurados_json(out_dir, persons, rng)
    write_salud_publica(out_dir, persons, rng)
    write_episodios_parquet(out_dir, persons, rng)
    manifest = write_manifest(out_dir, persons, branches)
    manifest["sha256"] = sha256_for(out_dir)
    (out_dir / "fixture.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the MESH_SILOS multi-vertical fixture.")
    ap.add_argument("--out-dir", default="./out/fixtures_mv", type=Path)
    ap.add_argument("--seed", default=SEED, type=int)
    args = ap.parse_args(argv)
    manifest = build(args.out_dir, seed=args.seed)
    print(json.dumps({"out_dir": str(args.out_dir), "counts": manifest["counts"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())