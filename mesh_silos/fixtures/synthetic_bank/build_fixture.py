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

Identifiers shared across silos — **read :data:`GROUND_TRUTH` for the
authoritative list**; this summary is prose and the constant is the
thing the benchmark scores against:

  * email      — 4 silos hold the same customer emails
  * phone      — 4 silos hold the same customer phones
  * dni (ES)   — 4 silos hold the same Spanish NIFs
  * iban       — 3 silos hold the same IBANs
  * name       — 2 silos hold the same "first last" string
  * branch     — the ES customer file's branch code and the branch directory

This docstring used to claim "dni / nif — 4 silos overlap on national IDs
(NIF_ES ↔ NIF_PT)". That was false and is corrected here: :func:`_dni_es`
emits 8 digits plus a letter and :func:`_nif_pt` emits 9 digits, so
``customers_es.dni`` and ``customers_pt.nif`` are disjoint by construction.
The Portuguese NIF column is declared as a *non*-match in
:data:`GROUND_TRUTH` — a truth manifest that called that pair a match would
have been wrong before it was even scored.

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

from ..ground_truth import ColumnKey, DisjointPair, GroundTruth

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


# ---------------------------------------------------------------------------
# Declared ground truth.
# ---------------------------------------------------------------------------

#: Filename -> ``(silo, asset)``, matching what each connector actually reports.
#:
#: The *asset* name is the connector's, not this module's choice: SQLite reports
#: the table name, while the flat-file connectors report the file name with its
#: suffix (``SiloAsset(name=self._path.name)``). Getting this wrong is silent —
#: every declared column would be unknown to the weave and the benchmark would
#: score an empty reference — so it is spelled out once, here, and
#: ``tests/unit/test_ground_truth.py`` builds the fixture and asserts that every
#: declared column really appears with exactly this key.
#:
#: The *silo* name is the caller's choice; the values below are what a directory
#: scan produces (``tools/golden_bench.py::discover`` uses the path without its
#: suffix). ``GroundTruth.label`` falls back to ``(asset, column)`` when the silo
#: does not match, so a run that opens these files under other names still
#: scores.
_SILO_ASSETS: dict[str, tuple[str, str]] = {
    "customers_es.sqlite": ("customers_es", "customers_es"),
    "customers_pt.sqlite": ("customers_pt", "clientes_pt"),
    "crm_export.csv": ("crm_export", "crm_export.csv"),
    "kyc_records.json": ("kyc_records", "kyc_records.json"),
    "accounts.parquet": ("accounts", "accounts.parquet"),
    "branches.csv": ("branches", "branches.csv"),
}


def _key(filename: str, column: str) -> ColumnKey:
    silo, asset = _SILO_ASSETS[filename]
    return (silo, asset, column)


#: Groups whose members provably hold one shared set of values, because
#: :func:`build` wrote the same list of strings into each of them.
_GROUP_MEMBERS: dict[str, list[tuple[str, str]]] = {
    "email": [
        ("customers_es.sqlite", "email"),
        ("customers_pt.sqlite", "email"),
        ("crm_export.csv", "contact_email"),
        ("kyc_records.json", "email_contact"),
    ],
    "phone": [
        ("customers_es.sqlite", "telefono"),
        ("customers_pt.sqlite", "telefone"),
        ("crm_export.csv", "contact_phone"),
        ("kyc_records.json", "phone_e164"),
    ],
    "dni_es": [
        ("customers_es.sqlite", "dni"),
        ("crm_export.csv", "contact_nif"),
        ("kyc_records.json", "doc_number"),
        ("accounts.parquet", "customer_dni"),
    ],
    "iban": [
        ("customers_es.sqlite", "iban"),
        ("customers_pt.sqlite", "iban"),
        ("accounts.parquet", "iban"),
    ],
    "person_name": [
        ("customers_es.sqlite", "nombre"),
        ("customers_pt.sqlite", "nome"),
    ],
    # NOTE: `customers_es.sucursal` is absent on purpose. It holds branch codes
    # that are a subset of `branches.branch_id`, so the two files genuinely refer
    # to the same entity — but 1:many, not 1:1, and 60 values against 8 is a
    # Jaccard of ~0.13. Declaring it a `match` would ask the value-identity
    # relation to express a containment it does not model, and would lower recall
    # for a defensible reason. Left unlabelled rather than mislabelled.
}

#: Columns positively known to hold *different* values, expressed as a star:
#: the first key against each of the others. A star rather than a clique because
#: "everything in this set differs from everything else" over-claims as soon as
#: one value is written to more than one column — the Spanish NIF goes to four
#: columns, so those four are identical to each other *and* different from the
#: Portuguese NIF. ``GroundTruth`` refuses that contradiction at construction.
_DISJOINT_STARS: list[tuple[str, tuple[str, str], list[tuple[str, str]]]] = [
    (
        "the PT NIF is 9 digits while the ES NIF is 8 digits plus a letter, so "
        "no value can be equal",
        ("customers_pt.sqlite", "nif"),
        [
            ("customers_es.sqlite", "dni"),
            ("crm_export.csv", "contact_nif"),
            ("kyc_records.json", "doc_number"),
            ("accounts.parquet", "customer_dni"),
        ],
    ),
    (
        "manager.<branch>@ is never a customer's <first>.<last>@",
        ("branches.csv", "manager_email"),
        [
            ("customers_es.sqlite", "email"),
            ("customers_pt.sqlite", "email"),
            ("crm_export.csv", "contact_email"),
            ("kyc_records.json", "email_contact"),
        ],
    ),
]

#: Each silo prefixes its own primary key differently (``ES-``/``PT-``/``CRM-``/
#: ``KYC-``/``ACCT-``) while the numeric suffix lines up row for row. So every
#: pair of these is disjoint, and the shape-only signal that this *looks* like a
#: shared key is the trap the matcher must not fall for.
_LOCAL_ID_COLUMNS: list[tuple[str, str]] = [
    ("customers_es.sqlite", "id"),
    ("customers_pt.sqlite", "id_cliente"),
    ("crm_export.csv", "customer_code"),
    ("kyc_records.json", "subject_id"),
    ("accounts.parquet", "account_id"),
]

_LOCAL_ID_REASON = (
    "each silo prefixes its local id differently (ES-/PT-/CRM-/KYC-/ACCT-), so no "
    "two of these strings are equal even though the numeric suffixes line up"
)


def _disjoint_pairs() -> tuple[DisjointPair, ...]:
    """Expand the star and clique specs above into explicit declared pairs."""
    out: list[DisjointPair] = []
    for reason, (left_file, left_column), rights in _DISJOINT_STARS:
        for right_file, right_column in rights:
            out.append(
                DisjointPair(
                    left=_key(left_file, left_column),
                    right=_key(right_file, right_column),
                    reason=reason,
                )
            )
    for i, (left_file, left_column) in enumerate(_LOCAL_ID_COLUMNS):
        for right_file, right_column in _LOCAL_ID_COLUMNS[i + 1 :]:
            out.append(
                DisjointPair(
                    left=_key(left_file, left_column),
                    right=_key(right_file, right_column),
                    reason=_LOCAL_ID_REASON,
                )
            )
    return tuple(out)


#: The fixture's declared truth. Scores nothing itself — it is the reference
#: ``tools/golden_set.py`` can compare against instead of against the matcher's
#: own ``VALUE_OVERLAP`` output, which is what makes a score here non-circular.
#:
#: It is declared in code rather than shipped as ``golden.json`` next to the
#: silos on purpose: a ``.json`` in that directory is itself a silo, so every
#: scan (``golden_bench.discover``, the CLI, the tests) would weave the answer
#: key into the data it measures.
GROUND_TRUTH: GroundTruth = GroundTruth(
    fixture="synthetic_bank",
    groups={
        name: frozenset(_key(f, c) for f, c in members)
        for name, members in _GROUP_MEMBERS.items()
    },
    disjoint=_disjoint_pairs(),
    note=(
        "Declared by the generator that writes the values, in build_fixture.py. "
        "Not derived from any matcher output."
    ),
)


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