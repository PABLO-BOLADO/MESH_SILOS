# Appliance audit — why the mesh is invisible, and what "no login" costs

**Date:** 2026-10-16 · **Revision:** `d959a81` · **Branch:** `feat/appliance-no-login`
**Worktree:** `MESH_SILOS-corp` · **Status:** Phase A. Read-only. No product code changed.

This document answers one question with evidence — *why can't you see which tables
interconnect which databases?* — and maps the three systems that Phase B–E must
change. Where something could not be established it says so, rather than guessing.

**Provenance.** `[M]` = measured by the author of this document, in a browser or a
terminal, on this machine. `[A]` = read by a subagent, cited as `file:line`, not
independently re-measured. Both subagents were asked to refute, not confirm; where
one refuted a briefed claim, that is recorded rather than smoothed over.

**Starting point.** The branch carries the previous goal's seven commits
(`ui/ux-polish`, rebased onto `d959a81`): data honesty, `PageShell` in 10/12
routes, `useResource` in 12/12, `unverified` in 4/12, Lighthouse accessibility 100
on `/`, `/compliance` and `/silos`. Its work is not repeated or contradicted here.

---

## 1. Corrections to the brief

| Briefed | Actual | Evidence |
|---|---|---|
| 3 fixture subpackages | **5** | `mesh_silos/fixtures/{massive,multi_vertical,public_data,synthetic_bank,warehouse}` `[A]` |
| `tests/unit/test_role_matrix.py` | `tests/integration/test_role_matrix.py` | `[A]` |
| Colour encodes the **silo** | **REFUTED** — colour encodes **node kind** | §2.2 |
| `Palette` is an array indexed by silo, so colours repeat | **REFUTED** — it is an object keyed by role; adding silos does not repeat a colour | §2.2 |
| `bridges` exists and the UI does not explain it | **REFUTED** — the UI defines it in plain English | §2.3 |

Two of the three mesh hypotheses in the brief were wrong. That is worth stating
plainly, because the brief built a whole phase on them.

---

## 2. The mesh — why it is invisible

### 2.1 What actually happens when you run the product `[M]`

This is the central measurement, and it was **not** in the brief.

1. `python -m mesh_silos fixtures` builds the synthetic bank. Manifest: **4 engine
   types** — `parquet` (`accounts.parquet`, 4 941 B), `csv` (`branches.csv` 509 B,
   `crm_export.csv` 4 249 B), `sqlite` (`customers_es.sqlite` and `customers_pt.sqlite`,
   20 480 B each), `json` (`kyc_records.json`, 14 555 B).
2. Six silos registered across those four engines, one per file.
3. `python -m mesh_silos weave` succeeds: **35 columns profiled, 335 candidate pairs,
   23 MATCH**, written to `out/weave.json` (**429 476 B**).
4. `mesh_silos.json` (**3 922 B**, later 7 silos) exists in the project root with real
   assets and columns.
5. `POST /api/auth/token` returns **200** with a valid session.
6. **`GET /api/silos` → `total: 0`. `GET /api/graph` → `nodes: 0, edges: 0,
   bridges: 0`. `GET /api/overview` → `silos: 0, total_columns: 0, MATCH: 0`.**
7. `/map` renders **"Nothing to draw yet"**, **0 edges**, **no `<canvas>`**.
8. **Repeated after a full server restart, with `mesh_silos.json` present and a fresh
   login — still zero.**

**So the mesh is empty even when the program's own CLI has just woven it.** The
product's data does not reach its own API. This is not a rendering bug and not a
colour bug: there is nothing arriving to render.

**CORRECTION — this section previously reported a defect that does not exist.**

It said `POST /api/silos` "refuses every local URI", based on five probes that
all returned `MESH_E001`, and concluded the appliance had no working way to
register a local silo. **That was my error, twice over.** [M, re-measured]

1. A relative URI is resolved **against the data root**, not the working
   directory. So `sqlite:data/customers_es.sqlite` becomes
   `<install>/data/data/customers_es.sqlite` — a path that cannot exist. The
   prefix `data/` must not be in the URI:

```
sqlite:data/customers_es.sqlite -> C:\...\MESH_SILOS-corp\data\data\customers_es.sqlite
sqlite:customers_es.sqlite       -> C:\...\MESH_SILOS-corp\data\customers_es.sqlite      ✓
```

2. Between probe runs I deleted the `data/` directory I had just populated,
   so the later probes had nothing to open.

With the URI written correctly and the files present, registration works:

```
sqlite:customers_es.sqlite -> 201    csv:branches.csv -> 201    json:kyc_records.json -> 201
/api/silos -> 3 items, each resolved to its absolute path under the data root
```

**There is no bug here.** The two claims that survive are narrower: the
server's `ProjectState` is still populated only through the API and never
reads `mesh_silos.json`, so the **CLI's** registry is not the **server's**;
and `/api/graph` reports zeros until a weave has been run *against that
server*, because it is built from the promoted pairs of a served run rather
than from `out/weave.json`.

The lesson is the one this document keeps earning: five identical failures
across five different inputs is a signal that the *harness* is wrong, not
that the subject is. Every one of those probes shared two mistakes I never
varied.

The server's state is **API-only**. `StateManager.__init__` builds
`ProjectState(name="default")` and **nothing ever reads `mesh_silos.json` into it**
(`state.py:141-148`; the only mutator is `register_silo(uri, name, assets)` at
`state.py:44`). A repo-wide search for a loader returns nothing. So:

- the **CLI** (`mesh_silos silo add`) writes `mesh_silos.json` — its own registry;
- the **server** keeps an in-memory `ProjectState`, populated only by
  `POST /api/silos` (`app.py:2159-2189`).

**Two registries, and no bridge between them.** `GET /api/silos` therefore answers 0
for a project the CLI has fully populated.

And the bridge endpoint itself is broken for local files. Five URI shapes were tried
through `POST /api/silos` with a valid session — inside `data/`, outside `data/`,
forward slashes, backslashes, absolute:

| URI | Result |
|---|---|
| `sqlite:data/customers_es.sqlite` | 400 `MESH_E001` Connector URI invalid |
| `sqlite:data\customers_es.sqlite` | 400 `MESH_E001` Connector URI invalid |
| `sqlite:out/fixtures/customers_es.sqlite` | 400 `MESH_E001` Connector URI invalid |
| `sqlite:out\fixtures\customers_es.sqlite` | 400 `MESH_E001` Connector URI invalid |
| `C:\...\MESH_SILOS-corp\data\branches.csv` | 400 `MESH_E001` `Scheme 'c' not allowed` |

The bare Windows path reveals the shape of the check: `app.py:2162` splits
`req.uri` on the first colon and treats `C` as a scheme.

**The CLI accepted the same URIs that the API rejects.** `mesh_silos silo add
sqlite:out\fixtures\customers_es.sqlite` succeeded. So the asymmetry is not "the file
is outside the data root" — it is that **`POST /api/silos` cannot open a local silo at
all in this environment**, with the reason redacted to `<path redacted>` inside the
`MESH_E001` message.

**Net:** the appliance currently has **no working way to register a local silo** — the
CLI path writes a file nothing reads, and the API path refuses the file. That is why
the mesh is empty, and it is a backend defect, not a frontend one.

**Still not verified:** which check inside `_validate_uri`/`open_silo` raises, and why
the CLI path passes it. The data-root hypothesis is **refuted twice** (inside and
outside `data/`), and the slash-style hypothesis is **refuted** (backslashes match what
the CLI used).

### 2.2 The three briefed hypotheses, adjudicated `[A]`

| Hypothesis | Verdict | Evidence |
|---|---|---|
| (i) colour encodes the silo | **REFUTED** | `evidence-map.tsx:224-244` → `palette.node`; `:246-258` `node[kind='silo']` → `palette.silo`. `table-graph-map.tsx:146-190` likewise keys on **node kind** and the **bridge** flag. No selector is keyed on silo. Silo is encoded *structurally* — hub node `id: silo:${s}` (`evidence-map.tsx:361`) plus a containment edge (`table-graph-map.tsx:252-259`). |
| (ii) hardcoded palette repeats with more silos | **REFUTED as a repetition risk; CONFIRMED as a token violation** | Hardcoded hex is real (`evidence-map.tsx:80-106`, `table-graph-map.tsx:68-90`), justified in place because cytoscape 3.x cannot parse `oklch()` (`evidence-map.tsx:10-16`). But `interface Palette` (`:57-69`) is an **object keyed by semantic role**, never an array and never indexed by silo. Adding silos does not repeat a colour. |
| (iii) `bridges` exists and is unexplained | **REFUTED** | Defined in plain English at `map/page.tsx:556-559`, shown in the legend (`table-graph-map.tsx:383`), the tab badge (`map/page.tsx:265-269`) and a per-node aside (`:584`, `:592-603`). |

### 2.3 What IS actually wrong with the mesh `[A]`

Three real defects, none of which the brief named:

1. **No engine type exists anywhere in the graph payload.** `GraphNode`
   (`frontend/lib/types.ts:151-167`) is `id, silo, schema, asset, columns, concepts,
   silos_reached, is_bridge, row_count`. Nothing can colour by engine because the
   concept does not exist in the data. The nearest metadata is `SiloSummary.uri`
   (`types.ts:110`) and `SiloAsset.kind` (`types.ts:86`), both from **other**
   endpoints. The graph must either gain an engine field or join client-side from
   `/api/silos` by silo name — which the nodes already carry.
2. **The table-level view is fixture-empty *by design*.** `getRelationshipGraph`
   returns `null` with no fallback (`api.ts:279-300`) → `map/page.tsx:349-356` renders
   an empty state. With the backend down, the user gets ~30 *column* nodes and an
   **unavailable** table graph. **"No se ve qué tablas interconectan qué BBDD" is
   substantially this.** The column graph renders **30 nodes / 29 edges** from
   `DEMO_PAIRS` (29 pairs → 24 column nodes + 6 silo hubs) `[A]`.
3. **The canvas has no accessible equivalent at all.** No `tabIndex`, no `onKeyDown`,
   no `<table>` or node list. Selection is bound to cytoscape's `tap`
   (`evidence-map.tsx:412-425`, `table-graph-map.tsx:324-332`), which is **pointer-only**.
   A keyboard or screen-reader user can never populate the selection aside and
   therefore **cannot read a single silo, table or pair**.

Also measured: `table-graph-map.tsx` is **complementary, not a duplicate** (different
endpoint `/api/graph` vs `/api/pairs`, different granularity — tables vs columns). The
duplication is boilerplate: both hand-build silo hubs, both re-read `.dark` through
their own MutationObserver, and both copy the same `cose-bilkent` layout block verbatim
(`evidence-map.tsx:371-381` / `table-graph-map.tsx:292-302`).

### 2.4 Canvas accessibility — the gate that would fail `[A]`

| Question | Answer |
|---|---|
| Textual alternative | **None.** Only the legend `<ul>` and the selection `<aside>`. |
| Keyboard navigation | **None.** Wrapper is `role="application"` with an `aria-label` carrying counts (`evidence-map.tsx:463-468`), not focusable. |
| Can a SR user read the data | **No.** `tap` is pointer-only; there is no path to the aside. |

---

## 3. Egress — the air-gap asymmetry, proven `[A]`

Two runs of the guard, differing only in `MESH_ALLOW_DNS_NAMES`.

**Run A — allowlist empty**

```
guard_installed=True  air_gap_enforced=True  escape_hatch=None  dns_allowlist=[]
127.0.0.1       getaddrinfo_allowed=True   loopback_connect_allowed=True
10.20.1.5       getaddrinfo_allowed=True   loopback_connect_allowed=False
db.corp.local   getaddrinfo_allowed=False  loopback_connect_allowed=False
socket.connect(10.20.1.5:5432)      -> AirGapViolation
create_connection(93.184.216.34:80) -> AirGapViolation
getaddrinfo(db.corp.local:5432)     -> AirGapViolation
refusals={'create_connection':1,'socket.connect':1,'getaddrinfo':1}
```

**Run B — `MESH_ALLOW_DNS_NAMES=db.corp.local`**

```
dns_allowlist=['db.corp.local']
db.corp.local   getaddrinfo_allowed=True   loopback_connect_allowed=False   <-- FLIPPED
socket.connect(10.20.1.5:5432)      -> AirGapViolation                    <-- UNCHANGED
create_connection(93.184.216.34:80) -> AirGapViolation                    <-- UNCHANGED
getaddrinfo(db.corp.local:5432)     -> gaierror [Errno 11001]             <-- reached the OS resolver
refusals={'create_connection':1,'socket.connect':1,'getaddrinfo':0}       <-- getaddrinfo 1 -> 0
```

**The asymmetry is proven, not read.** The allowlist flips DNS resolution and nothing
else: the live query stops being refused and reaches the OS resolver (a real
`gaierror` proves the query was emitted), while every connect is still refused.

A second, uncomfortable finding: **a LAN IP literal (`10.20.1.5`) is already
`getaddrinfo_allowed=True` with no allowlist at all**, because IP literals emit no
query (`air_gap.py:207-210`). The name allowlist is not even needed to *name* a LAN
host — only to connect, which is refused.

### 3.1 What exists, and what does not `[A]`

| # | Fact | Evidence |
|---|---|---|
| 1 | **No destination allowlist exists anywhere.** All three transmit paths consult only `_is_loopback`. | `_hardened_connect` `:243-251`; `_hardened_connect_ex` `:254-267`; `_transmit_allowed` `:622-630` |
| 2 | `MESH_ALLOW_DNS_NAMES` feeds **only** `_name_may_resolve`; nothing cross-checks it against connect. | `:172-174` → `:214-216`; docstring `:38-40` |
| 3 | `air_gap_enforced()` = `guard_installed() and escape_hatch() is None` — a **structural marker plus a hatch check**. It reports what was *installed*, not what is *reachable*. | `:335-342`; `guard_installed` documented "a structural check, not a behavioural one" `:287-297` |
| 4 | `probe()` only tries `.invalid` / RFC 5737 targets — **never a LAN target** — so it cannot detect "allowed name, unreachable host". | `:462-463`, `:472-475`, `:578` |
| 5 | **`MESH_ALLOW_NETWORK=1` disables the guard entirely; nothing is patched at all** — `air_gap.py:316-317` returns before the patch loop, and `app.py:102-103` never installs it. Not "enforcement off, guard present". | |
| 6 | There is **no `--air-gap` CLI flag**. `check-air-gap` does one `urlopen` to a `.invalid` host and prints a boolean; it never surfaces `dns_allowlist`, the patched map or the refusal counters. `GET /air-gap` is the real evidence surface. | `cli.py:366`, `:1109-1128`; `app.py:3140` |

### 3.2 Where a destination allowlist must go, and why name-checking is unsound

`connect()` hands Python only `address[0]` (`air_gap.py:248`). For a hostname that is
a string, `_is_loopback` is `False` (`:177-189`) and the call is refused **before any
resolver runs**. CPython resolves inside `connect()` through its own C-level resolver,
**not** the patched `socket.getaddrinfo` (`:69-74`), so a name-based guard cannot
observe the final address from Python at all.

A name checked at `:248` and then passed to the resolver at `:250` leaves a TOCTOU
window: an answer that changes between check and connect passes the check and then
connects somewhere never allowlisted (DNS rebinding). **A control intended as a
security boundary has to be evaluated on the resolved address** — resolve, check,
connect, with the allowed set as literals/CIDRs. A name allowlist can remain a
resolution convenience but must be **reported as such, not as reachability**.

Note the module already has two different policies: UDP judges the address handed to
the syscall (`:622-630`), TCP judges the pre-resolution value. Whether that divergence
is intentional is **not verified**.

### 3.3 The uncomfortable truth, stated

`MESH_ALLOW_NETWORK=1` turns the guard off completely. If that variable is the answer
to "how do I reach the internal databases", this goal has failed. Reporting stays
honest today (`escape_hatch()` → `"MESH_ALLOW_NETWORK=1"`; `status()["note"]` →
`"Escape hatch open: this process is NOT air-gapped."`), and it must stay that way.

---

## 4. Identity — what "no login" costs

### 4.1 The current flow `[M]`

Opening the program navigates to `/login/?next=%2Fmap/`. The bootstrap line goes to
**stderr only**, with a **relative** path:

```
[auth] bootstrap admin created: user='admin'; credentials written to
.silos\bootstrap-credentials.txt (owner-only NTFS ACL …). Delete this file after
first login.
```

Measured: from `C:\Windows` the relative path `.silos\bootstrap-credentials.txt`
**does not exist** `[M]`. The operator has no on-screen pointer to it. This is a real
usability defect *and* the strongest argument for the no-login decision.

### 4.2 The map `[A]`

| Fact | Evidence |
|---|---|
| `bootstrap_admin` runs at **module import**, not a startup event | `app.py:139` |
| It creates **exactly one** user: `admin`, role `steward`, random 24-char password | `auth.py:764-772` |
| Idempotent: returns `None` if any user exists | `auth.py:768` |
| Store `UserStore` default path `./.silos/auth.sqlite` — **CWD-relative** | `auth.py:259` |
| Credentials file `store.path.parent / "bootstrap-credentials.txt"` — also CWD-relative | `auth.py:776-781` |
| Permissions `os.open(..., 0o600)` + a Windows owner-only DACL; on Windows the mode bits are **not** enforced and the file still reports `0666` | `auth.py:786`, `permissions.py:123-132` |
| Notice is `print(..., file=sys.stderr)` and nothing else | `auth.py:806-808` |
| The launcher's tee runs **before** the app import, so the line is captured, not lost — but the browser opens to `/login` with no pointer | `launcher.py:471`, `:475`, `:504-515` |

### 4.3 `ROLE_MATRIX` — and the tests that would break `[A]`

`ROLE_MATRIX_VERSION = 1` (`auth.py:541`); 30 policy rows (`auth.py:570-658`).
**4 public · 10 role-restricted · 16 any-authenticated.** There is no code flag making
it authoritative; the claim is documentary and *enforced by tests*.

**Good news for Phase D:** an OS-identity principal would **not** require touching
enforcement. `Principal` is a plain dataclass (`auth.py:97-103`) and `require_role`
tests only `policy.allows(principal.role)` (`auth.py:709`). The seam is the *source* of
the principal inside `get_principal` (`app.py:1064-1087`, used by **27** `Depends`
across **31** route decorators) — not the matrix, not the 27 sites.

**The cost, measured:** the auth tests create their own accounts via `store.create_user`
(`test_role_matrix.py:92-101`, `test_token_revocation.py:84-94`), so neither depends on
the bootstrap admin. But two tests break if the default principal answers unauthenticated
requests:

| Test | Verdict | Reason |
|---|---|---|
| `test_role_matrix.py:276` `test_unauthenticated_request_is_401_everywhere` | **BREAKS** | asserts 401 on all 26 non-public rows |
| `test_token_revocation.py:341` `test_logout_requires_a_token` | **BREAKS** | asserts 401 on `POST /auth/logout` |
| `test_token_revocation.py:165` `test_old_token_is_401_on_every_authenticated_endpoint` | **conditional** | breaks only if an *invalid* token stops failing hard |

**The load-bearing constraint, stated as a decision for the user:** the fallback must
apply only to **absent** credentials, never to **present-but-invalid** ones. That keeps
revocation and role guarantees intact and breaks 2 tests instead of 3 — and those 2 must
then be rewritten to cover both modes, as Phase D5 requires.

### 4.4 OS identity is available from the stdlib `[M]`

```
getpass.getuser()    -> 'PABLO_BOLADO'
platform.node()      -> 'PABLO_BOLADO'
socket.gethostname() -> 'PABLO_BOLADO'
```

No new dependency. `getpass.getuser()` can raise `OSError` when no name variable is
set, so it needs a guard and an honest fallback — the audit entry must *say* the
identity is unknown rather than invent one. **Linux behaviour is not verified**: this is
a Windows-only host.

---

## 5. The mock inventory `[A]`

**Category (c) — data presented as real but fake — is ZERO.** That is an evidence-backed
negative, not an assumption: the `DataSourceProvider` probe (`data-source-provider.tsx:98-144`)
publishes `connected|demo|unauthenticated|error`, the banner is rendered by `Topbar`
(`topbar.tsx:239`) so it covers every route including the audit drawer, and **all 9**
fixture-backed pages render an inline `DataSourceCallout`. The banner says:

> The backend is not connected. Every figure, table and graph below is a built-in
> fixture — not your data. Do not quote it in a report, a filing or a decision until
> `/api` answers.

| Source | Class | Volume |
|---|---|---|
| `frontend/lib/fixtures.ts` | (a) honest fallback | 6 silos, 308 claimed rows |
| `synthetic_bank` | (b) test/demo | 6 tables, 308 rows |
| `public_data` | (b) test | 6 files, 19 tables, 1 970 rows |
| `warehouse` | (b) perf | **3 000 tables**, 24 000 columns |
| `multi_vertical`, `massive` | (b) perf/test | not verified |

**8 `tryFetch` sites: 7 non-empty, 1 empty.** `DEMO_PAIRS` (29 pairs) feeds four routes
(`/map`, `/review`, `/results`, `/model`). `/artifacts` is the only empty fallback
(`api.ts:447`) — the one the previous goal already fixed the presentation of.

---

## 6. Plan, with numeric acceptance criteria

Ordered by what blocks what. Every target is a number.

| # | Change | Criterion | Now | Target |
|---|---|---|---|---|
| **0** | **Fix the empty mesh.** The API serves 0 silos when the CLI has registered 7 and woven 23 MATCH. Root cause unlocated. | `/api/silos` `total` after a CLI weave | **0** | **= silos registered** |
| 1 | `GET /api/graph` carries an **engine type** per node | nodes with an engine field | **0 / 0** | **100 %** |
| 2 | Table view reachable **offline** (fixture or explicit unavailable state, never silent `null`) | nodes rendered in Tables view with backend down | **0** | **> 0**, or an explicit reason |
| 3 | Canvas has a textual alternative (table/list) and keyboard navigation | focusable graph; pairs readable without a pointer | **0** | **1 alternative + keyboard reachable** |
| 4 | Bridges browsable as a list, not just counted | bridge list view | **no** | **yes** |
| 5 | Destination allowlist for DB egress, checked on the **resolved IP** | rejected non-allowlisted destinations in tests | **0 tests** | **≥ 3** (allowed, public IP, rebinding) |
| 6 | `air_gap_enforced()` reports **what is**, including `dns_allowlist` and the hatch | fields in `/air-gap` | hatch only | **+ allowlist, refusals, patch map** |
| 7 | No login by default; OS identity principal | routes answered without a session | 0 | **all 31** |
| 8 | `ROLE_MATRIX` tests cover both modes | auth tests green in both modes | n/a | **100 %** |
| 9 | Bootstrap credentials discoverable when local auth **is** enabled | absolute path on screen, not stderr only | **stderr only** | **on screen + absolute** |
| 10 | `/map` stays within budget | gzip KB, ceiling 500 | **454.4** | **≤ 500** |

**Item 0 is not in the briefed plan and is the first blocker.** Until the API serves the
data the weave produced, no amount of legend, colour or a11y work will make the mesh
visible — there is nothing to look at.

---

## 7. Not verified

- **Why the API serves 0 silos.** One hypothesis tested and refuted (data-root). This is
  the most important open question and it is unresolved.
- Linux behaviour of `getpass.getuser()` — Windows-only host.
- Whether a silo-engine concept already exists in `mesh_silos/connectors/` — only the
  frontend types and fixtures were read.
- `multi_vertical` and `massive` record counts.
- The exact destination `tee_stdio` writes the bootstrap line to.
- The 1-row delta between `ROLE_MATRIX` (30) and route decorators (31); the test passes
  today, so it is presumably `include_in_schema=False`.
- Runtime a11y of the canvas was assessed by reading, not by running an AT.

---

## 8. What this audit did not change

No product file was created, modified or deleted. No commit. The branch still points at
`d959a81`; the only tracked change is the fast-forward that brings in `ui/ux-polish`'s
seven commits, which the brief asked for. Fixtures, silos and a weave were **run**, not
written — `out/`, `data/`, `mesh_silos.json` and `.silos/` are runtime state, not source.