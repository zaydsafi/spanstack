# Spanstack Data Ecosystem (Milestone 9)

Spreadsheets, analytics, charts and reports in one dependency-free
package — `spanstack-data` — wired into Studio (Data view + `/api/data/*`),
the CLI (`spanstack data ...`), the Spanstack language (`spanstack.data`) and
JavaScript (`@spanstack/data`). Brand palette throughout: Midnight Navy
`#101426`, Spanstack Indigo `#6366F1`, Electric Violet `#8B5CF6`, Neon
Cyan `#06B6D4`; Space Grotesk / Inter / JetBrains Mono.

> **Honest status.** Everything below is IMPLEMENTED and TESTED in this
> repository unless marked SUBSET or PLANNED. XLSX/ODS support is a
> real but partial subset (see the format matrix) — not full Excel /
> LibreOffice fidelity. Workbooks and tables are **in-memory**: there
> is no streaming or out-of-core engine, so very large files are
> bounded by RAM (Studio imports are capped at 10 MiB). The admin
> generator (brief Part 15) is **PLANNED**, not part of Milestone 9.
> The Spanstack name/domains/namespaces have not been trademark-checked
> or legally cleared (brief §0.8).

## Quickstart

```python
from spanstack_data import Workbook, ChartSpec, Report, read_csv, render_chart
import io

table = read_csv(io.StringIO("region,revenue\nNorth,100\nSouth,200\n"))
print(table.group_by(["region"], {"revenue": "sum"}).to_records())
# [{'region': 'North', 'revenue_sum': 100}, {'region': 'South', 'revenue_sum': 200}]

workbook = Workbook()
sheet = workbook.add_sheet("Sales")
sheet.set("A1", "region")
sheet.set("B1", "revenue")
sheet.set("A2", "North")
sheet.set("B2", 100)
sheet.set("A3", "South")
sheet.set("B3", 200)
sheet.set("B4", "=SUM(B2:B3)")
workbook.recalculate()
assert sheet.value("B4") == 300

svg = render_chart(ChartSpec(type="bar", title="Revenue", data=table, x="region", y="revenue"))
report = Report("Sales").add_kpis({"Rows": 2}).add_table(table)
html = report.render_html()  # branded HTML
pdf = report.render_pdf()  # bytes, real multi-page PDF writer
```

```bash
uv run spanstack data describe examples/data-analytics/sales.csv
uv run spanstack studio             # then open the Data view and import a file
```

## Spreadsheet engine

`Workbook` → ordered `Sheet`s (unique names, ≤31 chars) → sparse
`Cell`s addressed A1-style (`B3`, `$B$3`, ranges `B2:B9`, cross-sheet
`Sales!B2`, named ranges via `define_name`). Cells hold literals
(numbers, text, booleans, dates) or formulas (`=...`); `recalculate()`
recomputes in dependency order. Circular references compute to
`#CIRC!`; other failures use Excel error codes (`#DIV/0!`, `#VALUE!`,
`#REF!`, `#NAME?`, `#N/A`, …) instead of raising.

Sheet features: merges, freeze panes, column widths/row heights,
insert/delete rows & columns (formulas and ranges shift),
`to_table()` / `Sheet.from_table(table, name=...)` conversion,
`to_dict()` / `Workbook.from_dict()` JSON round-trip (this is the
Studio storage format).

### Formula functions

Arithmetic/comparison/concatenation operators, ranges and named
ranges, plus functions:

| Group | Functions |
| --- | --- |
| Math | `SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT`, `COUNTA`, `ABS`, `ROUND`, `INT`, `MOD`, `POWER`, `SQRT`, `EXP`, `LOG`, `PI` |
| Conditional aggregates | `SUMIF`, `COUNTIF`, `AVERAGEIF` |
| Logic | `IF`, `IFERROR`, `AND`, `OR`, `NOT`, `TRUE`, `FALSE`, `ISERROR` |
| Lookup | `VLOOKUP`, `HLOOKUP`, `INDEX`, `MATCH` |
| Text | `CONCAT`, `CONCATENATE`, `LEFT`, `RIGHT`, `MID`, `LEN`, `UPPER`, `LOWER`, `TRIM`, `FIND`, `SUBSTITUTE`, `TEXT`, `VALUE` |
| Date/time | `DATE`, `YEAR`, `MONTH`, `DAY`, `TODAY`, `NOW` |

Anything outside this list (array formulas, external links, macros,
pivot tables inside XLSX, …) is **PLANNED/subset** — unknown functions
compute to `#NAME?` rather than crashing the workbook.

### Validation & conditional formatting

`DataValidationRule` (list / whole / decimal / date / text_length /
custom; Excel operator names or symbols) checked by `sheet.validate()`
→ `[{sheet, cell, value, rule_type, message}]`.
`ConditionalFormatRule` types: `cell_is`, `text_contains`, `formula`,
`color_scale`, `data_bar` (icon sets are recognized in matching);
`sheet.conditional_formats_for(ref)` returns the painting style dicts.
Cell styles (`CellStyle`: number format, bold/italic, color, fill,
alignment, font size/name) round-trip through dict/XLSX/ODS/HTML.

## Formats

| Format | Read | Write | Status |
| --- | --- | --- | --- |
| CSV / TSV | `read_csv` / `read_tsv` (type inference, header row) | `write_csv` / `write_tsv`, `Table.to_csv()` | TESTED |
| JSON | `read_json` (records, `{columns, rows}`) | `write_json`, `Table.to_json()`; workbook dict JSON | TESTED |
| XLSX | `loads_xlsx` / `load_workbook` | `dumps_xlsx` / `save_workbook` | SUBSET (below) |
| ODS | `loads_ods` / `load_workbook` | `dumps_ods` / `save_workbook` | SUBSET (below) |
| HTML / Markdown tables | — | `table_to_html`, `table_to_markdown`, `Table.to_html()/to_markdown()` | TESTED |
| PDF reports | — | `Report.render_pdf()` | SUBSET (below) |

**XLSX/ODS subset, honestly:** sheets, literal + formula cells,
cached values, basic styles (bold/italic/color/fill/number format),
merges and freeze panes are written and read back; our own exports
round-trip. Not supported: charts/images/drawings inside the file,
macros/VBA, external links, pivot tables, conditional-formatting and
data-validation fidelity in foreign files, threaded comments, and
pixel-perfect rendering in Excel/LibreOffice. Files produced by
Excel/LibreOffice with features outside the subset load with those
features dropped, not with an error, where that is safe.

## Analytics (`Table`)

`Table(columns, rows)` — rows are dicts; `from_records`/`to_records`,
`from_csv`/`from_json`, `from_sqlite`, `from_orm` (duck-typed model
query). Operations return new tables:

- Shape: `select`, `rename`, `filter` (callable or expression string),
  `sort`, `limit`/`offset`/`head`/`tail`, `distinct`, `join`,
  `melt`, `pivot(index, columns, values, aggfunc)`, `rolling`.
- Grouping: `group_by(keys, aggs)` where `aggs` maps column → func
  name / list of names / callable, or `{"total": ("amount", "sum")}`
  for an explicit output name. Output columns are `<column>_<func>`.
  Aggregations include sum/avg/min/max/count and friends
  (`AGGREGATIONS`).
- Statistics: `describe()` (count/mean/std/min/quartiles/max per
  numeric column), `correlation()`, `histogram(column, bins)`,
  `outliers(column, method="iqr")`.
- Cleaning: `fillna`, `dropna`, `clean`.
- Export: `to_csv`, `to_json`, `to_html`, `to_markdown`,
  `to_workbook(name)`.

### Query DSL

`table.query(dsl)` — a safe mini-language (hand-written parser, **no
`eval`**), stages separated by `|`:

```
where revenue > 100 and region == 'North'
| group by region agg sum(revenue) as total, count(*) as n
| sort total desc | limit 10
```

Stages: `where`/`filter`, `select`, `group by ... agg ...`,
`sort`/`order by`, `limit`, `offset`, `head`, `distinct`; a bare
expression stage filters. Expressions: comparisons (`==`, `!=`, `<`,
`<=`, `>`, `>=`), `and`/`or`/`not`, `in (...)`, `contains`,
`is null` / `is not null`, string/number/boolean/null literals and
column names. Unknown columns and malformed stages raise `ValueError`
with the offending stage — they never execute code.

## Charts

`render_chart(ChartSpec(...)) -> str` — dependency-free SVG, brand
palette, dark (`theme="dark"`, Midnight Navy) or light theme,
`<title>` tooltips on marks, XML-escaped labels, valid XML output.
`ChartSpec(type, title, data, x, y, series, theme, width, height,
options)`; `data` may be a `Table`, record dicts, a column dict, a
number list or a matrix; `options` supports `y_scale="log"`,
`x_label`, `y_label`, `legend`, `grid`.

Types: `line`, `area`, `bar`, `hbar`, `grouped_bar`, `stacked_bar`,
`pie`, `donut`, `scatter`, `bubble`, `histogram`, `heatmap`,
`radar`, `candlestick`, `treemap`.

Adapters: `chartjs_config(spec)` and `echarts_config(spec)` export
Chart.js / ECharts configuration dicts from the same spec (config
generation is TESTED; rendering happens in the browser library, which
is not bundled). **Plotly and Matplotlib adapters are PLANNED** — no
code for them exists yet; SVG + Chart.js/ECharts config are the
supported outputs today.

## Reports

`Report(title, subtitle=None)` with `add_text`, `add_table(table,
title=)`, `add_chart(spec, title=)`, `add_kpis(dict|list)`,
`add_page_break`, then:

- `render_html()` — branded standalone HTML (inline CSS/SVG).
- `render_pdf()` — bytes from a real multi-page PDF writer (text,
  KPI blocks, tables, chart rendering). SUBSET: built-in fonts only,
  no embedded images beyond charts, no clickable links/annotations,
  long cell text is truncated to fit.
- `save_xlsx(path=None)` — report tables as workbook sheets (bytes
  when no path).
- `csv_bundle()` — zip bytes with one CSV per table section.

Scheduled reports exist in the core (`ReportSchedule`, 5-field cron
expressions via `parse_cron`, file delivery + mailer hook,
`console_mailer`); wiring a schedule into a running app (daemon,
real mail transport) is the host application's job.

## Studio Data view

`spanstack studio` → **Data** in the activity bar (lazy-loaded vanilla
ESM, brand dark/light): workbook picker + import (csv/tsv/json/xlsx/
ods) + create/delete, editable spreadsheet grid with formula bar
(double-click a cell or use the bar; Enter commits and recalculates),
sheet tabs with add/delete, insert/delete row/column at the selected
cell, sort/filter controls, conditional-format colors, validation
messages, an analytics panel (describe/group-by/pivot/query DSL), a
chart builder (type/x/y/theme → SVG preview) and a report builder
(title, table/chart/KPI toggles → preview iframe + PDF/XLSX/CSV/HTML
downloads), plus workbook export (xlsx/csv/json/ods). Pure helpers
live in `static/data-model.js` and are node-tested; the grid pads a
few blank rows/columns and caps rendering (500×100 from the API) so a
huge sheet cannot freeze the tab. Drag-fill, multi-cell selection,
clipboard paste of ranges and in-grid styling editors are PLANNED.

### `/api/data/*` (token-auth, workspace-confined)

All routes require the Studio token (`X-Studio-Token` header or
`?token=`), answer plain JSON, and store workbooks as
`.spanstack/data/<id>.json` inside the workspace. Without the
`spanstack-data` package installed they answer `501 {"error": ...}` and
Studio still starts.

| Route | Body → result |
| --- | --- |
| `GET /api/data/info` | availability, import/export formats, size cap |
| `GET /api/data/workbooks` | `{workbooks: [meta]}` |
| `POST /api/data/workbooks` | `{name}` → 201 `{workbook}` |
| `POST /api/data/import` | multipart file **or** JSON `{filename, contentBase64}` (also `content_base64`) → 201 `{workbook}` |
| `GET /api/data/workbooks/<id>` | `{workbook}` with sheets/cells/values/formulas/styles/validation/conditional formats |
| `DELETE /api/data/workbooks/<id>` | `{ok, id}` |
| `POST .../cell` | `{sheet, ref, value}` → recalculated `{workbook}` |
| `POST .../sheets` / `DELETE .../sheets/<name>` | add/delete sheet |
| `POST .../structure` | `{sheet, kind: row\|column, action: insert\|delete, index, count}` |
| `POST .../table` | `{sheet, sort, filter, limit}` → `{table}` |
| `POST .../analytics` | `{sheet, operation: describe\|groupby\|pivot\|query, params}` → `{table}` |
| `POST .../chart` | `{sheet, spec: {type, x, y, title, theme, format: svg\|chartjs\|echarts}}` → `{svg}` or `{config}` |
| `POST .../report` | `{sheet, title, sections\|includeTable/includeChart/includeKpis, chart}` → `{html}` |
| `POST .../report/download` | same + `{format: html\|pdf\|xlsx\|csv}` → attachment |
| `GET .../export?format=xlsx\|csv\|json\|ods&sheet=` | attachment |

## CLI

```bash
spanstack data import sales.csv [--out workbook.json]
spanstack data export sales.csv --format xlsx|csv|json|ods|html|md [--sheet S] [--out F]
spanstack data describe sales.csv
spanstack data query sales.csv "where revenue > 100 | sort revenue desc | limit 5"
spanstack data pivot sales.csv --index region --columns product --values revenue [--agg sum]
spanstack data chart sales.csv --type bar --x region --y revenue [--title T] [--out chart.svg]
spanstack data report sales.csv --title Sales --format html|pdf|xlsx [--chart-type bar --x region --y revenue]
spanstack data sheet sales.csv [--sheet S] [--formulas] [--limit N]
spanstack doctor    # now checks 19 packages, including spanstack_data
```

Inputs may be csv/tsv/json/xlsx/ods or a saved workbook JSON
(including Studio's `.spanstack/data/*.json` wrapper). Errors print
`error: ...` to stderr and exit 1; a missing `spanstack-data` package is
a clear error, not a traceback.

## Spanstack language: `spanstack.data`

Lazy bridge (zero hard dependencies, like `spanstack.ai`):
`load_csv(source)` / `load_json(source)` (path or text),
`load_workbook(path)`, `table(records)`, `describe(t)`, `query(t,
dsl)`, `group_by(t, keys, aggs)`, `pivot(t, index, columns, values,
agg)` — analytics return plain record lists — plus `chart(t, type, x,
y, title)` → SVG text, `report(title, t)` → HTML text and
`workbook(name)`. See `examples/language/data.spans`.

## JavaScript: `@spanstack/data`

Zero-dependency ESM + `.d.ts`, unpublished like the other `@spanstack/*`
SDKs (use `file:` references; npm scope unverified):
`createDataClient({baseUrl, token, fetch, timeout})` with
`importWorkbook`, `getWorkbook`, `editCell`, `addSheet`/`deleteSheet`,
`structure`, `table`, `analytics`, `chart`, `report`,
`reportDownload`, `exportWorkbook` and typed errors
(`DataAuthError`, `DataNotFoundError`, `DataUnavailableError`, …).
The token is sent as `X-Studio-Token` (override `tokenHeader`).

## Security

- **XXE / XML bombs:** XLSX/ODS XML is parsed with external entities
  disabled; DTD/entity declarations are rejected rather than expanded.
- **Zip bombs:** archive entry count and uncompressed sizes are
  checked before extraction; oversized archives are refused.
- **Formula injection:** CSV export neutralizes cells starting with
  `=`, `+`, `-`, `@`, tab or CR (prefixed with `'`) so exported files
  cannot smuggle formulas into Excel/Sheets. The query DSL and formula
  engine are hand-written parsers — no `eval`, no attribute access, no
  I/O from formulas.
- **Path confinement:** Studio workbook ids are slug-validated and
  resolved inside `.spanstack/data/`; import filenames are reduced to a
  sanitized basename (traversal segments never reach the filesystem);
  imports are size-capped (10 MiB) and extension-allowlisted.
- **Auth:** `/api/data/*` sits behind the same per-launch Studio token
  as the rest of Studio (127.0.0.1 by default). It is a local
  development tool, not a multi-user service.
- **Escaping:** chart/report/Studio rendering XML/HTML-escapes labels
  and cell text; Studio cell styles are whitelist-sanitized before
  they reach CSS.

## Limits & PLANNED

- In-memory only; no streaming, no columnar engine, no parallelism.
  Studio grid payloads cap at 500 rows × 100 columns per sheet
  (`truncated: true` when capped) — analytics/export still see all data.
- XLSX/ODS/PDF are subsets (above). No real-time collaboration, no
  version history for workbooks (Studio visual projects have history;
  data workbooks do not yet).
- PLANNED: admin generator (Part 15), Plotly/Matplotlib adapters,
  database visual manager integration, scheduled-report daemon/mail
  transport, drag-fill/multi-select/clipboard ranges in the grid.
- Example: `examples/data-analytics` (deterministic `sales.csv`,
  formula workbook, analytics/charts/reports with committed outputs).
