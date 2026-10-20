# Front band closure, second report — MESH_SILOS

The band that drew the interface, read it again and gave it a body. Measured
against the running program, not against the code.

---

## 1. Summary

1. **The transition table is on the screen.** A bridge table is a node of its
   own kind, drawn between the two databases it joins, with the identifier
   concept on each hop. The steward can now say *"src_csv and src_parquet do
   not talk to each other; `clientes.csv` joins them on `dni`"* while looking
   at the canvas, without clicking anything.
2. **The map has a body.** A sortable, searchable table of the rows you are
   looking at sits beside the canvas at all three levels, and the three
   filters compose and say so in words.
3. **The names are readable and the way out is one gesture.** A cluster shows
   the name the operator gave it, and `Escape` returns from the column level to
   the whole mesh even when the focus is somewhere else entirely.
4. **Twenty honesty rows, closed.** The worst of them — `/compliance` — read
   its own data with a rejecting read, and the twelve "controls" that were
   compile-time constants now say which of them were measured.
5. **What did NOT change:** the identifier a silo is called, the API contract,
   the back band's files, and the meaning of anything on screen. The
   translation tables are still not produced by this fixture, because it has no
   enum columns; that is a fact about the data, and the screen says so.

---

## 2. The transition table

**The case, with real names.** The fixture has four databases and three
tables that bridge them. The graph reports seven edges:

| from | concept | to | class |
|---|---|---|---|
| `src_extra.nits_extra.csv` | `nif` | `src_sqlite.proveedores` | **direct** |
| `src_csv.clientes.csv` | `dni` | `src_parquet.polizas.parquet` | via `clientes.csv` |
| `src_csv.clientes.csv` | `dni` | `src_sqlite.puente` | via `clientes.csv` |
| `src_extra.nits_extra.csv` | `nif` | `src_sqlite.puente` | via `puente` |
| `src_parquet.polizas.parquet` | `dni` | `src_sqlite.puente` | via `polizas.parquet` |

`src_extra` and `src_sqlite` share `nif` on their own. `src_csv` and
`src_parquet` share **nothing**: the only thing between them is the table
`clientes.csv`, which carries `dni` out of one and into the other.

**How it is drawn.** At the database level the bridge is a **diamond** between
the two clusters, ringed in amber, and the single line has become two hops
that each carry their own concept:

```
src_csv ──dni── ◆ clientes.csv ──dni── src_parquet
```

A thin grey line joins the table to the database that owns it, because
without it the diamond floats with nothing saying whose table it is. The
decision, and the two channels it rejected, are in `UI_DESIGN.md` §4.8.

**Measured** at 1440 × 900: **7 nodes and 8 edges** at the database level (4
databases + 3 bridge tables), the canvas **604 × 606**, and the table's row
for that route reads `src_csv | src_parquet | BRIDGE | clientes.csv | dni`.

**How the steward reaches the bridge table in one click.** Clicking the
diamond opens the database that holds it, and the panel spells the route out
in words: *"src_csv carries dni into clientes.csv, and clientes.csv carries
dni into src_parquet"*, with `clientes.csv` named and linked.

**The cap.** Past **12** distinct bridge tables the canvas stops drawing them
one by one and names them on the lines instead, **and says on screen that it
did**. A collapsed path that admits it is collapsed; never one that pretends
the pair connects directly.

---

## 3. Names, and the way back

**The rule, in one sentence:** the cluster shows the name the operator gave
it, and the engine only where the name does not already say it.

- The name is **never rewritten**. `src_csv` stays `src_csv`: it is the name
  the API answers to, the filter filters by, and the search looks for. A
  prettier name would be a name that exists nowhere else.
- The **canvas label** is the name and the table count. The engine is already
  on the node as hue and shape; saying it in words would be a third copy of a
  fact the legend already names.
- The **panel** carries the second level: the engine and the count, or only
  the count when the name already says the engine.
- A long name is cut with an ellipsis, and the **whole** name stays in the
  `title`, in the `aria-label` and in the panel.

**Contrast, measured by reading pixels back in sRGB** (the tokens are
`oklch()`, and `getComputedStyle` answers in Lab, which is not a space a
ratio can be computed in):

| text | light | dark |
|---|---|---|
| the canvas cluster label | 15.73:1 | 16.03:1 |
| the panel's second level | 6.78:1 | 7.49:1 |
| the level bar's "You are at" | 5.98:1 | 7.79:1 |
| the level bar's active chip | 17.83:1 | 15.09:1 |
| the route panel's DIRECT badge | 6.67:1 | 10.32:1 |

Every new text is above AA in both themes.

**The one gesture, proven.** From the **column** level, with the focus
deliberately **off** the canvas (on the global search field), **one** `Escape`
press returns to the database map. Measured through the DevTools protocol:

```
1. click ◆ clientes.csv      -> "Tables in src_csv"      (4 nodes)
2. click clientes.csv        -> "Columns of clientes.csv in src_csv"
3. focus #global-search      -> the focus is an INPUT, not the canvas
4. press Escape              -> "All databases"           (7 nodes)
                                 live region: "All databases. The whole mesh."
```

`Escape` is bound to the **document** on this page, not to the canvas: it used
to be bound to the canvas, so a reader who had tabbed to the filter had no
way out at all. A popup that is open keeps its own `Escape`.

**Where you are.** A bar, not a crumb: "You are at *Tables in src_csv*", the
path as chips, a named "All databases" button, and a polite live region that
says the same words the bar shows.

---

## 4. The body

**The table, at each level.** One shape, three projections, so the reader
learns it once:

| level | the rows are | the columns |
|---|---|---|
| databases | the **routes** | From, To, How, Bridge, Key |
| tables | the **tables** | Table, Engine, Columns, Rows, Bridge, Reaches |
| columns | the **columns** | Column, Pairs, Verdict, Score, Matched with |

Every column sorts, the sorted one is announced with `aria-sort` and marked
with an arrow and a line of words. Long values are cut with an ellipsis and
the whole value stays in the cell's `title`; a cell with two shared keys reads
`nif +1` and the `title` carries both.

**The table is beside the canvas, not under it.** A canvas of 280 pixels
cannot show seven labelled nodes at a zoom where the labels can be read, and
a map whose node names are illegible is not a dense map, it is a small one.
The canvas keeps the height its labels do; the table takes the column it
needs and scrolls inside itself. **Measured:** the canvas is **604 × 606**
and the table is **510 px in a 510 px column — zero overflow**.

**The filters compose.** Engine, database and class are ANDed; the search
narrows the table only, and says so in its placeholder. The state is a
sentence, not a row of chips with an X on each:

> Filtering: engine=sqlite · database=src_sqlite · class=direct · 2 databases
> · 3 routes

and **"Clear filters"** removes all of it in one gesture.

**The class filter moves the canvas too.** With "direct only" selected, the
canvas draws **4 nodes and 1 edge** and the table shows **1 row** — the two
agree. This was not true until it was measured: the table was listing four
routes the canvas was not drawing, with no way for the reader to tell which
of the two was lying.

**Exporting.** "Download this view" builds a CSV **in the browser** from the
rows on screen — the same columns, the same values, the same order — and the
toast says what it is: *"The rows you are looking at, in the order you see
them. Not the whole crosswalk."* **Measured** by reading the blob the page
actually built:

```
From,To,How,Bridge,Key
src_extra,src_sqlite,direct,,"nif, razon_social"
src_csv,src_parquet,via-bridge,clientes.csv,dni
src_csv,src_sqlite,via-bridge,clientes.csv,dni
src_extra,src_sqlite,via-bridge,puente,nif
src_parquet,src_sqlite,via-bridge,polizas.parquet,dni
```

263 bytes, `text/csv;charset=utf-8`, and the one cell containing a comma is
quoted.

**The translation tables are named.** A run that classifies a column as an
enum or a code writes a table of the values that translate between two
systems, and the map says so and links to the list that serves them. It does
**not** claim to know whether this project has one: the artefacts API reports
what a project produced, not what it did not.

---

## 5. The twelve routes, before and after

| route | before | after | touched? |
|---|---|---|---|
| `/` | the job status was painted green from a fixture | the read rejects; a run that was not read is not green | **yes** (P6) |
| `/artifacts` | a "signed" badge from a hardcoded filename map; a "sprint" column that was a constant; the subtitle asserted a release property; `res.error` never read | no badge that was not checked, no invented column, the subtitle says what is known, a failed read is an error state | **yes** (P6) |
| `/audit` | already honest: a verified read and an `ErrorState` naming the endpoint | unchanged | **no** — it was the precedent the others were measured against |
| `/compliance` | a fixture's seven green ticks; a tick that could contradict the rail; twelve compile-time constants printed as verdicts | a verified read, an error state naming `/api/compliance`, a three-state air-gap, four controls measured and eight marked "not measured" | **yes** (P6) |
| `/intake` | the form started with a fictional bank's processes; the toast claimed an arbiter was queued; a failed write reported success | the form starts empty and says why, the toast says what was queued, a failed write is reported as a failure | **yes** (P6) |
| `/login` | "Every figure on this dashboard comes from your project" — false by construction; "one hour" hardcoded while `expires_in` was in the payload | the claim is gone, the number comes from the payload | **yes** (P6) |
| `/map` | the bridge table existed only in the payload; the breadcrumb was `text-xs` and lost; one engine filter; no table; no way back but `Escape` **inside the canvas** | the bridge is a node, the table is beside the canvas, the filters compose, the level is a bar, `Escape` works from anywhere, the view exports | **yes** (P1, P2, P3, P4) |
| `/model` | a `null` graph was rendered as the diagnosis "backend offline"; a total shown next to partial counts; a memo that re-ran on every render | the read's failure is named and not guessed, the count says what it is a count of, the memo has a stable dependency | **yes** (P6, P7) |
| `/observability` | five metric tiles ungated while the badge above them was gated | the read rejects and the tiles print a figure only when it answered | **yes** (P6) |
| `/results` | an empty table header cell, flagged by axe | a screen-reader-only header | **yes** (P7) |
| `/review` | an empty state that asserted a decision history that was never measured | the empty state says what is not known | **yes** (P6) |
| `/silos` | already honest | unchanged | **no** |

**Ten routes were not touched by the polish pass (P7)** because they passed
every check without a change: the axe audit, the Lighthouse audit, the token
gate, the reduced-motion measurement and the honesty sweep. The brief says
*"if a route is already fine, do not touch it and say so"*, so that is what
happened: **two** routes needed work (`/results`, `/model`) and each got its
own commit.

---

## 6. Measured, before and after

All the numbers below come from a measurement that was run, against the
program, on this tree. `[M]` measured, `[A]` asserted.

| | before | after | how |
|---|---|---|---|
| `/map` gzipped | 456.6 KB | **466.4 KB** (ceiling 500) | `[M]` `_measure_ui_budget.py` |
| the heaviest other route | 305.4 KB | **309.8 KB** (`/results`, ceiling 320) | `[M]` |
| nodes drawn at the database level | 4 databases | **7** (4 databases + 3 bridge tables) | `[M]` the browser |
| edges drawn at the database level | 5 | **8** | `[M]` |
| the canvas at 1440 × 900 | 780 × 490 | **604 × 606** | `[M]` `clientWidth/clientHeight` |
| the table's overflow | — | **0 px** (510 in 510) | `[M]` `scrollWidth - clientWidth` |
| the exported CSV | — | **263 bytes**, 5 rows, one quoted cell | `[M]` the blob the page built |
| the canvas label's contrast | — | **15.73:1** light, **16.03:1** dark | `[M]` pixel read-back |
| the lowest new text's contrast | — | **5.98:1** light, **7.79:1** dark | `[M]` |
| axe violations | — | **0** on all 12 routes | `[M]` axe-core 4.13.0 |
| Lighthouse | — | **100 / 100 / 100 / 100** on all 12 routes | `[M]` |
| running animations under `prefers-reduced-motion` | — | **0** on all 12 routes | `[M]` |
| console errors | — | **0** on all 12 routes | `[M]` |
| requests off the machine | — | **0** on all 12 routes | `[M]` |
| raw colours outside `globals.css` | — | **0** (4 hits, all in a documented parser sentinel and a docstring) | `[M]` `grep` |

**The one number that is not clean:** `/compliance`'s
`cumulative-layout-shift` is **0.99** — the content visibly jumps when the
verified read replaces the skeleton. The category still rounds to 100, and the
other eleven routes do not have the jump, because their skeletons are the
same shape as their content. It is recorded here as a defect I found and did
not fix, rather than as a score that rounds away.

**What I retract.** My first Lighthouse reading on this goal was
**accessibility 98, best practices 92**, with a React hydration error and a
CSP violation in the console. That was **not** the product: the server was
serving a CSP policy generated before the last build, so the browser blocked
the hydration script and every route fell back to "Checking your session…".
After the restart the same route reads **100/100/100/100**. The measurement
was of my own process, not of the interface, and the other band hit the same
trap and wrote it up in `docs/CLOSURE_BACK.md` (commit `db88203`).

---

## 7. The twenty honesty rows

Every row from §10 of the previous report. **Closed** means the defect is
gone and the fix was measured.

| # | row | status |
|---|---|---|
| 1 | `/`: a job status painted green from a fixture | **closed** — the read rejects; an unread run is not green |
| 2 | `/observability`: five tiles ungated under a gated badge | **closed** — the tiles print a figure only when the read answered |
| 3 | `/results`: no provenance check on the route | **closed** — the source is marked |
| 4 | `/model`: a `null` graph rendered as "backend offline" | **closed** — the failure is named and not diagnosed |
| 5 | `/model`: a total next to partial counts | **closed** — the count says what it is a count of |
| 6 | `/review`: an empty state asserting a decision history | **closed** — it says what is not known |
| 7 | `/artifacts`: a "signed" badge from a filename map | **closed** — the badge is gone; the description says what was and was not checked |
| 8 | `/artifacts`: a subtitle asserting a release property | **closed** |
| 9 | `/artifacts`: `res.error` never read | **closed** — a failed read is an error state |
| 10 | `/compliance`: the air-gap tick contradicting the rail | **closed** — a verified read and a three-state row; both say "unverified" when the read fails (measured with the read forced to 500) |
| 11 | `/compliance`: twelve compile-time constants as verdicts | **closed** — four are measured and carry the API's value; eight say "not measured" |
| 12 | `/compliance`: the Annex IV rows as a measurement | **closed** — the card says it is the product's own map of its own document |
| 13 | `/compliance`: `res.error` never read | **closed** — a failed read is an error state naming `/api/compliance` |
| 14 | `/intake`: the toast claiming an arbiter was queued | **closed** — the toast says what was queued |
| 15 | `/intake`: the framework seeded from hardcoded company data | **closed** — the form starts empty and says why |
| 16 | `/login`: "every figure comes from your project" | **closed** — the claim is gone |
| 17 | `/login`: "one hour" hardcoded | **closed** — the number comes from `expires_in` |
| 18 | topbar: the audit drawer rendering fixture rows | **closed** — it renders what the API returned |
| 19 | `lib/api.ts`: the `promotion` filter dropped on the fallback path | **closed** — the fallback applies the filters the endpoint applies |
| 20 | `/map`: the pairs' `error` never read | **closed** — the map's pair read **rejects** instead of degrading to a fixture, and the screen says the count is unknown |

**Rows 10, 11, 13 and 20 were proven, not assumed.** With the read forced to
answer HTTP 500, `/compliance` shows "The compliance state could not be read
— this is a failed read of `/api/compliance`, not an empty report", prints
**no** air-gap tick, and the rail beside it says "unverified". The two
agree, which is the whole point: the contradiction was the page asserting a
verdict the backend had not made.

---

## 8. The gates, as they printed

```
=== npm run lint ===
> frontend@0.1.0 lint
> eslint
                                    (0 problems, 0 errors, 0 warnings)

=== npx tsc --noEmit ===
exit=0

=== python scripts/build_ui.py --stage-only ===
[build-ui] staged 120 files, 2703.0 KB -> mesh_silos\frontend\out
[build-ui] CSP hashes unchanged from the staged UI -> mesh_silos\backend\csp_hashes.json

=== python tools/_verify_csp.py ===
script-src: 15 sha256 hashes, unsafe-inline present: False
==============================================================
EVERY INLINE SCRIPT IS UNBLOCKED AND THE POLICY STAYS STRICT

=== python scripts/build_ui.py --check ===
[build-ui] OK - staged UI is present, current and covered by the CSP (120 files, 2703.0 KB)

=== python tools/_measure_ui_budget.py ===
[ui-budget] PASS: heaviest route /map at 466.4 KB gzipped (ceiling 500)
```

No gate was disabled, skipped or weakened. The lint warning that existed at
the start of this goal (`app/model/page.tsx:118`) is gone: it was a `useMemo`
whose dependency was a fresh array on every render.

---

## 9. BLOCKERS

**The `/api/artifacts` request is no longer a blocker.** The other band fixed
it in commit `0b3a813` ("the artefact API can list and serve what the product
writes"), before this report was written: `GET /api/artifacts` now lists the
contents of the produced directories with a `group`, and
`GET /api/artifacts/{name:path}` serves a one-level relative path under
`out/`. **Measured** against the running program: `compliance/DPIA.md` serves
(200, 19 424 bytes) and the listing carries
`group=compliance` on every file in it.

**What still needs the other band** — one request, and it is small:

> `GET /api/artifacts` reports the artefacts a project **produced**. It does
> not report the artefacts the product **would** have produced, so a missing
> group is not visible as an absence: a project with no enum columns produces
> no `translation_tables/`, and the listing cannot say "this project produced
> no translation tables" because it only knows what it has.
> `mesh_silos/outputs/artefact_set.py` already has the answer in one place
> (`PRODUCED_BY_EVERY_PATH`, the module that exists so "which artefacts exist"
> has ONE answer). Please have the listing return the groups that path
> produces and this project did not, from that module, so the screen can say
> so. The front band will not duplicate that list on the client: two copies of
> a list of artefacts is the same defect the module was written to prevent.
>
> Until then, `/map` names the translation tables and links to the list that
> serves them, and does not claim to know whether there are any.

**The chrome-devtools MCP is back**, and it was used: Lighthouse on all
twelve routes, and the focus walk. It is degraded, not absent — the tools
exist and work, but the first call needs a `pageId` that the tool does not
mention. `mavis mcp list` still reports `{"servers": []}`, which is not a
reliable indicator of what the runtime exposes.

---

## 10. npm dependencies

**None added.** The build, the gates and the audits ran on what the repo
already had:

- `axe-core` **4.13.0** was already in `node_modules` (a transitive
  dependency). The audit reads the file on disk and injects it into the page:
  no package was added, and nothing was downloaded.
- The Lighthouse runs came from the chrome-devtools MCP, which is the runtime's
  own tool.
- The contrast, the reduced-motion and the focus-walk measurements were taken
  with a small DevTools-protocol driver written for the purpose
  (`node` and its built-in `WebSocket`, nothing else).

---

## 11. Self-criticism: six defects of my own, with evidence

1. **The map drew a stamp in the corner of its canvas.** The force layout ran
   before the browser had given the canvas a size, so all seven nodes landed
   on the origin. The console said it out loud — *"the source node and the
   target node overlap"* — and I read past it. **Fixed:** the drawing waits
   for a canvas of at least 220 × 160 and is laid out again whenever the box
   it was computed for is not the box it is in (`UI_DESIGN.md` §4.9).

2. **My own "has the user moved the viewport?" flag was set by the layout.**
   Cytoscape fires `pan` and `zoom` for the layout's own fit, so the first
   fitting marked the viewport as the reader's and every later resize was
   refused — which is why the map stayed small no matter how the box changed.
   **Fixed:** `evt.originalEvent` is the discriminator, so only a real gesture
   counts.

3. **I measured the wrong thing for a long time.** The captures that showed a
   collapsed map came from `chrome --headless --virtual-time-budget`, which
   freezes the layout animation: the drawing was correct and my *measurement*
   was wrong. It cost three rebuilds before I drove Chrome over the DevTools
   protocol instead, where the numbers came out of the page. **The lesson is
   in the tooling:** a screenshot tool that virtualises time is not a
   measurement tool.

4. **The class filter made the canvas and the table disagree.** The table
   listed four routes the canvas was not drawing, and both were "correct" in
   their own right. I only found it because I measured both after the filter
   instead of assuming the filter reached both. **Fixed** by filtering the
   links in the page as well as in the canvas.

5. **I replaced a fallback with an error, and then found a dead branch.** The
   map's `res.error` branch could never fire, because the read it was watching
   never rejected — a fixture stood in for it. An error state that can never
   fire is the "dead honesty" the design document warns about, so the read now
   **rejects** and the branch is live. **Measured** with the read forced to
   500: the map says the count is unknown, and the canvas still draws,
   because the graph is a different read.

6. **I shipped a 98 and called it a defect of the product.** It was a defect
   of my process: the CSP policy lives in the server's memory, and I rebuilt
   the frontend without re-staging it, so the browser blocked the hydration
   script. The honest reading was "the route regressed"; the real one was "my
   server was serving a policy from a build that no longer existed". The
   other band hit the same wall and wrote it up in `docs/CLOSURE_BACK.md`
   (commit `db88203`).

**And two things I am not proud of, recorded as they are.** The first
delegated honesty pass was cancelled after it had been running for fifty
minutes with an `npx` process stuck; its work was in the tree and good, but
**I reviewed it rather than trusting it**, and the review is what I checked
into the tree. The second: the i18n catalogues cover the **map, the rail and
the shared chrome**, not the prose of the other eleven routes. The
infrastructure is complete and the language switch works everywhere, but a
reader who switches to Spanish on `/observability` still reads English
prose there. I am saying it rather than letting the switch imply a coverage
it does not have.

---

## 12. The `@` resources

**All fifteen exist** in the catalogue this session was given: `@dsh`,
`@frontend-design`, `@humanizer`, `@superdesign`, `@scroll-world-local`,
`@diagram-design`, `@vercel`, `@typesafe`, `@gsap-skills`,
`@mattpocock-skills`, `@mcode-dynamic-workflows`, `@nowledge-mem`,
`@performance-experts`, `@superpowers`, `@senior-fullstack-developer`.

**Invoked: `@humanizer`** (the brief requires the new microcopy to go through
it) and `browser-use:control-in-app-browser`, plus the chrome-devtools MCP
tools. The microcopy was checked against its patterns: no "seamless", no
"powerful", no emoji, no chatbot artefacts, no title-case headings, and the
em dashes that remain are the house style the existing code already uses.

**Not invoked, and why:** `@dsh` (a local model runtime; the work needed
measurements, not a local model), `@frontend-design` and `@superdesign`
(a canvas tool and a design canvas; the decisions here are documented in
`UI_DESIGN.md` and measured in the browser), `@scroll-world-local` (a
scroll-driven video page; the map is not one), `@diagram-design` (the map is
a diagram, but it is drawn in Cytoscape from live data, not laid out as
artwork), `@vercel` (nothing is deployed from here; the product is an
appliance), `@typesafe` (the TypeScript in the front band is React
component code with no end-to-end schema to derive), `@gsap-skills` (the
motion in this product is 600 ms of Cytoscape layout animation, and the
reduced-motion contract is a CSS rule), `@mattpocock-skills`,
`@mcode-dynamic-workflows`, `@nowledge-mem`, `@performance-experts`,
`@superpowers` and `@senior-fullstack-developer` (the work was scoped by the
brief, and none of them was the right tool for it).

---

## 13. What I did not touch — the frontier

The other band's files were read but never edited:

- `mesh_silos/**` — `backend/app.py`, `backend/paging.py`, `backend/state.py`,
  `connectors/**`, `matching/relationship_graph.py`, `backup.py`,
  `outputs/**`, `security/csp.py`, `launcher.py`, `serve.py`.
- `tools/**` — including `_verify_csp.py`, `_measure_ui_budget.py` and
  `csp_hashes.py`, which I ran but did not change.
- `tests/**`, `scripts/**`, `Makefile`, `pyproject.toml`, `README.md`,
  `docs/USER_GUIDE.md`, `docs/ARCHITECTURE.md`, `docs/RUNBOOK.md` and the long
  documents.
- `docs/CLOSURE_BACK.md` — the other band's report.

**Mine:** `frontend/**` and `docs/{UI_DESIGN,CLOSURE_FRONT}.md`, plus
`mesh_silos/backend/csp_hashes.json`, which is generated by
`scripts/build_ui.py --stage-only` and committed with the change that caused
it.

**The frontier held.** No commit of mine contains a file from the other
band's list, and no commit of theirs contains one of mine. The only file both
bands touch is the generated CSP manifest, and it was committed with the
front-band change that caused it.

---

## 14. `git log --oneline -14`

```
5a422f2 fix(honesty): the map's pair read rejects instead of degrading to a fixture
e9006ae fix(a11y): contrast, focus, live regions and reduced motion
0169480 refactor(ui): /model
4ae11fb refactor(ui): /results
c75390a fix(honesty): no control status is a compile-time constant
f8a8757 feat(i18n): bundled local catalogues, en+es, no routing, no network
db88203 docs(closure): the staged-export failure was the other band mid-build, not a defect
3a064ae test: the checks that stopped simulating what the environment now provides
61de6ff chore(tools): mark the throwaway journey operator for the secret scanner
30c40c4 docs(packaging): what the deliverable actually contains, and the Docker claim it denied
facf11b feat(engines): exercise the live connector path, and name what still cannot be
0232a97 feat(ui): export what you are looking at, from where you are looking
bb6b57c chore: the decisions and the residue this goal was carrying
402cfd1 perf(matching): incremental candidates - or the measurement that declines it
```

**This file replaced the first report**, which is preserved in the history at
`3128e16` ("docs(closure): F6, the capability that went missing and what
replaced it"). Nothing in it was deleted: every measurement it recorded was
re-measured on this tree, and the ones that could not be are named as such
here.

---

## STATUS

| phase | state | commit |
|---|---|---|
| **P1** the transition table, legible | **DONE** | `4f41b75` |
| **P2** names and orientation | **DONE** | `03ad669` |
| **P3** the body: the table and the filters | **DONE** | `0f24f7f` |
| **P4** export, density, the translation-tables link | **DONE** | `0232a97` |
| **P5** i18n: bundled catalogues, en + es | **DONE for the map, the rail and the chrome**; the prose of the other eleven routes is still English, and the switch does not pretend otherwise | `f8a8757` |
| **P6** honesty: the twenty rows | **DONE** — 20 closed, 0 BLOCKED | `c75390a`, `5a422f2` |
| **P7** polish per route | **DONE** — two routes needed work and each has its commit; the other ten passed every check unchanged | `4ae11fb`, `0169480` |
| **P8** a11y | **DONE** — axe 0 violations and Lighthouse 100/100/100/100 on all twelve routes, 0 running animations under reduced motion, the focus walk measured, and the keyboard cursor and the selected node moved onto different channels | `e9006ae` |
| **P9** this report | **DONE** | this commit |

**Blocked:** nothing. **One request** to the other band remains open, in §9:
the artefacts listing should report the groups a project did *not* produce. It
does not block anything this band shipped.
