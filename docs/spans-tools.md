# Spans tools (`spanstack-spans-tools`)

Status: **TESTED (formatter idempotent on shipped examples; name-based lint)** (0.18.0-alpha). Package README is the source; mirrored here.

Formatter, linter and Markdown doc generator for `.spans` source, built
on the `spanstack-language` lexer/parser.

```python
from spanstack_spans_tools import format_source, lint_source, generate_docs

format_source("function main(){print( 1+2 )}\n")
# 'function main() {\n    print(1 + 2)\n}\n'

for issue in lint_source(source, filename="app.spans"):
    print(issue)  # app.spans:3:5: warning ST006: unused variable 'x'

markdown = generate_docs(source, filename="app.spans")
```

## Formatter

`format_source(source, indent=4)` (alias `format_spans`), plus
`is_formatted(source)`. Token-based on the real lexer: token text is
recovered verbatim from source spans, so comments, string literals
(including interpolation) and number spellings (`0xFF`, `1_000`) are
preserved exactly — only whitespace between tokens is rewritten.
Block braces are expanded and re-indented, dict literals stay inline
when written inline, `} else {` / `} catch` stay joined, blank lines
collapse to one, trailing whitespace is stripped and the file ends
with a newline. Formatting is idempotent
(`format(format(x)) == format(x)`, tested on samples and on every
`examples/language/*.spans`, which are already in formatted style),
and formatted output still parses.

Limits, honestly: this is not an AST pretty-printer. Author line
breaks are mostly preserved, semicolons are kept as written (never
added/removed), and two statements on one line without a semicolon
stay on one line. Lexically invalid source raises `FormatError`
(with the lexer diagnostics) rather than guessing. Brace
classification (block vs dict literal) is contextual heuristics, and
the lexer's documented `//` ambiguity is inherited (a one-word `//`
comment right after a value lexes as floor division — use `#` there).
Brace classification detail:
e.g. a dict returned from a match arm (`_ => {"a": 1}`) is detected
by its `key:` shape and kept inline.

## Linter

`lint_source(source, filename=..., max_line_length=100, disabled={...})`
(alias `lint_spans`) returns `LintIssue`s sorted by position:

- `ST000` syntax error (error, from the parser; AST rules skipped)
- `ST001` trailing whitespace, `ST002` long lines, `ST008` tab
  indentation, `ST009` missing final newline / >2 blank lines
- `ST003` TODO/FIXME/XXX/HACK comments (not string contents)
- `ST004` naming: functions/variables/fields/params `snake_case`,
  classes/interfaces/enums/variants `PascalCase`, `const`
  `UPPER_SNAKE_CASE`
- `ST005` unused import, `ST006` unused variable / loop variable
  (`_`-prefixed exempt)
- `ST007` missing type hints (untyped params / no return type;
  `init`/`main` need no return type)

Limits: unused checks are name-based over the whole file, not
scope-resolved — a same-named use elsewhere can mask an unused
variable, and reflection/string-only references look unused.
Parameters are not checked for unused.

## Doc generator

`generate_docs(source, filename=..., title=..., include_private=False)`
(alias `generate_markdown`), `extract_symbols(source)` for the
structured form, and `generate_project_docs({filename: source})` for
several files. Signatures (functions, methods, fields, classes,
structs, traits, interfaces, enums, constants, imports) come from
the parsed AST; doc text is the contiguous `//`/`#` comment block
directly above a declaration, and the comment above the `module`
line becomes the page intro. Private members are omitted by
default. Unparseable source raises `SpanstackSyntaxError`.
