# Data Analytics example (Milestone 9)

Deterministic sales data → spreadsheet workbook with live formulas →
analytics, SVG charts and HTML/PDF reports, all through the
`spanstack-data` engine (zero runtime dependencies).

| File | What it does |
| --- | --- |
| `generate_sales.py` | Fixed-seed dataset generator (stdlib only); writes `sales.csv` (96 rows: month × region × product). |
| `sales.csv` | Committed dataset — regenerating it is byte-identical. |
| `build_workbook.py` | Builds `workbook.xlsx`: `Sales` sheet + `Summary` sheet with `SUM`/`AVERAGE`/`MAX`/`COUNT`, per-region `SUMIF`, and a `VLOOKUP` (INDEX/MATCH fallback) lookup. |
| `analyze.py` | `describe` / `group_by` / `pivot` / `query` prints, three SVG charts in `charts/`, and `report.html` + `report.pdf` + `workbook.xlsx`. |
| `report.html`, `report.pdf`, `workbook.xlsx`, `charts/*.svg` | Committed generated outputs (small; regenerate any time). |

## Run

```bash
uv run python examples/data-analytics/generate_sales.py   # sales.csv
uv run python examples/data-analytics/build_workbook.py   # workbook.xlsx
uv run python examples/data-analytics/analyze.py          # charts + reports
# or the CLI over the same file:
uv run spanstack data describe examples/data-analytics/sales.csv
uv run spanstack data pivot examples/data-analytics/sales.csv \
  --index region --columns product --values revenue
uv run spanstack data chart examples/data-analytics/sales.csv \
  --type bar --x region --y revenue --out /tmp/sales.svg
uv run spanstack data report examples/data-analytics/sales.csv \
  --title "Sales" --format pdf --out /tmp/sales.pdf
```

Outputs are written next to the scripts by default; pass `--out DIR`
to `build_workbook.py` / `analyze.py` to write elsewhere. The same
workbook can be opened in Spanstack Studio's Data view
(`uv run spanstack studio`, then import `sales.csv` or `workbook.xlsx`).

Full guide: [docs/data.md](../../docs/data.md).
