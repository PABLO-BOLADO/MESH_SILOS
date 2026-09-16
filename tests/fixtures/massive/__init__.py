"""Massive synthetic fixture for SILOS load + scalability tests.

Builds 4 silos at the requested row count each:

  - bank_a.csv        (CSV, Spanish DNI, IBAN, full address)
  - bank_b.csv        (CSV, dotted DNI 12.345.678-A, foreign phone)
  - insurance.csv     (CSV, dotted DNI, ramo / prima / estado)
  - customers.xlsx    (Excel, 3 sheets: customers + orders + claims)

Default 1,000,000 rows per silo. Deterministic (seed 20260516).

Usage:
  python tests/fixtures/massive/build_massive.py --rows 1000000

Output:
  out/fixtures_massive/
"""