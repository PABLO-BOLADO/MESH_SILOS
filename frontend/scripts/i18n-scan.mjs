/**
 * The scanner: one implementation, used by the gate and by the matrix.
 *
 * It was two copies, and they **disagreed**: the gate said every string was
 * accounted for while the matrix said forty-four were not. Two copies of a
 * rule is two chances to be wrong, and a gate that disagrees with the
 * report it produces is worse than no gate. So the rule lives here, once.
 */

const HTML_TAGS = new Set([
  "a", "abbr", "article", "aside", "b", "button", "caption", "code", "dd", "details",
  "div", "dl", "dt", "em", "fieldset", "figcaption", "figure", "footer", "form", "h1",
  "h2", "h3", "h4", "h5", "h6", "header", "hr", "i", "img", "input", "label", "li",
  "main", "nav", "ol", "option", "p", "pre", "section", "small", "span", "strong",
  "summary", "table", "tbody", "td", "textarea", "tfoot", "th", "thead", "tr", "ul",
]);

/** The shortest prose the gate looks at: below this it is a value, not prose. */
const MIN_LENGTH = 12;

/**
 * What is **code**, not a visible string.
 *
 * A JSX text node is matched between `>` and `<`, and a comparison or a
 * generic in the code produces the same shape. These are the shapes that are
 * not prose.
 */
const CODE_LIKE =
  /[;{}]|\b(const|let|var|function|return|import|export|await|async|React\.)\b|=>|\|\||&&/;

/**
 * The prose inside a **template literal**.
 *
 * `` `Job ${job.id} is queued. Refresh Observability to follow progress.` ``
 * is a visible sentence that the double-quote scanner never sees, because the
 * sentence is not between two quotes — it is between two backticks, with a
 * hole in it for the variable.
 *
 * The rule is conservative on purpose: only the **static** parts of the
 * template are read, and a part has to carry three words of at least three
 * letters before it counts as prose. That keeps ` · ${eyebrow}` and
 * `text-${size}` out of the report, and catches the sentences.
 */
export function staticProse(template) {
  const statics = template
    .split(/\$\{[^}]*\}/)
    .map((part) => part.replace(/\s+/g, " ").trim())
    .filter(Boolean);
  for (const part of statics) {
    if (isCssLike(part)) continue;
    if (CODE_LIKE.test(part)) continue;
    if (isCode(part)) continue;
    const words = part.match(/[A-Za-zÀ-ÿ]{3,}/g) || [];
    if (words.length >= 3) return part;
  }
  return null;
}

/**
 * A string of only lower-case tokens: a class list, a YAML fragment, a slug.
 *
 * "h-3.5 w-3.5 animate-spin" and ", departments:" are not prose, and the
 * gate has to be able to tell them from "No database reaches another".
 *
 * The tokens have to look like **code**, not like prose: at least one of them
 * carries a separator (`-`, `_`, `/`, `.`) or a digit. Without that rule every
 * lower-case English sentence is mistaken for a class list — "promoted column
 * pairs" is not a class list, it is a sentence, and the gate that called it
 * one let it through to the screen.
 */
const CSS_LIKE = /^[a-z0-9@:%/.,[\]_&!>=() -]*$/;

function isCssLike(value) {
  if (!value.includes(" ")) return false;
  const tokens = value.split(/\s+/);
  if (!tokens.every((token) => CSS_LIKE.test(token))) return false;
  return tokens.some((token) => /[-_/.\d]/.test(token));
}

/**
 * Two more shapes that are code, not prose:
 *
 *   - a **CSS selector** — `node[kind = 'db']` — which is a value the
 *     renderer reads, not something a reader reads;
 *   - a **regular expression**, which has a backslash in it.
 */
const SELECTOR_LIKE = /^[\w.#\[\]\s"'=_-]+$/;

/**
 * A YAML or a JSON key: `departments:`, `, headcount:`.
 *
 * The intake screen writes YAML into a textarea, and the keys of that
 * document are the document's, not the interface's.
 */
const YAML_KEY = /^[\w\s,.-]*:\s*$/;

function isCode(value) {
  if (value.includes("\\")) return true;
  if (value.includes("[") && SELECTOR_LIKE.test(value)) return true;
  if (value.includes(":") && YAML_KEY.test(value)) return true;
  return false;
}

/**
 * Strings allowed to stay as they are, without a `lang` declaration.
 *
 * Deliberately short and deliberate: each entry is a value, a name, or a
 * piece of the product's own vocabulary that is spelled the same way in every
 * language. Adding to this list is an editorial decision and shows up in the
 * diff.
 */
export const EXCEPTIONS = new Set([
  "MESH_SILOS",
  "Local-first mapping",
  "Knowledge Framework intake",
  "EUPL-1.2",
  "Ed25519",
  "SHA-256",
  "JetBrains Mono",
  // Example **values**: they show the operator the shape of what to type, and
  // a value is not translated in any language.
  "e.g. PABLO-BOLADO Holdings",
  "commercial-banking, insurance",
  "sales, compliance",
  "crm, core_banking",
  "dni, cif, iban, email",
  "nomina, salario, irpf, …",
  // The **document's** own metadata. A static export bakes it at build time,
  // so it is the product's default language by construction.
  "MESH_SILOS — Local-first silo mapping",
  "Consolidate reporting across silos without moving data. Designed for RGPD · LOPDGDD · EU AI Act · ENS-media.",
  // The regulation's own names for a category: quoted, not translated.
  "RGPD-Art-9",
  "Datos especialmente protegidos",
  // An endpoint path: a value, not prose.
  "GET /api/health/routes",
  // The **DPIA template's** own section names, quoted in Spanish from the
  // template: the document's words, not the interface's. The cell that shows
  // them declares `lang="es"`.
  "1. Descripción",
  "2. Necesidad",
  "3. Riesgos",
  "4. Medidas",
  "5. Salvaguardas",
  "6. Anexo",
  // A CSS media query: a value the browser reads, not a reader.
  "(prefers-reduced-motion: reduce)",
]);

function isRealTag(name, after) {
  if (!name) return false;
  // A single capital is a type parameter, not a component: `<T>`.
  if (/^[A-Z]$/.test(name)) return false;
  // A JSX tag is followed by whitespace, `>`, `/` or `=`. A generic is
  // followed by `<` (`Record<string, u>`) and a call by `(`.
  if (after && !/[\s>/=]/.test(after)) return false;
  if (name.startsWith(".")) return true; // a member expression: <Foo.Bar>
  if (/^[A-Z]/.test(name)) return true; // a component
  return HTML_TAGS.has(name.toLowerCase());
}

/**
 * Is this a **label** rather than a value?
 *
 * A single capitalised word is a label — "Model", "Observability", "Artefacts"
 * — and it is the most visible string on a page, so it must not be missed just
 * because it is short. An all-caps word is an acronym ("DPIA", "SQL"), and a
 * lower-case one is an identifier ("dni", "iban"): both are values.
 */
export function looksLikeALabel(value) {
  // A file name is a value: "DPIA.md", "readiness.json". The name of the
  // artefact is not the interface's copy.
  if (/^[\w.-]+\.[a-z]{1,5}$/.test(value)) return false;
  if (value.includes(" ")) {
    if (value.length >= MIN_LENGTH) return true;
    /**
     * A short capitalised phrase is still a label.
     *
     * "Sign out" is eight characters and it is a button. The length floor
     * exists to keep a class list out of the report, and a class list never
     * starts with a capital letter — so the capital is the better test, and
     * the value is not a label when it is a compound of names ("DPIA / DPA")
     * or of identifiers.
     */
    return (
      /^[A-ZÁÉÍÓÚÑ]/.test(value) &&
      value !== value.toUpperCase() &&
      !/[:/|—]/.test(value) &&
      value.split(/\s+/).at(-1).length >= 2
    );
  }
  if (!/^[A-ZÁÉÍÓÚÑ]/.test(value)) return false;
  if (value === value.toUpperCase()) return false; // an acronym
  return value.length >= 4;
}

/**
 * Blank out the comments, keeping the offsets.
 *
 * A docstring is not a visible string, and a `>` or a `<` inside one would
 * otherwise look like JSX text.
 */
export function blankComments(source) {
  const out = source.split("");
  let i = 0;
  const blank = (from, to) => {
    for (let k = from; k < to && k < out.length; k++) {
      if (out[k] !== "\n") out[k] = " ";
    }
  };
  while (i < source.length) {
    if (source.startsWith("/*", i)) {
      const end = source.indexOf("*/", i + 2);
      const stop = end === -1 ? source.length : end + 2;
      blank(i, stop);
      i = stop;
      continue;
    }
    if (source.startsWith("//", i)) {
      const end = source.indexOf("\n", i);
      const stop = end === -1 ? source.length : end;
      blank(i, stop);
      i = stop;
      continue;
    }
    i += 1;
  }
  return out.join("");
}

/**
 * The visible strings of one file, and what happens to each.
 *
 * A string is **accounted for** when it goes through `t()` (it is inside an
 * expression, so it never reaches the text scanner) or when it sits inside an
 * element that declares its language (`lang="en"`, or `lang="es"` for a
 * passage quoted from a Spanish document).
 */
export function scanFile(rawSource) {
  const source = blankComments(rawSource);
  const violations = [];
  const counts = { markedEnglish: 0, unmarked: 0 };
  const stack = [];

  const tagRe = /<(\/?)([A-Za-z][\w.]*)((?:"[^"]*"|'[^']*'|\{[^}]*\}|[^>"'])*?)(\/?)>/g;
  const textRe = />([^<>{}"']{2,})</g;
  /**
   * The attributes whose value the reader reads.
   *
   * `title`, `aria-label`, `placeholder` and `alt` are the ones the goal
   * names. `label` and `description` are the two the goal's own list of
   * structural strings implies — a field's label and a panel's description
   * are read out loud — and the gate that skipped them let "Checking your
   * session…" and a whole description sentence through.
   */
  const attrRe = /\b(title|aria-label|placeholder|alt|label|description)\s*=\s*"([^"]{2,})"/g;
  /**
   * A bare string inside a JSX expression: `{cond ? "yes" : "no"}`.
   *
   * The text scanner cannot see these — the braces are excluded from the text
   * pattern — and that is how an untranslated subtitle survived the gate.
   * A string literal is counted unless it is an **attribute value** (after an
   * `=`) or a **catalogue key** (inside `t(`).
   */
  const literalRe = /"([^"\n]{2,})"/g;
  /**
   * A **template literal** with prose in it.
   *
   * The sentence is between backticks and has a hole in it for the variable,
   * so neither the JSX text scanner nor the double-quote scanner sees it.
   */
  const templateRe = /`([^`]*)`/g;

  const events = [];
  let m;
  while ((m = tagRe.exec(source)) !== null) {
    const after = source[m.index + m[0].length];
    if (!isRealTag(m[2], after)) continue;
    events.push({ kind: "tag", start: m.index, end: m.index + m[0].length, m });
  }
  while ((m = textRe.exec(source)) !== null) {
    events.push({ kind: "text", start: m.index, end: m.index + m[0].length, m });
  }
  while ((m = attrRe.exec(source)) !== null) {
    events.push({ kind: "attr", start: m.index, end: m.index + m[0].length, m });
  }
  for (const hit of source.matchAll(literalRe)) {
    const before = source.slice(Math.max(0, hit.index - 60), hit.index);
    if (/=\s*$/.test(before)) continue; // an attribute value
    if (/\bt\(\s*$/.test(before)) continue; // a catalogue key
    events.push({
      kind: "literal",
      start: hit.index,
      end: hit.index + hit[0].length,
      m: [hit[0], hit[1]],
    });
  }
  for (const hit of source.matchAll(templateRe)) {
    const prose = staticProse(hit[1]);
    if (!prose) continue;
    events.push({
      kind: "template",
      start: hit.index,
      end: hit.index + hit[0].length,
      m: [hit[0], prose],
    });
  }
  events.sort((a, b) => a.start - b.start);

  /**
   * A block that **declares its language** is accounted for.
   *
   * `lang="en"` marks the English prose this product does not translate.
   * `lang="es"` marks a passage quoted from a Spanish document: WCAG 3.1.2
   * asks for the language of the *part*, so a quoted passage carries the
   * language it was written in. Both are a declaration, not a translation.
   */
  const inDeclaredLanguage = () =>
    stack.some((t) => /\blang\s*=\s*"[A-Za-z]{2}(?:-[A-Za-z0-9]+)*"/.test(t.attrs));
  let lastOpenTagEnd = -1;

  for (const e of events) {
    if (e.kind === "tag") {
      const [, closing, , attrs, selfClosing] = e.m;
      if (closing) {
        for (let i = stack.length - 1; i >= 0; i--) {
          if (stack[i].name === e.m[2]) {
            stack.length = i;
            break;
          }
        }
      } else if (!selfClosing) {
        stack.push({ name: e.m[2], attrs });
        lastOpenTagEnd = e.end;
      }
      continue;
    }

    const raw = e.kind === "attr" ? e.m[2] : e.m[1];
    const value = raw.replace(/\s+/g, " ").trim();
    if (!value) continue;
    if (!looksLikeALabel(value)) continue;
    if (CODE_LIKE.test(value)) continue;
    if (isCssLike(value)) continue;
    if (isCode(value)) continue;
    if (EXCEPTIONS.has(value)) continue;
    if (inDeclaredLanguage()) {
      counts.markedEnglish += 1;
      continue;
    }
    if (e.kind === "text") {
      // JSX text sits directly after the opening tag of its element. Anything
      // else is code that happens to contain a `>` and a `<` — an arrow
      // function, a generic, a comparison.
      if (stack.length === 0) continue;
      if (e.start - lastOpenTagEnd > 3) continue;
    }
    counts.unmarked += 1;
    const line = source.slice(0, e.start).split("\n").length;
    violations.push({
      line,
      value,
      kind: e.kind,
      attr: e.kind === "attr" ? e.m[1] : null,
    });
  }
  return { violations, counts };
}
