# UI design intent — MESH_SILOS

The document this interface never had. Every paragraph below is a decision with
a reason, and every decision that the tree does not implement yet says so.

## 0. How to read this file

This is written **after** the map pass (`03c4e4f`) landed, because the goal that
produced that pass did not ask for a design document. That ordering is a real
constraint and it is stated rather than hidden: the map was designed inside
`components/silo-map.tsx`, and this document was written by reading that code and
either ratifying it or correcting it.

Three tags, and no fourth:

| tag | meaning |
|---|---|
| **[SHIPPED]** | the tree does this today; the claim is checkable in the code |
| **[DECIDED]** | this document decides it; the code does not do it yet, and the owning phase is named |
| **[PRINCIPLE]** | a rule that constrains future work, not a fact about a screen |

Anything without a tag that reads like a fact about a screen is a mistake in this
document, and §9 is the table that exists to catch exactly that.

The reconciliation rule: **if this document says X and the code does Y, one of
the two is wrong, and it gets said out loud in `docs/CLOSURE_FRONT.md`, not
quietly patched.**

---

## 1. What this product is, and who is at the keyboard

MESH_SILOS is an **on-prem appliance**, not a web product: a binary installed on
one corporate workstation, reading that company's own databases, opening a local
UI on localhost. There is no SaaS, no signup, no mobile use, and no Internet
access at any moment — ever. It has two jobs, and nothing else: **decide which
unions between internal databases are legitimate**, and **leave a signed,
inspectable trail of that decision**. The person at the keyboard is one operator,
at a desktop, surrounded by other tabs, with more data than screen. The other
person reading the same screen later is a compliance officer or an external
auditor, and they are not in a hurry.

Two audiences, therefore, and they are not decoration — they are the two halves
of `components/nav-config.ts`:

- **Operations** (`ops`, teal): *where is my data and what got matched?*
  A data steward. Orients by action, reads graphs, decides.
- **Governance** (`gov`, violet): *can I prove this complies, and who decided
  what?* A DPO or auditor. Orients by evidence, reads tables, verifies.

The design test for any screen is not "does it look modern". It is:

> a steward understands their mesh in five seconds, and an auditor trusts what
> the screen claims.

A screen that fails the second test is a defect, not a UX nit.

---

## 2. The two questions, and the cut

Every route exists to answer one of two questions, and the design gives it the
rhythm that question needs:

- **"What is actually connected, and how?"** → orientation, graph, breadth.
  Ops density: generous padding, `space-y-6/8`, room to let a shape breathe.
- **"Where did this number come from, and who signed it?"** → orientation,
  tables, depth. Gov density: `space-y-4`, `p-4 sm:p-5`, `.th-dense` sticky
  headers, rows above the fold.

Density is **derived from the route's layer** in `PageShell` (`layerForPath`),
not passed per page, so a page cannot silently end up with the wrong rhythm. This
is a mechanism, not a convention, and it is why the two layers feel like one
product at two speeds. **[SHIPPED]**

**The cut.** A screen that answers neither question gets deleted, not decorated.
There is no "about", no "settings", no marketing surface, no onboarding tour. If
it is not in `LAYERS` or `SECONDARY_NAV`, it does not exist. This is the rule
that keeps a 12-route appliance from becoming a website.

---

## 3. Information architecture

### 3.1 The mesh has three levels, and it is a hierarchy, not a mode switch

```
DATABASE  ──  which databases interconnect, and in which of two ways
   │
   ▼  (Enter / click)
TABLE      ──  which tables this database owns, and which of them bridge out
   │
   ▼  (Enter / click)
COLUMN     ──  which fields carry the identity, the ones the union rests on
```

Three decisions inside that:

1. **The level is a position, not a toggle.** The old toolbar offered two flat
   switches competing for the same space, and neither of them said where you
   were. A breadcrumb (`Databases › src_sqlite › proveedores`) says where you are
   and gets you back one step. **[SHIPPED]** `app/map/page.tsx:239-262`.
2. **The level that opens is `database`, not `table`.** The interconnection
   graph is the thing this route exists to answer; tables are one keystroke
   deeper. A screen that opens one level too deep has already spent the
   operator's attention on detail. **[SHIPPED]** `silo-map.tsx:56`.
3. **`Escape` returns to `databases` from anywhere, and focus comes back with
   it.** Drilling in re-renders the canvas and Cytoscape takes the focus, which
   strands a keyboard user on `<body>` — measured in the map pass, not
   theorised: after drilling in, `Escape` did nothing. The level change was
   their own keystroke, so focus belongs back on the canvas. **[SHIPPED]**
   `silo-map.tsx:547-552`.

### 3.2 The 12 routes

| route | layer | density | the question it answers |
|---|---|---|---|
| `/` | ops | airy | what happened in the last weave |
| `/silos` | ops | airy | which databases are registered, and how are they read |
| `/map` | ops | airy (canvas-driven) | which databases interconnect, directly or through a bridge |
| `/results` | ops | airy | what was promoted, as a crosswalk |
| `/model` | ops | airy | what relationships and cardinalities were inferred |
| `/review` | ops | airy | which pairs need a human decision |
| `/compliance` | gov | dense | which control satisfies which obligation |
| `/audit` | gov | dense | what was decided, signed, and when |
| `/artifacts` | gov | dense | what can be downloaded as evidence |
| `/observability` | gov | dense | what ran, what failed, how long it took |
| `/intake` | utility | dense | project configuration **[SHIPPED]** |
| `/login` | utility | airy | establish a session |

`/intake` and `/login` belong to neither layer by design (`SECONDARY_NAV`); they
live in the rail footer so they stay reachable without diluting either layer.
**[SHIPPED]**

---

## 4. Visual language

### 4.1 Typography: one rule, not a preference

**Inter** (`next/font/google`, self-hosted at build — zero network at runtime)
carries everything a human reads as language: titles, labels, prose, buttons.

**JetBrains Mono** (`.t-mono`) carries everything a human might *copy, compare or
transcribe character by character*: table identifiers, schema-qualified names,
scores, hashes, timestamps, URIs, row counts, and every engine name.

The test: **if a reader could mistake one glyph for another — `1`/`l`/`I`,
`0`/`O` — it is mono.** `[PRINCIPLE]`, enforced at `.t-mono`
(`globals.css:302-308`).

The reason is not aesthetic. Two identifiers side by side in a proportional face
cannot be compared by eye; `clientes_v2` and `clientes_vZ` are indistinguishable
at 12 px, and that is exactly the comparison a steward makes when checking
whether two databases really hold the same thing.

The mapped styles: `.t-display` (page title, optical size, −0.022em),
`.t-label` (uppercase section eyebrow, tracked), `.t-meta` (secondary line),
`.t-mono` (the identifier channel). **[SHIPPED]**

### 4.2 Rhythm

A 4 px base. Ops pages breathe (`p-4 sm:p-6 lg:p-8`, `space-y-6 lg:space-y-8`);
gov pages compress (`p-4 sm:p-5`, `space-y-4`) because the unit of value in
governance is a **row**, and rows are what get lost to padding. Density is a
statement about which unit matters. **[SHIPPED]** `page-shell.tsx:67-73`.

### 4.3 Surfaces, hairlines, radius

Three stacked surfaces, `--surface-1` (inset wells, rails, table headers),
`--surface-2` (the default panel), `--surface-3` (popovers, selected rows,
active nav). Panels get a **soft directional shadow** rather than a 1 px box all
round, so a dense governance table never reads as twenty identical grey cards.
Radius: `--radius: 0.5rem`, with `-2/-4/+4/+10px` steps. **[SHIPPED]**

A faint 34 px measurement grid sits in the page background and in the canvas. It
is visible only in the gutters, which is where it does its work: it gives the
app an instrument-panel read instead of a document read, at zero layout cost.

### 4.4 The channel map — what each visual property is allowed to mean

This is the core of the language. **A channel may carry exactly one meaning. If
two meanings share a channel, one of them loses.**

| channel | carries | must never carry |
|---|---|---|
| node **hue** (1–6) | the **engine** that reads this silo | silo identity, verdict, health |
| node **shape** | the **engine**, redundantly | anything else — it is the channel that survives greyscale |
| node **ring style** | **scale cycle** (solid/dashed/dotted/double) when engines outnumber slots | anything else |
| node **ring colour** (amber, `--attention`) | **this table is a bridge** | warning, error, selection |
| **node shape** (the diamond reserved for a bridge table) | **this table is the translation between two databases** | engine, verdict |
| **line style** | the **class of interconnection**: solid = direct, dashed = via a bridge, thin = owns | promotion, score |
| **line width** | how many **table links** are folded into that database-to-database line | score, confidence |
| **line label** | the **identifier concept** that carries that hop | verdict, score, identity |
| **chip colour** (`--match`/`--candidate`/`--reduced`/`--excluded`/`--neutral`) | the **verdict** on a pair | engine, provenance |
| **layer hue** (teal / violet) | which **audience** a surface serves | data of any kind |
| **font** | language (Inter) vs **transcribable value** (mono) | emphasis |
| **hairline** | grouping within a surface | grouping between surfaces |

Two entries deserve their reasons stated:

**Engine on hue *and* shape, never hue alone.** `lib/engines.ts` pairs
`--engine-1..6` with `ENGINE_SHAPES` and cycles `CYCLE_BORDER_STYLES`. Hue
fails for colour-blind readers, for greyscale print, and at fit-to-view zoom
where a node is four pixels across and has no readable colour left. Shape
survives all three, so the repeat is never silent: when the scale wraps, the
ring style changes too, and the legend names it. **[SHIPPED]**

**Provenance is a channel of its own, and it is loud.** The backend banner
(`DataSourceBanner`) is in the sticky topbar on **every** route and cannot be
dismissed — a toast would be worse than useless, because a disappearing warning
about possibly-invented numbers is precisely the failure this appliance must not
have. **[SHIPPED]** `data-source-notice.tsx:59-66`.

### 4.5 The new channel: interconnection class

The old map had one edge style, so it could not answer the only question the
route exists for. The decision is **three redundant channels for two classes**:

| | direct | via a bridge |
|---|---|---|
| hue | `--match` (green) | `--candidate` (amber) |
| line style | solid | dashed |
| words | `DIRECT` | `VIA A BRIDGE`, plus the translating table's name |

Three, because this distinction is the product's most valuable finding and it
has to survive the worst conditions: a projector, a colour-blind reader, a
print-out, 4-px zoom. Words alone cannot be the channel — they are not drawn on
the canvas — and hue alone cannot be the channel for the reasons above.
**[SHIPPED]** `silo-map.tsx`, `silo-map-key.tsx`.

Width is **explicitly not** the class channel. It is the number of table links
folded into one database-to-database line, and the legend says so in words,
because "thicker = more important" is the reading a human brings and it would be
a lie. **[SHIPPED]**

### 4.8 The transition table, drawn — the decision of this pass

**The problem.** At the database level the map showed four clusters and five
lines. The bridge table existed only as a comma in the payload
(`deriveDbLinks` kept `bridge: bridgeNode.asset`), so the one claim the screen
exists to make — *these two databases do not talk to each other, they are
joined by this table* — was not on the screen at all.

**The channel chosen: a node, not a label on the line.**

Three channels were available, and this is why the node won:

1. **A label on the line.** A path has **two** concepts, one on each hop, and
   an edge label has room for one string. `A —dni→ table —dni→ B` cannot be
   written on the line from A to B without inventing a separator, and the
   reader would have to guess which concept belongs to which hop. It also
   cannot be clicked: the brief requires the bridge table to be a way **into**
   that table's own database, and a label is not a target.
2. **A dot on the line.** The same two-hop problem, and worse: a dot is
   invisible at fit-to-view zoom, which is the zoom the map opens at.
3. **A node.** A node can carry the table's name, can be clicked, and splits
   the single line into two hops that each carry their own concept. It scales
   with the *number of distinct tables*, not with the number of pairs, because
   one table reaching three databases is one node and not three.

**The drawing.** At the database level, a via-bridge route is now:

```
src_csv ──dni── ◆ clientes.csv ──dni── src_parquet
```

- The **bridge table** is a node of its own kind: a **diamond**, ringed in
  `--attention`, which is the same mark the table level already uses for a
  bridge. The engine shapes are reserved for databases, so a diamond can never
  be misread as a database.
- The **ownership line** (database → its own table) is thin, grey and
  arrowless. It says "this table is in this database" — which is the half of
  the claim that would otherwise leave the diamond floating with nothing saying
  whose table it is. An arrow there would claim the table *goes* to the
  database it already belongs to.
- The **concept** (`dni`, `nif`) is drawn on every hop, on a surface chip. A
  line with no name on it is the claim without its evidence.
- **One node per table, never one per route.** `clientes.csv` reaching two
  databases is one table on the map, and the two routes share the node.

**The cap, and what happens past it.** Past **12** distinct bridge tables the
canvas stops drawing them one by one: the force layout stops separating the
diamonds from the clusters, and a drawing nobody can read is worse than a
summary. Above the cap the map draws the pair edge labelled with the table
names **and says on screen that it did** — a collapsed path that admits it is
collapsed, never one that pretends the pair connects directly.

**What it costs.** The database level now has more nodes than it has
databases (7 nodes for 4 databases in the measured fixture), the force layout
has more to place, and the legend needs a fourth entry. Measured: the map
route grew from 456.6 KB to 458.2 KB gzipped, against a 500 KB ceiling.
**[SHIPPED]** `silo-map.tsx` (`BRIDGE_NODE_CAP`, `deriveBridgeTables`,
`BridgePath`), `silo-map-key.tsx`, `app/map/page.tsx` (`RoutePanel`).

### 4.9 The drawing belongs to the box it was made for

A force layout is a function of the canvas, not of the graph alone. This map
sits in a flex column whose height comes from the viewport, and the first
paint of the canvas can be a few pixels tall, so a layout that runs before the
browser has laid the page out puts every node in the same place — the console
says so out loud ("the source node and the target node overlap") and the
result is a drawing the size of a stamp in the corner of a canvas that could
have shown the whole mesh.

So the drawing waits for a canvas with a usable size (**220 × 160**), and it is
laid out again whenever the box it was computed for is not the box it is in.
Once the reader has panned or zoomed, the viewport is theirs and a resize is
not a reason to take it back. **[SHIPPED]** `silo-map.tsx` (`MIN_CANVAS_W`,
`MIN_CANVAS_H`, `laidOutFor`).

### 4.10 The table beside the canvas — the body of the screen

**The diagnosis.** The map answers one question and then stops. There is
nothing to inspect. Power BI works because the canvas has a **grid** next to
it: sortable, searchable, with the fields a reader wants to look at. A
steward who sees five routes and wants the five in a file has to go and find
them somewhere else, and a steward who wants to compare two numbers has
nothing to compare.

**The decision.** The table is **always visible, beside the canvas**, and it
is the same table at every level:

| level | the rows are |
|---|---|
| databases | the **routes**: from, to, class, bridge table, shared key |
| tables | the **tables**: name, engine, columns, rows, bridge, reaches |
| columns | the **columns**: name, pairs, verdict, score, matched with |

One shape, three projections, so the reader learns it once. It is **not** a
`<details>`: the old text alternative was a fallback for a reader who cannot
use the canvas, and this is not a fallback — it is the grid the reader works
in. A second copy of the same rows, collapsed under the first, would be two
sources of truth about the same data.

**Beside, not under.** The canvas and the table are **side by side**, and
that is a measured decision rather than a taste. A canvas of 280 pixels
cannot show seven labelled nodes at a zoom where the labels can be read, and a
map whose node names are illegible is not a dense map, it is a small one. The
canvas keeps the height its labels do (measured: **604 × 606** at 1440 × 900)
and the grid takes the column it needs (**32 rem**), scrolling inside itself.

**The table never overruns its column.** The columns are clipped with an
ellipsis and the **whole** value stays in the cell's `title`, so a name cut to
fit is still a name. Measured at 1440 × 900: the table is **446 px** in a
**446 px** column, zero overflow. Where two identifiers are shared on one
route the cell reads `nif +1` and the `title` carries both.

### 4.11 Filters that compose, and a state you can see

Three filters — **engine**, **database**, **class of connection** — and they
are **ANDed** together. A filter that a reader cannot see is a filter they
cannot undo, and two filters that overwrite each other are one filter with a
confusing name.

- The **engine** and the **database** filters apply to the **nodes**: a node
  whose silo is filtered out takes its edges with it, because an edge to a
  database that is not on the screen is a line to nowhere.
- The **class** filter applies to the **routes**, and it applies to the
  **canvas as well as the table**. That is not an extra: the canvas and the
  table are two projections of one thing, and if the table narrowed to the
  direct routes while the canvas still showed the bridges, the two would
  disagree about what is on screen with no way to tell which is lying.
- The **search** narrows the **table only**, and says so in its placeholder
  ("Search the rows below"). It is the one filter that is honestly about the
  rows and not about the mesh.
- The state is a **sentence**, not a set of chips with an X on each:
  "Filtering: engine=sqlite · database=src_sqlite · class=direct · 2
  databases · 3 routes". One fact, read in one go.
- **"Clear filters"** removes all of it in one gesture. A filter that takes
  three gestures to undo is a filter people stop using.

**Measured:** with the class filter on "direct", the canvas draws **4 nodes
and 1 edge** and the table shows **1 row** — the two agree. Typing
`clientes` in the search narrows the table to **2 rows** and leaves the
canvas at 7 nodes, because the search is about the rows. **[SHIPPED]**
`components/map-table.tsx`, `components/map-filters.tsx`, `app/map/page.tsx`.

### 4.12 Take the view with you

**The problem.** A steward sees five routes and wants the five in a file. The
map offered no way to do that, so the only route to the numbers was `/results`
— a different screen, with a different filter, that would have to be
reconfigured to answer the same question.

**The decision: a CSV of the view, built in the browser.** The button says
**"Download this view"**, and it exports the rows **on screen** — the same
columns, the same values, the same order, because the CSV is built by the
same `toCsv(columns, rows)` that reads the table. The toast says what it is:
*"The rows you are looking at, in the order you see them. Not the whole
crosswalk."*

**Why the browser and not the backend.** The data is already in the browser;
it came from the API. Building the file client-side invents nothing and
fetches nothing, and it works with the filter applied, which a server-side
export of "the crosswalk" would not.

**What it is not.** It is not the translation tables, and it is not the
crosswalk. The artefact files are written by the **export** and served by
`/api/artifacts`; a screen that cannot reach them must say so rather than
invent a file. §4.13.

**Measured**, by reading the blob the page actually built:
`From,To,How,Bridge,Key` plus the five rows, `text/csv;charset=utf-8`,
**263 bytes**, with the one cell that contains a comma quoted. **[SHIPPED]**
`components/map-table.tsx` (`toCsv`), `app/map/page.tsx` (`downloadView`).

### 4.14 Two languages, bundled, with no network and no router

**The constraint that decides everything.** MESH_SILOS is built with
`output: "export"` and the result is a directory of static files that
Starlette mounts. There is no server process. So:

- `next-intl` in server mode **cannot** work — there is no server to render a
  locale in;
- a locale in the **path** (`/es/map`) **cannot** work — the export would have
  to build every locale, and the server would have to know which one to serve
  before it can serve a file;
- a **network** fetch for the catalogue **cannot** work — the product is
  local-first and makes no outbound request, ever.

**The decision.** The catalogues are **imported at build time** (two JSON
files, `lib/i18n/catalogue.{en,es}.json`), the language is a **client**
decision kept in `localStorage`, and `<html lang>` follows it. The bundle grows
by the size of the two JSON files and nothing else.

**Why the server renders English.** The static HTML is built once, for
everybody, and cannot know what is in the reader's `localStorage`. So the
server renders English and the client switches right after mount. That is one
frame of English for a Spanish reader, and it is the price of not guessing: a
render that guessed would be a **hydration mismatch**, and on this product's
shell a hydration mismatch leaves the reader looking at "Checking your
session…" for ever. The language is read with `useSyncExternalStore` — an
external store with a **server snapshot** (the default language, so the page
hydrates) and a **client snapshot** (the stored language, applied after).

**What is never translated.** Identifiers, scores, hashes and timestamps are
**values**, not prose. They stay in JetBrains Mono, untranslated, in every
language — a name that changes with the interface is a name that can no longer
be searched for. Numbers and dates go through `Intl`, so they are *formatted*
for the language without being *translated*.

**Where the switch lives.** In the **rail**, not the top bar: the rail is the
one piece of the chrome that is on every route, so a reader who wants the
interface in another language does not have to go looking for a control. It is
a real `<select>` — a language is a setting, and a setting that works with
the keyboard and a screen reader is a setting that works — and the change is
announced, in the language it switched to.

**Measured**, against the running program: choosing "Español" sets
`document.documentElement.lang` to `es`, stores `mesh.locale=es`, and the
screen reads "Mapa de silos", "ESTÁS EN · Todas las bases de datos", table
headers "Desde · Hasta · Cómo · Puente · Clave" and the placeholder "Buscar
en las filas de abajo". No key is missing (a missing key renders as `⚠ key`,
which is how a gap is made visible instead of silent). **[SHIPPED]**
`lib/i18n.tsx`, `lib/i18n/catalogue.*.json`, `components/locale-switcher.tsx`,
`app/layout.tsx`, `components/sidebar.tsx`.



A run that classifies a column as an enum or a code writes a **translation
table** per concept: the mapping that turns one system's codes into another's.
Those files live in `out/translation_tables/` and are served by
`/api/artifacts` — a screen that draws the mesh and never says so is hiding
an artefact the product produces.

So the map **names them** and links to the list that serves them: a card in
the side panel that says what a translation table is, and a button to
`/artifacts`. It does not claim to know whether this project has one: the
artefacts API reports what a project **produced**, not what it did not, so the
absence of a group is not visible as an absence. That limit is written down in
`docs/CLOSURE_FRONT.md` §13 as a request to the other band: the listing
should carry the groups the product produces that this project did not
produce, taken from the one module that already knows them.
**[SHIPPED]** `app/map/page.tsx` (the "Translation tables" card).

### 4.15 The interface speaks the reader's language, all of it

**The rule, in one sentence: a string the reader sees is in the catalogue,
and the model that holds it carries a key rather than the string.**

Two decisions follow from it, and both were paid for in defects.

**The model carries the key.** `components/nav-config.ts` is the information
architecture: the two layers, their questions, their audiences and the ten
routes. It used to hold those as English literals, which meant no catalogue
could ever translate them and no gate could ever see them. It holds **keys**
now (`labelKey`, `descriptionKey`, `shortKey`, `questionKey`, `audienceKey`),
and the component translates them when it renders. The same rule applies to
`lib/naming.ts` ("3 tables") and to the notice's reason: a plain function
takes the translator as an argument, because `t()` is a hook.

**A catalogue is loaded with what is on the page, not with what the page is
called.** The chrome's catalogue (`components.es.json`) is loaded with
**every** route, because the rail is on every route. It was loaded only for
the route named "components" — a route that does not exist — and the result
was a page in Spanish with a rail in English, on eleven of the twelve
routes, and nothing said so. The route's own catalogue is split per route,
because the shared one was 8,74 KB gzipped and every route paid for it.

**The gate asks for the key, not only for the sentence.** A key the catalogue
does not have renders as `⚠ key`. Three keys did exactly that, on two routes,
under a gate that said PASS. `npm run i18n:check` now reads the source, takes
the JSX text, the attribute values, the bare strings inside `{…}` and the
template literals, and it fails both when a visible string is untranslated
**and** when a key the code asks for does not exist.

**Measured**, in the browser, against the running program: switching to
Spanish and reading every visible text node on the twelve routes, the strings
still in English went **274 → 0**, and 0 elements overflow their box without
the whole text reachable. **[SHIPPED]** `frontend/scripts/i18n-check.mjs`,
`frontend/scripts/i18n-scan.mjs`, `frontend/scripts/i18n-matrix.mjs`,
`lib/i18n.tsx`, `components/nav-config.ts`, `lib/naming.ts`,
`lib/i18n/routes/*.json`.

### 4.16 The path on the screen is the file's name, and nothing else

**The rule, in one sentence: the screen names the file; the path stays in
the API.**

A silo's URI is an **absolute** path, and on a real installation it lives
inside the operator's home directory. Printing it puts a stranger's home
directory in a screenshot of the product, and it is noise for the operator
too — the silo's name is already on the card next to it.

Keeping the **last two segments** (`engines5/clientes.csv`) looks right and
is not: when the file sits in the user's own home directory, the parent
segment **is the user's name** (`C:\Users\<someone>\report.csv` →
`<someone>/report.csv`), so the rule leaks exactly the thing it was written
to hide. The front band does not know where the personal part of a path
ends — the API reports no project root — so the only slice that cannot leak
is the **name of the file**.

**Measured**: 0 occurrences of `C:\Users\…`, `OneDrive`, `Escritorio` or the
user name in the DOM of the twelve routes, with a project and with an empty
one. The proper fix belongs to the backend: a silo summary should carry a
path **relative to the project**. **[SHIPPED]** `app/silos/page.tsx`
(`fileName`); the request is in `docs/CLOSURE_FRONT.md` §9.

### 5.8 One live region, one voice

**The rule, in one sentence: a page announces an event once, in one region,
and the region that owns the event is the one that says it.**

The map's cursor and the map's level are the same event stream, so they are
the same region: the map announces the level when the level changes and the
node when the cursor moves, and the page does not keep a second region
saying the same thing in different words — a screen reader that is told
twice is talking over itself.

A page can still carry several live regions (the rail's language switcher
is one). What it must not do is leave the **first** region on the page
belonging to something else: a tool that looks for the map's voice by
scanning for a polite live region finds the rail's, and reads it empty. The
language switcher's region is therefore a `role="status"` — a polite live
region by another name — and the map's is the one that answers.

**Measured**: the arrow keys move the cursor and the map's region says
`"src_extra, csv, 1 table"`; `tools/_browser_journeys.py` → `map_keyboard`
is green. **[SHIPPED]** `components/silo-map.tsx`, `app/map/page.tsx`,
`components/locale-switcher.tsx`.



### 4.6 Iconography

`lucide-react` only, always `aria-hidden` when a text label sits next to it and
never the sole carrier of meaning. **No emoji as icons** — they render in the
system font, differ per machine, and carry no accessible name. An icon with no
label is a control nobody can use. **[PRINCIPLE]**

### 4.7 Motion

Motion is allowed to do exactly two things: show that a **level changed**, and
show that a **request resolved**. It is not decoration, and it is never the only
signal — a layout that animates but does not change still reads as broken.

The map's layout runs `animate: !reducedMotion` with a 600 ms
`cose-bilkent` settle, and `prefers-reduced-motion` is read live (a media
*query*, with a change listener, because the user can flip the OS switch
mid-session). `MotionConfig reducedMotion="user"` in the root layout covers
Framer; a CSS `@media (prefers-reduced-motion: reduce)` block at
`globals.css:401` kills the shimmer and every CSS transition. Both layers are
required: Framer reads it in JS, the stylesheet reads it in CSS, and neither can
see the other's signal. **[SHIPPED]**

---

## 5. Interaction model

### 5.1 Selection and focus

One selection per screen, always visible, always reflected in a panel **beside**
the thing it describes — never on top of it. An overlay is a rectangle drawn
over the object it explains, and the reader has to guess what is hidden under
it. That is why the map's key lives in the right-hand `aside` and the textual
alternative lives *below* the canvas. **[SHIPPED]**

On a level change the focus returns to the canvas (§3.1.3). On every state
change the live region speaks (§5.4).

### 5.2 Keyboard contract

| key | meaning |
|---|---|
| `Tab` / `Shift+Tab` | every interactive element, in visual order, with a visible 2 px `--ring` outline and 2 px offset **[SHIPPED]** `globals.css:262` |
| `Arrow keys` | move the graph cursor (`kb-focus` underlay, announced) |
| `Home` / `End` | first / last node |
| `Enter` / `Space` | drill into the focused node |
| `Escape` | up one level, to `databases` — **from wherever the focus is** |
| `←` in text fields | a character, never navigation — graph keys are scoped to the canvas container, not the document |

The last row is the one that gets broken by accident: a global arrow-key handler
makes every text field on the page unusable. Graph keys are bound to the canvas
element, not to `document`. **[SHIPPED]**

**Escape is the exception, and deliberately so.** Escape is not a character
anyone types into a field, so unlike the arrow keys it is bound to the
**document** on `/map`: a reader who had tabbed to the engine filter, or to
the panel, had no way out of a database at all, because the key was only
listened for inside the canvas. A popup that is open keeps its own Escape —
closing a dropdown is not "leave the database". **[SHIPPED]** `app/map/page.tsx`.

### 5.4 The keyboard cursor and the selected node are different things

The map has two "this one" marks, and they used to share a channel:

- the **keyboard cursor**, which says *the keyboard is here*;
- the **selected node or line**, which says *this is what I picked*.

Both painted a **border**, so a node that was both showed whichever rule came
last, and a reader could not tell "the keyboard is here" from "this is the
route I chose". The brief's own finding — *"define the cursor de teclado del
mapa para que NO se confunda con 'seleccionado'"* — was this.

**The decision: a ring means selected, a halo means the cursor is here.**

| mark | channel | why |
|---|---|---|
| selected | a 4 px **ring** in `--attention` (amber) | a ring is the language the rest of the product already uses for "this one" |
| keyboard cursor | an **underlay halo** in `--foreground`, 35 %, 8 px | a halo sits *outside* the node, so it can be present at the same time as the ring without fighting it |

Measured by reading the painted styles back: the cursor node has
`border-width: 0px` and an underlay at 0.35 opacity; the selected node has a
4 px amber border (`rgb(193,100,0)`) and no underlay. **Both are visible on
the same node at once.** **[SHIPPED]** `silo-map.tsx` (`node.kb-focus`,
`node.sel`, `edge.sel`).

### 5.5 The focus walk, as it was measured

Tabbing through `/map` visits, in this order: the skip link, the two
audience switches, the seven rail links, the backend status, sign out, the
global search, "Run weave", the audit drawer, the theme toggle, the three
filters, the table's search, "Download this view", "Refresh", **the canvas**
— whose accessible name is "Silo map. 7 databases, 8 links between them" —
and then the table's sortable column headers, each a button.

The canvas is **one** tab stop and the arrows move a cursor inside it, so a
keyboard reader reaches the map without walking through its nodes. The
readings and the outline are the same thing: the readings are announced
through a live region, and the focus ring is drawn on the element that holds
the focus. **[SHIPPED]**

### 5.7 The focus after a decision, on the review queue

A decision replaces three buttons with a badge, so **the element that held the
focus is removed from the DOM** and the browser drops the focus to `<body>`.
A reviewer who then wants the next pair has to tab from the top of the
document again: on a queue of 361 pairs, that makes the screen unusable
without a mouse.

**The contract.**

| after a decision on | the focus goes to |
|---|---|
| a row with another row still to decide | the **next** row that still needs a decision |
| the last row of the page | the **previous** row that still needs a decision |
| the last row of the page, with nothing left to decide | the **list**, which has an accessible name |
| a decision that **failed** | the button that was pressed, because the row is still there |
| a row that disappeared from the view | the **list**, never an element that no longer exists |

**Never `<body>`.** The list is a `<caption>` with `tabIndex={-1}` and a name
("Pairs awaiting review, 25 on this page, 9 still pending"), so it is a real
focus target a screen reader can read out.

**Said out loud.** A polite live region announces the move: *"Row 5 of 25 has
the focus. 33 pairs still pending."* A screen reader user who accepts a pair
otherwise hears a toast that disappears and nothing about where they now are.

**Measured**, with `document.activeElement` read literally before and after:

| case | before | after |
|---|---|---|
| next | `BODY` (isBody: true) | `BUTTON#review-accept-src_sqlite.puente.nif<->src_extra.nits_extra.csv.nif` |
| last of the page | `BODY` | `BUTTON#review-accept-src_parquet.polizas.parquet.dni<->src_extra.nits_extra.csv.nif` |
| nothing left | `BODY` | `CAPTION#review-queue` — "Pairs awaiting review, 25 on this page, 9 still pending." |

**`Escape` is untouched**: it still means what it meant, and it is not reused
for the focus. **[SHIPPED]** `app/review/page.tsx`.

### 5.6 Where you are, and the one gesture that gets you out

The old breadcrumb was a row of `text-xs` between the filters, and it was
lost: a reader two levels down could not tell which level they were on, and
the only way out was a key that only worked inside the canvas.

The decision is a **bar, not a crumb**:

- It says **"You are at"** and then the level in words — "All databases",
  "Tables in src_csv", "Columns of clientes.csv in src_csv" — so the reader
  knows where they are without reading the canvas.
- The path is a row of chips under it, and the current one is marked.
- The way out is a **named button** ("All databases"), not a gesture.
- The level change is **announced** through a polite live region with the
  same words the bar shows, because a reader who is told "the map changed"
  has learned nothing.

**The acceptance test, and it is a real one:** from the column level, with the
focus deliberately **off** the canvas (on the global search field), one
`Escape` press returns to the database map, and the live region says "All
databases. The whole mesh." **[SHIPPED]** `app/map/page.tsx` (`LevelBar`,
`LevelAnnouncement`).

### 5.6 How a database is named

**The rule, in one sentence: the cluster shows the name the operator gave it,
and the engine only where the name does not already say it.**

- The name is **never rewritten**. `src_csv` stays `src_csv`: it is the name
  the API answers to, the filter filters by, and the search looks for. A
  prettier name would be a name that exists nowhere else.
- The **canvas label** is the name and the table count — the two facts the
  shape cannot carry. The engine is not in it: it is on the node already, as
  **hue and shape**, and saying it in words there would be a third copy of a
  fact the legend already names.
- The **panel** carries the second level: the engine and the count, or only
  the count when the name already says the engine (`src_csv` + "CSV" is the
  same fact twice).
- A name that does not fit is cut with an ellipsis, and the **whole** name
  stays in the `title` attribute, in the `aria-label` and in the panel. A name
  cut off with no way to see the rest is a name that does not exist.

Contrast, measured by reading pixels back in sRGB (the tokens are `oklch()`,
and `getComputedStyle` answers in Lab, which is not a space a ratio can be
computed in): the canvas label **15.73:1** light / **16.03:1** dark; the
panel subtitle **6.78:1** / **7.49:1**; the level bar **5.98:1** / **7.79:1**.
Every new text is above AA. **[SHIPPED]** `frontend/lib/naming.ts`
(`clusterName`), `components/silo-map.tsx`, `app/map/page.tsx`.

### 5.3 Four states, never merged

This is the honesty layer, expressed as layout. `empty` and `degraded` are the
classic defect: a screen that shows "no results" when the request *failed* is
asserting a fact it did not measure.

| state | what it means | what the screen does |
|---|---|---|
| **loading** | in flight | skeleton at the shape of the content, `aria-busy` |
| **empty** | the request succeeded and there is nothing | empty state that names the cause and the next action |
| **degraded** | the request failed, or data is a fixture | error state **naming the endpoint**, plus the provenance banner; never an empty state |
| **no data** | never configured (no silo registered yet) | first-run state that says what to do, distinct from `empty` |

The rule, and it is a hard one: **`error` may never be destructured and left
unused.** If a fetch's failure cannot change what the reader sees, the fetch is
wrong, not the render. **[PRINCIPLE]**; per-route status in
`docs/CLOSURE_FRONT.md` §10 (F3).

### 5.4 What is announced

`aria-live="polite"` speaks, in this order: the backend banner's state change
(connected / fixture / unhealthy), the graph cursor moving between nodes, and
any level change. The canvas is `role="img"` with an `aria-label` that carries
the counts, because a canvas is opaque to assistive technology. It is **not**
the only route to the data: the same projection ships as a real `<table>` with
`<th scope="col">` and a `<caption>`, which is what a screen reader, a
print-out and a two-column comparison actually use. **[SHIPPED]**
`silo-map.tsx:610-625`, `silo-map-key.tsx:147-223`.

---

## 6. The four invariants, translated into a visual decision

These are not style. They are what the product *asserts*, so the design has to
make them visible or the design is wrong, however good it looks.

### I1 — a database is a container, not a node

**Decision:** containment is drawn as a **compound parent** (a Cytoscape parent
node with `parent:` on each child), never as an edge. The old drawing had a
silo as a node joined to its own tables by `CONTAINMENT` edges — a claim the
data model does not make, and one that cost an invented empty hub node to hang
them on. A container needs no edge. The database is an 82 px node whose label
carries **name, engine and table count** in two lines, so the container states
what it contains without being opened. **[SHIPPED]**

### I2 — the tables are seen inside their database

**Decision:** level `table` shows the open database as a compound boundary with
its tables drawn inside it, **plus the neighbouring databases collapsed to one
node each**, because an arrow to a node that is not on screen is a lie about
what the map contains. The alternative — hiding neighbours — was rejected: the
steward cannot reason about a bridge without seeing both ends of it. **[SHIPPED]**
`silo-map.tsx:297-321`

### I3 — two classes of interconnection, separable at a glance

**Decision:** see §4.5. Solid green = direct, dashed amber = via a bridge. Both
classes are **derived from the payload**, never inferred from colour: an edge
crossing two silos is `direct` when neither endpoint is `is_bridge`, and
`via-bridge` when one is. The counting function (`deriveDbLinks`) is exported and
is the same function that feeds the status badge and the table, so the number on
screen and the number in the report cannot disagree. **[SHIPPED]**

### I4 — the bridge table is a visible node, not a footnote

**Decision:** a bridge is a node of its own kind at **both** levels, and it is
**between** the databases it joins rather than inside one of them, because the
claim it carries is about the *route*, not about the table's owner.

- At the **table level** it is drawn inside its own database, ringed in amber
  (`--attention`, 4 px), bold, and prefixed `◆` in its label.
- At the **database level** it is a **diamond** between the two clusters it
  joins, ringed in the same amber, with the identifier concept drawn on each
  of the two hops and a thin grey ownership line back to the database that
  holds it. See §4.8 for why the node and not the line label, and what the
  cap is.

The path `A → bridge → B` is therefore readable **as a shape on the canvas**,
as a sentence in the route panel, and as a row in the table alternative
(`through clientes.csv`). The legend names all three marks, and the sidebar
carries the one-line definition ("a table reaching two or more databases other
than its own") so nobody has to guess what the ring means. **[SHIPPED]**

---

## 7. What this interface will NOT do

A design with no explicit renunciations is a wish list. These are the refusals,
each with the reason it costs something.

1. **No Internet, ever.** No CDN, no remote font at runtime, no telemetry, no
   error reporting, no remote avatars, no tile server. The budget script does
   not check this, so it is a design constraint I carry, not one I can automate.
2. **No i18n by routing.** No `/es/...`. `output: "export"` admits no
   middleware, and a language negotiated over the network is a network request in
   a product that must make none. Language is a bundled catalogue and a
   `localStorage` choice. **[DECIDED — F7]**
3. **No login-gated chrome.** There is no login screen in the product's sense;
   identity is the OS user. `/login` establishes a backend session and nothing
   else, and it must not look like an auth product.
4. **No chart that the data cannot support.** No pie of "match ratio" when the
   denominator is a truncated list, no sparkline over an invented series, no
   percentage whose numerator was sampled. If the number is not measured, the
   number is not drawn.
5. **No colour as the sole carrier.** Every semantic colour ships with a second
   channel (shape, dash, ring, word) or it does not ship.
6. **No destructive bulk action without naming the count.** Accept/reject writes
   to a signed audit log; the button says how many pairs it touches.
7. **No layout that collapses at 375 px into a different product.** The rail
   becomes a bar and the banner takes its own row; it does not become a
   marketing page.
8. **No "new dashboard" features.** No global search, no notifications centre, no
   onboarding tour, no activity feed. Each would need its own honesty story and
   its own density decision; the cut in §2 is what keeps twelve routes coherent.
9. **No second copy of the same rows.** The table beside the canvas replaced the
   collapsed text alternative; there is one grid, not two. A second projection
   of the same data is a second thing that can disagree with the first.
10. **No filter that filters only the picture.** A filter that narrows the table
    but not the canvas (or the other way round) is a filter the reader has to
    learn twice and cannot trust once. The **search** is the one exception, and
    it says so in its own placeholder.
11. **No "edit the map" controls.** The canvas is a reading surface, not a
    diagram editor: no draggable nodes, no editable labels, no saved views.
    Every one of those needs its own persistence, its own honesty story about
    who changed what, and a way to undo. The map answers questions about the
    data; it does not become a second copy of the data.
12. **No colour picker, no theme per route, no user layout.** The rhythm is
    derived from the route's audience (`ops` airy, `gov` dense) and the reader
    does not get to argue with it. A tool a steward uses all day is a tool
    that must be the same every morning.

---

## 8. Honesty rules that bind the visual layer

1. **Counts come from the same function as the pixels.** `deriveDbLinks` feeds
   the canvas, the status badge and the table alternative. A number computed
   twice from the same payload will eventually be computed two ways.
2. **Truncation is stated with its size.** "The first 1,000 of 4,212 classified
   pairs" — not "pairs". **[SHIPPED]** `app/map/page.tsx:219-223`.
3. **A derived fact is labelled derived.** Engine names read off a URI are
   guesses, and the legend says so out loud: "read off each silo's URI, because
   the API does not report them. Treat them as a hint." **[SHIPPED]**
   `silo-map-key.tsx:104-109`
4. **Fixtures never impersonate data.** `tryFetch` returns a fixture rather than
   rejecting, and that is deliberate — but the banner, the pill and the inline
   callout publish `unverified` on every route. This is **not** to be "fixed".
5. **Dead honesty is worse than none.** An `ErrorState` on a page that cannot
   reach an error path is dead code pretending to be a safety net; it will never
   fire, and it makes the real error handling look present.

---

## 9. Reconciliation: this document against the tree

| § | decision | status | evidence / owner |
|---|---|---|---|
| 2 | density derived from layer | **[SHIPPED]** | `page-shell.tsx:50-52` |
| 3.1 | three levels + breadcrumb + focus return | **[SHIPPED]** | `silo-map.tsx:56`, `app/map/page.tsx:239` |
| 4.1 | Inter / mono channel rule | **[SHIPPED]** | `globals.css:302-308` |
| 4.4 | engine on hue + shape + cycle ring | **[SHIPPED]** | `lib/engines.ts:56-66` |
| 4.4 | provenance is a loud channel | **[SHIPPED]** | `data-source-notice.tsx:59` |
| 4.5 | direct vs via-bridge, three channels | **[SHIPPED]** | `silo-map.tsx:449-466` |
| 4.7 | `prefers-reduced-motion`, both layers | **[SHIPPED]** (CSS side **unverified** in browser — see CLOSURE §12) | `globals.css:401`, `app/map/page.tsx:55` |
| 5.2 | graph keys scoped to the canvas | **[SHIPPED]** | `silo-map.tsx:612-618` |
| 5.3 | `error` may not be destructured unused | **[DECIDED — F3]** | per-route sweep |
| 5.3 | four states never merged | **[DECIDED — F3]** | per-route sweep |
| 6 | I1–I4 | **[SHIPPED]** | `silo-map.tsx:231-327` |
| 7.2 | bundled catalogue, no routing | **[SHIPPED]** | `lib/i18n.tsx`, `lib/i18n/catalogue.*.json`; the `es` catalogue is a local chunk, zero requests leave the machine |
| 4.14 | two languages, bundled, no network, no router | **[SHIPPED]** | `lib/i18n.tsx`; `<html lang>` follows the reader's choice |
| 4.15 | every string in the catalogue; the model carries keys | **[SHIPPED]** | `npm run i18n:check` PASS; 274 → 0 untranslated, measured in the browser |
| 4.16 | the path on the screen is the file's name | **[SHIPPED]** | 0 personal paths in the DOM of the twelve routes, with data and empty |
| 5.8 | one live region, one voice | **[SHIPPED]** | `tools/_browser_journeys.py` → `map_keyboard` green |
| 8.1 | counts and pixels from one function | **[SHIPPED]** | `silo-map.tsx:107` |
| — | canvas fully visible at 1280×800 / 1440×900 | **UNVERIFIED** — the map pass could not resize the attached browser window past ~504 px. Not assumed. | `docs/CLOSURE_FRONT.md` §12.3 |

## 10. The biggest decisions, and what was discarded

- **A database is a compound parent, not a node.** *Discarded:* keeping a silo
  node and labelling the containment edges honestly — it still costs the layout a
  node per silo that groups nothing, and the edge would still be a statement the
  backend never made.
- **The key lives beside the canvas, closed by default.** *Discarded:* an
  overlay panel (it hides the thing it describes) and an always-open sidebar
  panel (it ate the height budget and pushed the map off-screen at the required
  viewports — the exact defect this pass exists to close).
- **Width = number of folded links, not importance.** *Discarded:* width as the
  class channel, because "thicker means more important" is the reading a human
  brings, and it would encode a score the map never computed.
- **Level is a position, not a mode.** *Discarded:* keeping the flat toggles and
  adding a third — three switches in one toolbar is a guessing game.
- **Bridge = ring + name, not a sidebar note.** *Discarded:* the old footnote
  definition, which described the most valuable finding in the product in 8 px
  grey text below a graph that did not show it.
- **Mono for every transcribable value.** *Discarded:* proportional digits with
  `font-variant-numeric: tabular-nums` alone — it aligns columns but does not
  make `1`, `l` and `I` distinguishable.