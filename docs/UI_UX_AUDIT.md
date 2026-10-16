# UI/UX audit — the frontend's state, measured

**Date:** 2026-10-16 · **Revision:** `cf188a7`, branch `ui/ux-polish`
**Scope:** the 12 routes of the Next.js 16 static export, the 33 shared
components, and the design system in `frontend/app/globals.css`.
**Status:** Phase A. Read-only. No product code was changed by this audit.

This document reports **state, not proposal**. It is allowed to say a route is
fine. Where it says "not measured", nothing was guessed.

---

## 0. Method, and how to read the numbers

Every count in §1–§6 was produced on this machine in this session. Two
provenance levels are used, and they are not interchangeable:

- **[M]** measured directly by the author of this document.
- **[A]** read by the audit pass (a read-only subagent traversing the 12 pages
  and 33 components), cited as `file:line` and not independently re-measured.

No ratio, score or byte figure appears here without a command behind it. Where
a metric needs a browser, it is listed in §9 as **not measured** rather than
estimated.

---

## 1. Two corrections to the brief

**1.1 The `text-[Npx]` count was 33 occurrences in 13 files, not 24 in 9.** [M]
The earlier figure came from a shell glob that did not recurse as intended and
silently omitted files. Re-measured with ripgrep:

```
text-\[[0-9.]+px\]   →  33 total occurrences across 13 files
```

Both figures sum correctly against the same total only for 33; the 24 figure is
a subset and was never reproducible.

**1.2 `any` is genuinely zero — but only in type positions.** [M]
A loose regex finds hits in 12 files; every one is the English word inside a
comment or a user-facing string, e.g. `lib/time.ts:11`:

```
 * `toDate` decides by magnitude rather than by trusting the caller: any value
```

Narrowed to actual type positions (`: any`, `as any`, `<any>`, `any[]`):

```
:\s*any\b|as\s+any\b|<any>|any\[\]   →  1 hit, lib/time.ts, the comment above
```

**There is no `any` to fix.** Type hygiene here is a genuine strength.

---

## 2. The structural finding: 5 of 12 routes bypass the shell

**7 of 12 routes use `PageShell`.** [M] `PageShell` appears 3× in each of
exactly seven files (21 occurrences total); `audit`, `artifacts`, `compliance`,
`intake` and `login` do not reference it at all.

`components/page-shell.tsx` derives the vertical rhythm from the route so a page
cannot get it wrong:

```
page-shell.tsx:52   const mode = density ?? (layer.id === "gov" ? "dense" : "airy");
page-shell.tsx:70-72  dense: "space-y-4 p-4 sm:p-5"
                     airy:  "space-y-6 p-4 sm:p-6 lg:space-y-8 lg:p-8"
```

Its own header comment states the intent: *"Density is derived from the route,
not passed in, so a page cannot silently end up with the wrong rhythm."* The
design is right. **The enforcement is missing.**

The five that bypass it hand-roll `Topbar` plus a container, and use a third
rhythm that matches neither mode: `flex-1 p-6 space-y-6`. [A]

| Route | Layer | Actual rhythm | Rhythm it should have | Consequence |
|---|---|---|---|---|
| `/audit` | gov | `p-6 space-y-6` | `space-y-4 p-4 sm:p-5` | gov label, ops spacing |
| `/artifacts` | gov | `p-6 space-y-6` | `space-y-4 p-4 sm:p-5` | gov label, ops spacing |
| `/compliance` | gov | `p-6 space-y-6` ×2 | `space-y-4 p-4 sm:p-5` | gov label, ops spacing |
| `/intake` | ops (fallback) | `p-6 space-y-6` | `space-y-6 p-4 sm:p-6 lg:p-8` | close, still divergent |
| `/login` | — | n/a | n/a | **correct**: renders bare by design |

`/login` is not a defect. `SessionGuard` deliberately renders it without the
rail. [M, `components/page-shell.tsx` comment; `app/layout.tsx:48-51`]

The visible symptom: on `/audit` and `/artifacts`, `Topbar` prints the
**Governance** eyebrow (it derives the layer label from the same `layerForPath`)
while the page below it is laid out at **Operations** spacing. [A] The layer and
the rhythm contradict each other on screen, on the two pages whose entire job
is to read as dense and auditable.

`compliance/page.tsx` also duplicates the whole shell a second time for its
loading branch, with a second hardcoded title string that must be kept in sync
by hand. [A]

---

## 3. The finding that reframes this audit: `tryFetch` never rejects

This is the single most important thing to know before judging any route's
error handling.

`lib/api.ts:145-157`: [M]

```ts
async function tryFetch<T>(path: string, fallback: T): Promise<T> {
  try {
    const r = await fetch(`${BACKEND_BASE}${path}`, {...});
    if (r.status === 401) noteUnauthorized();
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return (await r.json()) as T;
  } catch {
    return fallback;          // ← every failure becomes a fixture
  }
}
```

The bare `catch` swallows **all four** failure classes — network unreachable,
non-2xx, malformed JSON, and thrown auth errors — and resolves with a fixture
instead. Nothing is logged and nothing is rethrown.

`components/use-resource.ts:11-14` documents the consequence deliberately: [M]

> `lib/api.ts` never rejects for the read endpoints (it falls back to
> fixtures), so `error` here only fires when the wrapper itself throws. The
> *truthfulness* of the data is a separate axis and lives in `useDataSource()`.

**This is a considered design, not a bug**, and Phase B/C must not "fix" it.
But it inverts a question this audit was asked to answer:

> *"estados loading/empty/error/permiso en cada vista"*

For every route that reads through `tryFetch`, the **error** state is
**structurally unreachable**. `res.error` can only be set if a page's own
loader wrapper throws. So:

- Adding `ErrorState` to a missing route would add **dead code**, not safety.
- The real question per route is not "does it have an error state" but
  **"when the backend is down, does this page tell the truth?"**

That re-ranking is applied in §4. It moves `/audit` and `/compliance` *up* on
some axes and down on others, and it moves `/artifacts` **down** — because
`/artifacts` is the one page where the fallback produces a *false statement*.
[see §4.1]

---

## 4. Route verdicts

Layer/density from `nav-config.ts` + `page-shell.tsx:52`. [M]
State columns and `file:line` from the audit pass. [A]

| Route | Layer | Shell | Type debt | Verdict |
|---|---|---|---|---|
| `/login` | gate | n/a (by design) | 0 | **(a) professional** |
| `/` | ops | yes | 0 | **(a) professional** |
| `/silos` | ops | yes | 0 | **(a) professional** |
| `/map` | ops | yes | 2 | **(a) professional** |
| `/model` | ops | yes | 0 | **(a) professional** |
| `/review` | ops | yes | 0 | **(a) professional** |
| `/observability` | gov | yes | 0 | **(a) professional** |
| `/results` | ops | yes | **7** | **(b) mejorable** |
| `/intake` | ops (fallback) | **no** | 1 | **(b) mejorable** |
| `/audit` | gov | **no** | 1 | **(c) rota-inconsistente** |
| `/artifacts` | gov | **no** | 3 | **(c) rota-inconsistente** |
| `/compliance` | gov | **no** | **5** | **(c) rota-inconsistente** |

**7 professional · 2 mejorable · 3 rota-inconsistente.** The three broken routes
are exactly the three governance routes that bypass `PageShell` — the defect is
structural, not stylistic, and it is a single fix.

### 4.1 `/artifacts` — the worst of the three, for a reason the others do not share

`/audit` and `/compliance` lack an `ErrorState` branch. Per §3 that branch is
near-unreachable anyway, so its absence is close to cosmetic.

`/artifacts` is different on three counts: [A]

1. **It is the only page not using `useResource`** — own `useState` +
   `useEffect`, and **no `.catch`** on either the mount fetch or `reload`.
2. **It is the only page missing `DataSourceCallout`** (it still gets the global
   banner via `topbar.tsx:25`).
3. **Its `getArtifacts` fallback is `[]`.** So when the backend is
   unreachable, the page renders *"No artefacts yet. Click Run weave…"* — a
   statement that is **factually false**. Artefacts may exist; the backend is
   simply down.

`DataSourceCallout` is precisely the component that disambiguates those two
states, and this is the one page that omits it. This is the finding with the
highest user-facing cost in the whole audit: the page states something false,
with nothing on screen to correct it.

### 4.2 `/results` — best-architected data page, two local defects

`PageShell` + `useResource` + `SkeletonTable` + `EmptyRow` + `ErrorState` +
`DataSourceCallout`, and the highest type debt in the app at **7** `text-[Npx]`
(`results/page.tsx:265,549,589,667,670,681,684`). Three of those are in the
evidence `<dl>` (`:667-684`) where `.t-mono` is applied and then immediately
overridden by an arbitrary pixel size. [M for the count, A for the line list]

One non-semantic click target: `onClick` + `cursor-pointer` on a `TableRow`,
which renders a bare `<tr>`, with no `role`/`tabIndex`/key handler. [A] Low
severity — the identical action *is* keyboard-reachable through a real
`<button>` at `:454-458` with `aria-expanded` and an `aria-label`, so this is a
redundant pointer affordance, not the only path. It is nonetheless the only
`onClick` in the app on a non-interactive element.

### 4.3 `/intake` — the one real form-a11y defect

`Field` renders `<label>` with no `htmlFor` against an `Input` with no `id` —
**10 instances, all unassociated** (`intake/page.tsx:306-307`). The one
`<textarea>` has no label, no `aria-label` and no `id` (`:250-254`). [A]

This is the only place in the app where a visible label is not programmatically
bound to its control, and it is on the densest form in the product.
`/login` demonstrates the correct pattern **in the same codebase**:
`htmlFor="silos-username"` bound to a matching `id` (`login/page.tsx:178-186`).
So the fix has a precedent and needs no new component.

Two icon-only `<Button>`s whose only child is `<Trash2>` have **no accessible
name** (`intake/page.tsx:172-176`, `:202-206`). [A]

---

## 5. The type scale is the largest quantitative debt

**[M], measured with ripgrep over `frontend/**/*.tsx`:**

| Size | Count | Files | Below the declared scale? |
|---|---|---|---|
| `text-[9px]` | 6 | 3 | **yes** — scale floor is 11px |
| `text-[10px]` | 13 | 8 | **yes** |
| `text-[11px]` | 14 | 7 | at the floor; duplicates `.t-label` |
| **total** | **33** | **13** | **19 strictly below** |

The design system's smallest declared type size is `.t-label` = `0.6875rem` =
**11px** (`globals.css:262-268`). `.t-mono` is 12px (`:277-283`), `.t-meta` is
13px (`:271-274`).

**19 occurrences sit below the declared floor**, and 14 more re-implement
`.t-label` by hand.

Distribution — pages: [M]

```
/results 7 · /compliance 5 · /artifacts 3 · /map 2 · /audit 1 · /intake 1
/ /login /model /observability /review /silos   →  0 each
```

Distribution — components: [M]

```
table-graph-map 4 · sidebar 3 · ui/metric 3 · evidence-map 1
kpi-card 1 · ui/badge 1 · ui/table 1
```

Two of these are **legitimate and must stay**: `ui/table.tsx:19` and
`ui/metric.tsx:43-44` express the compact scale *inside the primitive*, which is
where it belongs. `sidebar.tsx` ×3 `text-[11px]` are ad-hoc re-implementations
of `.t-label` and are not. [A]

A recurring sub-pattern: the `Badge` `size="sm"` contract already resolves to
`text-[10px]` (`ui/badge.tsx:34`), but **7 call sites override it** with a raw
pixel class instead of passing the prop — `artifacts:206,210`,
`compliance:170,232,256,265`, `intake:218`. [A] `audit:164,168,170` and
`observability`, `silos` use the prop correctly. The variant exists and is
being bypassed.

---

## 6. Other inventory

| Finding | Count | Provenance |
|---|---|---|
| Colours outside `globals.css` | **2 files** | [M] |
| `any` in a type position | **0** | [M] |
| `<div onClick>` / `<span onClick>` | **0** | [A] |
| Hand-rolled `<button>` | 13 across 7 files — all legitimate | [A] |
| `title=` on truncated text | 5 sites, **all supplementary, not defects** — see §6 | [M] |
| Explicit `aria-hidden` on icons | 81, **not defects** — see §7 | [A] |

**Colours outside tokens: only 2 files, and both are justified.** [M]
`evidence-map.tsx` and `table-graph-map.tsx` carry explicit sRGB palettes, and
both document the reason in place: cytoscape cannot read `oklch()`, re-serialises
the custom property as `lab(...)` and rejects it, so the graph would otherwise
fall back to a default grey in both themes. These are the "documented in-line
deviations" the Phase B acceptance criterion anticipates. **The acceptance
target for B4 is therefore not "0" — it is "2, both adjacent to their
justification, unchanged".**

**Correction to an earlier claim in this document.** It previously said the
`title=` sites were text "whose full value exists only in `title`", with no
fallback for assistive technology. **That was wrong, and re-reading the source
refutes it.** At every one of the five sites the full string is the element's
own text content:

| Location | Element | Content |
|---|---|---|
| `silos/page.tsx:144` | `<code ... title={label}>` | `{label}` |
| `silos/page.tsx:402` | `<p ... title={s.uri}>` | `{s.uri}` |
| `ui/metric.tsx:108` | `<p ... title={hint}>` | `{hint}` |
| `data-source-notice.tsx:114` | `<span ... title={detail}>` | `{detail}` |
| `audit/page.tsx:165` | `<TableCell ... title={JSON.stringify(e.payload)}>` | `JSON.stringify(e.payload)` |

A screen reader receives the whole value in all five; only the *visual* is
truncated by CSS, and `title` is the supplementary affordance for that. There
is no accessibility defect here and **no fix was made**. The original claim was
counted from a grep for `title=` without reading what the element contained —
the same mistake that produced the wrong `text-[Npx]` count in §1.1.

---

## 7. Explicitly NOT defects — Phase B must leave these alone

This section exists because the audit pass found three things that look like
findings and are not. Removing or "fixing" them would be churn.

1. **The 81 explicit `aria-hidden` on icons.** Verified against the installed
   library: `lucide-react` sets `aria-hidden="true"` automatically for any icon
   without children and without an a11y prop
   (`hasAccessibleProp = Boolean(children) || hasA11yProp(rest)`). [A]
   Both `<Trash2 className="…" />` and `<Trash2 aria-hidden …/>` are hidden from
   assistive technology. There is **no behavioural difference**. Do not add
   more; do not remove these either — removing them risks a regression for zero
   gain. [A]
2. **The 13 hand-rolled `<button>`s.** They are chips, segmented controls, icon
   toggles — cases where `ui/button`'s variants genuinely do not fit. One
   exception is listed in §4.2 (`results:454`). [A]
3. **The 2 hardcoded cytoscape palettes.** §6. [M]

---

## 8. Prioritised plan, with numeric acceptance criteria

Ordered by leverage. Each row's target is a **number that can be measured**, not
a feeling. "Done" means the criterion reads the stated value.

| # | Change | Criterion | From → to | How measured |
|---|---|---|---|---|
| 1 | Route `/audit`, `/artifacts`, `/compliance` through `PageShell`; delete the 4 manual containers and the duplicated `compliance` loading shell | Routes using `PageShell` | **7/12 → 10/12** (`login` stays bare by design) | `grep -c PageShell frontend/app/**/page.tsx` |
| 2 | Give `/artifacts` `useResource` + `DataSourceCallout` | Pages hand-rolling their own fetch | **1 → 0** | grep for `useEffect`+`fetch` in `app/artifacts` |
| 3 | Bind `/intake` labels | `Field` instances with `htmlFor`/`id` | **0/10 → 10/10**, textarea **0 → 1**, icon-only buttons named **0 → 2** | grep `<label` in `app/intake/page.tsx` |
| 4 | Fold ad-hoc type sizes into the scale | `text-[Npx]` outside `components/ui/` | **28 → ≤4** (only the two legitimate primitive sites remain) | `grep -c 'text-\[[0-9.]*px\]' frontend/**/*.tsx` |
| 5 | Stop overriding `Badge size` | sites bypassing the `size` prop | **7 → 0** | grep `Badge[^>]*text-\[` |
| 6 | ~~Give the 5 `title=`-only texts a real text fallback~~ | — | **withdrawn** | §6: the full text is already the element content in all five |
| 7 | Replace 9 hand-rolled empty/loading blocks with the existing primitives | duplicated primitives | **9 → 0** | imports of `ui/empty-state` / `ui/skeleton` per route |
| 8 | Give `<tr>` on `results` real semantics | non-semantic click targets | **1 → 0** | grep `onClick` on `TableRow` |

Items 1–3 are the ones that change what a user perceives. Items 4–8 are debt
that compounds.

**Deliberately excluded:** adding `ErrorState` to the three routes that lack it.
Per §3 that branch is unreachable; adding it would be dead code. The equivalent
guarantee for those routes is item 2 (make the fallback *visible* rather than
*handled*).

---

## 9. Not verified — and what it would take

Stated as gaps rather than estimated.

- **No browser was run.** Every finding above is from reading source. No axe,
  no Lighthouse, no screen reader, no keyboard walk. Reachability claims about
  `res.error` are derived from `lib/api.ts:145-157` and `use-resource.ts:11-14`,
  which is strong static evidence but is not a browser observation. **Phase E
  must confirm before any of this is called verified.**
- **No contrast was measured.** `.t-label` at 11px and the `text-[9px]` /
  `text-[10px]` badges are flagged as *below the declared scale*, **not** as
  failing WCAG. `globals.css` documents measured ratios for its own tokens, but
  nothing has measured what these ad-hoc sizes *render* at. Requires a real
  contrast pass over the built UI.
- **No bundle was measured.** `tools/_measure_ui_budget.py` has not been run in
  this session; the 262–303 KB / 454.4 KB figures in the brief are unverified
  here.
- **`scope="col"` on `<th>` is absent repo-wide** [A]. Whether that matters
  depends on table complexity and assistive technology; untested.
- **`evidence-map.tsx` and `table-graph-map.tsx` were not read end-to-end**
  [A] — only the accessibility, legend and empty-state regions. No route verdict
  depends on them.
- The **[A]**-marked line references were not individually re-measured by the
  author. They come from a systematic read of every page and component, and are
  reproducible, but they have not been spot-checked against a second reader.

---

## 10. What this audit did not do

No product file was created, modified or deleted. No branch other than
`ui/ux-polish` was touched. The backend, the API contract, the JS budgets and
the CSP hashes were not read into scope and not changed. The commit `cf188a7`
and the files it carries (`.coveragerc`, `Makefile`, `tools/ci.py`,
`docs/PRODUCT_AUDIT.md`, `tests/unit/test_coverage_gate_config.py`) belong to a
different task and were not modified.