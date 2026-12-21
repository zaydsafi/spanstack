"""Chart SVG/config tests and report HTML/PDF/XLSX/cron tests."""

import io
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from spanstack_data import (
    ChartSpec,
    ConsoleMailer,
    Report,
    ReportSchedule,
    Table,
    chartjs_config,
    echarts_config,
    loads_xlsx,
    next_run,
    parse_cron,
    render_chart,
    run_due,
)

RECORDS = [
    {"month": "Jan", "sales": 100, "costs": 60},
    {"month": "Feb", "sales": 150, "costs": 80},
    {"month": "Mar", "sales": 120, "costs": 70},
]


def spec_for(chart_type: str) -> ChartSpec:
    if chart_type in ("scatter", "bubble"):
        return ChartSpec(
            type=chart_type,
            title=chart_type,
            data=[{"x": 1, "y": 2, "size": 5}, {"x": 3, "y": 6, "size": 9}],
            x="x",
            y="y",
        )
    if chart_type == "histogram":
        return ChartSpec(type=chart_type, title="hist", data=[1, 2, 2, 3, 5, 8, 8, 9])
    if chart_type == "heatmap":
        return ChartSpec(type=chart_type, title="heat", data=[[1, 2], [3, 4]])
    if chart_type == "candlestick":
        return ChartSpec(
            type=chart_type,
            title="candles",
            data=[
                {"date": "Mon", "open": 10, "high": 14, "low": 9, "close": 13},
                {"date": "Tue", "open": 13, "high": 15, "low": 11, "close": 12},
            ],
            x="date",
        )
    if chart_type in ("pie", "donut", "treemap"):
        return ChartSpec(
            type=chart_type,
            title=chart_type,
            data={"labels": ["A", "B", "C"], "values": [50, 30, 20]},
        )
    if chart_type == "radar":
        return ChartSpec(
            type=chart_type,
            title="radar",
            data={"labels": ["Speed", "Power", "Range"], "values": [80, 60, 90]},
        )
    return ChartSpec(
        type=chart_type, title=f"{chart_type} chart", data=RECORDS, x="month", y="sales"
    )


@pytest.mark.parametrize(
    "chart_type",
    [
        "line",
        "area",
        "bar",
        "hbar",
        "grouped_bar",
        "stacked_bar",
        "pie",
        "donut",
        "scatter",
        "bubble",
        "histogram",
        "heatmap",
        "radar",
        "candlestick",
        "treemap",
    ],
)
def test_each_chart_type_renders_valid_svg(chart_type: str) -> None:
    svg = render_chart(spec_for(chart_type))
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "#101426" in svg  # dark brand background
    assert "<title>" in svg  # tooltips / accessible title


def test_chart_themes_escaping_and_log_scale() -> None:
    svg = render_chart(
        "bar",
        {"labels": ["<script>", "b"], "values": [10, 1000]},
        title="A & B",
        theme="light",
        options={"y_scale": "log"},
    )
    ET.fromstring(svg)
    assert "&lt;script&gt;" in svg
    assert "#FFFFFF" in svg
    with pytest.raises(ValueError):
        render_chart("nope", [1, 2])


def test_chart_series_and_table_data() -> None:
    table = Table.from_records(RECORDS)
    svg = render_chart(
        ChartSpec(
            type="grouped_bar", title="Grouped", data=table, x="month", series=["sales", "costs"]
        )
    )
    assert "sales" in svg and "costs" in svg
    svg = render_chart(
        ChartSpec(
            type="line",
            data=None,
            series=[{"name": "S1", "data": [1, 3, 2], "labels": ["a", "b", "c"]}],
        )
    )
    ET.fromstring(svg)


def test_chartjs_and_echarts_configs() -> None:
    bar = ChartSpec(type="bar", title="Sales", data=RECORDS, x="month", y="sales")
    config = chartjs_config(bar)
    assert config["type"] == "bar"
    assert config["data"]["labels"] == ["Jan", "Feb", "Mar"]
    assert config["data"]["datasets"][0]["data"] == [100, 150, 120]
    donut = chartjs_config(spec_for("donut"))
    assert donut["type"] == "doughnut"
    hbar = chartjs_config(ChartSpec(type="hbar", data=RECORDS, x="month", y="sales"))
    assert hbar["options"]["indexAxis"] == "y"

    echarts = echarts_config(bar)
    assert echarts["series"][0]["type"] == "bar"
    assert echarts["xAxis"]["data"] == ["Jan", "Feb", "Mar"]
    pie = echarts_config(spec_for("pie"))
    assert pie["series"][0]["type"] == "pie"
    assert pie["series"][0]["data"][0] == {"name": "A", "value": 50}
    stacked = echarts_config(
        ChartSpec(type="stacked_bar", data=RECORDS, x="month", series=["sales", "costs"])
    )
    assert stacked["series"][0]["stack"] == "total"


def sample_report() -> Report:
    table = Table.from_records(RECORDS)
    return (
        Report("Quarterly <Sales>", "Q1 review")
        .add_kpis({"Revenue": 370, "Orders": 42})
        .add_text("Sales grew in February.", heading="Summary")
        .add_table(table, title="Monthly")
        .add_chart(ChartSpec(type="bar", title="Sales by month", data=table, x="month", y="sales"))
        .add_page_break()
        .add_text("Appendix notes.")
    )


def test_report_html() -> None:
    html = sample_report().render_html()
    assert "Quarterly &lt;Sales&gt;" in html
    assert "#101426" in html
    assert "<svg" in html
    assert "@media print" in html
    assert "page-break" in html
    assert "Revenue" in html


def _pdf_text(pdf: bytes) -> str:
    chunks = []
    for match in __import__("re").finditer(
        rb"stream\n(.*?)\nendstream", pdf, __import__("re").DOTALL
    ):
        try:
            chunks.append(zlib.decompress(match.group(1)).decode("latin-1"))
        except zlib.error:
            chunks.append(match.group(1).decode("latin-1", "replace"))
    return "\n".join(chunks)


def test_report_pdf_structure_and_text() -> None:
    pdf = sample_report().render_pdf()
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert b"/Type /Catalog" in pdf
    assert b"/Type /Pages" in pdf
    assert pdf.count(b"/Type /Page ") >= 2  # page break -> at least 2 pages
    assert b"/BaseFont /Helvetica" in pdf
    assert b"xref" in pdf and b"trailer" in pdf
    text = _pdf_text(pdf)
    assert "Quarterly" in text
    assert "Revenue" in text or "REVENUE" in text
    assert "Monthly" in text
    assert "Jan" in text


def test_report_pdf_pagination_long_table() -> None:
    table = Table.from_records([{"n": i, "v": i * 2} for i in range(120)])
    pdf = Report("Long").add_table(table, title="Rows").render_pdf()
    assert pdf.count(b"/Type /Page ") >= 3


def test_report_xlsx_and_csv_bundle(tmp_path: Path) -> None:
    report = sample_report()
    data = report.save_xlsx()
    workbook = loads_xlsx(data)
    assert "Monthly" in workbook.sheet_names
    assert "KPIs" in workbook.sheet_names
    path = tmp_path / "report.xlsx"
    assert report.save_xlsx(path) == data or path.exists()
    bundle = report.csv_bundle()
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        names = archive.namelist()
        assert "Monthly.csv" in names
        assert "kpis.csv" in names
        assert b"month,sales,costs" in archive.read("Monthly.csv")


def test_cron_parsing_and_next_run() -> None:
    expression = parse_cron("*/15 9-17 * * 1-5")
    assert expression.minutes == frozenset({0, 15, 30, 45})
    assert expression.hours == frozenset(range(9, 18))
    # 2026-12-21 is a Monday.
    monday = datetime(2026, 12, 21, 9, 7)
    assert expression.next_run(monday) == datetime(2026, 12, 21, 9, 15)
    assert next_run("0 0 1 * *", datetime(2026, 12, 21, 10, 0)) == datetime(2027, 1, 1)
    assert next_run("30 8 * * 0", datetime(2026, 12, 21)) == datetime(2026, 12, 27, 8, 30)
    assert next_run("0,30 12 * * *", datetime(2026, 12, 21, 12, 0)) == datetime(
        2026, 12, 21, 12, 30
    )
    with pytest.raises(ValueError):
        parse_cron("not a cron")
    with pytest.raises(ValueError):
        parse_cron("61 * * * *")


def test_report_schedule_run_due(tmp_path: Path) -> None:
    delivered: list[str] = []

    def mailer(schedule: ReportSchedule, path: Path, content: bytes) -> None:
        delivered.append(f"{schedule.name}:{path.name}:{len(content)}")

    schedule = ReportSchedule(
        name="daily sales",
        cron="0 9 * * *",
        report_factory=lambda: Report("Daily").add_text("hello"),
        output_dir=tmp_path,
        format="html",
        mailer=mailer,
    )
    assert schedule.next_run(datetime(2026, 12, 21, 8, 0)) == datetime(2026, 12, 21, 9, 0)
    assert run_due([schedule], datetime(2026, 12, 21, 8, 0)) == []
    paths = run_due([schedule], datetime(2026, 12, 21, 9, 0))
    assert len(paths) == 1
    assert paths[0].exists()
    assert "Daily" in paths[0].read_text()
    assert delivered and delivered[0].startswith("daily sales:")
    # Not run twice in the same minute.
    assert run_due([schedule], datetime(2026, 12, 21, 9, 0)) == []
    console = ReportSchedule(
        name="console",
        cron="* * * * *",
        report_factory=lambda: "plain",
        output_dir=tmp_path,
        mailer=ConsoleMailer(),
    )
    assert console.run(datetime(2026, 12, 21, 10, 0)).exists()
