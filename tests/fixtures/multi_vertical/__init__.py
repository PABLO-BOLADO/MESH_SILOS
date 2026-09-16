"""Multi-vertical fixture for SILOS Sprint 0.2.

Six silos across three regulated verticals — banking, insurance, public
healthcare — with **no shared key column**. The crosswalk challenge is
real:

  - Banking ES   (SQLite) — NIF as "DNI", IBAN present
  - Banking PT   (SQLite) — NIF as "NIF", no IBAN, address in PT
  - Insurance    (CSV)    — NIF as "nif_titular", policy_ref, ramo
  - Insured      (JSON)   — NIF as "documento", nested address
  - Public health(SQLite) — NIF as "dni", hospital + cabecera, SIP
  - Hospital epi.(Parquet) — internal "paciente_id" + "sip", ICD-10

Hard crosswalk — what makes it real:

  * NIF format diverges across silos: ES "12345678A" vs PT "123456789"
    vs "NIF-12345678-A" vs insurance "12.345.678-A".
  * Date formats diverge: ISO-8601, DD/MM/YYYY, "15 ene 2024",
    Excel serial, Parquet int32 days.
  * ID columns are named differently in every silo — no joinable key.
  * Phone formats diverge: +34 6XX XX XX XX, +351 9X XXX XXXX, 6XX.
  * One silo (Hospital episodios) uses an internal synthetic ID plus
    SIP; the real-world key is the SIP, which only appears in 2 silos.
  * Banking ES ↔ Banking PT: same person, different NIF layout and
    no IBAN in PT.
  * Insurance ↔ Banking: same NIF person, different IDs in each.
  * Health ↔ Insurance: same NIF person, different IDs in each.

All data is **synthetic but realistic** — generated with `Faker` seeded
to a fixed value so the fixture is deterministic. Spanish / Portuguese
phone formats, real Spanish postal-code prefixes, real ICD-10 codes,
real IBAN check digits.

No real customer data — NIFs follow the official checksum algorithm
but the digits are random. Phones, addresses and names are Faker's.

Sources we mirrored:

  - PSD2 OpenBanking schema (account + customer + branch).
  - Spanish Seguridad Social SIP (Sistema de Información Poblacional).
  - ICD-10-CM (WHO) — 200 sample codes drawn from the official list.
  - CIE-O-3 tumour registry (Registro Español de Tumores Infantiles).
  - DGS / DGOJ insurance policy reference conventions.

Run::

  python tests/fixtures/multi_vertical/build_fixture.py --out-dir out/fixtures_mv
"""
