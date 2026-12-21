"""Formula engine + workbook model tests."""

from datetime import date

import pytest
from spanstack_data import (
    CellStyle,
    ConditionalFormatRule,
    DataValidationRule,
    Sheet,
    Table,
    Workbook,
)


def make_sheet() -> Sheet:
    workbook = Workbook()
    sheet = workbook.add_sheet("Sheet1")
    sheet.set("A1", 10)
    sheet.set("A2", 20)
    sheet.set("A3", 30)
    sheet.set("B1", "apple")
    sheet.set("B2", "Banana")
    sheet.set("B3", "avocado")
    return sheet


def value(sheet: Sheet, formula: str) -> object:
    sheet.set("Z9", formula)
    return sheet.value("Z9")


def test_arithmetic_and_precedence() -> None:
    sheet = make_sheet()
    assert value(sheet, "=1+2*3") == 7
    assert value(sheet, "=(1+2)*3") == 9
    assert value(sheet, "=2^10") == 1024
    assert value(sheet, "=-5+3") == -2
    assert value(sheet, "=50%") == 0.5
    assert value(sheet, "=A1+A2*2") == 50
    assert value(sheet, "=$A$1+$A2") == 30
    assert value(sheet, "=10/4") == 2.5
    assert value(sheet, '="a"&"b"&1') == "ab1"


def test_comparisons_and_logic() -> None:
    sheet = make_sheet()
    assert value(sheet, "=A1<A2") is True
    assert value(sheet, "=A1<>A2") is True
    assert value(sheet, '="Apple"="apple"') is True
    assert value(sheet, '=IF(A1>5,"big","small")') == "big"
    assert value(sheet, '=IF(A1>50,"big")') is False
    assert value(sheet, "=AND(A1>5,A2>5)") is True
    assert value(sheet, "=OR(A1>50,A2>5)") is True
    assert value(sheet, "=NOT(A1>50)") is True


def test_aggregate_functions() -> None:
    sheet = make_sheet()
    assert value(sheet, "=SUM(A1:A3)") == 60
    assert value(sheet, "=AVERAGE(A1:A3)") == 20
    assert value(sheet, "=MIN(A1:A3)") == 10
    assert value(sheet, "=MAX(A1:A3)") == 30
    assert value(sheet, "=COUNT(A1:B3)") == 3
    assert value(sheet, "=COUNTA(A1:B3)") == 6
    assert value(sheet, "=SUM(A1:A3,5)") == 65


def test_math_functions() -> None:
    sheet = make_sheet()
    assert value(sheet, "=ROUND(2.567,2)") == 2.57
    assert value(sheet, "=ROUND(2.5,0)") == 3
    assert value(sheet, "=ABS(-7)") == 7
    assert value(sheet, "=SQRT(81)") == 9
    assert value(sheet, "=POWER(3,3)") == 27
    assert value(sheet, "=LOG(1000)") == 3
    assert value(sheet, "=LOG(8,2)") == 3
    assert value(sheet, "=EXP(0)") == 1
    assert value(sheet, "=SQRT(-1)") == "#VALUE!"


def test_text_functions() -> None:
    sheet = make_sheet()
    assert value(sheet, '=LEN("hello")') == 5
    assert value(sheet, '=UPPER("abc")') == "ABC"
    assert value(sheet, '=LOWER("ABC")') == "abc"
    assert value(sheet, '=CONCAT(B1,"-",B2)') == "apple-Banana"
    assert value(sheet, '=LEFT("hello",2)') == "he"
    assert value(sheet, '=RIGHT("hello",2)') == "lo"
    assert value(sheet, '=MID("hello",2,3)') == "ell"
    assert value(sheet, '=FIND("ll","hello")') == 3
    assert value(sheet, '=FIND("z","hello")') == "#VALUE!"
    assert value(sheet, '=SUBSTITUTE("a-b-a","a","x")') == "x-b-x"
    assert value(sheet, '=SUBSTITUTE("a-a-a","a","x",2)') == "a-x-a"


def test_text_format_function() -> None:
    sheet = make_sheet()
    assert value(sheet, '=TEXT(3.14159,"0.00")') == "3.14"
    assert value(sheet, '=TEXT(1234567,"#,##0")') == "1,234,567"
    assert value(sheet, '=TEXT(0.256,"0%")') == "26%"
    assert value(sheet, '=TEXT(DATE(2026,12,21),"yyyy-mm-dd")') == "2026-12-21"


def test_lookup_functions() -> None:
    workbook = Workbook()
    sheet = workbook.add_sheet("Data")
    for row, (name, price) in enumerate([("apple", 3), ("banana", 2), ("cherry", 5)], start=1):
        sheet.set(f"A{row}", name)
        sheet.set(f"B{row}", price)
    sheet.set("C1", "x")
    sheet.set("D1", "y")
    sheet.set("C2", 100)
    sheet.set("D2", 200)
    assert value(sheet, '=VLOOKUP("banana",A1:B3,2,FALSE)') == 2
    assert value(sheet, '=VLOOKUP("durian",A1:B3,2,FALSE)') == "#N/A"
    assert value(sheet, '=HLOOKUP("y",C1:D2,2,FALSE)') == 200
    assert value(sheet, "=INDEX(A1:B3,3,2)") == 5
    assert value(sheet, "=INDEX(B1:B3,2)") == 2
    assert value(sheet, '=MATCH("cherry",A1:A3,0)') == 3
    assert value(sheet, "=MATCH(4,B1:B3,0)") == "#N/A"
    assert value(sheet, "=INDEX(A1:B3,9,1)") == "#REF!"


def test_conditional_aggregates_and_wildcards() -> None:
    sheet = make_sheet()
    assert value(sheet, '=COUNTIF(A1:A3,">15")') == 2
    assert value(sheet, '=COUNTIF(B1:B3,"a*")') == 2
    assert value(sheet, '=COUNTIF(B1:B3,"?????")') == 1  # apple
    assert value(sheet, '=SUMIF(A1:A3,">15")') == 50
    assert value(sheet, '=SUMIF(B1:B3,"a*",A1:A3)') == 40
    assert value(sheet, '=AVERAGEIF(A1:A3,">=20")') == 25
    assert value(sheet, '=AVERAGEIF(A1:A3,">100")') == "#DIV/0!"


def test_date_functions() -> None:
    sheet = make_sheet()
    assert value(sheet, "=DATE(2026,1,15)") == date(2026, 1, 15)
    assert value(sheet, "=YEAR(DATE(2026,1,15))") == 2026
    assert value(sheet, "=MONTH(DATE(2026,1,15))") == 1
    assert value(sheet, "=DAY(DATE(2026,1,15))") == 15
    assert value(sheet, "=YEAR(TODAY())") == date.today().year
    assert value(sheet, "=NOW()>DATE(2020,1,1)") is True
    sheet.set("C1", date(2026, 12, 21))
    assert value(sheet, "=YEAR(C1)") == 2026


def test_errors_propagate() -> None:
    sheet = make_sheet()
    sheet.set("C1", "=1/0")
    sheet.set("C2", "=C1+1")
    sheet.set("C3", '=IFERROR(C1,"fallback")')
    sheet.set("C4", "=NOSUCHFUNC(1)")
    sheet.set("C5", "=Missing!A1")
    sheet.set("C6", '="text"+1')
    assert sheet.value("C1") == "#DIV/0!"
    assert sheet.value("C2") == "#DIV/0!"
    assert sheet.value("C3") == "fallback"
    assert sheet.value("C4") == "#NAME?"
    assert sheet.value("C5") == "#REF!"
    assert sheet.value("C6") == "#VALUE!"


def test_cross_sheet_and_named_ranges() -> None:
    workbook = Workbook()
    first = workbook.add_sheet("Sheet1")
    second = workbook.add_sheet("My Sheet")
    second.set("A1", 7)
    first.set("A1", "='My Sheet'!A1*2")
    first.set("A2", 3)
    first.set("A3", 4)
    workbook.define_name("Sales", "Sheet1!A2:A3")
    first.set("B1", "=SUM(Sales)")
    workbook.recalculate()
    assert first.value("A1") == 14
    assert first.value("B1") == 7
    assert workbook.named_ranges == {"Sales": "Sheet1!A2:A3"}
    assert workbook.sheet_names == ["Sheet1", "My Sheet"]


def test_circular_detection() -> None:
    sheet = make_sheet()
    sheet.set("C1", "=C2+1")
    sheet.set("C2", "=C1+1")
    sheet.set("C3", "=C3")
    sheet.set("C4", "=C1+1")
    sheet.set("C5", "=SUM(A1:A3)")
    assert sheet.value("C1") == "#CIRC!"
    assert sheet.value("C2") == "#CIRC!"
    assert sheet.value("C3") == "#CIRC!"
    assert sheet.value("C4") == "#CIRC!"
    assert sheet.value("C5") == 60


def test_dependency_order_chain() -> None:
    sheet = make_sheet()
    sheet.set("C1", "=C2+1")
    sheet.set("C2", "=C3+1")
    sheet.set("C3", "=A1")
    assert sheet.value("C1") == 12
    sheet.set("A1", 100)
    assert sheet.value("C1") == 102


def test_cell_and_sheet_basics() -> None:
    sheet = make_sheet()
    cell = sheet.get("A1")
    assert (cell.address, cell.row, cell.column, cell.value, cell.computed) == (
        "A1",
        1,
        1,
        10,
        10,
    )
    assert sheet.cell("A2").value == 20
    assert sheet.max_row == 3
    assert sheet.max_column == 2
    assert sheet.get("Q9").value is None
    sheet.merge("A5:B5")
    assert sheet.merged_cells == ["A5:B5"]
    sheet.freeze_panes = "B2"
    assert sheet.freeze_panes == "B2"
    sheet.column_widths["A"] = 18.5
    assert sheet.column_widths == {"A": 18.5}


def test_insert_delete_rows_columns_updates_formulas() -> None:
    sheet = make_sheet()
    sheet.set("C1", "=SUM(A1:A3)")
    sheet.insert_rows(2)
    assert sheet.get("C1").formula == "=SUM(A1:A4)"
    assert sheet.value("A3") == 20
    assert sheet.value("C1") == 60
    sheet.delete_rows(2)
    assert sheet.get("C1").formula == "=SUM(A1:A3)"
    assert sheet.value("C1") == 60
    sheet.set("D5", "=A1")
    sheet.delete_rows(1)
    assert sheet.get("D4").formula == "=#REF!"
    assert sheet.value("D4") == "#REF!"

    sheet2 = make_sheet()
    sheet2.set("D1", "=SUM(A1:A3)")
    sheet2.insert_columns(1)
    assert sheet2.get("E1").formula == "=SUM(B1:B3)"
    assert sheet2.value("E1") == 60
    sheet2.delete_columns("A")  # empty column: refs shift back
    assert sheet2.value("D1") == 60


def test_validation() -> None:
    sheet = make_sheet()
    sheet.set("C1", "red")
    sheet.set("C2", "blue")
    sheet.add_validation(DataValidationRule("C1:C2", "list", values=["red", "green"]))
    sheet.add_validation(
        DataValidationRule("A1:A3", "whole", operator="between", formula1=0, formula2=25)
    )
    errors = sheet.validate()
    cells = {(error["cell"], error["rule_type"]) for error in errors}
    assert cells == {("C2", "list"), ("A3", "whole")}


def test_conditional_formatting() -> None:
    sheet = make_sheet()
    sheet.add_conditional_format(
        ConditionalFormatRule(
            "A1:A3", "cell_is", operator=">", value=15, fill="#FF0000", color="#FFFFFF"
        )
    )
    sheet.add_conditional_format(
        ConditionalFormatRule("B1:B3", "text_contains", value="app", fill="#00FF00")
    )
    assert sheet.conditional_formats_for("A1") == []
    matches = sheet.conditional_formats_for("A2")
    assert len(matches) == 1
    assert matches[0]["style"]["fill"] == "#FF0000"
    assert len(sheet.conditional_formats_for("B1")) == 1
    assert sheet.conditional_formats_for("B2") == []


def test_conditional_formula_rule() -> None:
    sheet = make_sheet()
    sheet.add_conditional_format(
        ConditionalFormatRule("A1:A3", "formula", formula="=$A1>15", fill="#FF0000")
    )
    assert sheet.conditional_formats_for("A1") == []
    assert len(sheet.conditional_formats_for("A3")) == 1


def test_workbook_dict_roundtrip() -> None:
    workbook = Workbook()
    sheet = workbook.add_sheet("Sheet1")
    sheet.set("A1", date(2026, 12, 21))
    sheet.set("A2", 5, style=CellStyle(bold=True, fill="#6366F1", number_format="0.00"))
    sheet.set("A3", "=A2*2")
    sheet.merge("B1:C1")
    sheet.freeze_panes = "A2"
    workbook.define_name("Rate", "Sheet1!A2")
    restored = Workbook.from_dict(workbook.to_dict())
    restored_sheet = restored.sheet("Sheet1")
    assert restored_sheet.value("A1") == date(2026, 12, 21)
    assert restored_sheet.value("A3") == 10
    style = restored_sheet.get("A2").style
    assert style is not None and style.bold is True
    assert restored_sheet.merged_cells == ["B1:C1"]
    assert restored_sheet.freeze_panes == "A2"
    assert restored.named_ranges == {"Rate": "Sheet1!A2"}


def test_sheet_table_conversion() -> None:
    sheet = Sheet("Data")
    sheet.set("A1", "name")
    sheet.set("B1", "score")
    sheet.set("A2", "ada")
    sheet.set("B2", "=40+2")
    table = sheet.to_table()
    assert table.columns == ["name", "score"]
    assert table.rows == [{"name": "ada", "score": 42}]
    rebuilt = Sheet.from_table(Table(["x"], [{"x": 1}]), name="T")
    assert rebuilt.value("A1") == "x"
    assert rebuilt.value("A2") == 1


def test_duplicate_sheet_rejected() -> None:
    workbook = Workbook()
    workbook.add_sheet("Sheet1")
    with pytest.raises(ValueError):
        workbook.add_sheet("Sheet1")
    with pytest.raises(KeyError):
        workbook.sheet("Nope")
