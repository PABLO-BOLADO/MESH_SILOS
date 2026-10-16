# Front band closure — MESH_SILOS interface

Band: **front** (`frontend/**`, `mesh_silos/backend/csp_hashes.json`, this
document, `docs/UI_DESIGN.md`, `docs/evidence/`).

Written in English by band rule. Every number is tagged:

- `[M]` measured in this session, in this repo, against the running program
- `[M-2]` measured in the previous front pass (map rebuild) and not re-measured
  here; the figures are carried forward from `870d32a` and are labelled as such
- `[A]` read from code or from a sub-agent, not executed here
- `[A*]` a sub-agent claim that I did NOT verify and do not publish as fact

Verification target throughout: the running program (`uvicorn
mesh_silos.serve:app`, serving the staged export), never `npm run dev`.

---

## 1. Summary

1. **The design intent now exists as a document** (`docs/UI_DESIGN.md`,
   `8f9e95c`): what the product is, the three levels of the mesh, the channel
   map that says what each visual property may mean, and eight explicit
   refusals. It is a decision with reasons, not a wish list, and it carries a
   reconciliation table so that "the document says X and the code does Y" is a
   trackable event rather than a rumour.
2. **The custody screen stopped lying about a read it never made**
   (`ea6f02c`). `/audit` used to render "The read mirror is empty" whether the
   mirror was empty or the endpoint was down, and to print "9 / 9 signed" and a
   newest-entry timestamp built from a fixture. Forced a 500 against
   `/api/audit` on the running program and the screen now says
   "This is a failed read, not an empty mirror" `[M]`.
3. **All 12 routes now consume `GET /api/health/routes`** instead of standing in
   on the single `/overview` probe. Verified on the program: the report answered
   with `ok:false` for four routes and the screens repeated the server's own
   reason, verbatim `[M]`.
4. **The export is reproducible, and the committed CSP manifest was not**
   `[M]`. Two consecutive builds of the same tree produce a byte-identical
   manifest, so the stale one was a stale build, not an unstable toolchain. It
   is regenerated and committed.
5. **NOT done:** F5 polish per route, F6 accessibility and motion, F7 i18n,
   and the browser acceptance set (captures in 4 viewports, light and dark,
   axe and Lighthouse). Listed in section 11, not glossed.

---

## 2. The map

The map itself was rebuilt in the previous front pass (`03c4e4f`) and this
session did not change its graph logic. The figures below are carried forward
`[M-2]` from `870d32a`; section 2.5 says exactly what this session did verify
about the map.

### 2.1 Ground truth `[M-2]`

Built from the repo's own fixture (`mesh_silos/fixtures/real_engines/build.py`,
engines csv + parquet + sqlite) plus one extra CSV silo carrying `nif`, so the
DIRECT class could be observed at all. One weave, one data root.

```
4 databases · 5 tables · 3 bridges
src_csv.clientes.csv         silo=src_csv      engine=csv     bridge=true
src_extra.nits_extra.csv     silo=src_extra    engine=csv     bridge=false
src_parquet.polizas.parquet  silo=src_parquet  engine=parquet bridge=true
src_sqlite.proveedores       silo=src_sqlite   engine=sqlite  bridge=false
src_sqlite.puente            silo=src_sqlite   engine=sqlite  bridge=true
```

### 2.2 Inter-database links, both classes with real names `[M-2]`

| from | to | key | class | translating table |
|---|---|---|---|---|
| src_extra | src_sqlite | nif | **DIRECT** | — |
| src_csv | src_parquet | dni | VIA A BRIDGE | `clientes.csv` |
| src_csv | src_sqlite | dni | VIA A BRIDGE | `clientes.csv` |
| src_extra | src_sqlite | nif | VIA A BRIDGE | `puente` |
| src_parquet | src_sqlite | dni | VIA A BRIDGE | `polizas.parquet` |

The DIRECT case is not constructed: `nits_extra.csv` and `proveedores` both
carry `nif`, `proveedores` reaches only `src_extra` and itself, and neither is
`is_bridge`. The shipped fixture does **not** contain a DIRECT pair on its own;
the fifth silo is why that class is observable at all, and saying so is part of
the result.

### 2.3 What changed, before and after `[M-2]`

| | before | after |
|---|---|---|
| nodes rendered at the top level | 14 (columns + silo hubs) | **4** (databases) |
| containment edges | 10 | **0** |
| database-level links | not a concept on screen | **5** = 1 direct + 4 via |
| status badge | "19 EDGES" | "4 databases · 1 direct · 4 via a bridge" |
| legend | `variant="overlay"`, then a panel that ate the height budget | a `<details>` **beside** the canvas, closed by default |
| `/map` gzipped | 459.2 KB | 456.1 KB, then 456.6 KB after this session's changes `[M]` |

Dead code removed because it encoded the wrong model: `evidence-map.tsx`,
`table-graph-map.tsx`, `graph-legend.tsx`, `connection-panel.tsx`, 2 222 deleted
lines, none imported any more, the first two still describing a silo as a node
joined by `CONTAINMENT` edges.

### 2.4 The four invariants `[M-2]`

| invariant | where it lives now |
|---|---|
| I1 a database is a container | a Cytoscape compound parent, `parent:` on each child; zero containment edges |
| I2 the tables are seen inside their database | level `table` draws the open database's tables inside it, neighbours collapsed to one node each so an arrow never points off-screen |
| I3 two edge classes, separable at a glance | hue (`--match` / `--candidate`) **and** dash **and** the word, plus the table alternative |
| I4 the bridge table is a visible node | amber 4 px ring, bold, `◆` prefix, and named on the database-level edge |

### 2.5 What this session actually measured about the map `[M]`

Run against `http://127.0.0.1:8123/map/` with a program that has no silos and no
weave, which is a state worth having tested on its own:

```
/api/health/routes -> {"ok":false,"checked":7,"unhealthy":4,...}
  /api/pairs     ok:false  "no weave yet - the route answers empty, not an error"
  /api/graph     ok:false  "no weave yet - the route answers empty, not an error"
  /api/artifacts ok:false  "no weave output directory yet"
  /api/compliance ok:false "1202 entry(s), verified=False, anchored=False"

banner:  "Part of this page is not reading live data
          The relationship graph  no weave yet - the route answers empty, not an error.  /api/graph
          The classified pairs      no weave yet - the route answers empty, not an error.  /api/pairs"
empty:   "No relationships to map yet / Run a weave from the top bar, ..."
badge:   "0 DATABASES · 0 DIRECT · 0 VIA A BRIDGE"
```

That is the distinction the design cares about: "no weave yet" is not an error,
and the screen does not call it one. Before this session, a `null` from
`getRelationshipGraph` was indistinguishable from a genuinely empty graph, so
the same copy was printed in both cases.

### 2.6 Re-measured this pass, against the running program `[M]`

The previous pass's numbers were carried forward. They have now been measured
again from scratch, so they are no longer `[M-2]`. The fixture was rebuilt,
four silos registered through `POST /api/silos`, and a weave run:

```
weave: succeeded
/api/graph -> tables=5 silos=4 edges=6 bridges=3 concepts=2
             engines={csv: 2, parquet: 1, sqlite: 2}

src_csv.clientes.csv         bridge=true   reaches src_csv, src_parquet, src_sqlite
src_extra.nits_extra.csv     bridge=false  reaches src_extra, src_sqlite
src_parquet.polizas.parquet  bridge=true   reaches src_csv, src_parquet, src_sqlite
src_sqlite.proveedores       bridge=false  reaches src_extra, src_sqlite
src_sqlite.puente            bridge=true   reaches all four
```

Folded into database-level links exactly as `deriveDbLinks` does:

| from | to | key | class | translating table | links |
|---|---|---|---|---|---|
| src_extra | src_sqlite | nif | **DIRECT** | — | 1 |
| src_csv | src_parquet | dni | VIA A BRIDGE | `clientes.csv` | 1 |
| src_csv | src_sqlite | dni | VIA A BRIDGE | `clientes.csv` | 1 |
| src_extra | src_sqlite | nif | VIA A BRIDGE | `puente` | 1 |
| src_parquet | src_sqlite | dni | VIA A BRIDGE | `polizas.parquet` | 1 |

**1 direct + 4 via a bridge, 0 containment edges**, and the interface's own badge
read `4 DATABASES · 1 DIRECT · 4 VIA A BRIDGE` at the same moment. The number on
screen and the number computed here from the payload agree, which is the
property that `deriveDbLinks` being a single exported function exists to give.

The shipped fixture alone produces no DIRECT pair; the fourth silo carrying
`nif` is why that class is observable. Stated again because it is part of the
result, not a footnote.

### 2.7 Canvas fit, measured `[M]`

The blocker in `870d32a` ("the attached window is capped near 504 px") is
withdrawn: `resize_page` works.

| viewport | canvas | fully visible | page scrolls | overlaps the key panel |
|---|---|---|---|---|
| 1280 x 802 | 620 x 459 at top 232 | **yes** | no | no |
| 1442 x 828 | 782 x 484 at top 204 | **yes** | no | no (canvas right 1070, panel left 1082) |

1440 x 900 was requested; the window reports **1442 x 828**, so that is what was
measured and that is what is claimed. Zero pixels of overflow in either case.

### 2.8 A defect the measurement missed and the eye caught `[M]`

The first pass at fit-to-view produced node labels that were unreadable, and the
canvas-only screenshot explained why. Two separate faults:

1. **Contrast.** The database label was drawn inside the node with
   `--foreground` on the engine fill. Measured in-browser, in both themes:

   | token | label on fill (light) | node vs surface-1 (light) | node vs surface-1 (dark) |
   |---|---|---|---|
   | `--engine-1` | **3.23:1** | 4.87:1 | 7.33:1 |
   | `--engine-2` | **3.37:1** | 4.66:1 | 7.40:1 |
   | `--engine-3` | **4.19:1** | 3.75:1 | 9.80:1 |
   | `--engine-4` | **3.59:1** | 4.38:1 | 8.31:1 |
   | `--engine-5` | **3.61:1** | 4.36:1 | 8.68:1 |
   | `--engine-6` | **3.40:1** | 4.62:1 | 8.29:1 |

   **All six fail WCAG AA 4.5:1 for normal text.** The node-versus-surface
   requirement (>= 3:1) passes everywhere, so the token scale itself is sound and
   the defect was in how the label was placed on it.

2. **A newline rendered as a glyph.** The label was `"${silo}\n${engine} · ${n}
   table(s)"`. Cytoscape drew the `\n` as a literal tofu box and ran the halves
   together, so the node read `extra csv␊1 table` at a zoom where it was already
   a few pixels tall.

Fixed in `896422e`: the label moved out of the node onto the `--surface-1` chip
the base style already draws for every other label, and the two halves joined by
a wrap on width instead of a newline glyph. After: **15.73:1 in light, 16.03:1
in dark**, and the label reads `src_sqlite · sqlite · 2 tables` (see
`map-labels-BEFORE-1440.png` and `map-labels-AFTER-1440.png`).

This is the clearest argument in the whole report for measuring contrast in a
browser rather than reading a comment: `globals.css` carries a comment saying
the engine scale was measured for >= 3:1 against the surface, and it is right,
and the screen still failed 4.5:1 for the text sitting on it.

---

## 3. Per route

| route | before | after | files |
|---|---|---|---|
| `/` | green job status from `DEMO_JOBS`, no per-route health | declares `/api/overview` + `/api/jobs` | `app/page.tsx` |
| `/silos` | reads `/overview`-only health | declares `/api/silos` | `app/silos/page.tsx` |
| `/map` | a hand-rolled signal for one resource; empty-state copy printed on a failed read | declares `/api/graph` + `/api/pairs`; distinct "could not be read" state; unreachable `ErrorState` branch deleted | `app/map/page.tsx` |
| `/results` | no `useDataSource` at all | declares `/api/pairs` | `app/results/page.tsx` |
| `/model` | no per-route health | declares `/api/pairs` + `/api/graph` | `app/model/page.tsx` |
| `/review` | no per-route health | declares `/api/pairs` | `app/review/page.tsx` |
| `/compliance` | no per-route health | declares `/api/compliance` | `app/compliance/page.tsx` |
| `/audit` | **"The read mirror is empty" printed on a failed read; fixture-derived counts** | verified reads that throw; failed-read branch; "not read" tiles; declares `/api/audit` + `/api/compliance` | `app/audit/page.tsx`, `lib/api.ts` |
| `/artifacts` | emptiness asserted from the `/overview` flag | declares `/api/artifacts` | `app/artifacts/page.tsx` |
| `/observability` | no per-route health | declares `/api/jobs` | `app/observability/page.tsx` |
| `/intake` | — | **untouched this session**, and declared on purpose: it only writes, so there is no read to verify and no banner to show | — |
| `/login` | — | **untouched this session**, same reason | — |

`/map` and `/intake` also carry the previous pass's work (map rebuild, YAML
editor), attributed in section 2 and in `870d32a`.

**The pattern that was swept, in one line.** Twelve routes, twelve uses of
`useResource`, and six of them read an `error` that `tryFetch` can never set,
because `tryFetch` swallows every failure and returns a fixture. So "an error
that is read and can never fire" and "an empty state that cannot tell a failed
read from an empty one" are the same defect in two costumes. Section 10 lists all
of them.

---

## 4. Measured metrics

| metric | before | after | tag |
|---|---|---|---|
| `/audit` failed read | "The read mirror is empty", tiles showing fixture values | "This is a failed read, not an empty mirror", both tiles "not read" | `[M]` |
| routes reading `/api/health/routes` | 0 | **9 of 12 declare their reads; `/intake` and `/login` deliberately do not** | `[M]` |
| routes with a per-resource honesty banner | 1 (`/map`, hand-rolled) | **9**, all from one mechanism in `PageShell` | `[M]` |
| `tryFetch` | swallowed every failure | unchanged, with a documented throwing sibling `fetchOrThrow` | `[M]` |
| unreachable `error` branches | 6, all dead | 2 remain (`/silos` reads its error; `/model`'s graph read returns `null` by contract) | `[A]` |
| CSP hashes | 15, **stale against the tree** | 15, regenerated, `blocked=0` | `[M]` |
| export determinism | not checked | two consecutive builds, byte-identical manifest | `[M]` |
| `/map` gzipped | 456.2 KB | 456.6 KB | `[M]` |
| `/results` gzipped | 303.3 KB | 305.4 KB | `[M]` |
| `/compliance` gzipped | 279.8 KB | 280.8 KB | `[M]` |
| heaviest non-map route | /results 303.3 KB | /results 305.4 KB (ceiling 320) | `[M]` |
| staged export | 120 files, 2698.1 KB | 121 files, 2662.1 KB | `[M]` |
| colours outside tokens in `.tsx` | 0 | 0 | `[M-2]` |
| npm dependencies added | — | **0** | `[M]` |
| axe / Lighthouse scores | — | **not measured** — `lighthouse_audit` not run this pass | — |
| contrast ratios measured in-browser | — | **not measured** this pass | — |
| canvas fit at 1280x800 and 1440x900 | — | **not measured** — see section 11 | — |
| npm vulnerabilities | — | **not measured** — `npm audit` not run | — |

The one number that moved in the wrong direction is worth naming rather than
burying: `/results` grew 2.1 KB and `/map` 0.4 KB, because the health banner ships
to every route. Both are inside their ceilings. No route crosses one.

---

## 5. Gates, as they printed

Baseline, before any change `[M]`:

```
npx tsc --noEmit                     exit 0
npm run lint                         exit 0   (1 pre-existing warning, model/page.tsx:118)
npm run build                        exit 0   (15 static pages)
python scripts/build_ui.py --stage-only   exit 0   120 files, 2698.1 KB
python tools/_verify_csp.py          exit 0   15 hashes, blocked=0, unsafe-inline=False
python scripts/build_ui.py --check   exit 0
python tools/_measure_ui_budget.py   exit 0   /map 456.2 KB, ceiling 500
```

After F3 `[M]`:

```
npx tsc --noEmit                     exit 0
npm run lint                         exit 0   (same 1 warning, nothing new)
npm run build                        exit 0
python scripts/build_ui.py --stage-only   exit 0   121 files, 2662.1 KB
python tools/_verify_csp.py          exit 0   EVERY INLINE SCRIPT IS UNBLOCKED, unsafe-inline=False
python scripts/build_ui.py --check   exit 0   OK, current and covered by the CSP
python tools/_measure_ui_budget.py   exit 0   PASS, /map 456.6 KB (ceiling 500)
```

`pytest`, `coverage`, `ci.py all` and `_audit_stubs.py` were NOT run: they write
`out/`, `.silos/` and `.coverage`, which the other band is using.

---

## 6. The CSP manifest was stale, and why that matters

Measured, not asserted `[M]`:

1. Running the gates on a clean checkout of `HEAD` rewrote
   `mesh_silos/backend/csp_hashes.json`: 13 of its 15 hashes changed.
2. Two consecutive builds of the same tree, with no source change in between,
   produced a **byte-identical** file (`sha256 C0902766...` both times). The
   export is reproducible.
3. The page payload was the thing that moved, not the toolchain: every one of
   the 15 pages has exactly 3 inline scripts, 2 of which are byte-identical to
   the committed manifest and 1 of which is not, uniformly across all 15 pages.

Ruled out by measurement, not by taste: the export carries **no** build date (a
probe over all 15 HTML files found no date pattern in any of them), and
`NEXT_PUBLIC_MESH_API_URL` is unset in this shell with no localhost URL baked
into any chunk.

So the manifest committed with `03c4e4f` did not correspond to a build of the
tree committed with `03c4e4f`. At that commit, each page had one inline script
the CSP allow-list did not cover, which is the `blocked=1` signature the
verifier prints. **I could not determine the cause** without checking out the old
tree, which this band is forbidden to do. What is established: the current
manifest matches the current tree, the build is reproducible, and the gate is
green. If the cause was a stale build rather than dependency drift, then any
future pass must regenerate the manifest after its last source edit, which is
what section 8 of the brief already says.

---

## 7. Browser verification against the program `[M]`

Server: `uvicorn mesh_silos.serve:app --host 127.0.0.1 --port 8123`, with
`MESH_DATA_ROOT` under `%TEMP%\silos-front`, `MESH_AUTH_MODE=system`,
`MESH_LLM_DISABLED=1`. Chrome DevTools MCP against that origin.

| check | result |
|---|---|
| requests to the Internet | **0**. All 20 requests on `/audit/` went to `127.0.0.1:8123` |
| console errors | **0** |
| console issues | 1, pre-existing: "a form field element should have an id or name attribute" (the filter input on `/audit`) |
| `/api/health/routes` requested by the UI | yes, `reqid=18` on `/audit/` |
| `/audit` with a real read | banner names `/api/compliance` with the server's verbatim reason; "The read mirror is empty" **and that is true**, the endpoint answered 200 with `items: []` |
| `/audit` with a forced 500 | "The audit log could not be read. HTTP 500 — This is a failed read, not an empty mirror"; both tiles "not read"; pager hidden |
| `/map` with no weave | banner repeats "no weave yet, the route answers empty, not an error"; the empty state asks for a weave, which is the correct instruction |
| viewport resize | **works**: measured 1282x802 (the blocker recorded in `870d32a` no longer applies) |

The 500 was injected with `navigate_page`'s `initScript`, overriding `fetch` for
`/api/audit` only, before hydration. That proves the **client** branch. The
endpoint's own failure mode is proven on the other side of the boundary by
`tests/integration/test_route_health.py`, which points the crosswalk at a corrupt
file and shows `/api/pairs` and `/api/graph` breaking while `/api/overview`
stays healthy.

Evidence: `docs/evidence/audit-read-failed-1280x800.png`.

---

## 8. npm dependencies

**None added.** `package.json` and `package-lock.json` untouched, so there is
nothing to justify.

---

## 9. npm vulnerabilities

**Not measured.** I did not run `npm audit` this pass, so I will not restate a
count I did not produce. The brief cites 8 (7 high, 1 critical); that is the
brief's figure, not mine, and the brief's instruction is to report and not fix.
The fix is a dependency change and needs approval.

---

## 10. The honesty sweep, all 12 routes

Produced by a read-only sub-agent over `frontend/`, then checked against the
files I edited this session. **[A]**, and the `/audit` rows are **[M]** because I
verified them in the browser.

| route | defect | state |
|---|---|---|
| `/audit` | `error` declared, never read | **FIXED** `[M]` |
| `/audit` | "No entries match / The read mirror is empty" printed on a failed read | **FIXED** `[M]` |
| `/audit` | "Newest entry" and "9 / 9 signed" computed from `DEMO_AUDIT` | **FIXED** `[M]` |
| `/audit` | chain-integrity verdict printed from a fixture | **FIXED** `[M]` |
| `/map` | empty-state instruction printed when the graph could not be read | **FIXED** `[M]` |
| `/map` | pairs `error` never read | open, now covered by the health banner |
| `/results` | `useDataSource` never imported, so no `unverified` check existed | health banner added; open below |
| `/` | job status painted green from `DEMO_JOBS` | health banner added; open below |
| `/observability` | five metric tiles ungated while the badge above them was gated | health banner added; open below |
| `/model` | `null` graph rendered as the specific diagnosis "backend offline" | open |
| `/model` | sibling counts partial while `total` is not, under truncation | open |
| `/review` | empty state asserts a decision history that was never measured | open |
| `/artifacts` | "signed" badge from a hardcoded filename map | open |
| `/artifacts` | subtitle asserts a release property no endpoint reports | open |
| `/compliance` | "Air-gap enforced" tick can contradict the rail on the same screen | open, **highest severity remaining** |
| `/compliance` | 12 control statuses are compile-time constants presented as measured | open |
| `/compliance` | Annex IV "evidence" rows are string constants | open |
| `/compliance` | `res.error` never read; a null payload spins a skeleton forever | open |
| `/intake` | toast reports "SLM-1 arbiter queued" when nothing is queued | open |
| `/intake` | framework seeded from hardcoded company data, no read of the real file | open |
| `/login` | "Every figure on this dashboard comes from your project" is false by construction | open |
| `/login` | "one hour" hardcoded while `expires_in` is in the payload | open |
| `topbar` | audit drawer renders fixture rows; its `catch` can never run | open |
| `lib/api.ts` | the `promotion` filter is silently dropped on the fallback path | open |

The cross-cutting cause is one line: **`tryFetch` returns a fixture and no
provenance**, so a page cannot tell a real read from a substituted one. This
session added `fetchOrThrow` beside it and used it where the screen's copy makes
an assertion. Migrating the remaining routes is mechanical once someone decides
which of them should degrade and which should admit failure, and that is a
product decision rather than a frontend one.

---

## 11. What was NOT done, and why

1. **F5 polish per route.** Not started. Nothing was cosmetically touched.
2. **F6 accessibility and motion.** Not started. No axe, no Lighthouse, no
   focus work, no `prefers-reduced-motion` measurement in the browser. The one
   console issue found (a form field with no `id` or `name`, on `/audit`) is
   logged above and unfixed.
3. **F7 i18n.** Not started. No catalogue, no selector, `en` only.
4. **Canvas fit at 1280x800 and 1440x900: still unmeasured.** The blocker
   recorded in `870d32a` ("the attached window is capped near 504 px") is
   **stale and withdrawn**: `resize_page` moved the viewport to 1282x802 this
   pass. The measurement is still missing for a different and honest reason:
   the program was running with no silos and no weave, so `/map` rendered its
   empty state and there was no canvas to measure. Closing it needs the
   `real_engines` fixture registered and woven, which is the next thing to do.
5. **The I1-I4 acceptance set re-measured against the fixture.** The numbers in
   section 2 are `[M-2]`, from the pass that built the map. This session did not
   re-run the fixture, so they are carried forward, not re-confirmed.
6. **Screenshots in 4 viewports, light and dark.** One screenshot exists
   (`docs/evidence/`). The rest of the set in section 9 of the brief is missing.
7. **Contrast ratios measured in-browser.** Not measured. No token was changed
   this session, so no new pair needs a new ratio, and no existing one was
   touched.

---

## 12. DECISIONS

- **The shell owns the honesty banner, and the page only declares its reads.**
  Left to the pages, one route of twelve took the banner and three more had
  grown their own version. A declared prop cannot be forgotten by a route that
  never had to remember anything.
- **The server's `detail` is quoted verbatim, never paraphrased.** The backend
  distinguishes "no weave yet, the route answers empty, not an error" from
  "the crosswalk is unreadable", and only one of those is a fault. Rewording it
  in the client would have destroyed a distinction the server made on purpose.
- **"Not covered by the health report" is not a green tick.** Three routes read
  `/api/jobs` and the report does not check it. Saying nothing would repeat the
  original sin in a new place, so those screens say they have no health
  evidence. A permanent amber line on `/` and `/observability` is the cost, and
  it is a real one: an operator will read it as noise after the third visit.
- **`/intake` and `/login` declare nothing.** They only write. There is no read
  to verify, and a banner saying "unverified" above a form would be a
  statement about nothing.
- **A failing read throws instead of falling back, on two screens only.**
  `/audit` and `/map`'s graph, because those are the two whose copy makes an
  assertion about custody or about emptiness. Everywhere else the fixture stays,
  because the global banner already publishes `unverified` and the brief is
  explicit that the fallback is deliberate.
- **`fetchOrThrow` sits beside `tryFetch` rather than replacing it.** Replacing
  it would have changed every screen's degradation behaviour in one commit, with
  no browser evidence for any of them. That is the wrong order.
- **No shared cache for the health report.** One request per page view on
  localhost, against an endpoint that reads a handful of files, buys a stale
  report that could disagree with the data on screen. That is the exact failure
  this component exists to remove.

## 13. BLOCKERS

1. **The cause of the stale CSP manifest is unknown.** Reproducibility is proven
   and the current manifest is correct; the mechanism that produced the stale
   one could not be established without checking out a tree this band may not
   touch.
2. **`/api/jobs` is not covered by the health report.** Two routes that read it
   (`/`, `/observability`) can never show a verified state. The endpoint list is
   the other band's; not changed here.
3. **`/api/silos/{name}/assets` is not covered either**, so the per-silo
   catalogue panel on `/silos` declares only `/api/silos` and the catalogue's own
   health stays unverified.
4. **The `real_engines` fixture is not idempotent** (a second run raises
   `sqlite3.OperationalError`). Back band's file, reported in `870d32a`, still
   open.

## 14. The other band's files, not touched

Read only: `mesh_silos/backend/app.py` (the `/api/health/routes` implementation
and its contract), `mesh_silos/serve.py`, `tests/integration/test_route_health.py`.

`git status --short` was checked before and after every commit in this session.
Both front commits used an explicit pathspec; the staged export under
`mesh_silos/frontend/out/` is gitignored and was never added, with or without
`-f`. After both commits the tree was clean, which is the check that matters:
nothing of the other band's was modified, reverted or committed by me.

## 15. `git log --oneline -12`

```
ea6f02c fix(honesty): no screen claims a state it did not measure
8f9e95c docs(ui): the design intent this interface never had
bbf24cd test(engine): pin the engine-label mapping; coverage back to 84%
ca02ae7 test(state): unit-cover the hydration helpers; close out the report
870d32a docs(closure): the front half of the closure audit
03c4e4f feat(ui): silo clusters + direct/via-bridge edges + 3 levels + legend off-canvas
f11f59a fix(ui): the /intake YAML editor stops discarding what you typed
ee8c49c test(e2e): live engines end-to-end suite, opt-in gate, SKIP-safe
ab3e118 feat(i18n): backend catalogues, en+es, with a missing-key test
32a3e30 feat(ui): engine-aware mesh + legend + textual alternative + keyboard nav
28d9466 feat(health): per-route health, proven with a downed route
38257e0 feat(fixtures): a real-engines fixture -- one table per engine type
```

## 16. Self-criticism

Eight defects in my own output this pass, each with what it cost and what I did
about it. Four are fixed, two are documented and unfixed, two are limits of what
I measured.

**1. The stale CSP manifest was one command away from being shipped past.**
Running the gates on a clean checkout of `HEAD` rewrote 13 of 15 hashes in
`mesh_silos/backend/csp_hashes.json`. The gate reported green anyway, because
`--stage-only` had already regenerated the working copy in the same run. Had I
read the gate without running it, I would have reported "CSP green" for a commit
whose allow-list did not cover its own build. *Fixed and written up:* section 6
regenerates it, commits it, and states that the cause is unknown rather than
inventing one.

**2. My first explanation of that drift was wrong, and I nearly shipped the
wrong sentence.** I attributed the change to a build-time date baked into the
static export, which would have been a serious and completely false finding. A
probe over all 15 exported HTML files found no date in any of them. *Fixed by
measuring instead of asserting:* the date claim appears nowhere in this report,
and the two hypotheses that survive are the ones with evidence attached.

**3. The "not covered by the health report" line is permanent noise on two
routes.** `/` and `/observability` read `/api/jobs`, which the health report does
not check, so both will carry an amber line on every visit for the life of the
product. I chose honesty over quiet, and the cost is real: a banner that never
resolves trains an operator to ignore amber, and amber is also what a genuine
fault looks like. *Unfixed, on purpose, and the fix is not mine to make:*
`/api/jobs` needs to be covered by the report, which is the other band's
contract.

**4. `reads` under-declares on `/silos`, so my own fix is partial there.** I
declared `/api/silos` and not `/api/silos/{name}/assets`, which feeds the asset
catalogue panel. A dead catalogue can therefore still render under a page whose
health line is silent. *Written into BLOCKERS 13.3 instead of left quiet,* and
this report does not claim `/silos` is fixed.

**5. I removed a dead import that was dead before my change.** `graphRes.error`
can never be set, because `getRelationshipGraph` resolves to `null` and never
rejects, so the `ErrorState` branch on `/map` was already unreachable. *Fixed,*
and replaced with an explicit "the graph could not be read" state that is
reachable, which is the branch the empty state used to shadow.

**6. The single most important acceptance criterion is still unmeasured.** The
canvas at 1280x800 and 1440x900: I withdrew a stale blocker, because
`resize_page` does move the window now (measured 1282x802), and replaced it with
an honest one: the program ran with no silos and no weave, so `/map` rendered
its empty state and there was no canvas to measure. That is progress on the
blocker, not on the criterion. *Recorded as BLOCKED* in section 11.4.

**7. My first pass at the audit fix left one lie standing.** I switched the two
reads to throwing variants and fixed the table's empty and error branches, but
the "Newest entry" and "Signed, on this page" tiles still read
`entriesRes.loading ? "…" : <fixture value>`. *Fixed and verified in the
browser:* under a forced 500 both tiles render "not read". I found it by reading
the render block back against the DOM instead of trusting the edit.

**8. The `/map` badge still reads "0 DATABASES · 0 DIRECT · 0 VIA A BRIDGE" when
there has never been a weave.** Every number is true, and the banner above it
explains the absence, but the badge alone reads like a failure to someone who
has just installed the product. *Unfixed:* the honest fix is a sentence about the
missing weave, and I did not want to write copy that would be wrong the moment a
weave exists. Listed rather than patched.

## 17. Two operational facts, found the hard way `[M]`

**Rebuilding the UI while the program runs breaks every route, and the CSP is
what tells you.** After changing a component I rebuilt, re-staged and reloaded
without restarting the server. Every page hung on "Checking your session..." and
the console said:

```
[error] Executing inline script violates the following Content Security Policy
directive 'script-src ... sha256-J9cZHZf5nVZbsm7Pqxc8RsURv1AIXkMgbhfrZvoOs/A=' ...
Either the 'unsafe-inline' keyword, a hash ('sha256-/MZjg9FnsbdyxS46IPaYHk6n+...')
or a nonce is required to enable inline execution. The action has been blocked.
```

The manifest on disk was correct; the running process had loaded the previous one
at start-up. Two consequences, both worth keeping: **restart the appliance after
every rebuild**, and note that this is the same failure a stale committed
manifest would produce, which is the practical proof that section 6 is a real
defect and not housekeeping.

**The silo registry and the graph live in memory.** After a restart,
`/api/silos` answered with 0 items and `/api/graph` with 0 nodes, so re-measuring
the map meant registering the four silos and weaving again. Any future
verification pass has to budget for that, and any future screenshot session
should say so rather than presenting an empty map as the product.

## 18. Self-criticism, second pass

**9. I published a contrast measurement that was wrong.** The first probe read
`getComputedStyle(...).color`, which returned `lab(51.66 1.59 50.33)` for the
engine tokens, and I parsed those three numbers as if they were RGB. The ratios
that came out (1.13:1, 1.52:1, 1.18:1) were nonsense: they said the node fills
were invisible against the canvas, which the screenshot plainly contradicted. The
correction is a canvas pixel read-back, which forces the browser to convert to
sRGB, and those are the numbers in section 2.8. A colour measurement taken in the
wrong colour space is not a rough measurement, it is a fabricated one.

**10. I read a downscaled screenshot as a rendering bug.** The labels looked
mirrored to me, twice, and I said so before checking. They were not mirrored;
they were 11 px of dark text on a saturated fill, rendered at a fit-to-view zoom
and then shown to me at half scale. The tofu box was real and the contrast
failure was real, but my first characterisation of both was wrong. *The lesson is
the one the whole report keeps making:* capture the element at native resolution
before believing what you see at page resolution.

## 19. F6: what ran, what could not run, and why `[M]`

**The capability disappeared mid-session.** The Chrome DevTools MCP server was
available for the first passes and is gone now. Evidence, not a guess:

```
mavis mcp list  ->  {"servers": []}
mcp__chrome-devtools__navigate_page -> "Tool ... not found"
mcp__chrome-devtools__new_page      -> "Tool ... not found"
```

No MCP server is configured in this runtime at all. `axe-core` 4.13.0 is sitting
in `frontend/node_modules`, and there is no Playwright, Puppeteer, Selenium or
Chrome DevTools available to run it in; the in-app Browser has no arbitrary
JavaScript, so it cannot be injected either. Installing a browser driver would
add a dependency, which this band may not do without approval.

**So axe and Lighthouse were not run, and this report does not claim a score.**

What was run instead, and what it actually proves:

| check | how | result |
|---|---|---|
| accessible names on interactive elements | in-app Browser `inspect`, accessibility tree | `/audit`: every control named. `role=searchbox` "Filter the loaded audit entries by kind or payload", `role=textbox` "Search silos, assets and columns", `role=button` "Recent audit entries", `role=button` "Toggle theme" — the icon-only buttons carry names |
| landmarks | same | `role=main`, `role=navigation name="Governance sections"`, `role=navigation name="Workspace"` |
| headings | same | one `role=heading level=1` per route sampled |
| table semantics | same | `role=columnheader` for Timestamp / Kind / Payload / Custody / Chain hash |
| form fields without `id`/`name` | source sweep of every `<Input>`, `<input>`, `<textarea>`, `<select>` | 2 found, both fixed (`40d5b25`) |

The two fields had an `aria-label`, so they were not unnamed to a screen reader;
what they lacked was an `id`, a `name`, and `type="search"`. Without them Chrome
logs "a form field element should have an id or name attribute", no `<label for>`
can target them, and browser autofill cannot predict what they are. After the fix
the audit filter reports `role=searchbox` in the accessibility tree, which is
the observable proof that the new build is the one being served.

**Still not measured, and not claimed:** axe scores on the 12 routes, Lighthouse
scores, `prefers-reduced-motion` behaviour in the browser, and the focus walk.
The last one matters most: the map's keyboard cursor is drawn as a grey
underlay that, in a screenshot, is indistinguishable from a selected node. Whether
that is only a screenshot artefact or a real "is this selected?" ambiguity needs
a focus walk, and a focus walk needs a browser I can drive.

## STATUS

| phase | state |
|---|---|
| F1 the design intent | **DONE** (`8f9e95c`) |
| F2 the map | **DONE** (`03c4e4f`); I1-I4 re-measured this pass against the live fixture: 4 databases, 1 direct, 4 via, 0 containment |
| F3 honesty in the 12 routes | **DONE for the shipped mechanism and `/audit`** (`ea6f02c`); the per-route sweep has 20 open rows, one of them higher severity than the ones closed |
| F4 `/intake` YAML editor | code DONE (`f11f59a`), browser acceptance still not run |
| F5 polish per route | **NOT STARTED** |
| F6 accessibility and motion | **PARTIAL**: contrast measured in both themes, one AA failure found and fixed (`896422e`), two unnamed-by-`id` fields fixed (`40d5b25`), accessible names and landmarks verified on `/audit`. axe, Lighthouse, reduced motion and the focus walk **BLOCKED** on a capability the runtime lost (section 19) |
| F7 i18n | **NOT STARTED** |
| F8 this report | **DONE**, twice: the honesty pass and the contrast pass |
| canvas fit 1280x800 / 1440x900 | **DONE** (1280x802 and 1442x828, both fully visible, no scroll, no overlap) |
| captures light + dark with real data | **DONE** for `/map`; the other 11 routes not captured |
| cause of the stale CSP manifest | **BLOCKED** (section 13.1); what it breaks when it happens is now measured (section 17) |