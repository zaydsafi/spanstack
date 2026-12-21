// Spanstack Studio web UI — pure helpers (unit-tested with node --test).

export function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

const KEYWORDS = {
  spanstack: new Set(("module import from as class interface trait struct enum extends implements " +
    "function async await return if else while for in break continue try catch finally throw " +
    "let const var new this super true false null match private public static and or not").split(" ")),
  python: new Set(("def class return if elif else while for in import from as with try except " +
    "finally raise lambda yield async await pass break continue and or not is None True False " +
    "global nonlocal assert del").split(" ")),
  javascript: new Set(("const let var function return if else while for of in new class extends " +
    "import from export default async await try catch finally throw switch case break continue " +
    "typeof instanceof this null undefined true false").split(" ")),
};
KEYWORDS.typescript = KEYWORDS.javascript;
KEYWORDS.tsx = KEYWORDS.javascript;

/** Lightweight tokenizer -> HTML with tok-* classes. Input is escaped. */
export function highlight(code, language) {
  const keywords = KEYWORDS[language] || new Set();
  const pattern = new RegExp(
    [
      String.raw`(?<comment>\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/)`,
      String.raw`(?<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|` + "`(?:\\\\.|[^`\\\\])*`" + `)`,
      String.raw`(?<number>\b\d[\d_]*(?:\.\d+)?\b)`,
      String.raw`(?<word>[A-Za-z_$][\w$]*)`,
    ].join("|"),
    "g",
  );
  let out = "";
  let last = 0;
  for (const match of code.matchAll(pattern)) {
    out += escapeHtml(code.slice(last, match.index));
    const g = match.groups;
    let cls = null;
    if (g.comment) cls = "tok-comment";
    else if (g.string) cls = "tok-string";
    else if (g.number) cls = "tok-number";
    else if (g.word && keywords.has(g.word)) cls = "tok-keyword";
    else if (g.word && /^[A-Z]/.test(g.word)) cls = "tok-type";
    out += cls ? `<span class="${cls}">${escapeHtml(match[0])}</span>` : escapeHtml(match[0]);
    last = match.index + match[0].length;
  }
  out += escapeHtml(code.slice(last));
  return out + "\n";
}

/** Flatten a file-tree response into file paths (for quick open). */
export function flattenTree(entries, out = []) {
  for (const entry of entries || []) {
    if (entry.type === "dir") flattenTree(entry.children || [], out);
    else out.push(entry.path);
  }
  return out;
}

/** Subsequence fuzzy match; returns score (lower better) or -1. */
export function fuzzyScore(query, target) {
  const q = query.toLowerCase();
  const t = target.toLowerCase();
  let qi = 0;
  let score = 0;
  let lastIndex = -1;
  for (let i = 0; i < t.length && qi < q.length; i++) {
    if (t[i] === q[qi]) {
      score += lastIndex >= 0 ? i - lastIndex - 1 : i;
      lastIndex = i;
      qi++;
    }
  }
  return qi === q.length ? score : -1;
}

export function fuzzyFilter(query, items, limit = 30) {
  if (!query) return items.slice(0, limit);
  return items
    .map((item) => [fuzzyScore(query, item), item])
    .filter(([score]) => score >= 0)
    .sort((a, b) => a[0] - b[0] || a[1].length - b[1].length)
    .slice(0, limit)
    .map(([, item]) => item);
}

/** Strip ANSI escape sequences (terminal output rendering). */
export function stripAnsi(text) {
  // eslint-disable-next-line no-control-regex
  return String(text).replace(/\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][0-9A-B]/g, "");
}

/** 1-based line/column for a textarea selection offset. */
export function lineColAt(text, offset) {
  const before = text.slice(0, offset);
  const line = before.split("\n").length;
  const column = offset - before.lastIndexOf("\n");
  return { line, column };
}

/** Offset of the start of a 1-based line. */
export function offsetOfLine(text, line) {
  let index = 0;
  for (let current = 1; current < line; current++) {
    const next = text.indexOf("\n", index);
    if (next === -1) return text.length;
    index = next + 1;
  }
  return index;
}

export function languageForPath(path) {
  const ext = path.split(".").pop().toLowerCase();
  return {
    spans: "spanstack", py: "python", js: "javascript", mjs: "javascript",
    ts: "typescript", tsx: "tsx", jsx: "javascript", vue: "vue",
    json: "json", toml: "toml", md: "markdown", css: "css",
    html: "html", sql: "sql", rs: "rust",
  }[ext] || "text";
}
