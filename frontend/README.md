# MESH_SILOS frontend

The Next.js UI for MESH_SILOS. It is a **static export** (`output: "export"`),
served by the Python backend — there is no Node.js at runtime.

```bash
npm ci
npm run build      # writes frontend/out/
```

Then stage the export into the package so the wheel carries it:

```bash
python scripts/build_ui.py --stage-only   # from the repo root
```

Architecture notes for contributors:

- `app/` — one folder per route; every route has `"use client"` except none
  (the whole app is client-rendered). A route that is a *server* component
  would have its data baked at build time and never re-fetched — see the note
  in `app/compliance/page.tsx`.
- `components/` — shared UI. `components/ui/` holds the primitives; the rest
  are app-level (topbar, sidebar, evidence map, data-source provenance).
- `lib/api.ts` — the typed client. Read endpoints fall back to fixtures; the
  global `DataSourceBanner` is what tells the operator the numbers are demo
  data. Mutations reject rather than fabricate success.
- Styling is Tailwind v4 with an OKLCH token set in `app/globals.css`.

Build it **outside OneDrive/network-synced folders** if `node_modules` locks:
copy `frontend/` elsewhere, `npm ci && npm run build`, then copy `out/` back.
