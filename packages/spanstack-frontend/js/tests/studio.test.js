// Spanstack Studio web UI pure helpers (static/lib.js).
import assert from "node:assert/strict";
import test from "node:test";

import {
  escapeHtml, flattenTree, fuzzyFilter, fuzzyScore, highlight,
  languageForPath, lineColAt, offsetOfLine, stripAnsi,
} from "../../../spanstack-studio/src/spanstack_studio/static/lib.js";

test("escapeHtml escapes markup", () => {
  assert.equal(escapeHtml('<a href="x">&</a>'), "&lt;a href=&quot;x&quot;&gt;&amp;&lt;/a&gt;");
});

test("highlight marks keywords/strings/numbers/comments and escapes", () => {
  const html = highlight('function main() { return "hi <b>" + 42 } // note', "spanstack");
  assert.match(html, /tok-keyword">function</);
  assert.match(html, /tok-string">&quot;hi &lt;b&gt;&quot;</);
  assert.match(html, /tok-number">42</);
  assert.match(html, /tok-comment">\/\/ note</);
  assert.doesNotMatch(html, /<b>/);
});

test("flattenTree + fuzzy quick open", () => {
  const files = flattenTree([
    { name: "app", path: "app", type: "dir", children: [
      { name: "main.py", path: "app/main.py", type: "file" },
      { name: "util.spans", path: "app/util.spans", type: "file" },
    ] },
    { name: "README.md", path: "README.md", type: "file" },
  ]);
  assert.deepEqual(files, ["app/main.py", "app/util.spans", "README.md"]);
  assert.deepEqual(fuzzyFilter("main", files), ["app/main.py"]);
  assert.equal(fuzzyScore("zzz", "app/main.py"), -1);
  assert.ok(fuzzyScore("amp", "app/main.py") >= 0);
});

test("stripAnsi removes terminal escapes", () => {
  assert.equal(stripAnsi("\x1b[32mok\x1b[0m plain"), "ok plain");
});

test("lineColAt / offsetOfLine roundtrip", () => {
  const text = "one\ntwo\nthree";
  assert.deepEqual(lineColAt(text, 5), { line: 2, column: 2 });
  assert.equal(offsetOfLine(text, 3), 8);
  assert.equal(languageForPath("x/app.spans"), "spanstack");
  assert.equal(languageForPath("x/a.tsx"), "tsx");
});
