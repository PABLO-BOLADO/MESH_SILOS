# Security — MESH_SILOS

**This is the security *policy*: what the product enforces, what it checks, and
how to report a vulnerability (last section).** The *threat model* — what an
attacker gets by compromising the program, why there is no OIDC, and how
`MESH_EGRESS_ALLOW` decides which databases are in bounds — is
[`docs/SECURITY.md`](docs/SECURITY.md). Two documents with two jobs: this one
says what is true of the code, that one says what the design assumes. Where they
overlap they must agree, and a control described here is not re-described there.

## Local-first

`mesh_silos` makes no outbound network connections. The canonical guard in
`mesh_silos/security/air_gap.py` patches every egress entry point it can —
`socket.create_connection`, `socket.socket.connect`,
`socket.socket.connect_ex`, `socket.socket.sendto` (the UDP transmit
path), `socket.getaddrinfo`, and `socket.socket.sendmsg` where the
platform defines it (Windows does not) — and raises
`AirGapViolation` on any attempt. It is installed by importing
`mesh_silos.cli`, before any module that could open a socket is loaded.

**Six patched vectors, four declared unpatched resolvers.** Those are the two
numbers the probe reports, and they are the whole claim:

```
python tools/_audit_air_gap_probe.py
  patched: ['connect', 'connect_ex', 'create_connection', 'getaddrinfo', 'sendmsg', 'sendto']
  declared unguarded: ['socket.gethostbyname', 'socket.gethostbyname_ex',
                       'socket.gethostbyaddr', 'socket.getnameinfo']
  refused by the guard: 6 patched vector(s)
  went through:         4 declared-unguarded resolver(s)
```

The four that go through are DNS lookups: a name is data, so a lookup is a leak,
and the tool prints them as `[LEAK]` rather than as a pass. That is why the split
is published next to the guard instead of being summarised as "the network is
blocked".

To verify:

```
mesh_silos check-air-gap
```

or programmatically:

```python
from mesh_silos.security.air_gap import probe

report = probe()
assert report.ok          # == report.blocked
assert report.escape_hatch is None
```

**What this guard does not cover, stated so the claim is not read as
wider than it is.** `socket.gethostbyname`, `gethostbyname_ex`,
`gethostbyaddr` and `getnameinfo` are **not** patched; they appear in
`mesh_silos.security.air_gap.UNGUARDED_ENTRY_POINTS`, and both `probe()` and
`status()` report them so the gap is visible rather than implied away.
`socket.connect_ex` is patched but cannot be probed behaviourally — it
signals refusal by returning an errno — so it is verified structurally.
`socket.socket.sendmsg` is patched where the platform defines it and is
absent on Windows, so on this platform it is a structural fact and no
behavioural probe is claimed for it. Everything else listed above —
`create_connection`, `connect`, `getaddrinfo` and `sendto` — is exercised
for real by `probe()`. That the probe is a measurement and not a tautology
is itself asserted: `tests/unit/test_air_gap.py` neuters the guard and
requires `probe()` to report the escapees.

## Where the data-root boundary applies — and where it does not

`$MESH_DATA_ROOT(S)` constrains which files a **remote caller** can make
the server open. It is enforced in `POST /api/silos`, and it covers every
scheme that names a local path — including the ones that look remote: a
SQLAlchemy DSN with `sslrootcert`/`sslkey`, a `bigquery://` URI with
`credentials_path`, and a `sqlite:///file:C:/…?uri=true` that reaches
SQLite as a URI filename rather than a path.

**It is not enforced by the CLI.** `mesh_silos silo add` and `mesh_silos inspect`
call `open_silo()` directly and will open any file the invoking user can
read. Measured, both, deliberately:

    mesh_silos silo add   <file outside the root>   -> accepted, and inspect reads it
    POST /api/silos  <the same file>           -> 400 MESH_E001

That is the intended shape, not an oversight. On the CLI the operator *is*
the machine's user and could read the file with `cat`; a boundary there
would stop nothing and would break legitimate single-user work. The root
exists because the HTTP API is multi-user, where one authenticated
caller must not reach another tenant's files.

Stating it matters: a reader who reads "no silo can escape the data root"
and then tries it from a terminal would conclude the control is broken.
It is scoped to the API, on purpose, and this is where that is written
down.

If you need the same containment for a scheduled job, run it through the
API, or point `$MESH_DATA_ROOT(S)` at what the job needs and give the
job account no other filesystem rights.

## Read-only on user data

Read-only is enforced in layers, and the outer layer matters: `mode=ro`
alone does not close the vectors.

- The SQLite connector opens files with `mode=ro` **and** sets
  `PRAGMA query_only=1`.
- A statement classifier rejects writes **and** any `PRAGMA` with an
  `=` -- the assignment shape, not a list of names -- so
  `journal_mode`, `user_version` and friends cannot be used to change
  durability settings on a read-only handle.
- `ATTACH` is refused, for a file and for `:memory:` alike. The refusal
  does not enumerate the attached schema, so it is not an oracle for
  what is on disk elsewhere.
- A SQLite `authorizer` callback denies by default, and SQL-backed silos
  additionally go through a `before_cursor_execute` hook that raises
  `ReadOnlyViolationError`.
- The CSV / JSON / Parquet connectors have no write path to guard at all,
  and the connector `Protocol` (`mesh_silos/connectors/base.py`) deliberately
  omits any write method.

`mode=ro` is the layer that cannot be argued with -- SQLite itself
refuses the write -- but it is not the layer that closes `ATTACH` or a
`PRAGMA` assignment. Those need the classifier, which is why both are
listed.

`ReadOnlyError` is the *declared* contract every connector must honour.
No connector currently raises it, because each one is closed by a
stronger mechanism instead.

## Encryption at rest — what it covers, and what it does not

The split matters more than the word "encrypted", so it is stated first.

- **The silos themselves are not encrypted by MESH_SILOS.** The product never
  copies them: a connector reads a source in place and the source stays where it
  is. Those bytes are the storage layer's job — BitLocker, LUKS, an encrypted
  volume — and no application code can change that.
- **The profile cache is encrypted**, with **AES-256-GCM** and per-purpose
  subkeys derived with HKDF-SHA256. That file is the one place where the product
  writes down verbatim column content: a profile carries `sample_values`, which
  are real e-mails, NIFs, IBANs and phone numbers.

The key comes from, in order: `$MESH_AT_REST_KEY`, then `$MESH_AT_REST_KEY_FILE`,
then `$MESH_KEYS_DIR/at-rest.key` (32 bytes from `os.urandom`, generated on first
use, restricted with the same measured treatment the bootstrap credential gets),
and with none of the three configured **encryption is off**.

**Off means no payload on disk, not payload on disk in the clear.** With no key
the cache refuses to store payloads at all. That is the property worth checking,
because the failure it replaces was silent: cleartext payloads written to disk
with the exposure documented only in a docstring.

Reported, not assumed: `GET /healthz/deep` returns `checks.encryption_at_rest`
with the state the cipher is actually in, because *"the product encrypts profile
payloads"* and *"this installation encrypts profile payloads"* are different
claims. The module is `mesh_silos/security/at_rest.py`; the state is what
`at_rest.status()` answers.

**What this is not.** It is not a substitute for disk encryption: the key sits
next to the data on the same host, so it protects a copied file, not a
compromised machine.

## Backup and restore — availability, and the two things it will not do

RGPD Art. 32(1)(c)/(d) is availability and resilience, and it needs a way back
from `mesh_silos uninstall`. `mesh_silos backup <dir>` and
`mesh_silos restore <dir>` provide it, and both refusals are security controls
rather than conveniences:

- **The archive never contains the at-rest key.** An archive holding both the
  ciphertext and its key is not encrypted. The manifest records the key's
  fingerprint instead, and a restore under a different key is refused with
  `key_mismatch` — or the operator passes `--skip-cache` and the next weave
  re-profiles.
- **A restore never replaces a chain of custody.** Two audit chains cannot be
  merged, so an archive's chain is written only onto a host that has none;
  otherwise it is kept and the restore is appended to the chain already there.
  `--overwrite` cannot truncate an append-only chain.

It also never archives the operator's source data (`data/`) or the model
weights. `--list` and `--dry-run` print what would travel and what would not,
with a reason per row, and write nothing.

## The escape hatch — and its spelling

To opt out of the network guard for tests, set **`MESH_ALLOW_NETWORK=1`**
in the environment **before** importing `mesh_silos.cli`. That exact casing
matters: the guard reads `MESH_ALLOW_NETWORK` and nothing else.

> This is worth stating because it was the bug. An earlier version of
> this file documented a *misspelled* variant of the hatch — same words,
> different spelling — and `mesh_silos/cli.py` shipped a
> duplicate guard gated on that same misspelling, so the real guard was
> never installed on the console-script path, and `getaddrinfo` performed
> genuine DNS lookups that left the machine. Fixed in v0.8.8.
>
> The correction is a wildcard rather than a corrected spelling.
> `scripts/run_tests.py` cancels every `<something>_ALLOW_NETWORK` that is
> not the canonical one, so the *class* of bug cannot come back under a new
> spelling — and the guard itself still reads exactly one name, because a
> control that honours several spellings is a control with several ways to
> be disarmed by accident.

## Compliance posture (designed for, not certified to)

- **RGPD + LOPDGDD**: purpose limitation (artefacts are user-chosen),
  minimisation (nothing beyond the promoted crosswalk is written),
  auditor-first explanations on every match.
- **EU AI Act**: every SLM inference is logged with input hash, prompt,
  output, model label and decision impact. The reasoner is **opt-in** —
  no model, no `SEMANTIC` evidence, and every promotion decided by the
  deterministic workers alone.
- **ENS-media**: outbound network blocked, signed hash-chained audit log
  shipped in 0.2.
- **ENS-alto**, **ISO 27001**, **SOC 2**: future work.

## Payroll hard-exclusion

Payroll data is **always** refused. The `EXCLUDED_PATTERNS`
catalogue in `mesh_silos/core.py` covers:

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
`promotion()` rule in `mesh_silos/core.py` returns `EXCLUDED` for any
pair containing `EXCLUSION` evidence, and the guard is **column-level**:
a pair with a payroll column on either side is never promoted, not
merely a pair of the same column with itself.

## GDPR Art. 9 — blocked, not pseudonymised

Health, ideology, sexual orientation, biometric and criminal-record
columns, plus racial or ethnic origin, are detected by combined header +
content heuristics (`SPECIAL_PATTERNS` in `mesh_silos/core.py`, decided by
`pii_for()` in `mesh_silos/profilers/pii.py`) and promoted as `REDUCED`.

**They are blocked from promotion. They are not pseudonymised.** No
pseudonymisation routine exists anywhere in the code base, so the only
available mitigation is exclusion, and the compliance documents say so
under `NOT_IMPLEMENTED.pseudonymisation` rather than implying a control
that is not there.

A `REDUCED` pair cannot reach an artefact: `mesh_silos export` and `mesh_silos map`
route every writer through one filter, so a promoted crosswalk contains
none — and a promoted pair's own column headers are the special-category
signal, which is why the filter is column-level rather than value-level.

## Automated checks

Three gates, all runnable **locally and offline**. There is no hosted CI: a
CVE is published against code that has not changed, so a gate that only fires
when someone happens to commit is a gate you cannot rely on — run these before
you ship.

| Gate | What it is | Run it locally |
| --- | --- | --- |
| Secrets | `tools/_scan_secrets.py`, this repository's own scanner | `python tools/_scan_secrets.py` |
| SAST | `bandit`, medium severity and above, configured by `.bandit` | `bandit -c .bandit -r mesh_silos -q -ll` |
| Dependencies | `pip-audit` over the installed dependency set | `pip-audit --strict` |

All three come from the `[security]` extra —
`pip install -e ".[security]"` — and `pre-commit install` wires the secret
scanner and `ruff` into the commit path. The hooks are all local (`language:
system`), never a cloned hook repository, so they install on a machine with no
network.

**The secret scanner is deliberately not a hosted service.** It reads the
tracked tree, matches fixed credential shapes (AWS key ids, GitHub and Slack
tokens, Google API keys, PEM headers, JWTs) and long literals assigned to a
sensitive name. A line can only be excused by `# allowlist-secret: <reason>`,
and the reason is required: an opt-out without one is how a real secret
eventually gets waved through. Making it a GitHub Action would have meant the
one component of this project that could not run while disconnected.

### Known gap: `diskcache` (PYSEC-2026-2447)

`pip-audit` reports it, and it is **not fixed here**:

- `diskcache` arrives as a hard *transitive* dependency of `llama-cpp-python`
  (`Requires-Dist: diskcache>=5.6.1`). MESH_SILOS does not choose it and does not
  import it.
- the advisory has **no fixed version**, so there is nothing to upgrade to. A
  permanently red gate is a gate someone eventually deletes, so the dependency
  check ignores this one ID — with the reason recorded next to the command
  rather than left implicit.

It affects only installations using the `[llm]` extra, and the code path is a
cache layer for *remote* model downloads, which the air-gap guard forbids. That
reasoning is the mitigation for now. `docs/ROADMAP.md` item 6 is where it either
becomes a fix (drop `llama-cpp-python` from `[llm]` and load `libllama` through
the vendored `ctypes` binding alone) or gets written up here properly.

### Known gap: unpinned Hugging Face revisions

Bandit B615 fires six times in the `[train]` helpers
(`mesh_silos/slm/train/qlora.py`, `merge.py`) and
`mesh_silos/fixtures/download_model.py`: a base model or dataset is fetched
without pinning a commit, so a re-tagged `main` changes what is fetched. The
shipped runtime never calls any of them — the engine loads a local `.gguf` — but
the exposure is real on the machines that do. The rule is skipped in `.bandit`
with the reason recorded next to it, and pinning is `docs/ROADMAP.md` item 7.

## Reporting a vulnerability

Report to `PABLO-BOLADO@users.noreply.github.com` — the project's GitHub noreply address —
with the affected version, a reproducible PoC, and the impact.

**That address is a GitHub `users.noreply` alias, so it accepts mail
that no human reads.** Nothing here is monitored, and no
acknowledgement time is promised: a security policy that promises a
three-day reply from a mailbox nobody opens is worse than one that
admits there is nobody. If you would rather this reach a real
maintainer, replace the address above before publishing and restore the
response target with it. `python tools/_verify_publication.py` checks
that the address is not a placeholder; it cannot check that someone
reads it.
