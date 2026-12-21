"""File formats: XLSX (OOXML), ODS, CSV/TSV, JSON, HTML, Markdown.

Everything is stdlib-only.  Imports are hardened: zip entry count / total
uncompressed size / compression-ratio limits, input size limits, and XML
parsing that rejects DOCTYPE/ENTITY declarations (XXE / billion-laughs).
CSV writes escape formula-injection prefixes in string cells.
"""

from __future__ import annotations

import csv
import html
import io
import json
import re
import zipfile
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from spanstack_data.formula import (
    ERROR_CODES,
    column_to_letter,
    datetime_to_serial,
    letter_to_column,
    make_address,
    parse_range_ref,
    parse_ref,
    quote_sheet,
    serial_to_datetime,
)
from spanstack_data.table import Table
from spanstack_data.workbook import CellStyle, Sheet, Workbook

MAX_INPUT_BYTES = 50_000_000
MAX_ZIP_ENTRIES = 1000
MAX_UNCOMPRESSED_BYTES = 100_000_000
MAX_COMPRESSION_RATIO = 100
_RATIO_MIN_BYTES = 50_000


def _check_zip(archive: zipfile.ZipFile) -> None:
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ValueError(f"archive has too many entries ({len(infos)} > {MAX_ZIP_ENTRIES})")
    total = 0
    for info in infos:
        total += info.file_size
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("archive uncompressed size exceeds limit")
        if (
            info.file_size > _RATIO_MIN_BYTES
            and info.compress_size > 0
            and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO
        ):
            raise ValueError(f"suspicious compression ratio for {info.filename!r}")


def _safe_xml(data: bytes) -> ET.Element:
    lowered = data[:200_000].lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise ValueError("XML with DOCTYPE/ENTITY declarations is rejected")
    if len(data) > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("XML part exceeds size limit")
    return ET.fromstring(data)


def _read_source_bytes(source: Any) -> bytes:
    if isinstance(source, (bytes, bytearray)):
        data = bytes(source)
    elif isinstance(source, (str, Path)):
        data = Path(source).read_bytes()
    elif hasattr(source, "read"):
        raw = source.read()
        data = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
    else:
        raise TypeError(f"unsupported source type {type(source).__name__}")
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("input exceeds size limit")
    return data


def _attr(value: Any) -> str:
    return xml_escape(str(value), {'"': "&quot;"})


# --------------------------------------------------------------------------
# XLSX writing
# --------------------------------------------------------------------------

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


def _normalize_color(color: str | None) -> str | None:
    if not color:
        return None
    text = color.lstrip("#").upper()
    if len(text) == 6:
        return "FF" + text
    if len(text) == 8:
        return text
    return None


class _StyleTable:
    """Collects fonts/fills/numFmts/cellXfs for the styles part."""

    def __init__(self) -> None:
        self.fonts: list[tuple[bool, bool, str | None, float | None, str | None]] = [
            (False, False, None, None, None)
        ]
        self.fills: list[str | None] = [None, "gray125"]  # required defaults
        self.num_fmts: dict[str, int] = {}
        self.xfs: list[tuple[int, int, int, str | None]] = [(0, 0, 0, None)]
        self._cache: dict[tuple[Any, ...], int] = {}

    def index_for(self, style: CellStyle | None, value: Any) -> int:
        number_format = style.number_format if style else None
        if number_format is None and isinstance(value, datetime):
            number_format = "yyyy-mm-dd hh:mm:ss"
        elif number_format is None and isinstance(value, date):
            number_format = "yyyy-mm-dd"
        if style is None and number_format is None:
            return 0
        style = style or CellStyle()
        key = (
            style.bold,
            style.italic,
            _normalize_color(style.color),
            _normalize_color(style.fill),
            number_format,
            str(style.alignment),
            style.font_size,
            style.font_name,
        )
        if key in self._cache:
            return self._cache[key]
        font = (style.bold, style.italic, key[2], style.font_size, style.font_name)
        if font not in self.fonts:
            self.fonts.append(font)
        font_id = self.fonts.index(font)
        fill = key[3]
        if fill not in self.fills:
            self.fills.append(fill)
        fill_id = self.fills.index(fill)
        num_fmt_id = 0
        if number_format:
            if number_format not in self.num_fmts:
                self.num_fmts[number_format] = 164 + len(self.num_fmts)
            num_fmt_id = self.num_fmts[number_format]
        alignment = None
        if isinstance(style.alignment, str):
            alignment = style.alignment
        elif isinstance(style.alignment, dict):
            alignment = style.alignment.get("horizontal")
        xf = (num_fmt_id, font_id, fill_id, alignment)
        if xf not in self.xfs:
            self.xfs.append(xf)
        index = self.xfs.index(xf)
        self._cache[key] = index
        return index

    def to_xml(self) -> str:
        parts = [f'<styleSheet xmlns="{_MAIN_NS}">']
        if self.num_fmts:
            parts.append(f'<numFmts count="{len(self.num_fmts)}">')
            for fmt, fmt_id in self.num_fmts.items():
                parts.append(f'<numFmt numFmtId="{fmt_id}" formatCode="{_attr(fmt)}"/>')
            parts.append("</numFmts>")
        parts.append(f'<fonts count="{len(self.fonts)}">')
        for bold, italic, color, size, name in self.fonts:
            inner = ""
            if bold:
                inner += "<b/>"
            if italic:
                inner += "<i/>"
            inner += f'<sz val="{size or 11}"/>'
            if color:
                inner += f'<color rgb="{color}"/>'
            inner += f'<name val="{_attr(name or "Calibri")}"/>'
            parts.append(f"<font>{inner}</font>")
        parts.append("</fonts>")
        parts.append(f'<fills count="{len(self.fills)}">')
        for fill in self.fills:
            if fill is None:
                parts.append('<fill><patternFill patternType="none"/></fill>')
            elif fill == "gray125":
                parts.append('<fill><patternFill patternType="gray125"/></fill>')
            else:
                parts.append(
                    '<fill><patternFill patternType="solid">'
                    f'<fgColor rgb="{fill}"/><bgColor rgb="{fill}"/>'
                    "</patternFill></fill>"
                )
        parts.append("</fills>")
        parts.append('<borders count="1"><border/></borders>')
        parts.append(
            '<cellStyleXfs count="1">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        )
        parts.append(f'<cellXfs count="{len(self.xfs)}">')
        for num_fmt_id, font_id, fill_id, alignment in self.xfs:
            attrs = (
                f'numFmtId="{num_fmt_id}" fontId="{font_id}" '
                f'fillId="{fill_id}" borderId="0" xfId="0"'
            )
            if num_fmt_id:
                attrs += ' applyNumberFormat="1"'
            if font_id:
                attrs += ' applyFont="1"'
            if fill_id > 1:
                attrs += ' applyFill="1"'
            if alignment:
                parts.append(
                    f'<xf {attrs} applyAlignment="1">'
                    f'<alignment horizontal="{_attr(alignment)}"/></xf>'
                )
            else:
                parts.append(f"<xf {attrs}/>")
        parts.append("</cellXfs>")
        parts.append(
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        )
        parts.append("</styleSheet>")
        return "".join(parts)


def dumps_xlsx(workbook: Workbook) -> bytes:
    """Serialize a workbook to XLSX (OOXML) bytes."""
    workbook.recalculate()
    sheets = workbook.sheets or [workbook.add_sheet()]
    shared: list[str] = []
    shared_index: dict[str, int] = {}
    styles = _StyleTable()

    def shared_id(text: str) -> int:
        if text not in shared_index:
            shared_index[text] = len(shared)
            shared.append(text)
        return shared_index[text]

    sheet_xmls: list[str] = []
    sheet_rels: list[str | None] = []
    for sheet in sheets:
        rows: dict[int, list[str]] = {}
        hyperlinks: list[tuple[str, str]] = []
        for address in sorted(sheet.cells, key=lambda a: parse_ref(a)):
            cell = sheet.cells[address]
            if cell.value is None and not cell.formula and cell.style is None:
                continue
            computed = cell._computed
            style_index = styles.index_for(cell.style, computed)
            attrs = f'r="{address}"'
            if style_index:
                attrs += f' s="{style_index}"'
            inner = ""
            if cell.formula:
                formula_text = cell.formula[1:] if cell.formula.startswith("=") else cell.formula
                inner += f"<f>{xml_escape(formula_text)}</f>"
                if isinstance(computed, bool):
                    attrs += ' t="b"'
                    inner += f"<v>{1 if computed else 0}</v>"
                elif isinstance(computed, (int, float)):
                    inner += f"<v>{computed!r}</v>"
                elif isinstance(computed, (datetime, date)):
                    inner += f"<v>{datetime_to_serial(computed)!r}</v>"
                elif isinstance(computed, str) and computed in ERROR_CODES:
                    attrs += ' t="e"'
                    inner += f"<v>{xml_escape(computed)}</v>"
                elif computed is not None:
                    attrs += ' t="str"'
                    inner += f"<v>{xml_escape(str(computed))}</v>"
            elif isinstance(cell.value, bool):
                attrs += ' t="b"'
                inner += f"<v>{1 if cell.value else 0}</v>"
            elif isinstance(cell.value, (int, float)):
                inner += f"<v>{cell.value!r}</v>"
            elif isinstance(cell.value, (datetime, date)):
                inner += f"<v>{datetime_to_serial(cell.value)!r}</v>"
            elif isinstance(cell.value, time):
                seconds = cell.value.hour * 3600 + cell.value.minute * 60 + cell.value.second
                inner += f"<v>{seconds / 86400!r}</v>"
            elif cell.value is not None:
                attrs += ' t="s"'
                inner += f"<v>{shared_id(str(cell.value))}</v>"
            rows.setdefault(cell.row, []).append(f"<c {attrs}>{inner}</c>")
            if cell.hyperlink:
                hyperlinks.append((address, cell.hyperlink))
        parts = [
            f'<worksheet xmlns="{_MAIN_NS}" xmlns:r="{_REL_NS}">',
            f'<dimension ref="{sheet.dimensions}"/>',
        ]
        if sheet.freeze_panes:
            row, column = parse_ref(sheet.freeze_panes)
            parts.append(
                '<sheetViews><sheetView workbookViewId="0">'
                f'<pane xSplit="{column - 1}" ySplit="{row - 1}" '
                f'topLeftCell="{sheet.freeze_panes}" activePane="bottomRight" state="frozen"/>'
                "</sheetView></sheetViews>"
            )
        else:
            parts.append('<sheetViews><sheetView workbookViewId="0"/></sheetViews>')
        if sheet.column_widths:
            parts.append("<cols>")
            for letter, width in sorted(sheet.column_widths.items()):
                index = letter_to_column(letter)
                parts.append(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>')
            parts.append("</cols>")
        parts.append("<sheetData>")
        for row_number in sorted(rows):
            height = sheet.row_heights.get(row_number)
            height_attr = f' ht="{height}" customHeight="1"' if height else ""
            parts.append(f'<row r="{row_number}"{height_attr}>{"".join(rows[row_number])}</row>')
        parts.append("</sheetData>")
        if sheet.merged_cells:
            parts.append(f'<mergeCells count="{len(sheet.merged_cells)}">')
            for merged in sheet.merged_cells:
                parts.append(f'<mergeCell ref="{merged}"/>')
            parts.append("</mergeCells>")
        if hyperlinks:
            parts.append("<hyperlinks>")
            for i, (address, _url) in enumerate(hyperlinks, start=1):
                parts.append(f'<hyperlink ref="{address}" r:id="rId{i}"/>')
            parts.append("</hyperlinks>")
            rel_parts = [f'<Relationships xmlns="{_PKG_REL_NS}">']
            for i, (_address, url) in enumerate(hyperlinks, start=1):
                rel_parts.append(
                    f'<Relationship Id="rId{i}" '
                    f'Type="{_REL_NS}/hyperlink" Target="{_attr(url)}" TargetMode="External"/>'
                )
            rel_parts.append("</Relationships>")
            sheet_rels.append("".join(rel_parts))
        else:
            sheet_rels.append(None)
        parts.append("</worksheet>")
        sheet_xmls.append("".join(parts))

    workbook_parts = [f'<workbook xmlns="{_MAIN_NS}" xmlns:r="{_REL_NS}"><sheets>']
    for i, sheet in enumerate(sheets, start=1):
        workbook_parts.append(f'<sheet name="{_attr(sheet.name)}" sheetId="{i}" r:id="rId{i}"/>')
    workbook_parts.append("</sheets>")
    if workbook.named_ranges:
        workbook_parts.append("<definedNames>")
        for name, ref in workbook.named_ranges.items():
            workbook_parts.append(
                f'<definedName name="{_attr(name)}">{xml_escape(ref)}</definedName>'
            )
        workbook_parts.append("</definedNames>")
    workbook_parts.append("</workbook>")

    rel_parts = [f'<Relationships xmlns="{_PKG_REL_NS}">']
    for i in range(1, len(sheets) + 1):
        rel_parts.append(
            f'<Relationship Id="rId{i}" Type="{_REL_NS}/worksheet" '
            f'Target="worksheets/sheet{i}.xml"/>'
        )
    next_id = len(sheets) + 1
    rel_parts.append(
        f'<Relationship Id="rId{next_id}" Type="{_REL_NS}/styles" Target="styles.xml"/>'
    )
    if shared:
        rel_parts.append(
            f'<Relationship Id="rId{next_id + 1}" Type="{_REL_NS}/sharedStrings" '
            'Target="sharedStrings.xml"/>'
        )
    rel_parts.append("</Relationships>")

    content_types = [
        f'<Types xmlns="{_CT_NS}">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats'
        '-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for i in range(1, len(sheets) + 1):
        content_types.append(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    if shared:
        content_types.append(
            '<Override PartName="/xl/sharedStrings.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        )
    content_types.append("</Types>")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "".join(content_types))
        archive.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{_PKG_REL_NS}">'
            f'<Relationship Id="rId1" Type="{_REL_NS}/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        archive.writestr("xl/workbook.xml", "".join(workbook_parts))
        archive.writestr("xl/_rels/workbook.xml.rels", "".join(rel_parts))
        archive.writestr("xl/styles.xml", styles.to_xml())
        if shared:
            items = "".join(
                f'<si><t xml:space="preserve">{xml_escape(text)}</t></si>' for text in shared
            )
            archive.writestr(
                "xl/sharedStrings.xml",
                f'<sst xmlns="{_MAIN_NS}" count="{len(shared)}" '
                f'uniqueCount="{len(shared)}">{items}</sst>',
            )
        for i, sheet_xml in enumerate(sheet_xmls, start=1):
            archive.writestr(f"xl/worksheets/sheet{i}.xml", sheet_xml)
            rels = sheet_rels[i - 1]
            if rels:
                archive.writestr(f"xl/worksheets/_rels/sheet{i}.xml.rels", rels)
    return buffer.getvalue()


# --------------------------------------------------------------------------
# XLSX reading
# --------------------------------------------------------------------------

_BUILTIN_DATE_FORMATS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | {50, 57}
_BUILTIN_FORMATS = {
    1: "0",
    2: "0.00",
    3: "#,##0",
    4: "#,##0.00",
    9: "0%",
    10: "0.00%",
    14: "yyyy-mm-dd",
    22: "yyyy-mm-dd hh:mm:ss",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local(child.tag) == name]


def _child(element: ET.Element, name: str) -> ET.Element | None:
    for child in element:
        if _local(child.tag) == name:
            return child
    return None


def _descendants(element: ET.Element, name: str) -> list[ET.Element]:
    return [node for node in element.iter() if _local(node.tag) == name]


def _parse_xlsx_styles(archive: zipfile.ZipFile) -> list[CellStyle | None]:
    if "xl/styles.xml" not in archive.namelist():
        return []
    root = _safe_xml(archive.read("xl/styles.xml"))
    custom_formats: dict[int, str] = {}
    num_fmts = _child(root, "numFmts")
    if num_fmts is not None:
        for fmt in _children(num_fmts, "numFmt"):
            custom_formats[int(fmt.get("numFmtId", "0"))] = fmt.get("formatCode", "")
    fonts: list[tuple[bool, bool, str | None, float | None, str | None]] = []
    fonts_el = _child(root, "fonts")
    if fonts_el is not None:
        for font in _children(fonts_el, "font"):
            color_el = _child(font, "color")
            rgb = color_el.get("rgb") if color_el is not None else None
            size_el = _child(font, "sz")
            name_el = _child(font, "name")
            fonts.append(
                (
                    _child(font, "b") is not None,
                    _child(font, "i") is not None,
                    ("#" + rgb[-6:]) if rgb and len(rgb) >= 6 else None,
                    float(size_el.get("val", "11")) if size_el is not None else None,
                    name_el.get("val") if name_el is not None else None,
                )
            )
    fills: list[str | None] = []
    fills_el = _child(root, "fills")
    if fills_el is not None:
        for fill in _children(fills_el, "fill"):
            pattern = _child(fill, "patternFill")
            color = None
            if pattern is not None and pattern.get("patternType") == "solid":
                fg = _child(pattern, "fgColor")
                rgb = fg.get("rgb") if fg is not None else None
                if rgb and len(rgb) >= 6:
                    color = "#" + rgb[-6:]
            fills.append(color)
    styles: list[CellStyle | None] = []
    cell_xfs = _child(root, "cellXfs")
    if cell_xfs is not None:
        for xf in _children(cell_xfs, "xf"):
            num_fmt_id = int(xf.get("numFmtId", "0"))
            font_id = int(xf.get("fontId", "0"))
            fill_id = int(xf.get("fillId", "0"))
            bold, italic, color, size, name = (
                fonts[font_id] if font_id < len(fonts) else (False, False, None, None, None)
            )
            alignment_el = _child(xf, "alignment")
            alignment = alignment_el.get("horizontal") if alignment_el is not None else None
            style = CellStyle(
                number_format=custom_formats.get(num_fmt_id) or _BUILTIN_FORMATS.get(num_fmt_id),
                bold=bold,
                italic=italic,
                color=color,
                fill=fills[fill_id] if fill_id < len(fills) else None,
                alignment=alignment,
                font_size=size if size and size != 11 else None,
                font_name=name if name and name != "Calibri" else None,
            )
            styles.append(None if style.is_default() else style)
    return styles


def _is_date_format(style: CellStyle | None) -> bool:
    if style is None or not style.number_format:
        return False
    fmt = style.number_format.lower()
    if any(token in fmt for token in ("yyyy", "yy", "dd")):
        return True
    return bool(re.search(r"(^|[^a-z])m{1,4}([^a-z]|$)", fmt)) and any(c in fmt for c in "-/ ")


def loads_xlsx(data: bytes) -> Workbook:
    """Parse XLSX bytes into a :class:`Workbook`."""
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("input exceeds size limit")
    workbook = Workbook()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        _check_zip(archive)
        names = set(archive.namelist())
        if "xl/workbook.xml" not in names:
            raise ValueError("not an XLSX file (missing xl/workbook.xml)")
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = _safe_xml(archive.read("xl/sharedStrings.xml"))
            for item in _children(root, "si"):
                shared.append("".join(node.text or "" for node in _descendants(item, "t")))
        styles = _parse_xlsx_styles(archive)
        rels: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            root = _safe_xml(archive.read("xl/_rels/workbook.xml.rels"))
            for rel in root:
                target = rel.get("Target", "")
                if target.startswith("/"):
                    target = target.lstrip("/")
                elif not target.startswith("xl/"):
                    target = "xl/" + target
                rels[rel.get("Id", "")] = target
        workbook_root = _safe_xml(archive.read("xl/workbook.xml"))
        sheet_elements = _descendants(workbook_root, "sheet")
        for position, sheet_el in enumerate(sheet_elements, start=1):
            sheet_name = sheet_el.get("name") or f"Sheet{position}"
            rel_id = sheet_el.get(f"{{{_REL_NS}}}id") or sheet_el.get("r:id") or ""
            target = rels.get(rel_id, f"xl/worksheets/sheet{position}.xml")
            sheet = workbook.add_sheet(sheet_name)
            if target not in names:
                continue
            root = _safe_xml(archive.read(target))
            for pane in _descendants(root, "pane"):
                if pane.get("state") == "frozen" and pane.get("topLeftCell"):
                    sheet.freeze_panes = pane.get("topLeftCell")
            for col in _descendants(root, "col"):
                width = col.get("width")
                if width:
                    for index in range(int(col.get("min", "1")), int(col.get("max", "1")) + 1):
                        sheet.column_widths[column_to_letter(index)] = float(width)
            for row_el in _descendants(root, "row"):
                if row_el.get("ht"):
                    sheet.row_heights[int(row_el.get("r", "1"))] = float(row_el.get("ht", "0"))
            for cell_el in _descendants(root, "c"):
                address = cell_el.get("r")
                if not address:
                    continue
                style_index = cell_el.get("s")
                style = (
                    styles[int(style_index)]
                    if style_index is not None and int(style_index) < len(styles)
                    else None
                )
                cell_type = cell_el.get("t", "n")
                formula_el = _child(cell_el, "f")
                value_el = _child(cell_el, "v")
                raw = value_el.text if value_el is not None else None
                if formula_el is not None and formula_el.text:
                    cell = sheet.set(address, "=" + formula_el.text, style=style)
                elif cell_type == "inlineStr":
                    inline = _child(cell_el, "is")
                    text = (
                        "".join(node.text or "" for node in _descendants(inline, "t"))
                        if inline is not None
                        else ""
                    )
                    cell = sheet.set(address, text, style=style)
                elif raw is None:
                    if style is None:
                        continue
                    cell = sheet.set(address, None, style=style)
                elif cell_type == "s":
                    index = int(raw)
                    cell = sheet.set(
                        address, shared[index] if index < len(shared) else "", style=style
                    )
                elif cell_type == "b":
                    cell = sheet.set(address, raw in ("1", "true", "TRUE"), style=style)
                elif cell_type in ("str", "e"):
                    cell = sheet.set(address, raw, style=style)
                else:
                    try:
                        number = float(raw)
                    except ValueError:
                        cell = sheet.set(address, raw, style=style)
                    else:
                        if _is_date_format(style):
                            moment = serial_to_datetime(number)
                            value: Any = (
                                moment
                                if (moment.hour or moment.minute or moment.second)
                                else moment.date()
                            )
                            cell = sheet.set(address, value, style=style)
                        else:
                            cell = sheet.set(
                                address,
                                int(number) if number == int(number) else number,
                                style=style,
                            )
                del cell
            for merged in _descendants(root, "mergeCell"):
                if merged.get("ref"):
                    sheet.merge(merged.get("ref", ""))
            # Hyperlinks via the sheet's rels part.
            hyperlink_els = _descendants(root, "hyperlink")
            if hyperlink_els:
                rels_path = (
                    target.rsplit("/", 1)[0] + "/_rels/" + target.rsplit("/", 1)[1] + ".rels"
                )
                targets: dict[str, str] = {}
                if rels_path in names:
                    rel_root = _safe_xml(archive.read(rels_path))
                    for rel in rel_root:
                        targets[rel.get("Id", "")] = rel.get("Target", "")
                for link in hyperlink_els:
                    ref = link.get("ref")
                    rel_id = link.get(f"{{{_REL_NS}}}id") or ""
                    if ref and rel_id in targets and ref in sheet.cells:
                        sheet.cells[ref].hyperlink = targets[rel_id]
        for defined in _descendants(workbook_root, "definedName"):
            name = defined.get("name", "")
            if name and not name.startswith("_xlnm") and defined.text:
                workbook._named_ranges[name] = defined.text
    workbook._dirty = True
    return workbook


# --------------------------------------------------------------------------
# ODS writing / reading
# --------------------------------------------------------------------------

_ODS_NAMESPACES = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
    'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
    'xmlns:number="urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0"'
)


def _formula_to_ods(formula: str) -> str:
    """Convert '=SUM(A1:B2)+Sheet2!C1' to 'of:=SUM([.A1:.B2])+[Sheet2.C1]'."""
    text = formula[1:] if formula.startswith("=") else formula
    pattern = re.compile(
        r"(\"(?:[^\"]|\"\")*\")"
        r"|(?:('(?:[^']|'')*'|[A-Za-z_][A-Za-z0-9_.]*)!)?"
        r"(\$?[A-Za-z]{1,3}\$?[0-9]+)"
        r"(?:\s*:\s*(?:(?:'(?:[^']|'')*'|[A-Za-z_][A-Za-z0-9_.]*)!)?"
        r"(\$?[A-Za-z]{1,3}\$?[0-9]+))?"
        r"(?![A-Za-z0-9_(])"
    )

    def replace(match: re.Match[str]) -> str:
        if match.group(1):
            return match.group(1)
        sheet = match.group(2)
        first, second = match.group(3), match.group(4)
        prefix = f"{sheet.strip(chr(39))}." if sheet else "."
        if second:
            return f"[{prefix}{first}:{prefix}{second}]"
        return f"[{prefix}{first}]"

    return "of:=" + pattern.sub(replace, text)


def _formula_from_ods(formula: str) -> str:
    text = formula
    for prefix in ("of:=", "oooc:=", "msoxl:=", "of:", "="):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break

    def replace(match: re.Match[str]) -> str:
        inner = match.group(1)
        parts = inner.split(":")
        converted: list[str] = []
        for part in parts:
            part = part.strip()
            if part.startswith("."):
                converted.append(part[1:])
            elif "." in part:
                sheet, ref = part.rsplit(".", 1)
                converted.append(f"{quote_sheet(sheet)}!{ref}")
            else:
                converted.append(part)
        return ":".join(converted)

    text = re.sub(r"\[([^\]]+)\]", replace, text)
    # ODS argument separator is ';' outside strings.
    out: list[str] = []
    in_string = False
    for ch in text:
        if ch == '"':
            in_string = not in_string
        out.append("," if ch == ";" and not in_string else ch)
    return "=" + "".join(out)


def dumps_ods(workbook: Workbook) -> bytes:
    """Serialize a workbook to ODS (OpenDocument Spreadsheet) bytes."""
    workbook.recalculate()
    sheets = workbook.sheets or [workbook.add_sheet()]
    style_defs: list[str] = []
    style_names: dict[tuple[Any, ...], str] = {}

    def style_name(style: CellStyle | None) -> str | None:
        if style is None or style.is_default():
            return None
        key = (style.bold, style.italic, style.color, style.fill, style.number_format)
        if key in style_names:
            return style_names[key]
        name = f"ce{len(style_names) + 1}"
        style_names[key] = name
        props = ""
        if style.bold:
            props += ' fo:font-weight="bold"'
        if style.italic:
            props += ' fo:font-style="italic"'
        if style.color:
            props += f' fo:color="{_attr(style.color)}"'
        cell_props = ""
        if style.fill:
            cell_props = f'<style:table-cell-properties fo:background-color="{_attr(style.fill)}"/>'
        style_defs.append(
            f'<style:style style:name="{name}" style:family="table-cell">'
            f"{cell_props}<style:text-properties{props}/></style:style>"
        )
        return name

    tables: list[str] = []
    for sheet in sheets:
        merged_starts: dict[str, tuple[int, int]] = {}
        covered: set[str] = set()
        for merged in sheet.merged_cells:
            _, r1, c1, r2, c2 = parse_range_ref(merged)
            merged_starts[make_address(r1, c1)] = (r2 - r1 + 1, c2 - c1 + 1)
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    if (r, c) != (r1, c1):
                        covered.add(make_address(r, c))
        rows_xml: list[str] = []
        for row in range(1, sheet.max_row + 1):
            cells_xml: list[str] = []
            for column in range(1, sheet.max_column + 1):
                address = make_address(row, column)
                if address in covered:
                    cells_xml.append("<table:covered-table-cell/>")
                    continue
                cell = sheet.cells.get(address)
                attrs = ""
                name = style_name(cell.style) if cell else None
                if name:
                    attrs += f' table:style-name="{name}"'
                if address in merged_starts:
                    row_span, col_span = merged_starts[address]
                    attrs += (
                        f' table:number-rows-spanned="{row_span}"'
                        f' table:number-columns-spanned="{col_span}"'
                    )
                value = cell._computed if cell else None
                if cell is not None and cell.formula:
                    attrs += f' table:formula="{_attr(_formula_to_ods(cell.formula))}"'
                if isinstance(value, bool):
                    attrs += (
                        f' office:value-type="boolean" office:boolean-value="{str(value).lower()}"'
                    )
                    text = str(value).upper()
                elif isinstance(value, (int, float)):
                    attrs += f' office:value-type="float" office:value="{value!r}"'
                    text = str(value)
                elif isinstance(value, (datetime, date)):
                    iso = value.isoformat()
                    attrs += f' office:value-type="date" office:date-value="{iso}"'
                    text = iso
                elif value is None:
                    cells_xml.append(f"<table:table-cell{attrs}/>")
                    continue
                else:
                    attrs += ' office:value-type="string"'
                    text = str(value)
                cells_xml.append(
                    f"<table:table-cell{attrs}><text:p>{xml_escape(text)}</text:p></table:table-cell>"
                )
            rows_xml.append(f"<table:table-row>{''.join(cells_xml)}</table:table-row>")
        tables.append(
            f'<table:table table:name="{_attr(sheet.name)}">{"".join(rows_xml)}</table:table>'
        )
    content = (
        f'<office:document-content {_ODS_NAMESPACES} office:version="1.2">'
        f"<office:automatic-styles>{''.join(style_defs)}</office:automatic-styles>"
        f"<office:body><office:spreadsheet>{''.join(tables)}</office:spreadsheet></office:body>"
        "</office:document-content>"
    )
    manifest = (
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.2">'
        '<manifest:file-entry manifest:full-path="/" '
        'manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        '<manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>'
        "</manifest:manifest>"
    )
    styles_xml = (
        f'<office:document-styles {_ODS_NAMESPACES} office:version="1.2">'
        "<office:styles/></office:document-styles>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        # The mimetype entry must be first and stored uncompressed.
        archive.writestr(
            zipfile.ZipInfo("mimetype"),
            "application/vnd.oasis.opendocument.spreadsheet",
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr("META-INF/manifest.xml", manifest)
        archive.writestr("content.xml", content)
        archive.writestr("styles.xml", styles_xml)
    return buffer.getvalue()


def loads_ods(data: bytes) -> Workbook:
    """Parse ODS bytes into a :class:`Workbook` (repeat rows/cols handled)."""
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("input exceeds size limit")
    workbook = Workbook()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        _check_zip(archive)
        if "content.xml" not in archive.namelist():
            raise ValueError("not an ODS file (missing content.xml)")
        root = _safe_xml(archive.read("content.xml"))
    ns = {
        "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
        "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
        "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    }

    def attr(element: ET.Element, prefix: str, name: str) -> str | None:
        return element.get(f"{{{ns[prefix]}}}{name}")

    for table_el in root.iter(f"{{{ns['table']}}}table"):
        sheet = workbook.add_sheet(attr(table_el, "table", "name") or "Sheet1")
        row_number = 0
        for row_el in table_el.iter(f"{{{ns['table']}}}table-row"):
            repeat_rows = int(attr(row_el, "table", "number-rows-repeated") or "1")
            cells = [
                child
                for child in row_el
                if _local(child.tag) in ("table-cell", "covered-table-cell")
            ]
            has_content = any(
                attr(c, "office", "value-type") or attr(c, "table", "formula") for c in cells
            )
            if not has_content:
                # Skip (but count) empty repeated rows, capped for safety.
                row_number += min(repeat_rows, 100_000)
                continue
            for _ in range(min(repeat_rows, 10_000)):
                row_number += 1
                column_number = 0
                for cell_el in cells:
                    repeat_cols = int(attr(cell_el, "table", "number-columns-repeated") or "1")
                    formula = attr(cell_el, "table", "formula")
                    value_type = attr(cell_el, "office", "value-type")
                    text = "".join(node.text or "" for node in cell_el.iter(f"{{{ns['text']}}}p"))
                    row_span = int(attr(cell_el, "table", "number-rows-spanned") or "1")
                    col_span = int(attr(cell_el, "table", "number-columns-spanned") or "1")
                    for _repeat in range(min(repeat_cols, 1000)):
                        column_number += 1
                        address = make_address(row_number, column_number)
                        if (row_span > 1 or col_span > 1) and _repeat == 0:
                            end = make_address(
                                row_number + row_span - 1, column_number + col_span - 1
                            )
                            sheet.merge(f"{address}:{end}")
                        if formula:
                            sheet.set(address, _formula_from_ods(formula))
                        elif value_type == "float":
                            raw = attr(cell_el, "office", "value") or "0"
                            number = float(raw)
                            sheet.set(address, int(number) if number == int(number) else number)
                        elif value_type == "boolean":
                            sheet.set(
                                address,
                                (attr(cell_el, "office", "boolean-value") or "false") == "true",
                            )
                        elif value_type == "date":
                            raw = attr(cell_el, "office", "date-value") or ""
                            try:
                                moment = datetime.fromisoformat(raw)
                                value: Any = (
                                    moment
                                    if (moment.hour or moment.minute or moment.second)
                                    else moment.date()
                                )
                            except ValueError:
                                value = raw
                            sheet.set(address, value)
                        elif value_type == "string" or text:
                            sheet.set(address, text)
                    if column_number > 16384:
                        break
                if row_number > 1_000_000:
                    break
    if not workbook.sheets:
        workbook.add_sheet()
    workbook._dirty = True
    return workbook


# --------------------------------------------------------------------------
# CSV / TSV / JSON / HTML / Markdown
# --------------------------------------------------------------------------

_INJECTION_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: Any) -> Any:
    """Escape spreadsheet formula injection in a CSV cell.

    String cells starting with ``= + - @`` tab or CR get an apostrophe
    prefix.  Legitimate negative numbers (numeric type, or a numeric
    string like ``"-5"``) are left untouched.
    """
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _INJECTION_PREFIXES:
        if value[0] in "+-" and re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)", value):
            return value
        return "'" + value
    return value


def _infer_cell(text: str) -> Any:
    if text == "":
        return None
    lowered = text.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if re.fullmatch(r"-?[0-9]+", text) and not re.fullmatch(r"-?0[0-9]+", text):
        return int(text)
    if re.fullmatch(r"-?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text) or re.fullmatch(
        r"-?[0-9]+[eE][+-]?[0-9]+", text
    ):
        return float(text)
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return text
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(:[0-9]{2})?", text):
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return text
    return text


def _source_text(source: Any) -> str:
    if isinstance(source, (bytes, bytearray)):
        data = bytes(source)
        if len(data) > MAX_INPUT_BYTES:
            raise ValueError("input exceeds size limit")
        return data.decode("utf-8-sig")
    if isinstance(source, Path):
        return source.read_text(encoding="utf-8-sig")
    if isinstance(source, str):
        # A string is a path when it names an existing file and contains
        # no newline; otherwise it is the document text itself.
        if "\n" not in source and Path(source).is_file():
            return Path(source).read_text(encoding="utf-8-sig")
        return source
    if hasattr(source, "read"):
        raw = source.read()
        return raw.decode("utf-8-sig") if isinstance(raw, bytes) else str(raw)
    raise TypeError(f"unsupported source type {type(source).__name__}")


def _read_delimited(source: Any, delimiter: str | None) -> Table:
    text = _source_text(source)
    if len(text.encode("utf-8", "ignore")) > MAX_INPUT_BYTES:
        raise ValueError("input exceeds size limit")
    sample = text[:8192]
    if delimiter is None:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = [row for row in reader if row and any(cell != "" for cell in row)]
    if not rows:
        return Table([], [])
    # Header heuristic: first row all non-numeric strings, and (when there
    # is a second row) at least one second-row cell differs in kind or the
    # header names are unique identifiers.
    first = rows[0]
    header_like = all(
        cell.strip() != "" and isinstance(_infer_cell(cell.strip()), str) for cell in first
    ) and len(set(first)) == len(first)
    if header_like and len(rows) > 1:
        second_kinds = [type(_infer_cell(cell.strip())) for cell in rows[1]]
        if all(kind is str for kind in second_kinds) and not any(
            re.fullmatch(r"[A-Za-z_][A-Za-z0-9_ ]*", cell.strip()) for cell in first
        ):
            header_like = False
    if header_like:
        columns = [cell.strip() or f"column_{i + 1}" for i, cell in enumerate(first)]
        data_rows = rows[1:]
    else:
        width = max(len(row) for row in rows)
        columns = [f"column_{i + 1}" for i in range(width)]
        data_rows = rows
    records = [
        [_infer_cell(cell.strip()) if isinstance(cell, str) else cell for cell in row]
        for row in data_rows
    ]
    return Table(columns, records)


def read_csv(source: Any) -> Table:
    """Read CSV (path, bytes, text or file-like) with dialect sniffing and
    type inference (int/float/bool/date/None)."""
    return _read_delimited(source, None)


def read_tsv(source: Any) -> Table:
    return _read_delimited(source, "\t")


def _table_from_any(data: Any) -> Table:
    if isinstance(data, Table):
        return data
    if isinstance(data, Sheet):
        return data.to_table()
    if isinstance(data, Workbook):
        return data.active_sheet.to_table()
    if isinstance(data, list):
        return Table.from_records(data)
    raise TypeError(f"cannot convert {type(data).__name__} to a table")


def _write_delimited(data: Any, dest: Any, delimiter: str) -> str | None:
    """Write delimited text; streams row-by-row to a path/file dest.

    Milestone 10: with a destination, rows are written incrementally
    instead of building the whole export in memory first.  The text
    form (``dest=None``) is unchanged byte-for-byte.
    """
    table = _table_from_any(data)

    def emit(handle: Any) -> None:
        writer = csv.writer(handle, delimiter=delimiter, lineterminator="\n")
        writer.writerow([sanitize_csv_cell(column) for column in table.columns])
        for row in table.rows:
            writer.writerow(
                [sanitize_csv_cell(_csv_text(row.get(column))) for column in table.columns]
            )

    if dest is None:
        buffer = io.StringIO()
        emit(buffer)
        return buffer.getvalue()
    if isinstance(dest, (str, Path)):
        with Path(dest).open("w", encoding="utf-8", newline="") as handle:
            emit(handle)
        return None
    if hasattr(dest, "write"):
        emit(dest)
        return None
    raise TypeError(f"unsupported destination type {type(dest).__name__}")


def _csv_text(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def write_csv(data: Any, dest: Any = None) -> str | None:
    """Write CSV with formula-injection escaping.  Returns the text when
    ``dest`` is None, else writes to the path/file and returns None."""
    return _write_delimited(data, dest, ",")


def write_tsv(data: Any, dest: Any = None) -> str | None:
    return _write_delimited(data, dest, "\t")


def read_json(source: Any) -> Table:
    """Read JSON records (a list of objects, or ``{"records": [...]}``)."""
    text = _source_text(source)
    parsed = json.loads(text)
    if isinstance(parsed, dict):
        for key in ("records", "data", "rows"):
            if isinstance(parsed.get(key), list):
                parsed = parsed[key]
                break
        else:
            parsed = [parsed]
    if not isinstance(parsed, list):
        raise ValueError("JSON input must be a list of records")
    return Table.from_records([dict(item) for item in parsed])


def write_json(data: Any, dest: Any = None) -> str | None:
    """Write JSON records; streams record-by-record to a path/file dest.

    Output is byte-identical to ``json.dumps(records, indent=2)`` in
    both forms; with a destination the full text/records list is never
    materialized (Milestone 10 streaming export).
    """
    table = _table_from_any(data)

    def emit(handle: Any) -> None:
        rows = table.rows
        if not rows:
            handle.write("[]")
            return
        handle.write("[\n")
        for index, row in enumerate(rows):
            record = {column: _json_value(row.get(column)) for column in table.columns}
            chunk = json.dumps(record, indent=2, ensure_ascii=False)
            handle.write("\n".join("  " + line for line in chunk.split("\n")))
            handle.write(",\n" if index < len(rows) - 1 else "\n")
        handle.write("]")

    if dest is None:
        buffer = io.StringIO()
        emit(buffer)
        return buffer.getvalue()
    if isinstance(dest, (str, Path)):
        with Path(dest).open("w", encoding="utf-8") as handle:
            emit(handle)
        return None
    if hasattr(dest, "write"):
        emit(dest)
        return None
    raise TypeError(f"unsupported destination type {type(dest).__name__}")


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return value


def table_to_html(table: Any) -> str:
    table = _table_from_any(table)
    head = "".join(f"<th>{html.escape(str(column))}</th>" for column in table.columns)
    body_rows = []
    for row in table.rows:
        cells = "".join(
            f"<td>{html.escape('' if row.get(c) is None else str(row.get(c)))}</td>"
            for c in table.columns
        )
        body_rows.append(f"<tr>{cells}</tr>")
    return (
        "<table><thead><tr>"
        + head
        + "</tr></thead><tbody>"
        + "".join(body_rows)
        + "</tbody></table>"
    )


def table_to_markdown(table: Any) -> str:
    table = _table_from_any(table)

    def clean(value: Any) -> str:
        return ("" if value is None else str(value)).replace("|", "\\|").replace("\n", " ")

    lines = [
        "| " + " | ".join(clean(c) for c in table.columns) + " |",
        "| " + " | ".join("---" for _ in table.columns) + " |",
    ]
    for row in table.rows:
        lines.append("| " + " | ".join(clean(row.get(c)) for c in table.columns) + " |")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Workbook load/save dispatch
# --------------------------------------------------------------------------


def load_workbook(source: Any) -> Workbook:
    """Load XLSX/ODS from a path or bytes (extension, then magic sniffing)."""
    suffix = Path(source).suffix.lower() if isinstance(source, (str, Path)) else ""
    data = _read_source_bytes(source)
    if suffix == ".xlsx":
        return loads_xlsx(data)
    if suffix == ".ods":
        return loads_ods(data)
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
        if "xl/workbook.xml" in names:
            return loads_xlsx(data)
        if "content.xml" in names:
            return loads_ods(data)
    raise ValueError("unrecognized workbook format (expected .xlsx or .ods)")


def save_workbook(workbook: Workbook, path: str | Path) -> None:
    """Save by extension: .xlsx, .ods, or .csv (first sheet)."""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix == ".xlsx":
        target.write_bytes(dumps_xlsx(workbook))
    elif suffix == ".ods":
        target.write_bytes(dumps_ods(workbook))
    elif suffix == ".csv":
        write_csv(workbook.active_sheet.to_table(), target)
    else:
        raise ValueError(f"unsupported workbook extension {suffix!r}")


__all__ = [
    "dumps_ods",
    "dumps_xlsx",
    "load_workbook",
    "loads_ods",
    "loads_xlsx",
    "read_csv",
    "read_json",
    "read_tsv",
    "sanitize_csv_cell",
    "save_workbook",
    "table_to_html",
    "table_to_markdown",
    "write_csv",
    "write_json",
    "write_tsv",
]
