# Front band closure, final report — MESH_SILOS

The band that owns `frontend/**` closes here. This is the report the previous
one was supposed to be: every claim in it was measured in this tree, in this
session, in a browser. Where a number could not be measured, the row says so
instead of estimating.

The two previous reports are in the history (`fc6d43e`, and the second one
before it). This one supersedes both; where they disagree with a measurement
below, the measurement wins and §11 says so.

---

## 1. Summary

1. **F-01 (focus after a decision)**: closed and re-measured on the final
   build. The focus lands on a named element in all three cases, never on
   `body`.
2. **F-02 (i18n)**: the interface now speaks the reader's language. The rail,
   the top bar, all twelve routes and the notice are in the catalogue, the
   Spanish catalogue is bundled, and **0** visible strings are left in English
   (measured in the browser, 274 → 0).
3. **F-03 (`/map` weight)**: **466,4 KB → 319,8 KB** gzipped. The ceiling was
   not raised. The engine and the Spanish catalogue load on demand.
4. **F-04 (the artefact request)**: **delivered by the other band** in
   `f7aba0f`; the front band consumes it and says what the project did not
   produce. The request is closed, not pending.
5. **F-05 (preparation for showing the product)**: **0** personal paths in the
   DOM across the twelve routes, with data and with an empty project.
6. **F-06**: this report.

**What did NOT happen**: the map's English `aria-label` still says
"databases" while the visible copy says "silo" — it is pinned by another
band's test, and the request to unpin it is in §9. And one test in the
repository is red; it is not mine, and §7 says whose it is.

---

## 2. The table of phases

| Phase | Commit | State | Evidence |
|---|---|---|---|
| **F-01** the focus after a decision | `b031843` | **DONE**, re-measured | §4 — three `document.activeElement` values, none of them `body` |
| **F-02** i18n, complete and gated | `388a427` + `57abb0d` | **DONE** | §5 — the matrix, 0 untranslated, the gate green |
| **F-03** `/map` back under its ceiling | `80ae6e9` | **DONE** | §6 — 466,4 KB → 319,8 KB, ceiling untouched |
| **F-04** the artefact request | `f7aba0f` (other band) | **DONE** | §6 — the envelope consumed, the screen says what is missing |
| **F-05** ready to be shown | `57abb0d` | **DONE** | §6 — 0 personal paths, 12 routes, two data states |
| **F-06** this report | this commit | **DONE** | — |
| **P1** the transition table, legible | `4f41b75` | **DONE** | previous report §2 |
| **P2** names and orientation | `03ad669` | **DONE** | previous report §3 |
| **P3** the body: the table and the filters | `0f24f7f` | **DONE** | previous report §4 |
| **P4** export, density, the translation-tables link | `0232a97` | **DONE** | previous report §4 |
| **P5** i18n: bundled catalogues, en + es | `f8a8757` | **DONE for the map and the chrome**; the other eleven routes were English. **Closed in F-02** | §5 |
| **P6** honesty: the twenty rows | `c75390a`, `5a422f2` | **DONE** — 20 closed, 0 BLOCKED | previous report §7 |
| **P7** polish per route | `4ae11fb`, `0169480` | **DONE** — two routes needed work; the other ten passed unchanged | previous report §5 |
| **P8** a11y | `e9006ae` | **DONE**, re-measured in F-02's build | §7 — axe 0, Lighthouse 100/100/100/100 ×12, 0 animations |
| **P9** the previous report | `fc6d43e` | **DONE**, superseded by this one | history |

---

## 3. What F-01 measures, in values

The brief names three cases. Each one is read out of the page as
`document.activeElement` — the tag, the id and the text — and each one is
measured again here on the final build, because the build changed since the
commit.

**Before the decision** (the defect the brief describes):

```
BODY   (isBody: true)
```

**Case 1 — a row in the middle.** The next row's button takes the focus:

```
clicked  review-accept-src_csv.clientes.csv.dni<->src_csv.clientes.csv.email
focus    BUTTON#review-accept-src_csv.clientes.csv.dni<->src_extra.nits_extra.csv.nif
live    "Row 14 of 25 has the focus. 33 pairs still pending."
```

**Case 2 — the last row on the page.** The previous row's button takes it:

```
clicked  review-accept-src_parquet.polizas.parquet.dni<->src_sqlite.proveedores.iban
focus    BUTTON#review-accept-src_parquet.polizas.parquet.dni<->src_extra.nits_extra.csv.nif
live    "Row 24 of 25 has the focus. 32 pairs still pending."
```

**Case 3 — nothing left to decide.** The focus goes to the list's caption,
which has an accessible name, and not to an element that no longer exists:

```
focus    CAPTION#review-queue
text     "Pairs awaiting review, 25 on this page, 9 still pending."
live     "The list has the focus. 9 pairs still pending."
```

`isBody` is `false` in all three cases. `Escape` keeps its own meaning; it
was not reused for the focus.

---

## 4. The i18n matrix, per route

Counted by `frontend/scripts/i18n-matrix.mjs`, which reads the **same**
scanner the gate uses (`i18n-scan.mjs`) — two copies of a rule is two chances
to be wrong, and they disagreed once already.

| route | strings through `t()` | declared `lang="en"` | unmarked |
|---|---|---|---|
| / | 55 | 0 | 0 |
| /artifacts | 25 | 0 | 0 |
| /audit | 46 | 0 | 0 |
| /compliance | 55 | 0 | 0 |
| /intake | 64 | 0 | 0 |
| /login | 22 | 0 | 0 |
| /map | 80 | 0 | 0 |
| /model | 63 | 0 | 0 |
| /observability | 32 | 0 | 0 |
| /results | 64 | 0 | 0 |
| /review | 45 | 0 | 0 |
| /silos | 60 | 0 | 0 |
| **total** | **611** | **0** | **0** |

The catalogues behind it: **36** shared keys, **875** route keys, in thirteen
paired files (`en` + `es`, the same keys and the same `{placeholders}` — the
gate checks that and fails on a drift).

**The `lang="en"` column is zero, and that is a measurement, not a plan.**
The mechanism exists — the gate accepts a block declared as English, and the
backend's own words on the health note are declared that way
(`components/route-signal-note.tsx`) — but the prose that was left in the
previous phase is now translated, so nothing needs the declaration except
the strings that are values.

### 4.1 What the browser says, not the source

The matrix is static. The truth is what the reader sees, so it was measured
in the browser: the page is switched to Spanish, every visible text node is
read, and each one is checked against the Spanish catalogue and against the
English catalogue's vocabulary.

| measurement | before | after |
|---|---|---|
| visible strings still in English, twelve routes | **274** | **0** |
| strings the gate flags as untranslated | 0 (the gate was blind) | 0 (the gate can see) |

The detector is not a dictionary: it knows the product's own two catalogues,
so a string composed at runtime out of Spanish words is not an alarm, and a
string carrying a word the English catalogue uses and the Spanish one never
does is.

### 4.2 The gate, and what it could not see

The gate is `npm run i18n:check` (`frontend/scripts/i18n-check.mjs` +
`i18n-scan.mjs`). It walks the `.tsx` of `app/` and `components/`, reads the
JSX text, the attribute values (`title`, `aria-label`, `placeholder`, `alt`,
`label`, `description`), the bare strings inside `{…}` expressions and the
**template literals**, and it fails when a visible string is neither
translated nor declared as English.

It also does the thing the previous version could not do: **it checks that
the key `t()` is given exists.** A key that does not exist renders as
`⚠ key`, in the reader's face, and the previous gate said PASS. Three keys
did exactly that, on two routes, and the gate found them the moment it was
able to look.

The exception list is explicit and short: the product's own name, its
vocabulary, and the example values that show the operator what to type.

---

## 5. The numbers, before and after

### 5.1 `/map`, gzipped

| | KB gzip |
|---|---|
| before | **466,4** (93 % of the 500 ceiling) |
| after | **319,8** |
| margin under the goal's 420 KB target | **100,2 KB** |
| margin under the 500 ceiling | **180,2 KB** |

**The ceiling was not raised.** The lever was the one the brief pointed at,
plus a second one the measurement found: the Spanish catalogue arrives as its
own chunk with `import()`, and the **catalogue was split per route** — the
shared one was 8,74 KB gzipped and every route paid for it. The engine
(Cytoscape) is 163,7 KB gzipped and is loaded on demand too. Both are local
chunks on `127.0.0.1`: **zero requests leave the machine**, measured over the
twelve routes.

Every other route, for the record:

```
/404 267,6 · /artifacts 277,7 · /audit 277,6 · /compliance 288,8 · / 284,1
/intake 285,4 · /login 271,6 · /map 319,8 · /model 283,0 · /observability 279,1
/results 313,0 · /review 282,4 · /silos 281,3      (ceiling 320, all green)
```

### 5.2 The artefact request (F-04)

**Closed as delivered.** The other band shipped it in `f7aba0f`:
`GET /api/artifacts` answers

```json
{"items": [...], "produced_groups": ["compliance"], "missing_groups": ["translation_tables"]}
```

**Measured** against the running program, and the front band consumes the
envelope: `lib/verified-api.ts` reads it, `/artifacts` says *Not produced by
this run* and names `translation_tables`, and the client keeps **no copy** of
the list — one answer, one place.

### 5.3 Ready to be shown (F-05)

| measurement | result |
|---|---|
| personal paths in the DOM, twelve routes, project with data | **0** |
| personal paths in the DOM, twelve routes, empty project | **0** |
| "database" where the product says "silo" | **0** in the visible copy |

The search covers `C:\Users\…`, `OneDrive`, `Escritorio` and the user name,
in the text, in the accessible names and in the attributes that reach a copy
of the page. The empty states were read one by one: *no weave yet — the route
answers empty, not an error*, *Nothing waiting for you*, *No silos registered
yet* — an empty state that reads like a failure is the same class of defect
as the honesty rows.

### 5.4 The Spanish overflow

Spanish is longer than English, so a label that fits in English may not fit
in Spanish. Every element that overflows its own box was read in the
browser, with its computed style and the reason it overflows.

| route | element | text width / box | over | has the whole text |
|---|---|---|---|---|
| /artifacts | subtitle | 1291 / 700 | +591 | yes (`title`) |
| /audit | subtitle | 1129 / 700 | +429 | yes (`title`) |
| /model | subtitle | 835 / 544 | +291 | yes (`title`) |
| /review | subtitle | 650 / 544 | +106 | yes (`title`) |
| /map | table cell | 106 / 88 | +18 | yes (`title`) |
| /review | metric hint | 261 / 235 | +26 | yes (`title`) |

**Six elements overflow in Spanish; 0 overflow without a way to read the
whole text.** The top bar's title and subtitle had no `title` and now have
one: a line that is cut off with no way to see the rest is a line that does
not exist — the same rule the cluster names follow.

---

## 6. The gates, as they printed

```
npm run lint                       0 problems
npx tsc --noEmit                   exit 0
npm run i18n:check                 PASS — 48 tsx file(s), 36 shared catalogue keys,
                                   every visible string translated or declared,
                                   and every key the code asks for exists
npm run build                      13 static routes, exit 0
build_ui.py --stage-only           staged 137 files, 2833,7 KB
_verify_csp.py                     EVERY INLINE SCRIPT IS UNBLOCKED AND THE
                                   POLICY STAYS STRICT — exit 0
build_ui.py --check                OK — staged UI is present, current and
                                   covered by the CSP (137 files, 2833,7 KB)
_measure_ui_budget.py              PASS — heaviest route /map at 319,8 KB
                                   gzipped (ceiling 500)
axe, twelve routes                 0 violations (37–49 passes per route)
Lighthouse, twelve routes           100 / 100 / 100 / 100 on all twelve
prefers-reduced-motion, twelve      0 running animations
_browser_journeys.py               5 journeys, 39 steps, 0 console errors, 2 findings
pytest                             1 failed, 2316 passed, 22 skipped, 2 xfailed
```

**The one red** is `tests/unit/test_readme_truth.py`, and it is **not the
front band's**: the README claims 2318 tests and the tree collects 2341.
The difference is **exactly 23 tests**, and they are the other band's four
**uncommitted** files:

```
?? tests/integration/test_compliance_controls.py
?? tests/integration/test_csp_enforced.py
?? tests/integration/test_csrf.py
?? tests/unit/test_no_secrets_committed.py      →  23 tests collected
```

2318 + 23 = 2341. `README.md` and `tests/**` are outside this band's
frontier, so the claim was not edited here; §9 carries the request.

---

## 7. The map's live region, and the journey that was red

`tools/_browser_journeys.py` → `map_keyboard` was red, reported by the other
band with a file and a line, and the assertion was not relaxed to make it
green. The finding was correct and the screen was the thing that failed.

**Measured, in the browser, before touching anything:** the arrow keys
reached the widget, the cursor moved, and the map's own region said
`"src_extra, csv, 1 table"`. The region was never empty. What was empty was
a **different** region: the page carried four polite live regions, and the
journey reads the first `[aria-live="polite"].sr-only` in the document — which
was the **language switcher's**, in the rail, empty unless the language had
just changed.

So the defect was real but not the one it looked like: the map's voice was
not the first voice on the page. Three changes, all in this band:

1. The map announces **its own level** now (`app.map.announce.*`), in the
   reader's language, so a drill-down says what happened and not only what
   the state is.
2. The page's duplicate level announcement is gone: one region, one voice.
   A screen reader that is told the same thing twice, in two sentences, is
   talking over itself.
3. The language switcher's region is a `role="status"`, which is a polite
   live region by another name — and it stops being the first region a tool
   finds when it looks for the map's.

**After the change, all five journeys are green**, including `map_keyboard`
(21 steps, 0 console errors) and `review_decision` (the focus lands on a
button after the decision).

---

## 8. LO QUE NO SE ENTREGÓ

1. **The map's English `aria-label` says "databases" while the visible copy
   says "silo".** `tools/_browser_journeys.py` matches `(\d+) databases` and
   `Enter opens a database` on that label, and the other band refused to
   relax the assertion. The visible copy was changed to "silo" (it is the
   product's word: the route is `/silos`, the badge says "4 silos", the
   legend says "A silo"); the spoken label in English still says
   "databases" because the test pins it. The Spanish label says "silos".
   §9 carries the request: the journey should match the count and the level,
   not the noun.
2. **The `aria-live` of the map announces the level, but not the name of the
   table that was opened.** The map component does not receive the table's
   name — the level bar does — so the announcement says the silo
   ("the columns of one table in src_extra"). The table's name is announced
   by the cursor the moment the reader moves onto it.
3. **`/review` has no text filter.** The "the row disappears because of the
   filter" case of F-01 is reached by deciding every pair, not by filtering;
   the queue is filtered by the verdict set sent to the API, and there is no
   free-text filter on the screen. The focus behaviour is the same in both
   cases (it goes to the list's caption), and it is measured in the case that
   exists.
4. **The i18n gate is a floor, not a proof.** It reads the source; it cannot
   know that a value is a value. The runtime detector in §4.1 is the second
   half of the same contract, and it is a measurement script in the scratch
   directory, not a gate in the repository.
5. **The README's test count** (2318 vs 2341) is stale. It is the other
   band's file and their uncommitted tests; §9.

---

## 9. BLOCKERS

**1. The artefact request: CLOSED as delivered.** `f7aba0f` answers
`missing_groups`; the front band consumes it and does not duplicate the
list. Nothing is pending here.

**2. One request to the other band, small and precise:**

> `tools/_browser_journeys.py` matches the map's `aria-label` on the **noun**
> (`(\d+) databases`, `Enter opens a database`). The interface's word is
> "silo" — the route is `/silos`, the badge says "4 silos", the legend says
> "A silo" — and the label is the one place left that says "database".
> Please match the **count** and the **level** instead of the noun, the way
> the journey already matches `\d+ columns?\.` for the column level: the
> level is the contract, not the word. The English label would then say
> "silos" like the rest of the map, and the Spanish would not be the only
> language that knows the product's word.

**3. The README's test count.** The README claims 2318 tests; the tree
collects 2341, and the difference is the 23 tests in your four uncommitted
files. `README.md` is not this band's file, so the number was not edited
here.

**4. The chrome-devtools MCP is back and was used** — Lighthouse on all
twelve routes, and the focus walk. It is degraded, not absent: the first call
needs a `pageId` the tool does not mention, and `mavis mcp list` still
reports `{"servers": []}`, which is not a reliable picture of what the
runtime exposes.

---

## 10. npm dependencies

**None added.** The build, the gates and the audits ran on what the repo
already had:

- `axe-core` **4.13.0** was already in `node_modules` (a transitive
  dependency). The audit reads the file on disk and injects it into the page:
  no package was added and nothing was downloaded.
- The Lighthouse runs came from the chrome-devtools MCP, which is the
  runtime's, not the repository's.
- The i18n catalogues are JSON imported by the bundler: no `i18next`, no
  `next-intl`, no runtime and no network. The Spanish catalogue is a chunk
  of the same static export, served from the same origin.

---

## 11. AUTOCRÍTICA — my own defects, with evidence

**1. The gate I wrote could not see its own blind spot.** It reported PASS
over a tree where 274 visible strings were still English, because it only
read JSX text and four attributes, and because it treated any lower-case
multi-word string as a CSS class list — so "promoted column pairs" was a
class list, and "Relationships" was a value. **Evidence**: the runtime
detector found 274 strings the gate reported as 0. Fixed by reading every
attribute value, the template literals, and by requiring a CSS class list to
carry a separator or a digit.

**2. The gate could not see a missing key.** A key the catalogue does not
have renders as `⚠ key`. Three keys did exactly that, on two routes, and the
gate said PASS. **Evidence**: `app.components.healthNotCovered` was on screen
on `/` and `/observability`; `app.components.mirrorEmpty` was in the
notification drawer; `app.components.healthSources` was one arrow-key away
from being on screen. The gate now asks for the key, not only for the
sentence, and it found the fourth one on the same day it learned to look.

**3. I said "the i18n is done" and the rail was in English.** The previous
report claimed the i18n was closed for "the map, the rail and the chrome".
**Measured**: on eleven of the twelve routes the rail's navigation, the
layer switcher and the top bar were English while the page was Spanish,
because the chrome's Spanish catalogue was only loaded for a route called
"components" — a route that does not exist. Nothing said so: the page spoke
Spanish, the rail spoke English, and the reader had no way to tell that one
of the two was a bug. The claim was true about the map and false about the
interface.

**4. The nav was a module of English strings, not a model.** The
information architecture lived in `components/nav-config.ts` as literal
English, so no catalogue could ever have translated it, and no gate could
have seen it. **Fixed**: the model carries keys, the component translates
them. The same mistake was in `lib/naming.ts` ("3 tables") and in
`components/data-source-provider.tsx` (the banner's sentence, stored as a
string in the snapshot, so it could only ever be English — and it went stale
the moment the language changed).

**5. I said a path did not reach the DOM while it was in the DOM.** The
previous phase reported the personal path fixed: the visible text was
shortened, and the **full absolute path was in the `title` attribute**. The
title is in the DOM, and the goal asks for the DOM. **Measured**: 4 hits on
`/silos` — `C:\Users\josep\AppData\Local\Temp\…`. Now the file's name is all
the DOM carries, and the full path is the backend's to give (relative to the
project, which it does not do yet — §9).

**6. The first rule I wrote for the path was wrong in a way I would not have
seen.** "The last two segments" (`engines5/clientes.csv`) looks right and is
not: when the file sits in the user's own home directory, the parent segment
**is the user's name** — the rule leaks exactly the thing it was written to
hide. The front band cannot know where the personal part of a path ends, so
the only slice that cannot leak is the file's name.

**7. The Spanish overflow was measured with an instrument that lied.** The
first pass flagged five elements as overflowing; four of them were `sr-only`
boxes one pixel wide, and the ones that were real were `truncate` by design.
**Fixed**: the instrument now reads the computed style, the ancestors' overflow
and the painted rectangle, so it can say whether the text is cut off or
merely wider than its box, and whether the whole text is reachable.

**8. I measured the map's live region as "empty" without asking whose region
was empty.** The first diagnosis was that the map does not announce. The
measurement says the opposite: the map's region said
`"src_extra, csv, 1 table"` and a **different** region — the language
switcher's, in the rail — was the first one on the page and was empty. The
defect was real, my first reading of it was not, and the fix went to the
right place only because the instrument read the page instead of my
expectation.

**9. I nearly broke another band's test to fix a word.** The map's legend
said "databases" where the product says "silo"; fixing it broke the journey
that matches `(\d+) databases` on the `aria-label`. The fix was to change the
**visible** copy and leave the spoken one, and to say so in §9 — not to
quietly break a test, and not to leave the inconsistency unmentioned.

**10. Two of my own numbers were wrong before they were measured.** The
first Spanish run reported "0 untranslated" on every route, because the
detector skipped every element: the `<html lang="es">` element is an
ancestor of every text node, so "is this inside a declared language?" was
always "yes". The number was right by accident and wrong by 274.

---

## 12. The `@` resources

| resource | exists | invoked |
|---|---|---|
| `@frontend-design` | yes | for the reading of the interface, not for a tool |
| `@humanizer` | yes | for the microcopy, in both languages |
| `@superdesign`, `@diagram-design`, `@scroll-world-local` | yes | not needed for this goal |
| `@vercel`, `@typesafe`, `@gsap-skills`, `@mattpocock-skills` | yes | not needed |
| `@superpowers`, `@senior-fullstack-developer`, `@performance-experts` | yes | not needed |
| `@dsh`, `@mcode-dynamic-workflows`, `@nowledge-mem` | yes | not needed |
| `@mavis` | yes | the agent's own skills, used for the browser measurements |

---

## 13. The frontier — what was not touched

Proved with `git status` and the pathspec of every commit:

- `mesh_silos/**` — **not touched**, except the generated
  `mesh_silos/backend/csp_hashes.json`, which `scripts/build_ui.py
  --stage-only` rewrites and which is committed **with the change that caused
  it** (the tree shows it modified in the same commit as the `.tsx` that
  changed the inline scripts).
- `tools/**`, `tests/**`, `scripts/**`, `pyproject.toml`, `Makefile`,
  `README.md` — **not touched**. The journeys and the test suite were
  **run**, and one red in them is reported in §6 with its owner; neither was
  edited to make a gate green.
- `docs/CLOSURE_BACK.md`, `LOOSE_ENDS.md`, `UPGRADE_AUDIT.md`,
  `ARCHITECTURE.md`, `USER_GUIDE.md` — **not touched**.
- `docs/UI_DESIGN.md` and `docs/CLOSURE_FRONT.md` — **this band's**.

---

## 14. `git log --oneline -12`

```
0fb1eb9 docs(closure): the front band's final report, with the numbers this tree measures
57abb0d feat(i18n): the whole interface speaks the reader's language, and the gate says so
41c95e9 docs(audit): the gate list, and the report that failed its own subject
98c31a2 fix(audit): a chain that cannot be read no longer reports verified
9690d0e fix(journeys): every journey signs in by itself, so --only is not a lie
f62210f docs(closure): the BACK-B3 acta, with the numbers and the one red
7376678 feat(gates): a journey for /artifacts, a number gate, and two gaps closed
388a427 feat(i18n): every visible string translated or declared, and a gate that says so
e2bb971 docs(closure): the BACK-B2 acta, with the commit it describes
f7aba0f feat(api)!: /api/artifacts reports the groups a project did not produce
9af6881 docs(closure): the BACK-B1 acta, with the numbers this tree actually collects
27fb9d0 feat(connectors): a catalogue that admits what it could not read, and a native DuckDB
```

---

## 15. The three lists

### (a) What I measured and it came out differently than I expected

1. **The rail was English on eleven of the twelve routes**, and the page was
   Spanish at the same time. I had reported the i18n as closed.
2. **274 visible strings** were still English, and the gate said 0.
3. **`/map` was 466,4 KB and the lever was not only the Spanish catalogue**:
   splitting the catalogue per route and loading the engine on demand were
   worth more than the `es` chunk alone.
4. **The map's live region was never empty.** The empty one was the language
   switcher's, and the journey was reading that.
5. **The path was in the DOM the whole time**, in a `title`.
6. **My first Spanish measurement was 0 by accident** — the detector skipped
   every node.
7. **One test in the repository is red and it is not mine**: the README's
   count, by exactly the 23 tests of the other band's uncommitted files.

### (b) What I left undone, and why

1. **The map's English `aria-label` still says "databases"** — pinned by
   another band's test (§9). The request is written.
2. **The level announcement does not name the table** — the map component
   does not receive it; the level bar does (§8).
3. **`/review` has no free-text filter**, so F-01's "filtered out" case is
   reached by deciding everything (§8).
4. **The README's test count** — not this band's file (§9).
5. **The runtime Spanish detector lives in the scratch directory**, not in
   the repository: the goal asks for a static gate, and that is what the
   gate is; the runtime half is a measurement, and it is in the report.

### (c) Claims of mine that this goal proves false

1. **"P5 i18n: DONE for the map, the rail and the chrome"** — true for the
   map, **false for the interface**: the rail was in English on eleven routes
   and the top bar with it. Closed in F-02.
2. **"F-05: no personal path in the DOM"** — false: the path was in the
   `title` attribute. Closed in F-02.
3. **"The i18n gate proves the coverage"** — false: it could not see a
   missing key, a template literal, or a lower-case sentence. It now can,
   and the numbers it had been reporting were 0 against a tree with 274.
4. **"The map does not announce the cursor"** — false, and it was never the
   defect: the map announced; the journey was reading another region.

---

## STATUS

| item | state | commit |
|---|---|---|
| **F-01** the focus after a decision | **DONE** — three cases measured, none of them `body` | `b031843` |
| **F-02** i18n, complete and gated | **DONE** — 611 strings through `t()`, 0 untranslated, 0 unmarked | `388a427`, `57abb0d` |
| **F-03** `/map` under its ceiling | **DONE** — 466,4 KB → 319,8 KB, the ceiling untouched | `80ae6e9` |
| **F-04** the artefact request | **DONE** — delivered by the other band in `f7aba0f`, consumed, not duplicated | `f7aba0f` |
| **F-05** ready to be shown | **DONE** — 0 personal paths, 12 routes, two data states | `57abb0d` |
| **F-06** this report | **DONE** | this commit |
| **P1** … **P9** | **DONE** | see §2 |

**Blocked**: nothing in this band. **One request** to the other band is open
in §9 (the journey should match the level, not the noun), and one red test
that belongs to them is in §6.
