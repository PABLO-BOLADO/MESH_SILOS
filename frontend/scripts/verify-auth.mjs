/**
 * Verification harness for the MESH_SILOS authentication flow.
 *
 * WHY THIS SHAPE: this workspace has no DOM, no test runner and no browser
 * (node_modules contains neither jsdom, happy-dom, vitest, jest nor playwright —
 * only `typescript`). So this script does the only honest thing available: it
 * transpiles the REAL shipped modules with the project's own TypeScript,
 * evaluates them in-process, stubs `window` / `localStorage` / `fetch`, and
 * asserts on what they actually do.
 *
 * It exercises shipped logic (lib/auth.ts, lib/api.ts, the data-source probe).
 * It does NOT render React, so effect wiring inside the components themselves
 * (the guard's redirect effect, the sign-out button's click handler, the login
 * form) is NOT covered here — see the report for what that leaves unverified.
 *
 * Run:  node scripts/verify-auth.mjs
 */

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(import.meta.url);
const ts = require("typescript");

// ---------------------------------------------------------------------------
// Minimal in-memory CommonJS loader for the project's own TypeScript.
// ---------------------------------------------------------------------------

const loaded = new Map();

/** Resolve a specifier the way the bundler would: relative paths against the
 *  importing file, `@/` against the frontend root. */
function resolveFile(specifier, fromFile) {
  const bare = specifier.replace(/^@\//, "");
  const base = specifier.startsWith(".")
    ? resolve(dirname(fromFile), bare)
    : join(ROOT, bare);
  for (const ext of [".ts", ".tsx", "/index.ts", "/index.tsx", ".js"]) {
    const candidate = `${base}${ext}`;
    try {
      readFileSync(candidate);
      return candidate;
    } catch {
      /* try the next extension */
    }
  }
  throw new Error(`verify-auth: cannot resolve "${specifier}" from ${fromFile}`);
}

function load(file) {
  if (loaded.has(file)) return loaded.get(file).exports;

  // Named `mod`, not `module`: Next's lint reserves the latter for CJS globals.
  const mod = { exports: {} };
  loaded.set(file, mod);

  const source = readFileSync(file, "utf8");
  const js = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2020,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
    fileName: file,
  }).outputText;

  const localRequire = (specifier) =>
    specifier.startsWith(".") || specifier.startsWith("@/")
      ? load(resolveFile(specifier, file))
      : require(specifier);

  new Function("exports", "require", "module", "__filename", "__dirname", js)(
    mod.exports,
    localRequire,
    mod,
    file,
    dirname(file),
  );
  return mod.exports;
}

const auth = load(join(ROOT, "lib", "auth.ts"));
const api = load(join(ROOT, "lib", "api.ts"));
const provider = load(join(ROOT, "components", "data-source-provider.tsx"));

// ---------------------------------------------------------------------------
// Browser stubs.
// ---------------------------------------------------------------------------

function installBrowser() {
  const store = new Map();
  const requests = [];
  const navigations = [];

  globalThis.window = {
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    },
    location: {
      replace: (url) => navigations.push(url),
    },
    addEventListener() {},
    removeEventListener() {},
  };
  globalThis.location = globalThis.window.location;

  return {
    store,
    requests,
    navigations,
    reset() {
      store.clear();
      requests.length = 0;
      navigations.length = 0;
    },
    stub(handler) {
      globalThis.fetch = async (url, init = {}) => {
        requests.push({ url, init });
        return handler(url, init);
      };
    },
  };
}

const json = (status, body) => ({
  ok: status >= 200 && status < 300,
  status,
  // The probe rejects a non-JSON content type, so this has to be honest.
  headers: {
    get: (name) =>
      name.toLowerCase() === "content-type" ? "application/json" : null,
  },
  json: async () => body,
  // The download helpers read a blob and then drive an <a download>; the header
  // assertion only needs the request to complete without throwing.
  blob: async () => ({ size: 0 }),
});

/** Minimal DOM for `downloadArtifact` / `downloadComplianceDoc`. */
function installDownloadDom() {
  globalThis.document = {
    createElement: () => ({
      href: "",
      download: "",
      click() {},
    }),
  };
  globalThis.URL.createObjectURL = () => "blob:silos-test";
  globalThis.URL.revokeObjectURL = () => {};
}

const VALID_OVERVIEW = {
  name: "real-project",
  total_columns: 42,
  total_rows: 1000,
  silos: [],
  promotion_counts: { MATCH: 1, CANDIDATE_LIKELY: 0, NO: 0, EXCLUDED: 0, REDUCED: 0 },
};

const MESH_ERROR_401 = {
  code: "MESH_E004",
  message: "Token expired",
  details: {},
};

// ---------------------------------------------------------------------------
// Assertions.
// ---------------------------------------------------------------------------

let passed = 0;
const failures = [];

function check(label, condition, detail = "") {
  if (condition) {
    passed++;
    console.log(`  PASS  ${label}`);
  } else {
    failures.push(label);
    console.log(`  FAIL  ${label}${detail ? ` — ${detail}` : ""}`);
  }
}

function section(title) {
  console.log(`\n${title}`);
}

const browser = installBrowser();
const TOKEN = "header.payload.signature";

// ===========================================================================
section("(a) No token: a protected route redirects to /login");
// ===========================================================================
browser.reset();

for (const path of ["/", "/results", "/audit", "/compliance", "/map", "/silos"]) {
  check(
    `${path} without a token is gated`,
    auth.decideRoute(null, path) === "redirect-to-login",
    `got ${auth.decideRoute(null, path)}`,
  );
}
check(
  "/login stays reachable without a token",
  auth.decideRoute(null, "/login") === "render" &&
    auth.decideRoute(null, "/login/") === "render",
);
check(
  "guard redirects to the login route, preserving the destination",
  auth.loginUrl({ next: "/results" }) === "/login/?next=%2Fresults",
  auth.loginUrl({ next: "/results" }),
);
check(
  "next= is not open to an off-origin or self-referential redirect",
  auth.safeNextPath("//evil.example") === null &&
    auth.safeNextPath("https://evil.example") === null &&
    auth.safeNextPath("/login") === null &&
    auth.safeNextPath("/login/") === null,
);
check(
  "a same-origin destination is preserved",
  auth.safeNextPath("/audit") === "/audit",
);
check(
  "a token opens the protected routes",
  auth.decideRoute(TOKEN, "/results") === "render",
);

// ===========================================================================
section("(b) Valid token: Authorization is actually sent");
// ===========================================================================
browser.reset();
browser.store.set("mesh_silos_token", TOKEN);
browser.stub(() => json(200, VALID_OVERVIEW));

await api.getOverview();

check("a token in localStorage is picked up", auth.readToken() === TOKEN);
check(
  "GET /api/overview carries Authorization: Bearer <token>",
  browser.requests[0]?.init?.headers?.Authorization === `Bearer ${TOKEN}`,
  JSON.stringify(browser.requests[0]?.init?.headers),
);
check(
  "the call targets the shared backend base",
  browser.requests[0]?.url === "/api/overview",
  browser.requests[0]?.url,
);

browser.reset();
browser.store.set("mesh_silos_token", TOKEN);
browser.stub(() => json(200, VALID_OVERVIEW));
installDownloadDom();
await api.downloadArtifact("crosswalk.csv");
check(
  "the download path still sends the token",
  browser.requests[0]?.init?.headers?.Authorization === `Bearer ${TOKEN}`,
);

browser.reset(); // no token at all
browser.stub(() => json(200, VALID_OVERVIEW));
await api.getOverview();
check(
  "no token means no Authorization header, and no throw",
  !("Authorization" in (browser.requests[0]?.init?.headers ?? {})),
);

// ===========================================================================
section("(c) A 401 with a token present clears it and returns to /login");
// ===========================================================================
browser.reset();
browser.store.set("mesh_silos_token", TOKEN);
browser.stub(() => json(401, MESH_ERROR_401));

const after401 = await api.getOverview();

check("the read still returns its fixture rather than throwing", Boolean(after401));
check("the stale token is gone", auth.readToken() === null);
check(
  "the browser is sent back to the login screen",
  browser.navigations.at(-1) === "/login/?reason=expired",
  JSON.stringify(browser.navigations),
);

browser.reset();
browser.store.set("mesh_silos_token", TOKEN);
browser.stub(() => json(401, MESH_ERROR_401));
// `startWeave` is the one call that deliberately does NOT fall back to a
// fixture: a mutation that did not happen must reject so the caller can say
// so. It therefore also THROWS here, and the rejection has to be caught —
// an unawaited rejection is what made this harness fail from the day the
// no-fallback contract landed, unnoticed because nothing ran it. Caught and
// asserted, the throw is not noise: it is half of the contract.
let weaveRejected = false;
try {
  await api.startWeave();
} catch {
  weaveRejected = true;
}
check(
  "a 401 on a mutating call ends the session too",
  auth.readToken() === null &&
    browser.navigations.at(-1) === "/login/?reason=expired",
  JSON.stringify(browser.navigations),
);
check(
  "and the mutation rejects rather than reporting a success that did not happen",
  weaveRejected,
);

// A 401 with NO token must not bounce the browser: that would loop on /login.
browser.reset();
browser.stub(() => json(401, MESH_ERROR_401));
await api.getOverview();
check(
  "a 401 without a token does not redirect (no login loop)",
  browser.navigations.length === 0,
  JSON.stringify(browser.navigations),
);

// ===========================================================================
section("Sign out: revokes server-side, then clears locally either way");
// ===========================================================================
browser.reset();
browser.store.set("mesh_silos_token", TOKEN);
browser.stub(() => json(200, { ok: true, sub: "steward" }));
await api.logout();
check(
  "logout calls POST /api/auth/logout with the token",
  browser.requests[0]?.url === "/api/auth/logout" &&
    browser.requests[0]?.init?.method === "POST" &&
    browser.requests[0]?.init?.headers?.Authorization === `Bearer ${TOKEN}`,
);

browser.reset();
browser.store.set("mesh_silos_token", TOKEN);
browser.stub(() => {
  throw new TypeError("Failed to fetch");
});
let revokeFailed = false;
try {
  await api.logout();
} catch {
  revokeFailed = true;
}
auth.endSession(revokeFailed ? "revoke-failed" : "signed-out");
check("a failed revoke is reported, not swallowed", revokeFailed);
check(
  "the local session still dies when the revoke fails",
  auth.readToken() === null,
);
check(
  "and the operator is told the token may still be valid",
  browser.navigations.at(-1) === "/login/?reason=revoke-failed",
  JSON.stringify(browser.navigations),
);

// ===========================================================================
section("Login: error mapping, and no fixture fallback on the auth path");
// ===========================================================================
browser.reset();
browser.stub(() => json(401, { code: "MESH_E004", message: "Invalid credentials" }));
let authError = null;
try {
  await api.login("steward", "wrong-password");
} catch (e) {
  authError = e;
}
check("bad credentials raise an AuthError", authError?.name === "AuthError");
check("bad credentials report status 401", authError?.status === 401);
check(
  "the message does not echo the backend's wording",
  authError?.message === "Incorrect username or password.",
  authError?.message,
);

browser.reset();
browser.stub(() =>
  json(422, { detail: [{ loc: ["body", "username"], msg: "String should have at least 3 characters" }] }),
);
try {
  await api.login("ab", "whatever");
} catch (e) {
  authError = e;
}
check(
  "a Pydantic validation error is surfaced verbatim",
  authError?.status === 422 &&
    authError.message === "String should have at least 3 characters",
  `${authError?.status} ${authError?.message}`,
);

browser.reset();
browser.stub(() => {
  throw new TypeError("Failed to fetch");
});
try {
  await api.login("steward", "some-password");
} catch (e) {
  authError = e;
}
check(
  "an unreachable backend is reported as status 0, not as bad credentials",
  authError?.status === 0,
);

browser.reset();
browser.stub(() =>
  json(200, { access_token: TOKEN, token_type: "Bearer", expires_in: 3600, role: "steward" }),
);
const session = await api.login("steward", "correct-password-1");
check("a valid login yields a token", session.access_token === TOKEN);
check("the token is persisted by the caller", auth.writeToken(session.access_token));
check("and is then readable", auth.readToken() === TOKEN);

// ===========================================================================
section("Data source: 401 is reported as 'not signed in', not 'unhealthy'");
// ===========================================================================
browser.reset();
browser.stub(() => json(401, MESH_ERROR_401));
const anonProbe = await provider.probe("/api");
check("the probe classifies 401 as unauthenticated", anonProbe.status === "unauthenticated", anonProbe.status);
check(
  "the detail names the cause instead of blaming the backend",
  /401/.test(anonProbe.detail) && /not signed in/i.test(anonProbe.detail),
  anonProbe.detail,
);

browser.reset();
browser.store.set("mesh_silos_token", TOKEN);
browser.stub(() => json(401, MESH_ERROR_401));
await provider.probe("/api");
check("a rejected token ends the session from the probe too", auth.readToken() === null);
check(
  "and lands on the login screen",
  browser.navigations.at(-1) === "/login/?reason=expired",
);

browser.reset();
browser.store.set("mesh_silos_token", TOKEN);
browser.stub(() => json(200, VALID_OVERVIEW));
const goodProbe = await provider.probe("/api");
check("with a valid token the probe reports connected", goodProbe.status === "connected", goodProbe.status);
check(
  "the probe itself now sends the token (this is why it can reach connected)",
  browser.requests[0]?.init?.headers?.Authorization === `Bearer ${TOKEN}`,
);

browser.reset();
browser.stub(() => json(500, { message: "boom" }));
const brokenProbe = await provider.probe("/api");
check(
  "a non-401 failure is still reported as unhealthy",
  brokenProbe.status === "error",
  brokenProbe.status,
);

// ===========================================================================
console.log(`\n${passed} passed, ${failures.length} failed`);
if (failures.length) {
  console.log(`\nFailed checks:\n  - ${failures.join("\n  - ")}`);
  process.exit(1);
}