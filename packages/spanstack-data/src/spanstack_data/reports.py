"""Reports: branded HTML, a real multi-page PDF writer, XLSX/CSV export,
and 5-field cron scheduling with file delivery + mailer hook."""

from __future__ import annotations

import html
import io
import math
import re
import textwrap
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from spanstack_data.charts import PALETTE, ChartSpec, _normalize, render_chart
from spanstack_data.formats import dumps_xlsx, table_to_html, write_csv
from spanstack_data.table import Table
from spanstack_data.workbook import Sheet, Workbook

BRAND_DARK = "#101426"
BRAND_INDIGO = "#6366F1"
BRAND_VIOLET = "#8B5CF6"
BRAND_CYAN = "#06B6D4"


@dataclass
class _Section:
    kind: str  # text | table | chart | kpis | page_break
    title: str | None = None
    text: str | None = None
    table: Table | None = None
    spec: ChartSpec | None = None
    kpis: list[tuple[str, Any]] = field(default_factory=list)


class Report:
    """A report assembled from text, tables, charts and KPI blocks."""

    def __init__(self, title: str, subtitle: str | None = None) -> None:
        self.title = title
        self.subtitle = subtitle
        self.sections: list[_Section] = []
        self.created_at = datetime.now()

    def add_text(self, text: str, heading: str | None = None) -> Report:
        self.sections.append(_Section("text", title=heading, text=text))
        return self

    def add_table(self, table: Table, title: str | None = None) -> Report:
        if not isinstance(table, Table):
            table = Table.from_records(table)  # type: ignore[arg-type]
        self.sections.append(_Section("table", title=title, table=table))
        return self

    def add_chart(self, spec: ChartSpec, title: str | None = None) -> Report:
        self.sections.append(_Section("chart", title=title or spec.title, spec=spec))
        return self

    def add_kpis(self, kpis: dict[str, Any] | list[Any]) -> Report:
        if isinstance(kpis, dict):
            items = [(str(k), v) for k, v in kpis.items()]
        else:
            items = []
            for entry in kpis:
                if isinstance(entry, dict):
                    items.append(
                        (str(entry.get("label", entry.get("name", ""))), entry.get("value"))
                    )
                elif isinstance(entry, (list, tuple)) and len(entry) == 2:
                    items.append((str(entry[0]), entry[1]))
                else:
                    items.append((str(entry), ""))
        self.sections.append(_Section("kpis", kpis=items))
        return self

    def add_page_break(self) -> Report:
        self.sections.append(_Section("page_break"))
        return self

    # -- HTML -----------------------------------------------------------------

    def render_html(self) -> str:
        body: list[str] = []
        for section in self.sections:
            if section.kind == "page_break":
                body.append('<div class="page-break"></div>')
            elif section.kind == "text":
                if section.title:
                    body.append(f"<h2>{html.escape(section.title)}</h2>")
                for paragraph in (section.text or "").split("\n\n"):
                    body.append(f"<p>{html.escape(paragraph)}</p>")
            elif section.kind == "table" and section.table is not None:
                if section.title:
                    body.append(f"<h2>{html.escape(section.title)}</h2>")
                body.append(table_to_html(section.table))
            elif section.kind == "chart" and section.spec is not None:
                if section.title:
                    body.append(f"<h2>{html.escape(section.title)}</h2>")
                body.append(f'<div class="chart">{render_chart(section.spec)}</div>')
            elif section.kind == "kpis":
                cards = "".join(
                    '<div class="kpi">'
                    f'<div class="kpi-value">{html.escape(str(value))}</div>'
                    f'<div class="kpi-label">{html.escape(label)}</div></div>'
                    for label, value in section.kpis
                )
                body.append(f'<div class="kpis">{cards}</div>')
        subtitle = f'<p class="subtitle">{html.escape(self.subtitle)}</p>' if self.subtitle else ""
        return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{html.escape(self.title)}</title>
<style>
  body {{ font-family: Inter, Arial, sans-serif; margin: 0; color: #111827;
         background: #F8FAFC; }}
  header {{ background: linear-gradient(120deg, {BRAND_DARK}, {BRAND_INDIGO},
            {BRAND_VIOLET}, {BRAND_CYAN}); color: #fff; padding: 32px 40px; }}
  header h1 {{ margin: 0; font-size: 28px; }}
  .subtitle {{ opacity: .85; margin: 8px 0 0; }}
  main {{ max-width: 960px; margin: 0 auto; padding: 24px 40px 48px;
         background: #fff; }}
  h2 {{ color: {BRAND_DARK}; border-bottom: 2px solid {BRAND_INDIGO};
        padding-bottom: 6px; margin-top: 32px; }}
  table {{ border-collapse: collapse; width: 100%; margin: 12px 0; }}
  th {{ background: {BRAND_DARK}; color: #fff; text-align: left;
        padding: 8px 10px; }}
  td {{ border-bottom: 1px solid #E5E7EB; padding: 7px 10px; }}
  tr:nth-child(even) td {{ background: #F1F5F9; }}
  .kpis {{ display: flex; gap: 16px; flex-wrap: wrap; margin: 16px 0; }}
  .kpi {{ background: {BRAND_DARK}; color: #fff; border-radius: 12px;
          padding: 16px 22px; min-width: 140px; }}
  .kpi-value {{ font-size: 26px; font-weight: 700; color: {BRAND_CYAN}; }}
  .kpi-label {{ font-size: 12px; text-transform: uppercase;
                letter-spacing: .08em; opacity: .8; }}
  .chart svg {{ max-width: 100%; height: auto; border-radius: 12px; }}
  footer {{ color: #6B7280; font-size: 12px; padding: 16px 40px; }}
  @media print {{
    body {{ background: #fff; }}
    main {{ max-width: none; padding: 0 12px; }}
    .page-break {{ page-break-after: always; }}
    h2, .kpi, .chart {{ page-break-inside: avoid; }}
    header {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  }}
</style></head><body>
<header><h1>{html.escape(self.title)}</h1>{subtitle}</header>
<main>{"".join(body)}</main>
<footer>Generated by Spanstack Data · {self.created_at:%Y-%m-%d %H:%M}</footer>
</body></html>"""

    # -- PDF --------------------------------------------------------------------

    def render_pdf(self) -> bytes:
        """A real multi-page PDF (Catalog/Pages/Page/content streams,
        Helvetica, extractable text, vector chart subset)."""
        builder = _PdfBuilder()
        builder.title_block(self.title, self.subtitle)
        for section in self.sections:
            if section.kind == "page_break":
                builder.page_break()
            elif section.kind == "text":
                if section.title:
                    builder.heading(section.title)
                builder.paragraph(section.text or "")
            elif section.kind == "table" and section.table is not None:
                if section.title:
                    builder.heading(section.title)
                builder.table(section.table)
            elif section.kind == "chart" and section.spec is not None:
                if section.title:
                    builder.heading(section.title)
                builder.chart(section.spec)
            elif section.kind == "kpis":
                builder.kpis(section.kpis)
        return builder.build(self.title)

    # -- other exports -------------------------------------------------------------

    def save_xlsx(self, path: str | Path | None = None) -> bytes:
        """One sheet per table (plus KPIs); returns the XLSX bytes and also
        writes them when ``path`` is given."""
        workbook = Workbook()
        used: set[str] = set()
        index = 0
        for section in self.sections:
            if section.kind == "table" and section.table is not None:
                index += 1
                name = _sheet_name(section.title or f"Table {index}", used)
                sheet = Sheet.from_table(section.table, name=name)
                sheet._workbook = workbook
                workbook._sheets.append(sheet)
            elif section.kind == "kpis" and section.kpis:
                name = _sheet_name("KPIs", used)
                table = Table(
                    ["Metric", "Value"],
                    [{"Metric": label, "Value": value} for label, value in section.kpis],
                )
                sheet = Sheet.from_table(table, name=name)
                sheet._workbook = workbook
                workbook._sheets.append(sheet)
        if not workbook.sheets:
            sheet = workbook.add_sheet("Report")
            sheet.set("A1", self.title)
        data = dumps_xlsx(workbook)
        if path is not None:
            Path(path).write_bytes(data)
        return data

    def csv_bundle(self) -> bytes:
        """Zip archive with one CSV per table (plus KPIs)."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            index = 0
            for section in self.sections:
                if section.kind == "table" and section.table is not None:
                    index += 1
                    name = re.sub(r"[^A-Za-z0-9_-]+", "_", section.title or f"table_{index}")
                    archive.writestr(f"{name}.csv", write_csv(section.table) or "")
                elif section.kind == "kpis" and section.kpis:
                    table = Table(
                        ["Metric", "Value"],
                        [{"Metric": label, "Value": value} for label, value in section.kpis],
                    )
                    archive.writestr("kpis.csv", write_csv(table) or "")
        return buffer.getvalue()


def _sheet_name(raw: str, used: set[str]) -> str:
    name = re.sub(r"[\[\]:*?/\\]", " ", raw).strip()[:31] or "Sheet"
    candidate, counter = name, 2
    while candidate in used:
        suffix = f" {counter}"
        candidate = name[: 31 - len(suffix)] + suffix
        counter += 1
    used.add(candidate)
    return candidate


# --------------------------------------------------------------------------
# Minimal PDF writer
# --------------------------------------------------------------------------

_PAGE_W, _PAGE_H = 595.28, 841.89  # A4 points
_MARGIN = 48.0


def _pdf_text(value: Any) -> str:
    text = str(value)
    replacements = {"—": "-", "–": "-", "·": "-", "“": '"', "”": '"', "‘": "'", "’": "'"}
    for source, target in replacements.items():
        text = text.replace(source, target)
    encoded = text.encode("latin-1", "replace").decode("latin-1")
    return encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _hex_rgb(color: str) -> tuple[float, float, float]:
    text = color.lstrip("#")
    return (
        int(text[0:2], 16) / 255,
        int(text[2:4], 16) / 255,
        int(text[4:6], 16) / 255,
    )


class _PdfBuilder:
    def __init__(self) -> None:
        self.pages: list[list[str]] = [[]]
        self.y = _PAGE_H - _MARGIN

    @property
    def _ops(self) -> list[str]:
        return self.pages[-1]

    def _ensure(self, height: float) -> None:
        if self.y - height < _MARGIN:
            self.page_break()

    def page_break(self) -> None:
        self.pages.append([])
        self.y = _PAGE_H - _MARGIN

    def _text(
        self,
        x: float,
        y: float,
        content: Any,
        size: float = 11,
        bold: bool = False,
        color: str = "#111827",
    ) -> None:
        r, g, b = _hex_rgb(color)
        font = "F2" if bold else "F1"
        self._ops.append(
            f"BT /{font} {size} Tf {r:.3f} {g:.3f} {b:.3f} rg "
            f"{x:.1f} {y:.1f} Td ({_pdf_text(content)}) Tj ET"
        )

    def _rect(
        self, x: float, y: float, w: float, h: float, color: str, *, stroke: bool = False
    ) -> None:
        r, g, b = _hex_rgb(color)
        operator = "S" if stroke else "f"
        mode = "RG" if stroke else "rg"
        self._ops.append(
            f"{r:.3f} {g:.3f} {b:.3f} {mode} {x:.1f} {y:.1f} {w:.1f} {h:.1f} re {operator}"
        )

    def _line(
        self, x1: float, y1: float, x2: float, y2: float, color: str, width: float = 1
    ) -> None:
        r, g, b = _hex_rgb(color)
        self._ops.append(
            f"{r:.3f} {g:.3f} {b:.3f} RG {width} w {x1:.1f} {y1:.1f} m {x2:.1f} {y2:.1f} l S"
        )

    def title_block(self, title: str, subtitle: str | None) -> None:
        self._rect(0, _PAGE_H - 92, _PAGE_W, 92, BRAND_DARK)
        self._rect(0, _PAGE_H - 98, _PAGE_W, 6, BRAND_INDIGO)
        self._text(_MARGIN, _PAGE_H - 58, title, size=22, bold=True, color="#FFFFFF")
        if subtitle:
            self._text(_MARGIN, _PAGE_H - 80, subtitle, size=12, color="#C7D2FE")
        self.y = _PAGE_H - 130

    def heading(self, text: str) -> None:
        self._ensure(34)
        self.y -= 10
        self._text(_MARGIN, self.y, text, size=15, bold=True, color=BRAND_DARK)
        self._line(_MARGIN, self.y - 6, _PAGE_W - _MARGIN, self.y - 6, BRAND_INDIGO, 1.6)
        self.y -= 24

    def paragraph(self, text: str) -> None:
        for block in text.split("\n\n"):
            for line in textwrap.wrap(block.replace("\n", " "), width=96) or [""]:
                self._ensure(16)
                self._text(_MARGIN, self.y, line, size=11)
                self.y -= 15
            self.y -= 6

    def kpis(self, kpis: list[tuple[str, Any]]) -> None:
        if not kpis:
            return
        per_row = min(len(kpis), 4)
        box_w = (_PAGE_W - 2 * _MARGIN - (per_row - 1) * 10) / per_row
        for start in range(0, len(kpis), per_row):
            self._ensure(66)
            row = kpis[start : start + per_row]
            for i, (label, value) in enumerate(row):
                x = _MARGIN + i * (box_w + 10)
                self._rect(x, self.y - 54, box_w, 54, BRAND_DARK)
                self._text(x + 10, self.y - 26, value, size=16, bold=True, color=BRAND_CYAN)
                self._text(x + 10, self.y - 44, label.upper(), size=8, color="#C7D2FE")
            self.y -= 66

    def table(self, table: Table) -> None:
        if not table.columns:
            return
        usable = _PAGE_W - 2 * _MARGIN
        col_w = usable / len(table.columns)
        row_h = 17.0

        def header() -> None:
            self._ensure(row_h + 4)
            self._rect(_MARGIN, self.y - row_h + 4, usable, row_h, BRAND_DARK)
            for i, column in enumerate(table.columns):
                self._text(
                    _MARGIN + i * col_w + 5,
                    self.y - 8,
                    _truncate(column, col_w),
                    size=9.5,
                    bold=True,
                    color="#FFFFFF",
                )
            self.y -= row_h

        header()
        for index, row in enumerate(table.rows):
            if self.y - row_h < _MARGIN:
                self.page_break()
                header()
            if index % 2 == 1:
                self._rect(_MARGIN, self.y - row_h + 4, usable, row_h, "#F1F5F9")
            for i, column in enumerate(table.columns):
                value = row.get(column)
                self._text(
                    _MARGIN + i * col_w + 5,
                    self.y - 8,
                    _truncate("" if value is None else value, col_w),
                    size=9.5,
                )
            self.y -= row_h
        self.y -= 10

    def chart(self, spec: ChartSpec) -> None:
        """Vector subset: bar/line/pie drawn for real; other types get a
        titled placeholder box with data labels."""
        height = 220.0
        self._ensure(height + 16)
        x0, width = _MARGIN, _PAGE_W - 2 * _MARGIN
        y_top = self.y
        y_bottom = self.y - height
        labels, series = _normalize(spec)
        chart_type = spec.type.lower()
        if chart_type in ("bar", "grouped_bar", "stacked_bar", "histogram") and series:
            values = [v for item in series for v in item.values]
            high = max(values) if values else 1.0
            low = min(min(values), 0.0) if values else 0.0
            span = (high - low) or 1.0
            base = y_bottom + 28 + (0 - low) / span * (height - 56)
            slot = width / max(len(labels), 1)
            bar_w = slot * 0.65 / max(len(series), 1)
            running = [0.0] * len(labels)
            for s_index, item in enumerate(series):
                for i, value in enumerate(item.values):
                    if chart_type == "stacked_bar":
                        bottom_value = running[i]
                        running[i] += value
                    else:
                        bottom_value = 0.0
                    y1 = y_bottom + 28 + (bottom_value - low) / span * (height - 56)
                    y2 = y_bottom + 28 + (bottom_value + value - low) / span * (height - 56)
                    x = x0 + slot * i + slot * 0.175 + bar_w * s_index
                    self._rect(
                        x,
                        min(y1, y2),
                        bar_w * 0.9,
                        max(abs(y2 - y1), 1),
                        PALETTE[s_index % len(PALETTE)],
                    )
            self._line(x0, base, x0 + width, base, "#6B7280")
            for i, label in enumerate(labels):
                self._text(x0 + slot * i + 2, y_bottom + 14, _truncate(label, slot), size=8)
        elif chart_type in ("line", "area") and series:
            values = [v for item in series for v in item.values]
            high, low = (max(values), min(values)) if values else (1.0, 0.0)
            span = (high - low) or 1.0
            for s_index, item in enumerate(series):
                points = []
                for i, value in enumerate(item.values):
                    x = x0 + width * (i / max(len(item.values) - 1, 1))
                    y = y_bottom + 28 + (value - low) / span * (height - 56)
                    points.append((x, y))
                r, g, b = _hex_rgb(PALETTE[s_index % len(PALETTE)])
                path = " ".join(
                    f"{x:.1f} {y:.1f} {'m' if i == 0 else 'l'}" for i, (x, y) in enumerate(points)
                )
                self._ops.append(f"{r:.3f} {g:.3f} {b:.3f} RG 2 w {path} S")
                for (x, y), value in zip(points, item.values, strict=False):
                    self._text(x - 8, y + 6, _fmt_number(value), size=8)
            slot = width / max(len(labels), 1)
            for i, label in enumerate(labels):
                self._text(x0 + slot * i + 2, y_bottom + 14, _truncate(label, slot), size=8)
        elif chart_type in ("pie", "donut") and series:
            values = [max(v, 0.0) for v in series[0].values]
            total = sum(values) or 1.0
            cx, cy, radius = x0 + 130, (y_top + y_bottom) / 2, 84.0
            angle = 90.0
            for i, value in enumerate(values):
                sweep = 360.0 * value / total
                if sweep <= 0:
                    continue
                steps = max(int(sweep / 6), 2)
                points = [(cx, cy)]
                for step in range(steps + 1):
                    theta = math.radians(angle - sweep * step / steps)
                    points.append((cx + radius * math.cos(theta), cy + radius * math.sin(theta)))
                r, g, b = _hex_rgb(PALETTE[i % len(PALETTE)])
                path = " ".join(
                    f"{x:.1f} {y:.1f} {'m' if j == 0 else 'l'}" for j, (x, y) in enumerate(points)
                )
                self._ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg {path} h f")
                label = labels[i] if i < len(labels) else str(i + 1)
                self._rect(x0 + 250, y_top - 24 - i * 18, 10, 10, PALETTE[i % len(PALETTE)])
                self._text(
                    x0 + 266,
                    y_top - 24 - i * 18,
                    f"{label}: {_fmt_number(value)} ({100 * value / total:.1f}%)",
                    size=10,
                )
                angle -= sweep
        else:
            self._rect(x0, y_bottom, width, height, "#F1F5F9")
            self._rect(x0, y_bottom, width, height, BRAND_INDIGO, stroke=True)
            self._text(
                x0 + 14,
                y_top - 26,
                spec.title or f"{chart_type} chart",
                size=13,
                bold=True,
                color=BRAND_DARK,
            )
            self._text(
                x0 + 14,
                y_top - 46,
                f"({chart_type} chart - see HTML report for the full rendering)",
                size=10,
                color="#6B7280",
            )
            line_y = y_top - 72
            for item in series:
                summary = ", ".join(
                    f"{labels[i] if i < len(labels) else i + 1}={_fmt_number(v)}"
                    for i, v in enumerate(item.values[:8])
                )
                self._text(x0 + 14, line_y, f"{item.name}: {summary}", size=10)
                line_y -= 16
        self.y = y_bottom - 14

    def build(self, title: str) -> bytes:
        objects: list[bytes] = []

        def add_object(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        # Reserve: 1 catalog, 2 pages, 3 font regular, 4 font bold.
        page_ids: list[int] = []
        content_ids: list[int] = []
        next_id = 5
        for _ in self.pages:
            page_ids.append(next_id)
            content_ids.append(next_id + 1)
            next_id += 2
        info_id = next_id
        kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
        bodies: dict[int, bytes] = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode(),
            3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
            b"/Encoding /WinAnsiEncoding >>",
        }
        for page_id, content_id, ops in zip(page_ids, content_ids, self.pages, strict=True):
            bodies[page_id] = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
                f"/Contents {content_id} 0 R "
                "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>"
            ).encode()
            stream = zlib.compress("\n".join(ops).encode("latin-1", "replace"))
            bodies[content_id] = (
                b"<< /Length "
                + str(len(stream)).encode()
                + b" /Filter /FlateDecode >>\nstream\n"
                + stream
                + b"\nendstream"
            )
        bodies[info_id] = f"<< /Title ({_pdf_text(title)}) /Producer (Spanstack Data) >>".encode(
            "latin-1", "replace"
        )
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: dict[int, int] = {}
        for object_id in sorted(bodies):
            offsets[object_id] = len(out)
            out += f"{object_id} 0 obj\n".encode() + bodies[object_id] + b"\nendobj\n"
        xref_pos = len(out)
        total = info_id + 1
        out += f"xref\n0 {total}\n".encode()
        out += b"0000000000 65535 f \n"
        for object_id in range(1, total):
            out += f"{offsets[object_id]:010d} 00000 n \n".encode()
        out += (
            f"trailer\n<< /Size {total} /Root 1 0 R /Info {info_id} 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode()
        return bytes(out)


def _truncate(value: Any, width_points: float) -> str:
    text = str(value)
    limit = max(int(width_points / 5.2), 3)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _fmt_number(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:.4g}"


# --------------------------------------------------------------------------
# Cron scheduling
# --------------------------------------------------------------------------


@dataclass
class CronExpression:
    """Parsed 5-field cron: minute hour day-of-month month day-of-week.

    Supports ``*``, lists (``1,15``), ranges (``1-5``) and steps
    (``*/15``, ``1-30/2``).  Day-of-week 0 and 7 are Sunday.  When both
    day-of-month and day-of-week are restricted, standard cron OR
    semantics apply.
    """

    expression: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]
    dom_restricted: bool = True
    dow_restricted: bool = True

    def matches(self, moment: datetime) -> bool:
        if moment.minute not in self.minutes:
            return False
        if moment.hour not in self.hours:
            return False
        if moment.month not in self.months:
            return False
        dom_match = moment.day in self.days_of_month
        cron_dow = (moment.weekday() + 1) % 7  # Monday=1 ... Sunday=0
        dow_match = cron_dow in self.days_of_week
        if self.dom_restricted and self.dow_restricted:
            return dom_match or dow_match
        if self.dom_restricted:
            return dom_match
        if self.dow_restricted:
            return dow_match
        return True

    def next_run(self, after: datetime | None = None) -> datetime:
        """First matching minute strictly after ``after`` (default: now)."""
        start = (after or datetime.now()).replace(second=0, microsecond=0) + timedelta(minutes=1)
        candidate = start
        # Search day by day, then hour/minute within matching days.
        for _day in range(366 * 5):
            day_start = candidate.replace(hour=0, minute=0)
            probe = day_start.replace(hour=12)
            if probe.month in self.months and self._day_matches(probe):
                for hour in sorted(self.hours):
                    for minute in sorted(self.minutes):
                        moment = day_start.replace(hour=hour, minute=minute)
                        if moment >= start:
                            return moment
            candidate = day_start + timedelta(days=1)
        raise ValueError(f"cron expression {self.expression!r} never fires within 5 years")

    def _day_matches(self, moment: datetime) -> bool:
        dom_match = moment.day in self.days_of_month
        cron_dow = (moment.weekday() + 1) % 7
        dow_match = cron_dow in self.days_of_week
        if self.dom_restricted and self.dow_restricted:
            return dom_match or dow_match
        if self.dom_restricted:
            return dom_match
        if self.dow_restricted:
            return dow_match
        return True


def _parse_cron_field(field_text: str, low: int, high: int, name: str) -> frozenset[int]:
    values: set[int] = set()
    for part in field_text.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"empty item in cron {name} field")
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            step = int(step_text)
            if step < 1:
                raise ValueError(f"invalid step in cron {name} field")
        if part == "*":
            start, end = low, high
        elif "-" in part:
            start_text, end_text = part.split("-", 1)
            start, end = int(start_text), int(end_text)
        else:
            start = end = int(part)
        if start < low or end > high or start > end:
            raise ValueError(f"cron {name} value out of range: {part!r}")
        values.update(range(start, end + 1, step))
    return frozenset(values)


def parse_cron(expression: str) -> CronExpression:
    fields = expression.split()
    if len(fields) != 5:
        raise ValueError("cron expression must have 5 fields: minute hour dom month dow")
    dow = _parse_cron_field(fields[4], 0, 7, "day-of-week")
    dow = frozenset(0 if day == 7 else day for day in dow)
    return CronExpression(
        expression=expression,
        minutes=_parse_cron_field(fields[0], 0, 59, "minute"),
        hours=_parse_cron_field(fields[1], 0, 23, "hour"),
        days_of_month=_parse_cron_field(fields[2], 1, 31, "day-of-month"),
        months=_parse_cron_field(fields[3], 1, 12, "month"),
        days_of_week=dow,
        dom_restricted=fields[2] != "*",
        dow_restricted=fields[4] != "*",
    )


def next_run(expression: str | CronExpression, after: datetime | None = None) -> datetime:
    parsed = expression if isinstance(expression, CronExpression) else parse_cron(expression)
    return parsed.next_run(after)


class ConsoleMailer:
    """Mailer hook that prints instead of sending (for local runs/tests)."""

    def send(self, schedule: ReportSchedule, path: Path, content: bytes) -> None:
        print(
            f"[spanstack-data] report {schedule.name!r} delivered to {path} ({len(content)} bytes)"
        )


def console_mailer(schedule: ReportSchedule, path: Path, content: bytes) -> None:
    ConsoleMailer().send(schedule, path, content)


@dataclass
class ReportSchedule:
    """A scheduled report: cron expression + factory + delivery.

    ``report_factory`` is a zero-arg callable returning a :class:`Report`
    (or str/bytes content).  ``format`` is ``html``/``pdf``/``xlsx``/``csv``
    (csv = bundle zip).  Delivery writes a timestamped file into
    ``output_dir`` and then calls the optional ``mailer`` hook, which may
    be a callable ``(schedule, path, content)`` or an object with
    ``send(schedule, path, content)`` (see :class:`ConsoleMailer`).
    """

    name: str
    cron: str
    report_factory: Callable[[], Any] | None = None
    output_dir: str | Path = "."
    format: str = "html"
    mailer: Any = None
    last_run: datetime | None = field(default=None, repr=False)

    @property
    def expression(self) -> CronExpression:
        return parse_cron(self.cron)

    def next_run(self, after: datetime | None = None) -> datetime:
        return self.expression.next_run(after)

    def is_due(self, now: datetime | None = None) -> bool:
        moment = (now or datetime.now()).replace(second=0, microsecond=0)
        if self.last_run is not None and self.last_run.replace(second=0, microsecond=0) >= moment:
            return False
        return self.expression.matches(moment)

    def run(self, now: datetime | None = None) -> Path:
        moment = now or datetime.now()
        if self.report_factory is None:
            raise ValueError(f"schedule {self.name!r} has no report_factory")
        produced = self.report_factory()
        extension = {"html": "html", "pdf": "pdf", "xlsx": "xlsx", "csv": "zip"}.get(
            self.format.lower()
        )
        if extension is None:
            raise ValueError(f"unknown report format {self.format!r}")
        if isinstance(produced, Report):
            if self.format.lower() == "html":
                content = produced.render_html().encode("utf-8")
            elif self.format.lower() == "pdf":
                content = produced.render_pdf()
            elif self.format.lower() == "xlsx":
                content = produced.save_xlsx()
            else:
                content = produced.csv_bundle()
        elif isinstance(produced, str):
            content = produced.encode("utf-8")
        elif isinstance(produced, (bytes, bytearray)):
            content = bytes(produced)
        else:
            raise TypeError("report_factory must return a Report, str or bytes")
        directory = Path(self.output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", self.name)
        path = directory / f"{safe_name}-{moment:%Y%m%d-%H%M}.{extension}"
        path.write_bytes(content)
        self.last_run = moment
        if self.mailer is not None:
            send = getattr(self.mailer, "send", None)
            if callable(send):
                send(self, path, content)
            elif callable(self.mailer):
                self.mailer(self, path, content)
        return path


def run_due(schedules: list[ReportSchedule], now: datetime | None = None) -> list[Path]:
    """Run every schedule due at ``now`` (matching minute, not yet run)."""
    moment = now or datetime.now()
    return [schedule.run(moment) for schedule in schedules if schedule.is_due(moment)]


__all__ = [
    "ConsoleMailer",
    "CronExpression",
    "Report",
    "ReportSchedule",
    "console_mailer",
    "next_run",
    "parse_cron",
    "run_due",
]
