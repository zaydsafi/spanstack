"""Spanstack Data Ecosystem (Milestone 9): spreadsheet engine, file formats,
analytics tables, SVG charts, reports and scheduled delivery.

Stdlib-only.  Highlights:

- :class:`Workbook` / :class:`Sheet` / :class:`Cell` with a real formula
  engine (dependency-ordered recalculation, circular detection, Excel
  error values, named ranges, validation, conditional formatting).
- XLSX/ODS/CSV/TSV/JSON import-export with import-safety limits (zip
  bombs, XXE) and CSV formula-injection escaping.
- :class:`Table` analytics (group-by, join, pivot, melt, describe,
  correlation, histogram, outliers, safe query DSL).
- :class:`ChartSpec` + :func:`render_chart` SVG rendering for 14 chart
  types, plus Chart.js/ECharts config export.
- :class:`Report` HTML/PDF/XLSX/CSV-bundle rendering and cron-scheduled
  delivery via :class:`ReportSchedule`.
"""

from spanstack_data.charts import (
    CHART_TYPES,
    PALETTE,
    ChartSpec,
    chartjs_config,
    echarts_config,
    render_chart,
)
from spanstack_data.formats import (
    dumps_ods,
    dumps_xlsx,
    load_workbook,
    loads_ods,
    loads_xlsx,
    read_csv,
    read_json,
    read_tsv,
    sanitize_csv_cell,
    save_workbook,
    table_to_html,
    table_to_markdown,
    write_csv,
    write_json,
    write_tsv,
)
from spanstack_data.formula import SUPPORTED_FUNCTIONS, FormulaError
from spanstack_data.reports import (
    ConsoleMailer,
    CronExpression,
    Report,
    ReportSchedule,
    console_mailer,
    next_run,
    parse_cron,
    run_due,
)
from spanstack_data.table import Table
from spanstack_data.workbook import (
    Cell,
    CellStyle,
    ConditionalFormatRule,
    DataValidationRule,
    Sheet,
    Workbook,
)

__version__ = "0.15.0-alpha"

__all__ = [
    "CHART_TYPES",
    "PALETTE",
    "SUPPORTED_FUNCTIONS",
    "Cell",
    "CellStyle",
    "ChartSpec",
    "ConditionalFormatRule",
    "ConsoleMailer",
    "CronExpression",
    "DataValidationRule",
    "FormulaError",
    "Report",
    "ReportSchedule",
    "Sheet",
    "Table",
    "Workbook",
    "__version__",
    "chartjs_config",
    "console_mailer",
    "dumps_ods",
    "dumps_xlsx",
    "echarts_config",
    "load_workbook",
    "loads_ods",
    "loads_xlsx",
    "next_run",
    "parse_cron",
    "read_csv",
    "read_json",
    "read_tsv",
    "render_chart",
    "run_due",
    "sanitize_csv_cell",
    "save_workbook",
    "table_to_html",
    "table_to_markdown",
    "write_csv",
    "write_json",
    "write_tsv",
]
