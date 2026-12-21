# @spanstack/data

> **Unpublished.** The `@spanstack` npm scope has **not** been verified or
> claimed, and these packages are not on npm. Use them via `file:`
> references to this repository (see `../README.md`) until publishing is
> sorted out. Version `0.16.0-alpha`.

Zero-dependency ESM client for the Spanstack Studio Data API (Milestone 9):
workbook import (csv/tsv/json/xlsx/ods), spreadsheet cell edits with
formula recalculation, analytics (describe/group-by/pivot/query DSL),
SVG charts (plus Chart.js/ECharts config adapters) and HTML/PDF/XLSX
reports. The `token` is the Studio launch token, sent as
`X-Studio-Token` by default.

```js
import { createDataClient } from '@spanstack/data';

const data = createDataClient({ baseUrl: 'http://127.0.0.1:8765', token });

const { workbook } = await data.importWorkbook({
  filename: 'sales.csv',
  content: 'region,revenue\nNorth,120\nSouth,90\n',
});
await data.editCell(workbook.id, { sheet: 'sales', ref: 'B4', value: '=SUM(B2:B3)' });

const { table } = await data.analytics(workbook.id, { operation: 'describe' });
const { svg } = await data.chart(workbook.id, {
  type: 'bar', x: 'region', y: 'revenue', title: 'Revenue by region',
});
const { html } = await data.report(workbook.id, { title: 'Sales report' });
const pdf = await data.reportDownload(workbook.id, { title: 'Sales report', format: 'pdf' });
// pdf: { content: Uint8Array, contentType, filename, status }
const xlsx = await data.exportWorkbook(workbook.id, { format: 'xlsx' });
```

## Wire contract

Plain JSON (`{ workbook }`, `{ table }`, `{ svg }`, `{ html }`,
`{ error }`); the Spanstack envelope `{ success, data }` is also
unwrapped. Typed errors: `SpanstackDataError`, `DataAuthError` (401/403),
`DataNotFoundError` (404), `DataUnavailableError` (501 — the backend
has no `spanstack-data` package), `DataNetworkError`, `DataTimeoutError`.

| Method | Endpoint |
| --- | --- |
| `info()` / `listWorkbooks()` / `createWorkbook(name)` | `GET/POST /api/data/info`, `/api/data/workbooks` |
| `importWorkbook({filename, content})` | `POST /api/data/import` (JSON base64) |
| `getWorkbook(id)` / `deleteWorkbook(id)` | `GET/DELETE /api/data/workbooks/<id>` |
| `editCell(id, {sheet, ref, value})` | `POST .../cell` |
| `addSheet` / `deleteSheet` / `structure` | `POST .../sheets`, `DELETE .../sheets/<name>`, `POST .../structure` |
| `table(id, {sort, filter, limit})` | `POST .../table` |
| `analytics(id, {operation, params})` | `POST .../analytics` |
| `chart(id, spec)` | `POST .../chart` → `{format, svg}` or `{format, config}` |
| `report(id, spec)` / `reportDownload(id, spec)` | `POST .../report`, `POST .../report/download` |
| `exportWorkbook(id, {format, sheet})` | `GET .../export?format=xlsx\|csv\|json\|ods` |

`fetch`, `timeout` (ms, default 30000, 0 disables), `tokenHeader` and
endpoint paths are injectable. See `docs/data.md` in the repository
root for the full Data Ecosystem guide.
