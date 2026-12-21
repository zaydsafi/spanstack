"""XLSX/ODS/CSV/JSON format tests, including import-safety limits."""

import io
import zipfile
from datetime import date, datetime
from pathlib import Path

import pytest
from spanstack_data import (
    CellStyle,
    Table,
    Workbook,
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


def sample_workbook() -> Workbook:
    workbook = Workbook()
    sheet = workbook.add_sheet("Sales")
    sheet.set("A1", "Region", style=CellStyle(bold=True, fill="#101426", color="#FFFFFF"))
    sheet.set("B1", "Amount", style=CellStyle(bold=True, alignment="center"))
    sheet.set("A2", "North")
    sheet.set("B2", 150.5, style=CellStyle(number_format="#,##0.00"))
    sheet.set("A3", "South")
    sheet.set("B3", 200)
    sheet.set("B4", "=SUM(B2:B3)")
    sheet.set("C2", date(2026, 12, 21))
    sheet.set("C3", datetime(2026, 12, 21, 10, 30))
    sheet.set("D2", True)
    sheet.merge("A5:B5")
    sheet.set("A5", "merged")
    sheet.freeze_panes = "A2"
    sheet.column_widths["A"] = 22.0
    sheet.set("E1", "docs")
    sheet.get("E1").hyperlink = "https://example.com/docs"
    other = workbook.add_sheet("Second")
    other.set("A1", "=Sales!B4*2")
    workbook.define_name("Total", "Sales!B4")
    return workbook


def test_xlsx_roundtrip() -> None:
    data = dumps_xlsx(sample_workbook())
    workbook = loads_xlsx(data)
    assert workbook.sheet_names == ["Sales", "Second"]
    sheet = workbook.sheet("Sales")
    assert sheet.value("A1") == "Region"
    assert sheet.value("B2") == 150.5
    assert sheet.get("B4").formula == "=SUM(B2:B3)"
    assert sheet.value("B4") == 350.5
    assert sheet.value("C2") == date(2026, 12, 21)
    assert sheet.value("C3") == datetime(2026, 12, 21, 10, 30)
    assert sheet.value("D2") is True
    assert sheet.merged_cells == ["A5:B5"]
    assert sheet.freeze_panes == "A2"
    assert sheet.column_widths["A"] == 22.0
    assert sheet.get("E1").hyperlink == "https://example.com/docs"
    assert workbook.sheet("Second").value("A1") == 701.0
    assert workbook.named_ranges.get("Total") == "Sales!B4"
    style = sheet.get("A1").style
    assert style is not None and style.bold is True
    assert style.fill == "#101426"
    amount_style = sheet.get("B2").style
    assert amount_style is not None
    assert amount_style.number_format == "#,##0.00"


def test_xlsx_ooxml_structure() -> None:
    data = dumps_xlsx(sample_workbook())
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
        assert "[Content_Types].xml" in names
        assert "_rels/.rels" in names
        assert "xl/workbook.xml" in names
        assert "xl/worksheets/sheet1.xml" in names
        assert "xl/sharedStrings.xml" in names
        assert "xl/styles.xml" in names
        sheet_xml = archive.read("xl/worksheets/sheet1.xml").decode()
        assert "<f>SUM(B2:B3)</f>" in sheet_xml
        assert "<v>350.5</v>" in sheet_xml  # cached value
        assert 'state="frozen"' in sheet_xml
        assert '<mergeCell ref="A5:B5"/>' in sheet_xml


def test_xlsx_inline_strings_and_errors() -> None:
    workbook = Workbook()
    sheet = workbook.add_sheet("S")
    sheet.set("A1", "=1/0")
    sheet.set("A2", '=IF(TRUE,"yes","no")')
    restored = loads_xlsx(dumps_xlsx(workbook))
    assert restored.sheet("S").value("A1") == "#DIV/0!"
    assert restored.sheet("S").value("A2") == "yes"


def test_ods_roundtrip() -> None:
    data = dumps_ods(sample_workbook())
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        first = archive.infolist()[0]
        assert first.filename == "mimetype"
        assert first.compress_type == zipfile.ZIP_STORED
        assert "content.xml" in archive.namelist()
        assert "META-INF/manifest.xml" in archive.namelist()
    workbook = loads_ods(data)
    sheet = workbook.sheet("Sales")
    assert sheet.value("A2") == "North"
    assert sheet.value("B2") == 150.5
    assert sheet.get("B4").formula == "=SUM(B2:B3)"
    assert sheet.value("B4") == 350.5
    assert sheet.value("C2") == date(2026, 12, 21)
    assert sheet.value("D2") is True
    assert "A5:B5" in sheet.merged_cells


def test_load_save_workbook_dispatch(tmp_path: Path) -> None:
    workbook = sample_workbook()
    xlsx_path = tmp_path / "book.xlsx"
    ods_path = tmp_path / "book.ods"
    save_workbook(workbook, xlsx_path)
    save_workbook(workbook, ods_path)
    assert load_workbook(xlsx_path).sheet("Sales").value("B4") == 350.5
    assert load_workbook(ods_path).sheet("Sales").value("B4") == 350.5
    # Magic sniffing from bytes.
    assert load_workbook(xlsx_path.read_bytes()).sheet_names[0] == "Sales"
    assert load_workbook(ods_path.read_bytes()).sheet_names[0] == "Sales"
    with pytest.raises(ValueError):
        load_workbook(b"not a workbook")


def test_csv_sniffing_and_inference() -> None:
    table = read_csv("name;score;active;when\nada;42;true;2026-12-21\nbob;3.5;false;\n")
    assert table.columns == ["name", "score", "active", "when"]
    assert table.rows[0] == {
        "name": "ada",
        "score": 42,
        "active": True,
        "when": date(2026, 12, 21),
    }
    assert table.rows[1]["score"] == 3.5
    assert table.rows[1]["when"] is None
    tsv = read_tsv("a\tb\n1\t2\n")
    assert tsv.rows == [{"a": 1, "b": 2}]
    no_header = read_csv("1,2\n3,4\n")
    assert no_header.columns == ["column_1", "column_2"]
    assert no_header.rows[0] == {"column_1": 1, "column_2": 2}


def test_csv_formula_injection_escaping() -> None:
    assert sanitize_csv_cell("=2+2") == "'=2+2"
    assert sanitize_csv_cell("+SUM(A1)") == "'+SUM(A1)"
    assert sanitize_csv_cell("@cmd") == "'@cmd"
    assert sanitize_csv_cell("\t=cmd") == "'\t=cmd"
    assert sanitize_csv_cell("-5") == "-5"
    assert sanitize_csv_cell(-5) == -5
    table = Table(["a", "b"], [{"a": "=HYPERLINK(x)", "b": -12}])
    text = write_csv(table) or ""
    assert "'=HYPERLINK(x)" in text
    assert "-12" in text
    assert "'-12" not in text
    tsv_text = write_tsv(table) or ""
    assert "'=HYPERLINK(x)" in tsv_text


def test_csv_write_read_roundtrip(tmp_path: Path) -> None:
    table = Table(
        ["name", "amount"],
        [{"name": "ada, lovelace", "amount": 10}, {"name": "bob", "amount": 2.5}],
    )
    path = tmp_path / "data.csv"
    assert write_csv(table, path) is None
    restored = read_csv(path)
    assert restored.rows == table.rows


def test_json_html_markdown() -> None:
    table = Table(["name", "score"], [{"name": "<ada>", "score": 42}])
    text = write_json(table)
    assert read_json(text).rows == table.rows
    html = table_to_html(table)
    assert "&lt;ada&gt;" in html
    assert "<th>name</th>" in html
    markdown = table_to_markdown(table)
    assert markdown.splitlines()[0] == "| name | score |"
    assert "| <ada> | 42 |" in markdown


def _zip_with(entries: dict[str, bytes], compress: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compress) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_xxe_rejected() -> None:
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE workbook [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b"<sheets/></workbook>"
    )
    data = _zip_with({"xl/workbook.xml": evil})
    with pytest.raises(ValueError, match="DOCTYPE"):
        loads_xlsx(data)


def test_zip_limits() -> None:
    many = {f"xl/worksheets/sheet{i}.xml": b"<x/>" for i in range(1001)}
    many["xl/workbook.xml"] = b"<workbook/>"
    with pytest.raises(ValueError, match="too many entries"):
        loads_xlsx(_zip_with(many))
    bomb = _zip_with({"xl/workbook.xml": b"<workbook/>", "xl/big.xml": b"0" * 2_000_000})
    with pytest.raises(ValueError, match="compression ratio"):
        loads_xlsx(bomb)
