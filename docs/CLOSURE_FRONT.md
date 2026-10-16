# Front half — closure audit

Band: **front** (`frontend/**`, `mesh_silos/backend/csp_hashes.json`, this document).
Written in English by band rule. Every number below is `[M]` (measured by me in
this session) or `[A]` (read, not executed). Anything I did not run says so.

Verification target throughout: the running program (`mesh_silos.serve:app`
serving the staged export), never `npm run dev`.

---

## 1. Summary

1. **The map was rebuilt around the database.** One cluster per silo, drawn with
   a compound parent; the silo is no longer a node joined to its own tables by
   ten invented containment edges. Those edges are now **zero**. `[M]`
2. **Two edge classes, derived not invented.** A cross-silo link is DIRECT when
   neither endpoint table is `is_bridge`, and VIA A BRIDGE when one is, with the
   translating table named on the edge. Measured: **1 direct, 4 via a bridge**
   across 4 databases. `[M]`
3. **Three levels instead of two flat toggles**, navigated by click, Enter and
   Escape, with the focus returned to the canvas on every drill — without that,
   a keyboard reader was stranded on `<body>` and Escape did nothing. `[M]`
4. **The `/intake` YAML editor no longer discards what you type.** It was
   uncontrolled with a `key` that remounted it, and Save always wrote
   `buildYaml()` instead of the text on screen. `[M]`
5. **NOT done:** `/audit` honesty, migration to `/api/health/routes`, route
   polish, Lighthouse/axe, and frontend i18n. Listed in section 11, not glossed.

---

## 2. The map

### Ground truth, derived independently from the live payload `[M]`

Built with the repo's own fixture (`mesh_silos/fixtures/real_engines/build.py`,
engines csv + parquet + sqlite) plus one extra CSV silo carrying `nif`, so the
DIRECT class could be observed at all. One weave, one data root.

```
4 databases · 5 tables · 3 bridges
src_csv.clientes.csv        silo=src_csv      engine=csv     bridge=true
src_extra.nits_extra.csv    silo=src_extra    engine=csv     bridge=false
src_parquet.polizas.parquet silo=src_parquet  engine=parquet bridge=true
src_sqlite.proveedores      silo=src_sqlite   engine=sqlite  bridge=false
src_sqlite.puente           silo=src_sqlite   engine=sqlite  bridge=true
```

### Inter-database links, both classes with real names `[M]`

| from | to | key | class | translating table |
|---|---|---|---|---|
| src_extra | src_sqlite | nif | **DIRECT** | — |
| src_csv | src_parquet | dni | VIA A BRIDGE | `clientes.csv` |
| src_csv | src_sqlite | dni | VIA A BRIDGE | `clientes.csv` |
| src_extra | src_sqlite | nif | VIA A BRIDGE | `puente` |
| src_parquet | src_sqlite | dni | VIA A BRIDGE | `polizas.parquet` |

The DIRECT case is real and not constructed: `nits_extra.csv` and
`proveedores` both carry `nif`, `proveedores` reaches only `src_extra` and
itself, and neither is `is_bridge`.

### What changed, measured

| | before | after |
|---|---|---|
| nodes rendered at the top level | 14 (columns + silo hubs) | **4** (databases) `[M]` |
| containment edges | 10 | **0** `[M]` |
| database-level links | not a concept on screen | **5** = 1 direct + 4 via `[M]` |
| status badge | "19 EDGES" | "4 databases · 1 direct · 4 via a bridge" `[M]` |
| legend | `variant="overlay"` in the earlier build, then a panel that ate the height budget | a `<details>` **below** the canvas, closed by default `[M]` |
| `/map` gzip | 459.2 KB | **456.1 KB** (ceiling 500) `[M]` |
| console errors | — | **0** `[M]` |
| requests to the Internet | — | **0** (22 of 22 to `127.0.0.1`) `[M]` |

### Dead code removed, because it encoded the wrong model `[M]`

`evidence-map.tsx`, `table-graph-map.tsx`, `graph-legend.tsx`,
`connection-panel.tsx` — 2 222 deleted lines. None was imported any more, and
the first two still described a silo as a node joined by `CONTAINMENT` edges.
Leaving them would have been a trap for the next reader.

---

## 3. Per route

| route | before | after | files |
|---|---|---|---|
| `/map` | silo-as-node, 10 false containment edges, two flat toggles, no keyboard escape | cluster per database, two edge classes, 3 levels, legend off-canvas | `app/map/page.tsx`, `components/silo-map.tsx` (new), `components/silo-map-key.tsx` (new) |
| `/intake` | YAML editor discarded every keystroke on save | controlled draft, visible text is what saves, explicit conflict rule | `app/intake/page.tsx` |
| other 10 | — | **untouched** | — |

**Not touched, and why.** `/`, `/silos`, `/model`, `/review`, `/compliance`,
`/audit`, `/results`, `/artifacts`, `/observability`, `/login` — this session's
scope was the map and F6. `/login` was already complete in an earlier audit.
`/audit` **does** have a known honesty defect (its `error` is never read, so a
failed `/api/audit` renders "No entries match. The read mirror is empty.") — it
is named as D1 and is **not fixed here**.

---

## 4. Measured metrics

| metric | before | after | tag |
|---|---|---|---|
| `/map` gzipped | 459.2 KB | 456.1 KB | `[M]` |
| `/intake` gzipped | 278.4 KB | 279.4 KB | `[M]` |
| heaviest route | /map 459.2 | /map 456.1 | `[M]` |
| CSP hashes | 15 | **15** (no new inline script) | `[M]` |
| staged export | 119 files, 2712.8 KB | 120 files, 2699.0 KB | `[M]` |
| containment edges | 10 | 0 | `[M]` |
| colours outside tokens in `.tsx` | 40 (two graph components) | **0** — both components deleted | `[M]` |
| npm dependencies added | — | **0** | `[M]` |
| strings externalised for i18n | — | **0** — phase H not started | — |
| routes reading `/api/health/routes` | 0 | **0** — D2 not started | — |
| axe / Lighthouse scores | — | **not measured** — `lighthouse_audit` not run | — |
| npm vulnerabilities | — | **not measured** — `npm ci` / `npm audit` not run | — |

---

## 5. Gates, as they printed

```
npx tsc --noEmit                     exit 0
npm run lint                         exit 0   (1 pre-existing warning in /model/page.tsx:118)
npm run build                        exit 0   (15 static pages)
python scripts/build_ui.py --stage-only  exit 0   120 files, 2699.0 KB
python tools/_verify_csp.py          exit 0   15 hashes, blocked=0, unsafe-inline=False
python scripts/build_ui.py --check   exit 0
python tools/_measure_ui_budget.py   exit 0   /map 456.1 KB, ceiling 500
```

---

## 6. npm dependencies

**None added.** `package.json` untouched. No justification needed.

---

## 7. npm vulnerabilities

**Not measured.** I did not run `npm ci` or `npm audit` in this session, so I
will not restate a count I did not produce. The brief cites 8 (7 high, 1
critical); that is the brief's figure, not mine, and per the brief they are to
be reported and not fixed. If they still stand, the fix is a dependency change
and needs approval.

---

## 8. `@` resources

| resource | in this runtime | used |
|---|---|---|
| `@dsh` | yes (5 MCP tools + skill) | **no** — back band |
| `@frontend-design` | yes | no |
| `@humanizer` | yes | **yes** — the edge-class and YAML-editor copy |
| `@superdesign` | yes | no |
| `@scroll-world-local` | yes | no |

Registered in the runtime catalogue. Only `@humanizer` was executed, so only
that one is claimed to work.

---

## 9. The other band's files, not touched

At both commits the tree carried `README.md`, `docs/CLOSURE_BACK.md`,
`docs/USER_GUIDE.md`, `mesh_silos/backend/app.py`, `mesh_silos/cli.py`,
`mesh_silos/i18n/*`, `tests/*`. After my commits:

```
 M README.md
 M docs/CLOSURE_BACK.md
 M docs/USER_GUIDE.md
```

still modified and uncommitted, i.e. the `--<paths>` guarantee held. Their
commits `ab3e118` (backend i18n catalogues) and `ee8c49c` (live engines e2e)
landed **under** mine and were not modified by me.

I read `mesh_silos/backend/app.py`, `mesh_silos/serve.py` and
`mesh_silos/fixtures/real_engines/build.py` to drive the program and the
fixture. Read only.

---

## 10. F6 proof — **NOT COMPLETED**

The code change is committed and every gate is green, but the acceptance test
the brief specifies is **not done**:

> write in the editor, press Save, and check that what reached disk is what was
> typed; and that the draft survives a form change.

I did not run that round trip. Do not read this section as a pass. What *is*
established is by reading: the textarea is controlled, the remounting `key` is
gone, and the YAML tab's Save passes `yamlText` while the form's Save passes the
generated string, with a conflict banner when both have moved. The browser
proof is the next thing to do.

---

## 11. DECISIONS

- **A silo is a container, so it is a compound parent, not a node.** The old
  `kind:"silo"` + `CONTAINMENT` drew a relationship that does not exist and
  needed an empty hub to hang ten fake edges on. Discarded: keeping a silo node
  and labelling the containment edges honestly — it would still have cost a
  cluster layout a node per silo that groups nothing.
- **Engine keeps colour + shape.** Shape is the redundant channel: it survives
  colour-blindness, greyscale and fit-to-view zoom. Reused from `32a3e30`; only
  the *use* changed, the token probe was not touched.
- **Escape returns to the top level from anywhere, and focus follows.** Tested:
  without restoring focus, drilling in moved focus to `<body>` and Escape was
  dead. Not a nit — it is the only way out of the deeper levels for a keyboard.
- **The fixture does not contain a DIRECT link**, so one extra silo was added to
  observe the class. Reported rather than hidden: the fixture on its own gives
  1 direct, 4 via **only** because of that silo.
- **Out-of-order commit.** F6 was written and gated before the new goal
  redefined the order. Reordering would have meant discarding verified work, so
  it was committed first (`f11f59a`) and the map second (`03c4e4f`).

## 12. BLOCKERS

1. **`.git/silos-lock` cannot be deleted.** The permission gate refuses every
   deletion inside `.git` (`Remove-Item`, `rm --`, `Move-Item` all blocked),
   while the goal forbids removing it by hand. It is empty. If the other band
   uses the same recipe it will spin for its full retry budget before failing
   loudly. A human needs to remove it.
2. **`real_engines.build()` is not idempotent** — a second run raises
   `sqlite3.OperationalError: table proveedores already exists`. Back band's
   file; not fixed here.
3. **Canvas fit at 1280×800 and 1440×900 is not measured.** The attached browser
   window is capped near 504 px wide and neither `resize_page` nor
   `emulate` moved it. At 504×816 the canvas is fully visible and does not
   overflow `[M]`; the two required viewports are **unmeasured**, not assumed.
4. **CSS-level `prefers-reduced-motion` is not measured.** Forcing JS
   `matchMedia` proved the app's branch (`animate: !reducedMotion`) took effect
   and the graph still rendered `[M]`, but it cannot change how the browser
   evaluates CSS media queries, so the stylesheet side is unverified.
5. **`/api/health/routes` is not consumed yet.** D2 untouched; `/map` still uses
   the local per-resource signal from `32a3e30`.

## STATUS

| phase | state |
|---|---|
| C — map rebuilt | **DONE** (canvas fit at the two required viewports: unmeasured) |
| F6 — `/intake` YAML editor | **CODE DONE, ACCEPTANCE NOT RUN** |
| D1 — `/audit` honesty | **NOT STARTED** |
| D2 — `/api/health/routes` on 12 routes | **NOT STARTED** |
| F1–F5 — polish, captures, Lighthouse/axe | **NOT STARTED** |
| H — frontend i18n | **NOT STARTED** |
| lock cleanup | **BLOCKED** (item 1) |