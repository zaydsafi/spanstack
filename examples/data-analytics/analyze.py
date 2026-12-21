"""Analytics + charts + report over sales.csv (Milestone 9 example).

Writes into the output directory (default: this folder):
  charts/revenue-by-region.svg, charts/revenue-by-month.svg,
  charts/units-by-product.svg, report.html, report.pdf, workbook.xlsx
(and prints describe/group-by/pivot/query results). Run:

    uv run python examples/data-analytics/analyze.py [--out DIR]
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path
from typing import Any

from build_workbook import build as build_workbook
from spanstack_data import ChartSpec, Report, dumps_xlsx, read_csv, render_chart

HERE = Path(__file__).parent


def _records(table: Any) -> list[dict[str, Any]]:
    if hasattr(table, "to_records"):
        return list(table.to_records())
    columns = [str(getattr(c, "name", c)) for c in table.columns]
    return [
        row if isinstance(row, dict) else dict(zip(columns, row, strict=False))
        for row in table.rows
    ]


def _print(title: str, table: Any) -> None:
    print(f"\n== {title} ==")
    for record in _records(table):
        print("  " + ", ".join(f"{key}={value}" for key, value in record.items()))


def _pick_column(table: Any, wanted: str) -> str:
    """Group-by results may rename aggregates (revenue -> revenue_sum)."""
    records = _records(table)
    keys = list(records[0]) if records else []
    if wanted in keys:
        return wanted
    for key in keys:
        if key.startswith(wanted):
            return key
    return wanted


def _add_table(report: Report, table: Any, title: str) -> None:
    try:
        report.add_table(table, title=title)
    except TypeError:
        report.add_table(table)


def _chart(table: Any, chart_type: str, x: str, y: str, title: str) -> str:
    spec = ChartSpec(type=chart_type, title=title, data=table, x=x, y=y)
    svg = render_chart(spec)
    return svg.decode("utf-8", errors="replace") if isinstance(svg, bytes) else str(svg)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", default=str(HERE / "sales.csv"))
    parser.add_argument("--out", default=str(HERE), help="Output directory")
    args = parser.parse_args()
    out_dir = Path(args.out)
    (out_dir / "charts").mkdir(parents=True, exist_ok=True)

    table = read_csv(io.StringIO(Path(args.csv).read_text(encoding="utf-8-sig")))
    _print("describe", table.describe())
    by_region = table.group_by(["region"], {"revenue": "sum", "units": "sum"})
    _print("revenue by region", by_region)
    by_month = table.group_by(["month"], {"revenue": "sum"})
    _print("revenue by month", by_month)
    by_product = table.group_by(["product"], {"units": "sum"})
    pivot = table.pivot(index="region", columns="product", values="revenue", aggfunc="sum")
    _print("pivot region x product (revenue)", pivot)
    big = table.query("revenue > 5000")
    print(f"\n== query revenue > 5000 ==\n  {len(_records(big))} rows")

    charts = {
        "revenue-by-region.svg": _chart(
            by_region, "bar", "region", _pick_column(by_region, "revenue"), "Revenue by region"
        ),
        "revenue-by-month.svg": _chart(
            by_month, "line", "month", _pick_column(by_month, "revenue"), "Revenue by month"
        ),
        "units-by-product.svg": _chart(
            by_product, "pie", "product", _pick_column(by_product, "units"), "Units by product"
        ),
    }
    for name, svg in charts.items():
        (out_dir / "charts" / name).write_text(svg, encoding="utf-8")
        print(f"Wrote charts/{name} ({len(svg)} bytes)")

    records = _records(table)
    total_revenue = round(sum(float(r["revenue"]) for r in records), 2)
    total_units = sum(int(r["units"]) for r in records)
    report = Report("Sales Analytics Report")
    report.add_text(
        "Deterministic sample sales data (examples/data-analytics/sales.csv): "
        f"{len(records)} region/product/month rows."
    )
    report.add_kpis(
        {"Rows": len(records), "Total revenue": total_revenue, "Total units": total_units}
    )
    _add_table(report, by_region, "Revenue by region")
    report.add_chart(
        ChartSpec(
            type="bar",
            title="Revenue by region",
            data=by_region,
            x="region",
            y=_pick_column(by_region, "revenue"),
        )
    )
    _add_table(report, pivot, "Revenue pivot (region x product)")
    html = report.render_html()
    (out_dir / "report.html").write_text(
        html.decode("utf-8", errors="replace") if isinstance(html, bytes) else str(html),
        encoding="utf-8",
    )
    (out_dir / "report.pdf").write_bytes(bytes(report.render_pdf()))
    workbook = build_workbook(Path(args.csv))
    (out_dir / "workbook.xlsx").write_bytes(dumps_xlsx(workbook))
    for name in ("report.html", "report.pdf", "workbook.xlsx"):
        print(f"Wrote {name} ({(out_dir / name).stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
