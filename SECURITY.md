# Security — silomap

## Local-first

`silomap` never makes outbound network connections. The
`silomap.cli` module installs a guard at import time that replaces
`socket.socket` with a hardened version that raises `OSError` on
any attempt to open a TCP or UDP socket. To verify:

```
silomap check-air-gap
```

or programmatically:

```python
from silomap.security.air_gap import probe
report = probe()
assert report.ok
```

## Read-only on user data

Connectors are read-only by construction. The SQLite connector opens
files with `mode=ro`; the CSV / JSON / Parquet connectors open
files only for the duration of one `iter_rows` / `values` call.
The connector `Protocol` (`silomap/connectors/base.py`) deliberately
omits any write method.

To opt out of the network guard for tests, set
`SILOMAP_ALLOW_NETWORK=1` in the environment **before** importing
`silomap.cli`.

## Compliance posture (designed for, not certified to)

* **RGPD + LOPDGDD**: data minimisation (we never materialise),
  purpose limitation (artefacts are user-chosen), auditor-first
  explanations on every match.
* **EU AI Act**: every SLM inference is logged with input hash,
  prompt, output, model version, decision impact. Sprint 1 has
  no SLM; the infrastructure is in place for Sprint 3.
* **ENS-media**: outbound network blocked, signed audit log
  shipped in 0.2.
* **ENS-alto**, **ISO 27001**, **SOC 2**: future work.

## Payroll hard-exclusion

Payroll data is **always** refused. The `EXCLUDED_PATTERNS`
catalogue in `silomap/core.py` covers:

```
nomina, nomina_, salario, salary, sueldo, wage,
irpf, mutua, mutual, finiquito, settlement, severance,
cotizacion, cotización, contribution,
afiliacion_sindical, union_affiliation,
salud_laboral, occupational_health,
sancion_disciplinaria, disciplinary_action,
afiliacion, afiliación,
trabajador, empleado_rrhh
```

Any column whose header matches a pattern is flagged `PAYROLL`. The
`promotion()` rule in `silomap/core.py` returns `EXCLUDED` for any
pair containing `EXCLUSION` evidence.

## GDPR Art. 9 reduction

Health, ideology, sexual orientation, biometric, criminal records,
racial / ethnic origin — detected by combined header + content
heuristics and reduced to pseudonymised statistics. The
`SPECIAL_PATTERNS` catalogue in `silomap/core.py` lists the keywords;
the `pii_for()` function in `silomap/profilers/pii.py` decides when
they fire.

## Reporting a vulnerability

Email `security@silomap.example.invalid` (placeholder) with the
affected version, a reproducible PoC, and the impact. We aim to
acknowledge within 3 business days.