# Documentation site

`spanstack_cli.docsgen` builds a branded static site from the markdown
in `docs/` — stdlib only, no build dependencies.

```python
from spanstack_cli.docsgen import build_docs, check_links, check_code_examples

result = build_docs("docs", "site", packages_dir="packages")
broken = check_links("site")  # internal links + anchors
problems = check_code_examples("docs")  # python fences, compile-only
```

(The CLI parent wires this as `spanstack docs build`.)

## What the build produces

- One HTML page per `docs/**/*.md` (relative `.md` links rewritten to
  `.html`), sidebar navigation from the docs tree, brand palette
  `#6366F1` / `#8B5CF6` / `#06B6D4` / `#101426`, dark/light toggle
  (persisted in `localStorage`), and a version selector placeholder
  (current version only — multi-version hosting is not set up).
- `search-index.json` (title/url/plain text per page) plus a small
  client-side search script; no server needed.
- Optional API reference pages under `api/<package>.html`, generated
  from docstrings and signatures via `ast` parsing of
  `packages/*/src/**/*.py`. Package code is **never imported or
  executed** during generation.
- Basic syntax highlighting for fenced code (keyword/string/comment/
  number spans); this is a small tokenizer, not Pygments.

## Markdown subset (honest limits)

Supported: headings (with anchor ids), paragraphs, unordered/ordered
lists, tables, fenced code, blockquotes, horizontal rules, inline
code, bold/italic, links and images. Not CommonMark: no nested
lists, reference links, footnotes, or raw-HTML passthrough guarantees.
Keep docs inside the subset, or extend `markdown_to_html` with tests.

## Checks

- `check_links(out_dir)` — every internal `href`/`src` target must
  exist and every `#anchor` must resolve to an `id` in the target.
- `extract_code_examples(docs_dir)` / `check_code_examples(docs_dir)`
  — fenced blocks are extracted; `python` blocks are syntax-checked
  with `compile()` only (never executed), so examples that need a
  running app still pass, but typos are caught.
