#!/usr/bin/env node
/**
 * Give the map its own route catalogue, and register every route's catalogue.
 *
 * The map was the last route whose strings sat in the shared catalogue, which
 * meant every route in the product paid for the map's words. After this, the
 * shared catalogue holds only what the chrome needs.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const FRONTEND = fileURLToPath(new URL("..", import.meta.url));
const routesDir = join(FRONTEND, "lib/i18n/routes");

/** The prefixes that belong to the map. */
const MAP_PREFIXES = [
  "app.map.",
  "app.level.",
  "app.filter.",
  "app.table.",
  "app.route.",
  "app.legend.",
  "app.title",
  "app.subtitle",
];

/** [file, the route name] */
const PAGES = [
  ["app/page.tsx", "home"],
  ["app/artifacts/page.tsx", "artifacts"],
  ["app/audit/page.tsx", "audit"],
  ["app/compliance/page.tsx", "compliance"],
  ["app/intake/page.tsx", "intake"],
  ["app/login/page.tsx", "login"],
  ["app/map/page.tsx", "map"],
  ["app/model/page.tsx", "model"],
  ["app/observability/page.tsx", "observability"],
  ["app/results/page.tsx", "results"],
  ["app/review/page.tsx", "review"],
  ["app/silos/page.tsx", "silos"],
];

// 1. The map's own catalogue, out of the merged one.
for (const locale of ["en", "es"]) {
  const merged = JSON.parse(
    readFileSync(join(FRONTEND, `lib/i18n/catalogue.${locale}.json`), "utf8"),
  );
  const mine = {};
  for (const [k, v] of Object.entries(merged)) {
    if (MAP_PREFIXES.some((p) => k === p || k.startsWith(p))) mine[k] = v;
  }
  writeFileSync(
    join(routesDir, `map.${locale}.json`),
    `${JSON.stringify(mine, null, 2)}\n`,
    "utf8",
  );
  console.log(`[i18n] map.${locale}.json: ${Object.keys(mine).length} keys`);
}

// 2. Every route imports and registers its own catalogue.
for (const [file, route] of PAGES) {
  const path = join(FRONTEND, file);
  let source = readFileSync(path, "utf8");
  if (source.includes("registerCatalogue")) {
    console.log(`skip ${file}`);
    continue;
  }
  const importLine = `import catalogue from "@/lib/i18n/routes/${route}.en.json";\nimport { registerCatalogue } from "@/lib/i18n";`;
  const anchor = 'import { useI18n } from "@/lib/i18n";';
  if (source.includes(anchor)) {
    source = source.replace(anchor, `${importLine}\n${anchor}`);
  } else {
    const importRe = /^import .*?;$/gm;
    let last = null;
    for (const m of source.matchAll(importRe)) last = m.index + m[0].length;
    source = source.slice(0, last) + "\n" + importLine + source.slice(last);
  }
  // The registration is at module scope, before the component renders.
  const firstExport = source.search(/^export default function/m);
  if (firstExport === -1) {
    console.error(`MISS ${file}: no default export`);
    continue;
  }
  source =
    source.slice(0, firstExport) +
    `registerCatalogue("${route}", catalogue);\n\n` +
    source.slice(firstExport);
  writeFileSync(path, source, "utf8");
  console.log(`ok   ${file} -> ${route}`);
}

// 3. The chrome, registered by the layout, because the rail is on every route.
const layout = join(FRONTEND, "app/layout.tsx");
let layoutSource = readFileSync(layout, "utf8");
if (!layoutSource.includes("registerCatalogue")) {
  layoutSource = layoutSource.replace(
    'import { I18nProvider } from "@/lib/i18n";',
    'import { I18nProvider, registerCatalogue } from "@/lib/i18n";\nimport components from "@/lib/i18n/routes/components.en.json";',
  );
  layoutSource = layoutSource.replace(
    "export default function RootLayout({",
    'registerCatalogue("components", components);\n\nexport default function RootLayout({',
  );
  writeFileSync(layout, layoutSource, "utf8");
  console.log("ok   app/layout.tsx -> components");
}
