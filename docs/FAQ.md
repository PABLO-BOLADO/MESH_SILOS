# FAQ

Questions an evaluator actually asks before deciding whether to use SILOS.

The README covers what the tool does, how to install it and its known
limitations. This file covers the questions it deliberately does not answer,
because the honest answer is longer than a bullet.

If a claim here disagrees with the code, the code is right — see
[ARCHITECTURE.md](ARCHITECTURE.md) for citations.

---

## 1. Does this replace my data catalog?

**No, and it is not trying to.**

A catalog answers *"what do we have?"* SILOS answers *"do these two columns
describe the same thing?"*. They are different questions with different
failure modes.

| | Data catalog | SILOS |
|---|---|---|
| Unit | table / column | column *pair*, across silos |
| Question | what exists, who owns it | are these the same real-world entity |
| Needs a central warehouse | usually | **never** |
| Output | searchable inventory | a crosswalk plus the evidence behind each decision |
| What it cannot tell you | whether two columns are the same thing | who owns `customers_v2` |

SILOS has no crawler, no scheduler, no ownership metadata, no glossary and no
query engine. If you do not already have a catalog, SILOS is not a substitute
for getting one.

**It complements a catalog**, specifically at the point where a catalog hands
you a list of columns and you still have to decide what they mean.

---

## 2. Will it work with my sources?

Connectors ship for CSV, JSON/NDJSON, SQLite, Parquet, Excel, generic SQL, and
Snowflake / BigQuery / Databricks. See `silos_mesh/connectors/`.

Three things to check before you invest an afternoon:

**What "read-only" actually buys you.** The connectors have *no write path* —
they issue `SELECT` and `information_schema` queries and nothing else. But
SILOS does not enforce read-only: a database role that permits writes is still
a database role that permits writes. The README says this; repeating it because
it is the single most misread claim about this kind of tool. **Add `mode=ro` or
a read-only role as the belt to the braces.**

**Cloud connectors are implemented, not verified.** Snowflake, BigQuery and
Databricks are tested against recording fake cursors that capture the SQL
(`tests/unit/test_cloud_connectors.py:1-55`). That proves the SQL is correct
and that hostile table names are skipped. It does **not** prove they work
against a real warehouse — the drivers were never installed in this project's
own environment. Test on your account before you rely on it.

**A source with no rows profiles as unknown.** Types are derived from content
(`silos_mesh/core.py:27-56`), so a column with nothing to look at ends up `UNKNOWN`
and carries no useful evidence. SILOS needs some values to do the thing it is
good at — comparing value sets. A pure schema-to-schema mapping with no data
behind it is a job for a catalog.

**Unsupported source?** The contract is small — read columns, yield `ColumnMeta`
— and adding a connector is a single file plus one import in
`silos_mesh/connectors/__init__.py`. See [CONTRIBUTING.md](../CONTRIBUTING.md) §5.

---

## 3. What happens to my personal data?

This is the question the whole project is built around, so the answer has three
parts: what SILOS *does*, what SILOS *writes*, and what *you* still have to do.

### What SILOS does

- **Reads columns, never rows into a destination.** Values are read to compute
  a `DistSignature` and then discarded. Nothing is copied anywhere.
- **Classifies rather than transmits.** GDPR Art. 9 special-category columns
  (`salary`, `diagnosis`, …) are demoted to `REDUCED`; payroll is hard-excluded
  to `EXCLUDED` and can never be promoted to `MATCH`, regardless of evidence
  strength (`silos_mesh/core.py:281-284`).
- **Closes the network.** The socket guard is installed before anything else is
  imported, so a dependency cannot quietly phone home.

### What SILOS writes - read this part

**The evidence file carries no row values.** This changed in v0.8.11 and
v0.8.12. This section used to say the opposite, and it was the wrong
thing to tell someone sizing their handling controls.

- `ValueOverlapWorker` reports *counts* - how many values two columns
  share - not the values themselves
  (`silos_mesh/matching/workers/value_overlap_worker.py`).
- `IdentifierWorker` names both columns with their ctype, row count,
  distinct count, value-length range and sensitivity class
  (`silos_mesh/matching/workers/identifier_worker.py`). It used to embed a raw
  sample value in its free-text `rationale`, which put **88 live email,
  phone, NIF and IBAN values** into `weave.json` and `map.html`.
- `DistSignature.sample_values` still holds verbatim values **in memory**,
  because that is what the matchers need. It is never serialised into an
  artefact. The field was renamed from `sample_redacted` in v0.8.12
  because it was not redacted, and a field advertising a protection it
  does not perform is worse than no field at all.

Verified on the synthetic fixture after the fix: **zero** raw email
addresses, NIFs, IBANs or phone numbers across all twelve artefacts.

What an artefact *does* carry is column **names** - and in a customer
estate a name can be sensitive on its own. A column called
`orientacion_sexual` is Art. 9 by name alone. Pairs touching a detected
Art. 9 column are blocked from promotion and never reach an artefact, but
a column that *could* be Art. 9 without tripping the detector still ships
its name.

**Treat the artefacts as personal data. What changed is that they no
longer carry the row values behind those columns.**

### What you still have to do

SILOS reduces what you must justify; it does not discharge the obligation.
You still decide the lawful basis, the retention period for `weave.json`, who
may read it, and whether Art. 9 columns may be profiled at all. The generated
`compliance/` bundle is a *draft input* to that assessment, not the assessment.

---

## 4. Why is the LLM optional, and should I turn it on?

**Default: leave it off.** The pipeline is complete without it.

The reasoner is a *tie-breaker*, not a matcher. Its influence is structurally
limited: a semantic verdict can promote an under-supported pair **only** if at
least one non-semantic medium evidence already corroborates it
(`silos_mesh/core.py:327-347`). A model with no algorithmic support gets no vote.
This is deliberate — an LLM that could promote on its own would make every
promotion non-reproducible and would arguably bring the system into scope of
the AI Act's high-risk provisions for no measurable gain.

Reasons to leave it off:

- **Determinism.** Without it, two runs on the same input produce the same
  crosswalk. With it, they may not.
- **Auditability.** "The model said so" is not an answer to a compliance
  officer; "these 412 values are identical" is.
- **Cost.** 3–60 s per call on CPU (measured, README *Performance*). Fine for a
  handful of borderline pairs, unusable as a primary matcher.
- **Install.** `llama-cpp-python` 0.3.x ships `py3-none-<platform>` ctypes
  wheels — no compiler — so `.[llm]` installs anywhere; the engine can also be
  baked into the program with `tools/vendor_llm_engine.py`.

Turn it on when you have a large estate, many borderline pairs, and someone who
will review the output. It is an accelerator for the review queue, not a
replacement for it.

---

## 5. The benchmark says 100%. Should I trust it?

**No. Not yet, and you should be suspicious of any mapping tool that says 100%.**

The number is circular, and both paths are. `derive_truth_from_evidence`
labels a pair from `VALUE_OVERLAP` / `VALUE_DISJOINT`
(`tools/golden_set.py:125-126`); `build_golden_set` reads `VALUE_OVERLAP` /
`FK_STRUCTURAL` (`tools/golden_set.py:189`). That label is then used to score
the pipeline that produced it.

What this costs you is not what you would guess. Measured by suppressing
`ValueOverlapWorker`'s evidence entirely: **the F1 does not sit at a
flattering 1.0 — it disappears.** On `public_data` the labelled set fell from
148 pairs to 147 and on `synthetic_bank` from 46 to 23, with the lost ground
truth matching the suppressed evidence 1:1 in both. The reference moves
with the prediction, so breaking the matcher deletes the ruler instead of
failing it.

Two further things before you quote any of this: on `public_data` the
positive class is a **single** pair, so its F1 of 1.0 is one instance and not
a measurement. And `tools/golden_set.py` used to carry a docstring promising
that truth came from a fixture manifest and that the function returned an
empty set without one; no such manifest branch exists in the code. That
docstring is corrected as of v0.8.38 — it is worth knowing it was wrong, since
it is the kind of claim that survives review because it reads like a fix
rather than a promise.

Treat the shipped F1 as a regression signal between two runs of the same
code. Never as evidence of matching quality.

What you can rely on instead:

- **The veto works, and it is tested.** `VALUE_DISJOINT` demonstrably blocks
  promotion of shape-identical, value-disjoint columns
  (`silos_mesh/core.py:316-325`). This is the property that makes false positives
  less likely, and you can see it in `weave.json`.
- **Your own review.** Run it, look at `CANDIDATE_LIKELY`, and check the
  evidence by hand. That is the only accuracy measurement that means anything
  on your data.

Fixing the circularity is the single highest-value contribution to this project
right now.

---

## 6. How does a human sign off on a match?

SILOS separates *proposing* from *accepting*, and records who did which.

- `golden_records.csv` is the reviewable subset — pairs a human has decided on.
- `POST /api/review` persists a decision and writes it to the audit log **with
  the reviewer's identity**, not just that something happened
  (`backend/app.py:2156-2195`).
- **Engineers are excluded from that endpoint on purpose.** They build the
  candidate pairs, so letting them accept or reject them would defeat the
  separation of duties the audit trail exists to evidence. `steward` and
  `reviewer` only.

The audit log is hash-chained and Ed25519-signed, and
`tools/_verify_audit_chain.py` verifies the chain end to end. So the answer to
*"who decided these two columns are the same customer?"* is a signature-backed
record, not a hunch.

One qualification, because "signature-backed" is worth two different things
depending on one setting. The signing key is generated per process by
default, so the signature proves nobody re-signed the log inconsistently —
tamper-*evident*. Pin `$SILOS_AUDIT_PUBLIC_KEY_HEX` to a key you hold and it
becomes tamper-*proof* for anyone who does not have that key: a wholesale
re-signing fails verification. Without the pin, whoever can write the file
can re-sign the whole chain. The report prints which of the two you have;
it does not silently take the stronger reading.

One qualification, because "signature-backed" is worth two different things
depending on one setting. The signing key is generated per process by
default, so the signature proves nobody re-signed the log inconsistently —
tamper-*evident*. Pin `$SILOS_AUDIT_PUBLIC_KEY_HEX` to a key you hold and it
becomes tamper-*proof* for anyone who does not have that key: a wholesale
re-signing fails verification. Without the pin, whoever can write the file
can re-sign the whole chain. The report prints which of the two you have;
it does not silently take the stronger reading.

One qualification, because "signature-backed" is worth two different things
depending on one setting. The signing key is generated per process by
default, so the signature proves nobody re-signed the log inconsistently —
tamper-*evident*. Pin `$SILOS_AUDIT_PUBLIC_KEY_HEX` to a key you hold and it
becomes tamper-*proof* for anyone who does not have that key: a wholesale
re-signing fails verification. Without the pin, whoever can write the file
can re-sign the whole chain. The report prints which of the two you have;
it does not silently take the stronger reading.

---

## 7. Can I run this in an air-gapped environment?

Yes — that is the primary use case.

The socket guard is installed at import time, before any other `silos_mesh` import,
and blocks `socket.create_connection`, `socket.getaddrinfo`, `socket.connect`, `socket.connect_ex`,
`socket.sendto` and `socket.sendmsg` (`silos_mesh/security/air_gap.py`, installed at
`backend/app.py:99-102`).

Three caveats, stated plainly:

1. **It is a CPython-level control.** Code that does not go through the Python
   socket API — a C extension, a subprocess, a vendored library with its own
   networking — is not covered. `silos_mesh install` is not a substitute for a
   network-isolated host if your threat model requires one.
2. **`probe()` is a containment test, not a status flag.** It performs a real
   DNS resolution and a real socket connect and expects them to be refused, so
   the compliance report cannot say "compliant" while the control is broken.
3. **The tests run with `SILOS_ALLOW_NETWORK=1`** (`scripts/run_tests.py:49`),
   because pyarrow and the sqlite drivers may open sockets internally. Your
   production run does not.

Check your installation with `silos_mesh check-air-gap` or `GET /air-gap`.

---

## 8. What state does SILOS keep, and does it scale to more users?

Worth knowing before a multi-team deployment: **the rate limiter and the audit
denylist live in process memory.** A multi-worker deployment needs shared state
for both, or each worker enforces its own budget and can be bypassed by
rotating across workers.

This is in the README's *Known limitations*. It is repeated here because it is
the kind of thing that is fine in a pilot and is a finding in a penetration
test.

SILOS is otherwise stateless with respect to your data: it reads your sources
directly and writes artefacts to an output directory you choose. There is no
central store to size.

---

## 9. What would make me *not* use this?

Honesty cuts both ways, and a list like this is more useful than a sales page.

**Do not use SILOS if:**

- You need a data catalog, lineage, ownership or cost attribution. It is not
  that tool (§1).
- Your sources have essentially no data behind them. SILOS works by comparing
  value sets; with no values there is nothing to compare (§2).
- You need a proven accuracy figure before you commit. The benchmark is
  circular today and we say so (§5).
- You need cloud connectors validated by someone who ran them against a real
  warehouse. They have not been (§2).
- You need `weave.json` to be free of personal data. The row values are
  gone (§3), but a column **name** can be Art. 9 on its own, so the
  artefact is still personal data and should be handled as such.
- You need multi-worker HTTP serving with a shared rate-limit budget, without
  adding shared state (§8).

**SILOS is a good fit if** you have several silos describing the same entities,
you need to defend the mapping to a compliance officer, you cannot move the
data, and you want the evidence behind each decision to be a file rather than
a memory.
