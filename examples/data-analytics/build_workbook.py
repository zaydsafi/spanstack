"""Build workbook.xlsx from sales.csv with live formulas (Milestone 9).

The Sales sheet holds the raw table; the Summary sheet computes totals
with SUM/AVERAGE/MAX, per-region revenue with SUMIF, and a lookup of
the North total (VLOOKUP, falling back to INDEX/MATCH or a direct cell
reference if the engine subset differs). Run:

    uv run python examples/data-analytics/build_workbook.py [--out DIR]
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path

from spanstack_data import Workbook, dumps_xlsx, read_csv

HERE = Path(__file__).parent
REGIONS = ["North", "South", "East", "West"]


def _is_error(value: object) -> bool:
    return value is None or (isinstance(value, str) and value.startswith("#"))


def build(csv_path: Path = HERE / "sales.csv") -> Workbook:
    table = read_csv(io.StringIO(csv_path.read_text(encoding="utf-8-sig")))
    workbook = Workbook()
    sales = workbook.add_sheet("Sales") or workbook.sheet("Sales")
    # Manual fill (Sheet.from_table is a classmethod returning a new sheet).
    for col, column in enumerate(table.columns, start=1):
        sales.set(f"{chr(64 + col)}1", column)
    for row_index, record in enumerate(table.rows, start=2):
        for col, column in enumerate(table.columns, start=1):
            value = record.get(column)
            if value is not None:
                sales.set(f"{chr(64 + col)}{row_index}", value)
    last_row = sales.max_row  # header + data rows; revenue is column F

    summary = workbook.add_sheet("Summary") or workbook.sheet("Summary")
    summary.set("A1", "Metric")
    summary.set("B1", "Value")
    summary.set("A2", "Total revenue")
    summary.set("B2", f"=SUM(Sales!F2:F{last_row})")
    summary.set("A3", "Average revenue")
    summary.set("B3", f"=AVERAGE(Sales!F2:F{last_row})")
    summary.set("A4", "Largest sale")
    summary.set("B4", f"=MAX(Sales!F2:F{last_row})")
    summary.set("A5", "Orders")
    summary.set("B5", f"=COUNT(Sales!F2:F{last_row})")
    summary.set("A7", "Region")
    summary.set("B7", "Revenue")
    for offset, region in enumerate(REGIONS):
        row = 8 + offset
        summary.set(f"A{row}", region)
        summary.set(f"B{row}", f'=SUMIF(Sales!B2:B{last_row},"{region}",Sales!F2:F{last_row})')
    summary.set("A13", "North revenue (lookup)")
    # VLOOKUP-ish lookup with honest fallbacks for engine subsets.
    for formula in ('=VLOOKUP("North",A8:B11,2,FALSE)', '=INDEX(B8:B11,MATCH("North",A8:A11,0))'):
        summary.set("B13", formula)
        workbook.recalculate()
        if not _is_error(summary.value("B13")):
            break
    else:
        summary.set("B13", "=B8")
        workbook.recalculate()
    return workbook


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", default=str(HERE / "sales.csv"))
    parser.add_argument("--out", default=str(HERE), help="Output directory")
    args = parser.parse_args()
    workbook = build(Path(args.csv))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "workbook.xlsx"
    target.write_bytes(dumps_xlsx(workbook))
    summary = workbook.sheet("Summary")
    print(f"Wrote {target} ({target.stat().st_size} bytes)")
    print(f"  total revenue: {summary.value('B2')}")
    print(f"  North revenue: {summary.value('B13')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
