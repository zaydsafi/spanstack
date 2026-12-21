"""SVG chart rendering (stdlib only) plus Chart.js / ECharts config export.

Brand palette: indigo ``#6366F1``, violet ``#8B5CF6``, cyan ``#06B6D4`` on
dark ``#101426`` (or a light theme).  Every mark carries a ``<title>``
tooltip and all labels are XML-escaped; output is valid XML.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from spanstack_data.table import Table

PALETTE = [
    "#6366F1",
    "#8B5CF6",
    "#06B6D4",
    "#22C55E",
    "#F59E0B",
    "#EF4444",
    "#EC4899",
    "#14B8A6",
    "#F97316",
    "#84CC16",
]
DARK_BG = "#101426"
LIGHT_BG = "#FFFFFF"

CHART_TYPES = (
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
)


@dataclass
class ChartSpec:
    """Chart description.

    ``data`` may be a :class:`~spanstack_data.table.Table`, a list of record
    dicts, a dict of columns (``{"x": [...], "y": [...]}`` or
    ``{"labels": [...], "values": [...]}``), a list of numbers, or a matrix
    (heatmap).  ``x``/``y`` name columns; ``series`` is a list of column
    names or dicts ``{"name": ..., "data"/"values": [...], "x": [...],
    "y": [...], "color": ...}``.  ``options`` supports ``y_scale='log'``,
    ``x_label``, ``y_label``, ``legend`` (bool), ``grid`` (bool).
    """

    type: str = "bar"
    title: str | None = None
    data: Any = None
    x: str | None = None
    y: str | None = None
    series: list[Any] = field(default_factory=list)
    theme: str = "dark"
    width: int = 800
    height: int = 480
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Series:
    name: str
    values: list[float]
    xs: list[float] | None = None
    sizes: list[float] | None = None
    color: str | None = None


def _records(data: Any) -> list[dict[str, Any]] | None:
    if isinstance(data, Table):
        return data.to_records()
    if isinstance(data, list) and data and all(isinstance(item, dict) for item in data):
        return list(data)
    return None


def _number(value: Any) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _normalize(spec: ChartSpec) -> tuple[list[str], list[_Series]]:
    """Return (category labels, series) from any supported data shape."""
    data = spec.data
    records = _records(data)
    labels: list[str] = []
    series: list[_Series] = []

    if spec.series:
        for index, entry in enumerate(spec.series):
            if isinstance(entry, str):
                if records is None:
                    raise ValueError("series column names require tabular data")
                if not labels and spec.x:
                    labels = [str(row.get(spec.x)) for row in records]
                series.append(_Series(entry, [_number(row.get(entry)) for row in records]))
            elif isinstance(entry, dict):
                values = entry.get("data") or entry.get("values") or entry.get("y") or []
                xs = entry.get("x")
                series.append(
                    _Series(
                        str(entry.get("name", f"Series {index + 1}")),
                        [_number(v) for v in values],
                        [_number(v) for v in xs] if xs is not None else None,
                        [_number(v) for v in entry["sizes"]] if entry.get("sizes") else None,
                        entry.get("color"),
                    )
                )
                if not labels and entry.get("labels"):
                    labels = [str(v) for v in entry["labels"]]
            elif isinstance(entry, (list, tuple)):
                series.append(_Series(f"Series {index + 1}", [_number(v) for v in entry]))
        if records is not None and not labels and spec.x:
            labels = [str(row.get(spec.x)) for row in records]
        if not labels and series:
            labels = [str(i + 1) for i in range(max(len(s.values) for s in series))]
        return labels, series

    if records is not None:
        columns = list(records[0].keys()) if records else []
        numeric = [
            c
            for c in columns
            if any(
                isinstance(row.get(c), (int, float)) and not isinstance(row.get(c), bool)
                for row in records
            )
        ]
        x_column = spec.x or next(
            (c for c in columns if c not in numeric), columns[0] if columns else None
        )
        y_columns = [spec.y] if spec.y else [c for c in numeric if c != x_column]
        if spec.type in ("scatter", "bubble"):
            x_values = [_number(row.get(x_column)) for row in records] if x_column else []
            for y_column in y_columns:
                sizes = None
                if spec.type == "bubble":
                    size_column = spec.options.get("size") or next(
                        (c for c in numeric if c not in (x_column, y_column)), None
                    )
                    if size_column:
                        sizes = [_number(row.get(size_column)) for row in records]
                series.append(
                    _Series(
                        str(y_column),
                        [_number(row.get(y_column)) for row in records],
                        list(x_values),
                        sizes,
                    )
                )
            labels = [str(row.get(x_column)) for row in records] if x_column else []
            return labels, series
        labels = [str(row.get(x_column)) for row in records] if x_column else []
        for y_column in y_columns:
            series.append(_Series(str(y_column), [_number(row.get(y_column)) for row in records]))
        return labels, series

    if isinstance(data, dict):
        if "labels" in data:
            labels = [str(v) for v in data["labels"]]
            values = data.get("values") or data.get("data") or []
            if values and isinstance(values[0], (list, tuple)):
                for i, row in enumerate(values):
                    series.append(_Series(f"Series {i + 1}", [_number(v) for v in row]))
            else:
                series.append(_Series(spec.y or "Value", [_number(v) for v in values]))
            return labels, series
        x_key = spec.x or ("x" if "x" in data else next(iter(data), None))
        if x_key is not None:
            labels = [str(v) for v in data[x_key]]
        y_keys = [spec.y] if spec.y else [k for k in data if k != x_key]
        for key in y_keys:
            values = data.get(key, [])
            xs = None
            if spec.type in ("scatter", "bubble") and x_key:
                xs = [_number(v) for v in data[x_key]]
            series.append(_Series(str(key), [_number(v) for v in values], xs))
        return labels, series

    if isinstance(data, (list, tuple)):
        if data and all(isinstance(item, (list, tuple)) for item in data):
            # Matrix (heatmap) or list of [x, y] pairs (scatter).
            if spec.type in ("scatter", "bubble"):
                series.append(
                    _Series(
                        spec.y or "Points",
                        [_number(item[1]) if len(item) > 1 else 0.0 for item in data],
                        [_number(item[0]) for item in data],
                        [_number(item[2]) if len(item) > 2 else 1.0 for item in data]
                        if spec.type == "bubble"
                        else None,
                    )
                )
                return [str(i + 1) for i in range(len(data))], series
            for i, row in enumerate(data):
                series.append(_Series(f"Row {i + 1}", [_number(v) for v in row]))
            width = max((len(row) for row in data), default=0)
            return [str(i + 1) for i in range(width)], series
        values = [_number(v) for v in data]
        series.append(_Series(spec.y or "Value", values))
        return [str(i + 1) for i in range(len(values))], series

    return labels, series


def _fmt(value: float) -> str:
    if value == int(value) and abs(value) < 1e12:
        return str(int(value))
    return f"{value:.4g}"


def _nice_ticks(low: float, high: float, count: int = 5) -> list[float]:
    if low == high:
        low, high = low - 1, high + 1
    span = high - low
    step = 10 ** math.floor(math.log10(span / count))
    for multiplier in (1, 2, 2.5, 5, 10):
        if span / (step * multiplier) <= count:
            step *= multiplier
            break
    start = math.floor(low / step) * step
    ticks: list[float] = []
    value = start
    while value <= high + step * 0.001 and len(ticks) < 20:
        ticks.append(round(value, 10))
        value += step
    return ticks


class _Canvas:
    def __init__(self, spec: ChartSpec) -> None:
        self.spec = spec
        self.width = spec.width
        self.height = spec.height
        self.dark = spec.theme != "light"
        self.bg = DARK_BG if self.dark else LIGHT_BG
        self.text = "#E5E7EB" if self.dark else "#111827"
        self.muted = "#9CA3AF" if self.dark else "#6B7280"
        self.grid = "#2A3050" if self.dark else "#E5E7EB"
        self.parts: list[str] = []

    def add(self, fragment: str) -> None:
        self.parts.append(fragment)

    def text_el(
        self,
        x: float,
        y: float,
        content: Any,
        *,
        size: int = 12,
        anchor: str = "middle",
        color: str | None = None,
        bold: bool = False,
        rotate: float | None = None,
    ) -> None:
        transform = f' transform="rotate({rotate} {x:.1f} {y:.1f})"' if rotate else ""
        weight = ' font-weight="bold"' if bold else ""
        self.add(
            f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{color or self.text}" '
            f'text-anchor="{anchor}" font-family="Inter, Arial, sans-serif"{weight}{transform}>'
            f"{xml_escape(str(content))}</text>"
        )

    def legend(self, entries: list[tuple[str, str]], x: float, y: float) -> None:
        if self.spec.options.get("legend") is False or not entries:
            return
        cursor = x
        for name, color in entries:
            self.add(
                f'<rect x="{cursor:.1f}" y="{y - 10:.1f}" width="12" height="12" '
                f'rx="2" fill="{color}"/>'
            )
            self.text_el(cursor + 16, y, name, size=11, anchor="start")
            cursor += 24 + len(name) * 7

    def render(self, body: list[str]) -> str:
        title = self.spec.title or ""
        header = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" '
            f'height="{self.height}" viewBox="0 0 {self.width} {self.height}" role="img">',
            f"<title>{xml_escape(title)}</title>",
            f'<rect width="{self.width}" height="{self.height}" fill="{self.bg}"/>',
        ]
        if title:
            self.text_el(self.width / 2, 28, title, size=16, bold=True)
        return "\n".join([*header, *self.parts, *body, "</svg>"])


def _color(series: _Series, index: int) -> str:
    return series.color or PALETTE[index % len(PALETTE)]


def _axis_bounds(
    spec: ChartSpec, values: list[float], *, include_zero: bool
) -> tuple[float, float]:
    if spec.options.get("y_scale") == "log":
        positive = [v for v in values if v > 0]
        low = min(positive) if positive else 1.0
        high = max(positive) if positive else 10.0
        return 10 ** math.floor(math.log10(low)), 10 ** math.ceil(math.log10(high))
    low = min(values) if values else 0.0
    high = max(values) if values else 1.0
    if include_zero:
        low = min(low, 0.0)
        high = max(high, 0.0)
    if low == high:
        high = low + 1
    padding = (high - low) * 0.05
    return (low if include_zero and low == 0 else low - padding), high + padding


def _scale(spec: ChartSpec, value: float, low: float, high: float) -> float:
    """Map value to 0..1 along an axis (log-aware)."""
    if spec.options.get("y_scale") == "log":
        value = max(value, low)
        return (math.log10(value) - math.log10(low)) / (math.log10(high) - math.log10(low))
    return (value - low) / (high - low)


def _cartesian(spec: ChartSpec, labels: list[str], series: list[_Series]) -> str:
    canvas = _Canvas(spec)
    chart_type = spec.type
    left, right = 64.0, spec.width - 24.0
    top = 56.0 if spec.title else 32.0
    bottom = spec.height - 56.0
    horizontal = chart_type == "hbar"

    if chart_type == "stacked_bar":
        totals = [sum(s.values[i] for s in series if i < len(s.values)) for i in range(len(labels))]
        all_values = totals
    elif chart_type in ("scatter", "bubble"):
        all_values = [v for s in series for v in s.values]
    else:
        all_values = [v for s in series for v in s.values]
    include_zero = chart_type in ("bar", "hbar", "grouped_bar", "stacked_bar", "area", "histogram")
    low, high = _axis_bounds(spec, all_values, include_zero=include_zero)

    def y_pos(value: float) -> float:
        return bottom - _scale(spec, value, low, high) * (bottom - top)

    def x_pos(value: float) -> float:
        return left + _scale(spec, value, low, high) * (right - left)

    # Gridlines + value axis ticks.
    if spec.options.get("y_scale") == "log":
        ticks = []
        power = math.log10(low)
        while power <= math.log10(high) + 1e-9:
            ticks.append(10**power)
            power += 1
    else:
        ticks = _nice_ticks(low, high)
    show_grid = spec.options.get("grid") is not False
    for tick in ticks:
        if tick < low or tick > high:
            continue
        if horizontal:
            x = x_pos(tick)
            if show_grid:
                canvas.add(
                    f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{bottom}" '
                    f'stroke="{canvas.grid}" stroke-width="1"/>'
                )
            canvas.text_el(x, bottom + 18, _fmt(tick), size=11, color=canvas.muted)
        else:
            y = y_pos(tick)
            if show_grid:
                canvas.add(
                    f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" '
                    f'stroke="{canvas.grid}" stroke-width="1"/>'
                )
            canvas.text_el(left - 8, y + 4, _fmt(tick), size=11, anchor="end", color=canvas.muted)
    canvas.add(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" stroke="{canvas.muted}"/>')
    canvas.add(
        f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="{canvas.muted}"/>'
    )
    if spec.options.get("x_label"):
        canvas.text_el((left + right) / 2, spec.height - 12, spec.options["x_label"], size=12)
    if spec.options.get("y_label"):
        canvas.text_el(18, (top + bottom) / 2, spec.options["y_label"], size=12, rotate=-90)

    count = max(len(labels), 1)
    slot = (right - left) / count
    slot_y = (bottom - top) / count

    def category_labels() -> None:
        for i, label in enumerate(labels):
            if horizontal:
                canvas.text_el(
                    left - 8,
                    top + slot_y * (i + 0.5) + 4,
                    label,
                    size=11,
                    anchor="end",
                    color=canvas.muted,
                )
            else:
                rotate = -30 if len(labels) > 8 else None
                canvas.text_el(
                    left + slot * (i + 0.5),
                    bottom + 18,
                    label,
                    size=11,
                    color=canvas.muted,
                    rotate=rotate,
                )

    if chart_type in ("bar", "grouped_bar", "histogram"):
        group_width = slot * 0.7
        bar_width = group_width / max(len(series), 1)
        zero = y_pos(max(low, 0.0)) if low < 0 else bottom
        for s_index, item in enumerate(series):
            color = _color(item, s_index)
            for i, value in enumerate(item.values):
                x = left + slot * i + (slot - group_width) / 2 + bar_width * s_index
                y = y_pos(value)
                height = abs(zero - y)
                label = labels[i] if i < len(labels) else str(i + 1)
                canvas.add(
                    f'<rect x="{x:.1f}" y="{min(y, zero):.1f}" width="{bar_width * 0.9:.1f}" '
                    f'height="{height:.1f}" fill="{color}" rx="2">'
                    f"<title>{xml_escape(label)}: {xml_escape(item.name)}"
                    f" = {_fmt(value)}</title></rect>"
                )
        category_labels()
    elif chart_type == "stacked_bar":
        bar_width = slot * 0.6
        for i, label in enumerate(labels):
            x = left + slot * i + (slot - bar_width) / 2
            running = 0.0
            for s_index, item in enumerate(series):
                value = item.values[i] if i < len(item.values) else 0.0
                y_top = y_pos(running + value)
                y_bottom = y_pos(running)
                canvas.add(
                    f'<rect x="{x:.1f}" y="{y_top:.1f}" width="{bar_width:.1f}" '
                    f'height="{abs(y_bottom - y_top):.1f}" fill="{_color(item, s_index)}">'
                    f"<title>{xml_escape(label)}: {xml_escape(item.name)}"
                    f" = {_fmt(value)}</title></rect>"
                )
                running += value
        category_labels()
    elif chart_type == "hbar":
        bar_height = slot_y * 0.6 / max(len(series), 1)
        zero = x_pos(max(low, 0.0)) if low < 0 else left
        for s_index, item in enumerate(series):
            color = _color(item, s_index)
            for i, value in enumerate(item.values):
                y = top + slot_y * i + slot_y * 0.2 + bar_height * s_index
                x = x_pos(value)
                label = labels[i] if i < len(labels) else str(i + 1)
                canvas.add(
                    f'<rect x="{min(x, zero):.1f}" y="{y:.1f}" width="{abs(x - zero):.1f}" '
                    f'height="{bar_height * 0.9:.1f}" fill="{color}" rx="2">'
                    f"<title>{xml_escape(label)}: {xml_escape(item.name)}"
                    f" = {_fmt(value)}</title></rect>"
                )
        category_labels()
    elif chart_type in ("line", "area"):
        for s_index, item in enumerate(series):
            color = _color(item, s_index)
            points = []
            for i, value in enumerate(item.values):
                x = left + slot * (i + 0.5) if len(item.values) > 1 else (left + right) / 2
                points.append((x, y_pos(value), value, i))
            if chart_type == "area" and points:
                path = (
                    f"M {points[0][0]:.1f} {bottom:.1f} "
                    + " ".join(f"L {x:.1f} {y:.1f}" for x, y, _v, _i in points)
                    + f" L {points[-1][0]:.1f} {bottom:.1f} Z"
                )
                canvas.add(f'<path d="{path}" fill="{color}" fill-opacity="0.35"/>')
            polyline = " ".join(f"{x:.1f},{y:.1f}" for x, y, _v, _i in points)
            canvas.add(
                f'<polyline points="{polyline}" fill="none" stroke="{color}" stroke-width="2.5"/>'
            )
            for x, y, value, i in points:
                label = labels[i] if i < len(labels) else str(i + 1)
                canvas.add(
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{color}">'
                    f"<title>{xml_escape(label)}: {xml_escape(item.name)}"
                    f" = {_fmt(value)}</title></circle>"
                )
        category_labels()
    elif chart_type in ("scatter", "bubble"):
        xs = [x for s in series for x in (s.xs or [])]
        x_low, x_high = _axis_bounds(ChartSpec(options={}), xs, include_zero=False)
        for tick in _nice_ticks(x_low, x_high):
            x = left + (tick - x_low) / (x_high - x_low) * (right - left)
            canvas.text_el(x, bottom + 18, _fmt(tick), size=11, color=canvas.muted)
        max_size = max([v for s in series for v in (s.sizes or [])] or [1.0])
        for s_index, item in enumerate(series):
            color = _color(item, s_index)
            for i, value in enumerate(item.values):
                x_value = item.xs[i] if item.xs and i < len(item.xs) else i
                x = left + (x_value - x_low) / (x_high - x_low) * (right - left)
                radius = 5.0
                if item.sizes and i < len(item.sizes) and max_size > 0:
                    radius = 4 + 14 * math.sqrt(abs(item.sizes[i]) / max_size)
                canvas.add(
                    f'<circle cx="{x:.1f}" cy="{y_pos(value):.1f}" r="{radius:.1f}" '
                    f'fill="{color}" fill-opacity="0.75">'
                    f"<title>{xml_escape(item.name)}: ({_fmt(x_value)}, "
                    f"{_fmt(value)})</title></circle>"
                )

    if len(series) > 1 or chart_type in ("pie", "donut"):
        canvas.legend(
            [(item.name, _color(item, i)) for i, item in enumerate(series)],
            left,
            spec.height - 34,
        )
    return canvas.render([])


def _pie(spec: ChartSpec, labels: list[str], series: list[_Series]) -> str:
    canvas = _Canvas(spec)
    values = series[0].values if series else []
    total = sum(v for v in values if v > 0) or 1.0
    cx, cy = spec.width * 0.38, spec.height * 0.54
    radius = min(spec.width, spec.height) * 0.34
    inner = radius * 0.55 if spec.type == "donut" else 0.0
    angle = -90.0
    for i, value in enumerate(values):
        sweep = 360.0 * max(value, 0.0) / total
        if sweep <= 0:
            continue
        start, end = math.radians(angle), math.radians(angle + sweep)
        large = 1 if sweep > 180 else 0
        x1, y1 = cx + radius * math.cos(start), cy + radius * math.sin(start)
        x2, y2 = cx + radius * math.cos(end), cy + radius * math.sin(end)
        color = PALETTE[i % len(PALETTE)]
        label = labels[i] if i < len(labels) else str(i + 1)
        percent = 100.0 * value / total
        if inner:
            ix1, iy1 = cx + inner * math.cos(end), cy + inner * math.sin(end)
            ix2, iy2 = cx + inner * math.cos(start), cy + inner * math.sin(start)
            path = (
                f"M {x1:.1f} {y1:.1f} A {radius:.1f} {radius:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} "
                f"L {ix1:.1f} {iy1:.1f} A {inner:.1f} {inner:.1f} 0 {large} 0 {ix2:.1f} {iy2:.1f} Z"
            )
        elif sweep >= 359.99:
            path = (
                f"M {cx - radius:.1f} {cy:.1f} A {radius:.1f} {radius:.1f} 0 1 1 "
                f"{cx + radius:.1f} {cy:.1f} A {radius:.1f} {radius:.1f} 0 1 1 "
                f"{cx - radius:.1f} {cy:.1f} Z"
            )
        else:
            path = (
                f"M {cx:.1f} {cy:.1f} L {x1:.1f} {y1:.1f} "
                f"A {radius:.1f} {radius:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} Z"
            )
        canvas.add(
            f'<path d="{path}" fill="{color}" stroke="{canvas.bg}" stroke-width="2">'
            f"<title>{xml_escape(label)}: {_fmt(value)} ({percent:.1f}%)</title></path>"
        )
        mid = math.radians(angle + sweep / 2)
        label_radius = (radius + inner) / 2 if inner else radius * 0.65
        if sweep > 12:
            canvas.text_el(
                cx + label_radius * math.cos(mid),
                cy + label_radius * math.sin(mid) + 4,
                f"{percent:.0f}%",
                size=12,
                color="#FFFFFF",
                bold=True,
            )
        angle += sweep
    legend_x = spec.width * 0.68
    legend_y = spec.height * 0.3
    for i, value in enumerate(values):
        label = labels[i] if i < len(labels) else str(i + 1)
        canvas.add(
            f'<rect x="{legend_x:.1f}" y="{legend_y + i * 24 - 10:.1f}" width="12" '
            f'height="12" rx="2" fill="{PALETTE[i % len(PALETTE)]}"/>'
        )
        canvas.text_el(
            legend_x + 18,
            legend_y + i * 24,
            f"{label} ({_fmt(value)})",
            size=12,
            anchor="start",
        )
    return canvas.render([])


def _heatmap(spec: ChartSpec, labels: list[str], series: list[_Series]) -> str:
    canvas = _Canvas(spec)
    records = _records(spec.data)
    row_labels = [item.name for item in series]
    if records is not None and spec.x and spec.y:
        # Long form: x categories, y categories, value column.
        value_column = spec.options.get("value") or next(
            (c for c in records[0] if c not in (spec.x, spec.y)), None
        )
        x_values: list[str] = []
        y_values: list[str] = []
        lookup: dict[tuple[str, str], float] = {}
        for row in records:
            x_label, y_label = str(row.get(spec.x)), str(row.get(spec.y))
            if x_label not in x_values:
                x_values.append(x_label)
            if y_label not in y_values:
                y_values.append(y_label)
            lookup[(y_label, x_label)] = _number(row.get(value_column) if value_column else None)
        labels = x_values
        row_labels = y_values
        series = [
            _Series(y_label, [lookup.get((y_label, x_label), 0.0) for x_label in x_values])
            for y_label in y_values
        ]
    values = [v for item in series for v in item.values]
    low, high = (min(values), max(values)) if values else (0.0, 1.0)
    left, top = 110.0, 64.0 if spec.title else 40.0
    cell_w = (spec.width - left - 30) / max(len(labels), 1)
    cell_h = (spec.height - top - 60) / max(len(series), 1)
    for r, item in enumerate(series):
        canvas.text_el(left - 8, top + cell_h * (r + 0.5) + 4, row_labels[r], size=11, anchor="end")
        for c, value in enumerate(item.values):
            intensity = 0.15 + 0.85 * ((value - low) / (high - low) if high > low else 0.5)
            canvas.add(
                f'<rect x="{left + cell_w * c:.1f}" y="{top + cell_h * r:.1f}" '
                f'width="{cell_w - 2:.1f}" height="{cell_h - 2:.1f}" rx="3" '
                f'fill="#6366F1" fill-opacity="{intensity:.2f}">'
                f"<title>{xml_escape(row_labels[r])} / "
                f"{xml_escape(labels[c] if c < len(labels) else str(c))}: "
                f"{_fmt(value)}</title></rect>"
            )
            canvas.text_el(
                left + cell_w * (c + 0.5),
                top + cell_h * (r + 0.5) + 4,
                _fmt(value),
                size=11,
                color="#FFFFFF",
            )
    for c, label in enumerate(labels):
        canvas.text_el(
            left + cell_w * (c + 0.5),
            top + cell_h * len(series) + 20,
            label,
            size=11,
            color=canvas.muted,
        )
    return canvas.render([])


def _radar(spec: ChartSpec, labels: list[str], series: list[_Series]) -> str:
    canvas = _Canvas(spec)
    cx, cy = spec.width / 2, spec.height * 0.55
    radius = min(spec.width, spec.height) * 0.34
    count = max(len(labels), 3)
    high = max([v for item in series for v in item.values] or [1.0]) or 1.0
    for ring in (0.25, 0.5, 0.75, 1.0):
        points = []
        for i in range(count):
            angle = math.radians(-90 + 360 * i / count)
            points.append(
                f"{cx + radius * ring * math.cos(angle):.1f},"
                f"{cy + radius * ring * math.sin(angle):.1f}"
            )
        canvas.add(f'<polygon points="{" ".join(points)}" fill="none" stroke="{canvas.grid}"/>')
    for i, label in enumerate(labels):
        angle = math.radians(-90 + 360 * i / count)
        canvas.add(
            f'<line x1="{cx}" y1="{cy}" x2="{cx + radius * math.cos(angle):.1f}" '
            f'y2="{cy + radius * math.sin(angle):.1f}" stroke="{canvas.grid}"/>'
        )
        canvas.text_el(
            cx + (radius + 24) * math.cos(angle),
            cy + (radius + 24) * math.sin(angle) + 4,
            label,
            size=12,
        )
    for s_index, item in enumerate(series):
        color = _color(item, s_index)
        points = []
        for i, value in enumerate(item.values):
            angle = math.radians(-90 + 360 * i / count)
            distance = radius * max(value, 0.0) / high
            points.append(
                f"{cx + distance * math.cos(angle):.1f},{cy + distance * math.sin(angle):.1f}"
            )
        canvas.add(
            f'<polygon points="{" ".join(points)}" fill="{color}" fill-opacity="0.3" '
            f'stroke="{color}" stroke-width="2">'
            f"<title>{xml_escape(item.name)}</title></polygon>"
        )
    canvas.legend(
        [(item.name, _color(item, i)) for i, item in enumerate(series)],
        64,
        spec.height - 24,
    )
    return canvas.render([])


def _candlestick(spec: ChartSpec, labels: list[str], series: list[_Series]) -> str:
    canvas = _Canvas(spec)
    records = _records(spec.data) or []
    candles: list[tuple[str, float, float, float, float]] = []
    for i, row in enumerate(records):
        label = str(row.get(spec.x or "date", labels[i] if i < len(labels) else i + 1))
        candles.append(
            (
                label,
                _number(row.get("open")),
                _number(row.get("high")),
                _number(row.get("low")),
                _number(row.get("close")),
            )
        )
    if not candles and series:
        values = series[0].values
        candles = [
            (labels[i] if i < len(labels) else str(i + 1), v, v, v, v) for i, v in enumerate(values)
        ]
    left, right = 64.0, spec.width - 24.0
    top = 56.0 if spec.title else 32.0
    bottom = spec.height - 56.0
    lows = [c[3] for c in candles] or [0.0]
    highs = [c[2] for c in candles] or [1.0]
    low, high = min(lows), max(highs)
    if low == high:
        high = low + 1
    padding = (high - low) * 0.08
    low -= padding
    high += padding

    def y_pos(value: float) -> float:
        return bottom - (value - low) / (high - low) * (bottom - top)

    for tick in _nice_ticks(low, high):
        y = y_pos(tick)
        canvas.add(
            f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="{canvas.grid}"/>'
        )
        canvas.text_el(left - 8, y + 4, _fmt(tick), size=11, anchor="end", color=canvas.muted)
    slot = (right - left) / max(len(candles), 1)
    for i, (label, open_, high_, low_, close) in enumerate(candles):
        x = left + slot * (i + 0.5)
        color = "#22C55E" if close >= open_ else "#EF4444"
        canvas.add(
            f'<line x1="{x:.1f}" y1="{y_pos(high_):.1f}" x2="{x:.1f}" y2="{y_pos(low_):.1f}" '
            f'stroke="{color}" stroke-width="1.5"/>'
        )
        body_top, body_bottom = y_pos(max(open_, close)), y_pos(min(open_, close))
        canvas.add(
            f'<rect x="{x - slot * 0.3:.1f}" y="{body_top:.1f}" width="{slot * 0.6:.1f}" '
            f'height="{max(body_bottom - body_top, 1.5):.1f}" fill="{color}">'
            f"<title>{xml_escape(label)}: O {_fmt(open_)} H {_fmt(high_)} "
            f"L {_fmt(low_)} C {_fmt(close)}</title></rect>"
        )
        canvas.text_el(x, bottom + 18, label, size=10, color=canvas.muted)
    return canvas.render([])


def _treemap(spec: ChartSpec, labels: list[str], series: list[_Series]) -> str:
    canvas = _Canvas(spec)
    values = series[0].values if series else []
    items = sorted(
        [(labels[i] if i < len(labels) else str(i + 1), max(v, 0.0)) for i, v in enumerate(values)],
        key=lambda item: -item[1],
    )
    total = sum(v for _label, v in items) or 1.0
    top = 56.0 if spec.title else 24.0
    rect = (24.0, top, spec.width - 48.0, spec.height - top - 24.0)

    # Deterministic palette assignment by sorted position.
    ordered = [(label, value) for label, value in items if value > 0]
    palette_index = {label: i for i, (label, _v) in enumerate(ordered)}

    def layout_colored(
        entries: list[tuple[str, float]], x: float, y: float, w: float, h: float
    ) -> None:
        if not entries:
            return
        if len(entries) == 1:
            label, value = entries[0]
            color = PALETTE[palette_index.get(label, 0) % len(PALETTE)]
            canvas.add(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w - 2, 1):.1f}" '
                f'height="{max(h - 2, 1):.1f}" rx="4" fill="{color}">'
                f"<title>{xml_escape(label)}: {_fmt(value)} "
                f"({100 * value / total:.1f}%)</title></rect>"
            )
            if w > 56 and h > 30:
                canvas.text_el(x + w / 2, y + h / 2, label, size=12, color="#FFFFFF", bold=True)
                canvas.text_el(x + w / 2, y + h / 2 + 16, _fmt(value), size=11, color="#FFFFFF")
            return
        subtotal = sum(v for _label, v in entries) or 1.0
        running = 0.0
        split = 1
        for i, (_label, value) in enumerate(entries):
            running += value
            if running >= subtotal / 2:
                split = i + 1
                break
        split = min(max(split, 1), len(entries) - 1)
        first, rest = entries[:split], entries[split:]
        fraction = sum(v for _label, v in first) / subtotal
        if w >= h:
            layout_colored(first, x, y, w * fraction, h)
            layout_colored(rest, x + w * fraction, y, w * (1 - fraction), h)
        else:
            layout_colored(first, x, y, w, h * fraction)
            layout_colored(rest, x, y + h * fraction, w, h * (1 - fraction))

    layout_colored(ordered, *rect)
    return canvas.render([])


def render_chart(
    spec_or_type: ChartSpec | str,
    data: Any = None,
    **kwargs: Any,
) -> str:
    """Render a chart to an SVG string.

    Accepts a :class:`ChartSpec` or a type name plus ``data=`` and spec
    keyword arguments (``title``, ``x``, ``y``, ``series``, ``theme``,
    ``width``, ``height``, ``options``).
    """
    if isinstance(spec_or_type, ChartSpec):
        spec = spec_or_type
        if data is not None:
            spec = ChartSpec(
                type=spec.type,
                title=spec.title,
                data=data,
                x=spec.x,
                y=spec.y,
                series=spec.series,
                theme=spec.theme,
                width=spec.width,
                height=spec.height,
                options={**spec.options, **kwargs.pop("options", {})},
            )
        for key, value in kwargs.items():
            setattr(spec, key, value)
    else:
        spec = ChartSpec(type=str(spec_or_type), data=data, **kwargs)
    chart_type = spec.type.lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "column": "bar",
        "horizontal_bar": "hbar",
        "doughnut": "donut",
        "grouped": "grouped_bar",
        "stacked": "stacked_bar",
        "candle": "candlestick",
    }
    chart_type = aliases.get(chart_type, chart_type)
    if chart_type not in CHART_TYPES:
        raise ValueError(f"unknown chart type {spec.type!r}; expected one of {CHART_TYPES}")
    spec = ChartSpec(
        type=chart_type,
        title=spec.title,
        data=spec.data,
        x=spec.x,
        y=spec.y,
        series=spec.series,
        theme=spec.theme,
        width=spec.width,
        height=spec.height,
        options=spec.options,
    )
    if chart_type == "histogram":
        labels, series = _histogram_series(spec)
        return _cartesian(spec, labels, series)
    labels, series = _normalize(spec)
    if chart_type in ("pie", "donut"):
        return _pie(spec, labels, series)
    if chart_type == "heatmap":
        return _heatmap(spec, labels, series)
    if chart_type == "radar":
        return _radar(spec, labels, series)
    if chart_type == "candlestick":
        return _candlestick(spec, labels, series)
    if chart_type == "treemap":
        return _treemap(spec, labels, series)
    return _cartesian(spec, labels, series)


def _histogram_series(spec: ChartSpec) -> tuple[list[str], list[_Series]]:
    bins = int(spec.options.get("bins", 10))
    records = _records(spec.data)
    if records is not None:
        column = (
            spec.y
            or spec.x
            or next((c for c in records[0] if isinstance(records[0].get(c), (int, float))), None)
        )
        values = [_number(row.get(column) if column else None) for row in records]
        name = str(column or "Value")
    elif isinstance(spec.data, dict):
        key = spec.y or spec.x or next(iter(spec.data), None)
        values = [_number(v) for v in spec.data.get(key, [])] if key else []
        name = str(key or "Value")
    elif isinstance(spec.data, (list, tuple)):
        values = [_number(v) for v in spec.data]
        name = spec.y or "Value"
    else:
        values, name = [], "Value"
    if not values:
        return [], [_Series(name, [])]
    low, high = min(values), max(values)
    if low == high:
        return [_fmt(low)], [_Series(name, [float(len(values))])]
    width = (high - low) / bins
    counts = [0] * bins
    for value in values:
        counts[min(int((value - low) / width), bins - 1)] += 1
    labels = [f"{_fmt(low + i * width)}–{_fmt(low + (i + 1) * width)}" for i in range(bins)]
    return labels, [_Series(name, [float(c) for c in counts])]


# --------------------------------------------------------------------------
# Chart.js / ECharts config export
# --------------------------------------------------------------------------

_CHARTJS_TYPES = {
    "line": "line",
    "area": "line",
    "bar": "bar",
    "hbar": "bar",
    "grouped_bar": "bar",
    "stacked_bar": "bar",
    "pie": "pie",
    "donut": "doughnut",
    "scatter": "scatter",
    "bubble": "bubble",
    "histogram": "bar",
    "radar": "radar",
    "heatmap": "bar",
    "candlestick": "bar",
    "treemap": "bar",
}


def chartjs_config(spec: ChartSpec) -> dict[str, Any]:
    """Map a spec to a Chart.js configuration dict."""
    labels, series = _histogram_series(spec) if spec.type == "histogram" else _normalize(spec)
    chart_type = _CHARTJS_TYPES.get(spec.type, "bar")
    datasets: list[dict[str, Any]] = []
    for index, item in enumerate(series):
        color = _color(item, index)
        if chart_type in ("pie", "doughnut"):
            datasets.append(
                {
                    "label": item.name,
                    "data": item.values,
                    "backgroundColor": [PALETTE[i % len(PALETTE)] for i in range(len(item.values))],
                }
            )
        elif chart_type in ("scatter", "bubble"):
            points = []
            for i, value in enumerate(item.values):
                point: dict[str, Any] = {
                    "x": item.xs[i] if item.xs and i < len(item.xs) else i,
                    "y": value,
                }
                if chart_type == "bubble":
                    point["r"] = item.sizes[i] if item.sizes and i < len(item.sizes) else 5
                points.append(point)
            datasets.append(
                {"label": item.name, "data": points, "backgroundColor": color, "borderColor": color}
            )
        else:
            dataset: dict[str, Any] = {
                "label": item.name,
                "data": item.values,
                "backgroundColor": color,
                "borderColor": color,
            }
            if spec.type == "area":
                dataset["fill"] = True
            if spec.type == "stacked_bar":
                dataset["stack"] = "stack1"
            datasets.append(dataset)
    options: dict[str, Any] = {
        "responsive": True,
        "plugins": {
            "title": {"display": bool(spec.title), "text": spec.title or ""},
            "legend": {"display": len(series) > 1 or chart_type in ("pie", "doughnut")},
        },
    }
    if spec.type == "hbar":
        options["indexAxis"] = "y"
    if spec.type == "stacked_bar":
        options["scales"] = {"x": {"stacked": True}, "y": {"stacked": True}}
    if spec.options.get("y_scale") == "log":
        options.setdefault("scales", {})["y"] = {"type": "logarithmic"}
    return {
        "type": chart_type,
        "data": {"labels": labels, "datasets": datasets},
        "options": options,
    }


_ECHARTS_TYPES = {
    "line": "line",
    "area": "line",
    "bar": "bar",
    "hbar": "bar",
    "grouped_bar": "bar",
    "stacked_bar": "bar",
    "pie": "pie",
    "donut": "pie",
    "scatter": "scatter",
    "bubble": "scatter",
    "histogram": "bar",
    "radar": "radar",
    "heatmap": "heatmap",
    "candlestick": "candlestick",
    "treemap": "treemap",
}


def echarts_config(spec: ChartSpec) -> dict[str, Any]:
    """Map a spec to an Apache ECharts option dict."""
    labels, series = _histogram_series(spec) if spec.type == "histogram" else _normalize(spec)
    chart_type = _ECHARTS_TYPES.get(spec.type, "bar")
    config: dict[str, Any] = {
        "title": {"text": spec.title or ""},
        "tooltip": {"trigger": "item" if chart_type in ("pie", "treemap") else "axis"},
        "color": PALETTE,
        "legend": {"data": [item.name for item in series]},
    }
    if chart_type == "pie":
        item = series[0] if series else _Series("Value", [])
        config["series"] = [
            {
                "name": item.name,
                "type": "pie",
                "radius": ["45%", "70%"] if spec.type == "donut" else "65%",
                "data": [
                    {"name": labels[i] if i < len(labels) else str(i + 1), "value": value}
                    for i, value in enumerate(item.values)
                ],
            }
        ]
        return config
    if chart_type == "treemap":
        item = series[0] if series else _Series("Value", [])
        config["series"] = [
            {
                "type": "treemap",
                "data": [
                    {"name": labels[i] if i < len(labels) else str(i + 1), "value": value}
                    for i, value in enumerate(item.values)
                ],
            }
        ]
        return config
    if chart_type == "radar":
        high = max([v for item in series for v in item.values] or [1.0])
        config["radar"] = {"indicator": [{"name": label, "max": high} for label in labels]}
        config["series"] = [
            {
                "type": "radar",
                "data": [{"name": item.name, "value": item.values} for item in series],
            }
        ]
        return config
    if chart_type == "heatmap":
        data = [
            [c, r, value] for r, item in enumerate(series) for c, value in enumerate(item.values)
        ]
        values = [v for item in series for v in item.values] or [0.0, 1.0]
        config["xAxis"] = {"type": "category", "data": labels}
        config["yAxis"] = {"type": "category", "data": [item.name for item in series]}
        config["visualMap"] = {"min": min(values), "max": max(values), "calculable": True}
        config["series"] = [{"type": "heatmap", "data": data}]
        return config
    if chart_type == "candlestick":
        records = _records(spec.data) or []
        config["xAxis"] = {"type": "category", "data": labels}
        config["yAxis"] = {"scale": True}
        config["series"] = [
            {
                "type": "candlestick",
                "data": [
                    [
                        _number(row.get("open")),
                        _number(row.get("close")),
                        _number(row.get("low")),
                        _number(row.get("high")),
                    ]
                    for row in records
                ],
            }
        ]
        return config
    # Cartesian family.
    value_axis: dict[str, Any] = {"type": "value"}
    if spec.options.get("y_scale") == "log":
        value_axis["type"] = "log"
    if spec.type == "hbar":
        config["xAxis"] = value_axis
        config["yAxis"] = {"type": "category", "data": labels}
    elif chart_type == "scatter":
        config["xAxis"] = {"type": "value"}
        config["yAxis"] = value_axis
    else:
        config["xAxis"] = {"type": "category", "data": labels}
        config["yAxis"] = value_axis
    echarts_series: list[dict[str, Any]] = []
    for item in series:
        entry: dict[str, Any] = {"name": item.name, "type": chart_type}
        if chart_type == "scatter":
            entry["data"] = [
                [item.xs[i] if item.xs and i < len(item.xs) else i, value]
                for i, value in enumerate(item.values)
            ]
            if spec.type == "bubble" and item.sizes:
                entry["symbolSize"] = "data[2]"
                entry["data"] = [
                    [
                        item.xs[i] if item.xs and i < len(item.xs) else i,
                        value,
                        item.sizes[i] if i < len(item.sizes) else 5,
                    ]
                    for i, value in enumerate(item.values)
                ]
        else:
            entry["data"] = item.values
        if spec.type == "area":
            entry["areaStyle"] = {}
        if spec.type == "stacked_bar":
            entry["stack"] = "total"
        echarts_series.append(entry)
    config["series"] = echarts_series
    return config


__all__ = [
    "CHART_TYPES",
    "DARK_BG",
    "LIGHT_BG",
    "PALETTE",
    "ChartSpec",
    "chartjs_config",
    "echarts_config",
    "render_chart",
]
