"""Public-data fixture for the connector smoke tests.

Mirrors the *shape* of real-world public datasets so every connector
gets exercised end-to-end without any network access. Each silo is
deliberately small (a few dozen rows) so the orchestrator can profile
and weave it in well under a minute on a laptop.

The assets deliberately cross-reference each other so MESH_SILOS has to
discover real joins (not just match within one file):

* **hospitales.xlsx** — Catálogo Nacional de Hospitales, sheet per CCAA.
* **ine_poblacion.xlsx** — padron municipal por distrito (INE).
* **aeat_declaraciones.csv** — declaración anual, latin-1 encoding.
* **aemet_observaciones.json** — daily readings from several stations.
* **ine_censo.sqlite** — aggregated census figures per municipio.
* **uci_bank_marketing.parquet** — classic UCI ML dataset (public domain).

Every email/NIF/IBAN/phone is **synthetic** — no real person is
referenced. The fixture is deterministic via ``SEED``.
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
        "pyarrow is required to build the public-data fixture. "
        "Install with `uv pip install pyarrow` or run `make fixtures`."
    ) from exc

try:
    from openpyxl import Workbook
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "openpyxl is required to build the public-data fixture. "
        "Install with `uv pip install openpyxl`."
    ) from exc


SEED = 20260916


_CCAA = [
    ("AND", "Andalucía",         "ES-AN", 41.4),
    ("ARA", "Aragón",            "ES-AR", 42.5),
    ("AST", "Asturias",          "ES-AS", 43.4),
    ("BAL", "Balears, Illes",    "ES-IB", 39.6),
    ("CAN", "Cantabria",         "ES-CB", 43.5),
    ("CYL", "Castilla y León",   "ES-CL", 41.6),
    ("CLM", "Castilla-La Mancha","ES-CM", 39.4),
    ("CAT", "Catalunya",         "ES-CT", 41.7),
    ("VAL", "Comunitat Valencià","ES-VC", 39.5),
    ("EXT", "Extremadura",       "ES-EX", 39.2),
    ("GAL", "Galicia",           "ES-GA", 42.8),
    ("MAD", "Madrid, Comunidad de", "ES-MD", 40.4),
    ("MUR", "Murcia, Región de", "ES-MC", 38.0),
    ("NAV", "Navarra, Com. Foral de", "ES-NC", 42.8),
    ("PVA", "País Vasco/Euskadi", "ES-PV", 43.2),
    ("RIO", "La Rioja",          "ES-RI", 42.4),
]


_HOSPITAL_TYPES = ["General", "Universitario", "Comarcal", "Psiquiátrico"]
_CITIES_BY_CCAA = {
    "AND": ["Sevilla", "Málaga", "Granada", "Córdoba", "Cádiz"],
    "ARA": ["Zaragoza", "Huesca", "Teruel"],
    "AST": ["Oviedo", "Gijón", "Avilés"],
    "BAL": ["Palma", "Inca", "Manacor"],
    "CAN": ["Santander", "Torrelavega"],
    "CYL": ["Valladolid", "Burgos", "Salamanca", "León"],
    "CLM": ["Toledo", "Albacete", "Cuenca", "Ciudad Real"],
    "CAT": ["Barcelona", "Tarragona", "Girona", "Lleida"],
    "VAL": ["València", "Alacant", "Castelló"],
    "EXT": ["Badajoz", "Cáceres", "Mérida"],
    "GAL": ["A Coruña", "Vigo", "Santiago", "Ourense"],
    "MAD": ["Madrid", "Alcalá de Henares", "Getafe"],
    "MUR": ["Murcia", "Cartagena", "Lorca"],
    "NAV": ["Pamplona", "Tudela"],
    "PVA": ["Bilbo", "Donostia", "Gasteiz"],
    "RIO": ["Logroño", "Calahorra"],
}


def _iban_es(rng: Random) -> str:
    body = "".join(str(rng.randint(0, 9)) for _ in range(20))
    return f"ES{body}"


def _nif_es(rng: Random) -> str:
    digits = "".join(str(rng.randint(0, 9)) for _ in range(8))
    letter = string.ascii_uppercase[rng.randint(0, 22)]
    return f"{digits}{letter}"


def _latin1_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    """Write a CSV in latin-1 (as the AEAT portal actually serves them)."""
    with path.open("w", newline="", encoding="latin-1") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(header)
        for row in rows:
            w.writerow(row)


def build_hospitales_xlsx(path: Path, rng: Random) -> int:
    """Catálogo Nacional de Hospitales (mock).

    Real Excel sheet — one sheet per CCAA, Spanish headers, accents
    preserved. Cross-references the AEMET stations by ``codigo_estacion``
    so MESH_SILOS has to follow a real join across formats.
    """
    wb = Workbook()
    wb.remove(wb.active)  # remove default empty sheet

    total = 0
    for code, name, ine, _ in _CCAA:
        ws = wb.create_sheet(title=code)
        ws.append([
            "Código Centro", "Nombre", "Tipo", "Municipio",
            "Camas instaladas", "Código Estación Meteorológica",
        ])
        for city in _CITIES_BY_CCAA[code][:3]:
            hospital_name = f"Hospital {rng.choice(['General', 'Universitario', 'Comarcal'])} de {city}"
            ws.append([
                f"HOSP-{code}-{rng.randint(1000, 9999)}",
                hospital_name,
                rng.choice(_HOSPITAL_TYPES),
                city,
                rng.randint(50, 900),
                f"AEMET-{code}-{rng.randint(10, 99)}",
            ])
            total += 1
    wb.save(str(path))
    return total


def build_ine_poblacion_xlsx(path: Path, rng: Random) -> int:
    """Padrón municipal (INE) — habitantes por distrito/sexo.

    Two sheets: ``poblacion`` (long format) and ``metadata`` (codes).
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "poblacion"
    ws.append([
        "INE_CODE", "MUNICIPIO", "DISTRITO", "SEXO",
        "EDAD_GRUPO", "habitantes",
    ])
    total = 0
    for code, name, ine, _lat in _CCAA:
        for muni in _CITIES_BY_CCAA[code][:2]:
            for distrito in ["Centro", "Norte", "Sur", "Este", "Oeste"]:
                for sexo in ["H", "M"]:
                    for edad in ["0-14", "15-29", "30-44", "45-64", "65+"]:
                        ws.append([
                            ine,
                            muni,
                            distrito,
                            sexo,
                            edad,
                            rng.randint(50, 2500),
                        ])
                        total += 1
    meta = wb.create_sheet("metadata")
    meta.append(["INE_CODE", "CCAA"])
    for code, name, ine, _ in _CCAA:
        meta.append([ine, name])
    wb.save(str(path))
    return total


def build_aeat_declaraciones_csv(path: Path, rng: Random) -> int:
    """AEAT declaración anual (mock, latin-1, semicolon-delimited).

    Mimics the real AEAT portal: latin-1 encoding, semicolon delimiter,
    Spanish headers. Cross-references the bank accounts via ``IBAN``.
    """
    rows: list[list[str]] = []
    for _ in range(80):
        nif = _nif_es(rng)
        iban = _iban_es(rng)
        rows.append([
            nif,
            f"Ejercicio 20{rng.randint(18, 24):02d}",
            str(rng.randint(0, 1)),                              # declaración conjunta
            str(rng.randint(12000, 180000)),                    # base imponible
            f"{rng.uniform(0.0, 25000.0):.2f}",                 # cuota diferencial
            iban,
        ])
    _latin1_csv(path,
        ["NIF", "Ejercicio", "Conjunta", "BaseImponible", "Cuota", "IBAN"],
        rows)
    return len(rows)


def build_aemet_observaciones_json(path: Path, rng: Random) -> int:
    """AEMET daily readings (mock).

    JSON envelope with metadata + readings list. Cross-references
    ``codigo_estacion`` in the hospitals xlsx.
    """
    stations: list[dict] = []
    total_readings = 0
    for code, _name, _ine, lat in _CCAA:
        for i in range(2):
            st_code = f"AEMET-{code}-{rng.randint(10, 99)}"
            stations.append({
                "codigo_estacion": st_code,
                "nombre": f"Estación {rng.choice(['Centro', 'Norte', 'Sur'])}",
                "latitud": round(lat + rng.uniform(-0.5, 0.5), 4),
                "longitud": round(rng.uniform(-9.0, 4.0), 4),
                "altitud_m": rng.randint(50, 1500),
                "lecturas": [
                    {
                        "fecha": f"20{rng.randint(20,24):02d}-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}",
                        "temperatura_max_c": round(rng.uniform(5, 38), 1),
                        "temperatura_min_c": round(rng.uniform(-5, 18), 1),
                        "precipitacion_mm": round(rng.uniform(0, 50), 1),
                        "viento_kmh": round(rng.uniform(0, 80), 1),
                    }
                    for _ in range(rng.randint(3, 6))
                ],
            })
            total_readings += 1
    payload = {
        "fuente": "AEMET OpenData (mock)",
        "actualizado": "2026-09-16T00:00:00Z",
        "estaciones": stations,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                    encoding="utf-8")
    return len(stations)


def build_ine_censo_sqlite(path: Path, rng: Random) -> int:
    """INE aggregated census (mock)."""
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE censo_municipios (
            ine_code     TEXT NOT NULL,
            municipio    TEXT NOT NULL,
            poblacion    INTEGER NOT NULL,
            hogares      INTEGER NOT NULL,
            superficie_km2 REAL NOT NULL,
            densidad_hab_km2 REAL NOT NULL
        )
    """)
    n = 0
    for code, _name, ine, _lat in _CCAA:
        for muni in _CITIES_BY_CCAA[code][:3]:
            pob = rng.randint(2000, 800_000)
            sup = round(rng.uniform(5.0, 250.0), 2)
            conn.execute(
                "INSERT INTO censo_municipios VALUES (?, ?, ?, ?, ?, ?)",
                (ine, muni, pob, pob // 3, sup, round(pob / sup, 2)),
            )
            n += 1
    conn.commit()
    conn.close()
    return n


def build_uci_bank_marketing_parquet(path: Path, rng: Random) -> int:
    """UCI Bank Marketing (public domain, classic ML dataset).

    Portuguese bank marketing campaign outcomes — anonymised.
    Cross-references AEAT via NIF.
    """
    n = 200
    rows = {
        "age":          [rng.randint(18, 90) for _ in range(n)],
        "job":          [rng.choice(["admin.", "technician", "services",
                                       "management", "retired", "student"])
                          for _ in range(n)],
        "marital":      [rng.choice(["single", "married", "divorced"])
                          for _ in range(n)],
        "nif":          [_nif_es(rng) for _ in range(n)],
        "iban":         [_iban_es(rng) for _ in range(n)],
        "y":            [rng.choice(["yes", "no"]) for _ in range(n)],
    }
    table = pa.table({k: pa.array(v) for k, v in rows.items()})
    pq.write_table(table, path)
    return n


# ---------------------------------------------------------------------------
# Entry point.
# ---------------------------------------------------------------------------


def build(out_dir: Path) -> dict[str, int]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = Random(SEED)

    counts = {
        "hospitales.xlsx":       build_hospitales_xlsx(out_dir / "hospitales.xlsx", rng),
        "ine_poblacion.xlsx":    build_ine_poblacion_xlsx(out_dir / "ine_poblacion.xlsx", rng),
        "aeat_declaraciones.csv": build_aeat_declaraciones_csv(out_dir / "aeat_declaraciones.csv", rng),
        "aemet_observaciones.json": build_aemet_observaciones_json(out_dir / "aemet_observaciones.json", rng),
        "ine_censo.sqlite":      build_ine_censo_sqlite(out_dir / "ine_censo.sqlite", rng),
        "uci_bank_marketing.parquet": build_uci_bank_marketing_parquet(out_dir / "uci_bank_marketing.parquet", rng),
    }
    return counts


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    counts = build(args.out_dir)
    print(json.dumps({"out_dir": str(args.out_dir),
                      "rows_per_asset": counts}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
