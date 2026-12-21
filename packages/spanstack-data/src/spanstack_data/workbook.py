"""Workbook / Sheet / Cell model with dependency-ordered recalculation."""

from __future__ import annotations

import contextlib
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import TYPE_CHECKING, Any

from spanstack_data.formula import (
    ERR_CIRC,
    ERR_REF,
    ERR_VALUE,
    Evaluator,
    FormulaError,
    column_to_letter,
    extract_dependencies,
    is_error_value,
    letter_to_column,
    make_address,
    parse_formula,
    parse_range_ref,
    parse_ref,
    quote_sheet,
    split_sheet_ref,
    to_number,
)

if TYPE_CHECKING:
    from spanstack_data.table import Table


def _encode_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return {"__type__": "datetime", "value": value.isoformat()}
    if isinstance(value, date):
        return {"__type__": "date", "value": value.isoformat()}
    if isinstance(value, time):
        return {"__type__": "time", "value": value.isoformat()}
    return value


def _decode_value(value: Any) -> Any:
    if isinstance(value, dict) and "__type__" in value:
        kind, raw = value["__type__"], value.get("value", "")
        if kind == "datetime":
            return datetime.fromisoformat(raw)
        if kind == "date":
            return date.fromisoformat(raw)
        if kind == "time":
            return time.fromisoformat(raw)
    return value


@dataclass
class CellStyle:
    """Visual style of a cell (subset shared by XLSX/ODS/HTML export)."""

    number_format: str | None = None
    bold: bool = False
    italic: bool = False
    color: str | None = None
    fill: str | None = None
    alignment: str | dict[str, Any] | None = None
    font_size: float | None = None
    font_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "number_format": self.number_format,
            "bold": self.bold,
            "italic": self.italic,
            "color": self.color,
            "fill": self.fill,
            "alignment": self.alignment,
            "font_size": self.font_size,
            "font_name": self.font_name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CellStyle | None:
        if not data:
            return None
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def is_default(self) -> bool:
        return self == CellStyle()


@dataclass
class DataValidationRule:
    """A validation rule over a range.

    ``type`` is one of ``list`` (value must be in ``values``), ``whole`` /
    ``decimal`` / ``date`` (numeric bounds via ``operator`` + ``formula1`` /
    ``formula2``), ``text_length`` or ``custom``.  Operators accept Excel
    names (``between``, ``greaterThan`` ...) and symbols (``>``, ``>=`` ...).
    """

    range_ref: str = "A1"
    type: str = "list"
    operator: str | None = None
    formula1: Any = None
    formula2: Any = None
    values: list[Any] = field(default_factory=list)
    allow_blank: bool = True
    error_message: str | None = None
    prompt: str | None = None

    def __init__(
        self,
        range_ref: str = "A1",
        type: str = "list",
        operator: str | None = None,
        formula1: Any = None,
        formula2: Any = None,
        values: list[Any] | None = None,
        **kwargs: Any,
    ) -> None:
        # Accept common aliases from other spreadsheet APIs.
        range_ref = kwargs.pop("range", kwargs.pop("ref", range_ref))
        type = kwargs.pop("kind", kwargs.pop("validation_type", type))
        self.range_ref = range_ref
        self.type = type
        self.operator = kwargs.pop("operator", operator)
        self.formula1 = kwargs.pop("formula1", kwargs.pop("min", kwargs.pop("value", formula1)))
        self.formula2 = kwargs.pop("formula2", kwargs.pop("max", formula2))
        self.values = list(
            kwargs.pop("values", kwargs.pop("options", kwargs.pop("list", values or [])))
        )
        self.allow_blank = kwargs.pop("allow_blank", True)
        self.error_message = kwargs.pop("error_message", kwargs.pop("error", None))
        self.prompt = kwargs.pop("prompt", None)
        for key, value in kwargs.items():
            setattr(self, key, value)

    # ``range`` alias (attribute name shadows the builtin only on the object).
    @property
    def range(self) -> str:  # noqa: A003 - spreadsheet terminology
        return self.range_ref

    def to_dict(self) -> dict[str, Any]:
        return {
            "range_ref": self.range_ref,
            "type": self.type,
            "operator": self.operator,
            "formula1": _encode_value(self.formula1),
            "formula2": _encode_value(self.formula2),
            "values": [_encode_value(v) for v in self.values],
            "allow_blank": self.allow_blank,
            "error_message": self.error_message,
            "prompt": self.prompt,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DataValidationRule:
        rule = cls(data.get("range_ref", "A1"), data.get("type", "list"))
        rule.operator = data.get("operator")
        rule.formula1 = _decode_value(data.get("formula1"))
        rule.formula2 = _decode_value(data.get("formula2"))
        rule.values = [_decode_value(v) for v in data.get("values", [])]
        rule.allow_blank = data.get("allow_blank", True)
        rule.error_message = data.get("error_message")
        rule.prompt = data.get("prompt")
        return rule


@dataclass
class ConditionalFormatRule:
    """A conditional-formatting rule over a range.

    ``type`` is ``cell_is`` (operator + value), ``text_contains``,
    ``formula`` (``formula`` evaluated per cell with relative refs anchored
    at the range's top-left), ``color_scale`` or ``data_bar``.
    """

    range_ref: str = "A1"
    type: str = "cell_is"
    operator: str | None = None
    value: Any = None
    formula: str | None = None
    style: CellStyle | dict[str, Any] | None = None
    color: str | None = None
    fill: str | None = None

    def __init__(
        self,
        range_ref: str = "A1",
        type: str = "cell_is",
        operator: str | None = None,
        value: Any = None,
        style: CellStyle | dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        range_ref = kwargs.pop("range", kwargs.pop("ref", range_ref))
        type = kwargs.pop("kind", type)
        self.range_ref = range_ref
        self.type = type
        self.operator = kwargs.pop("operator", operator)
        self.value = kwargs.pop("value", kwargs.pop("formula1", value))
        self.formula = kwargs.pop("formula", None)
        style = kwargs.pop("style", style)
        self.style = CellStyle.from_dict(style) if isinstance(style, dict) else style
        self.color = kwargs.pop("color", None)
        self.fill = kwargs.pop("fill", None)
        for key, val in kwargs.items():
            setattr(self, key, val)

    @property
    def range(self) -> str:  # noqa: A003
        return self.range_ref

    def effective_style(self) -> CellStyle:
        style = self.style if isinstance(self.style, CellStyle) else CellStyle()
        merged = CellStyle.from_dict(style.to_dict()) or CellStyle()
        if self.color and not merged.color:
            merged.color = self.color
        if self.fill and not merged.fill:
            merged.fill = self.fill
        return merged

    def to_dict(self) -> dict[str, Any]:
        return {
            "range_ref": self.range_ref,
            "type": self.type,
            "operator": self.operator,
            "value": _encode_value(self.value),
            "formula": self.formula,
            "style": self.effective_style().to_dict(),
            "color": self.color,
            "fill": self.fill,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConditionalFormatRule:
        return cls(
            data.get("range_ref", "A1"),
            data.get("type", "cell_is"),
            operator=data.get("operator"),
            value=_decode_value(data.get("value")),
            formula=data.get("formula"),
            style=data.get("style"),
            color=data.get("color"),
            fill=data.get("fill"),
        )


class Cell:
    """One cell. ``value`` is the stored literal; ``formula`` the ``=...``
    string when present; ``computed`` the recalculated result (an error-code
    string such as ``#DIV/0!`` when evaluation failed)."""

    __slots__ = (
        "row",
        "column",
        "value",
        "formula",
        "style",
        "hyperlink",
        "_computed",
        "_sheet",
    )

    def __init__(
        self,
        row: int,
        column: int,
        value: Any = None,
        formula: str | None = None,
        style: CellStyle | None = None,
        sheet: Sheet | None = None,
    ) -> None:
        self.row = row
        self.column = column
        self.value = value
        self.formula = formula
        self.style = style
        self.hyperlink: str | None = None
        self._computed: Any = value
        self._sheet = sheet

    @property
    def address(self) -> str:
        return make_address(self.row, self.column)

    @property
    def computed(self) -> Any:
        if self._sheet is not None:
            self._sheet._ensure_calculated()
        return self._computed

    @computed.setter
    def computed(self, value: Any) -> None:
        self._computed = value

    @property
    def is_formula(self) -> bool:
        return self.formula is not None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"address": self.address}
        if self.formula is not None:
            data["formula"] = self.formula
        elif self.value is not None:
            data["value"] = _encode_value(self.value)
        if self.style is not None and not self.style.is_default():
            data["style"] = self.style.to_dict()
        if self.hyperlink:
            data["hyperlink"] = self.hyperlink
        return data

    def __repr__(self) -> str:
        shown = self.formula if self.formula is not None else repr(self.value)
        return f"Cell({self.address}={shown})"


_OPERATOR_ALIASES = {
    "greaterthan": ">",
    "greater_than": ">",
    "lessthan": "<",
    "less_than": "<",
    "greaterthanorequal": ">=",
    "lessthanorequal": "<=",
    "equal": "=",
    "notequal": "<>",
    "between": "between",
    "notbetween": "not_between",
    "not_between": "not_between",
}


def _normalize_operator(operator: str | None) -> str:
    if not operator:
        return "between"
    return _OPERATOR_ALIASES.get(operator.lower().replace(" ", ""), operator)


def _check_bounds(value: Any, operator: str, low: Any, high: Any) -> bool:
    try:
        number = to_number(value)
        first = to_number(low) if low is not None else None
        second = to_number(high) if high is not None else None
    except FormulaError:
        return False
    if operator == "between":
        return first is not None and second is not None and first <= number <= second
    if operator == "not_between":
        return first is not None and second is not None and not (first <= number <= second)
    if first is None:
        return True
    return {
        ">": number > first,
        ">=": number >= first,
        "<": number < first,
        "<=": number <= first,
        "=": number == first,
        "<>": number != first,
    }.get(operator, True)


class Sheet:
    """A worksheet: sparse cells plus merges, freeze panes, widths, rules."""

    def __init__(self, name: str = "Sheet1") -> None:
        self.name = name
        self.cells: dict[str, Cell] = {}
        self._merged: list[str] = []
        self._freeze_panes: str | None = None
        self.column_widths: dict[str, float] = {}
        self.row_heights: dict[int, float] = {}
        self.validations: list[DataValidationRule] = []
        self.conditional_formats: list[ConditionalFormatRule] = []
        self._workbook: Workbook | None = None
        self._dirty = True

    # -- basic cell access -------------------------------------------------

    def set(
        self,
        ref: str,
        value: Any,
        style: CellStyle | dict[str, Any] | None = None,
    ) -> Cell:
        """Set a cell; strings starting with ``=`` become formulas."""
        _, rest = split_sheet_ref(ref)
        row, column = parse_ref(rest)
        address = make_address(row, column)
        cell = self.cells.get(address)
        if cell is None:
            cell = Cell(row, column, sheet=self)
            self.cells[address] = cell
        if isinstance(value, str) and value.startswith("="):
            cell.formula = value
            cell.value = None
        else:
            cell.formula = None
            cell.value = value
        if style is not None:
            cell.style = CellStyle.from_dict(style) if isinstance(style, dict) else style
        cell._computed = cell.value
        self._mark_dirty()
        return cell

    def get(self, ref: str) -> Cell:
        """Return the cell at ``ref`` (a transient empty cell if unset)."""
        _, rest = split_sheet_ref(ref)
        row, column = parse_ref(rest)
        cell = self.cells.get(make_address(row, column))
        if cell is None:
            return Cell(row, column, sheet=self)
        return cell

    def cell(self, ref: str) -> Cell:
        return self.get(ref)

    def value(self, ref: str) -> Any:
        """Computed value at ``ref`` (recalculating first if needed)."""
        return self.get(ref).computed

    def __getitem__(self, ref: str) -> Cell:
        return self.get(ref)

    def __setitem__(self, ref: str, value: Any) -> None:
        self.set(ref, value)

    @property
    def max_row(self) -> int:
        rows = [c.row for c in self.cells.values() if c.value is not None or c.formula]
        return max(rows, default=0)

    @property
    def max_column(self) -> int:
        cols = [c.column for c in self.cells.values() if c.value is not None or c.formula]
        return max(cols, default=0)

    @property
    def dimensions(self) -> str:
        if not self.max_row:
            return "A1"
        return f"A1:{make_address(self.max_row, self.max_column)}"

    # -- structure ----------------------------------------------------------

    def merge(self, range_ref: str) -> None:
        _, r1, c1, r2, c2 = parse_range_ref(range_ref)
        normalized = f"{make_address(r1, c1)}:{make_address(r2, c2)}"
        if normalized not in self._merged:
            self._merged.append(normalized)

    def unmerge(self, range_ref: str) -> None:
        _, r1, c1, r2, c2 = parse_range_ref(range_ref)
        normalized = f"{make_address(r1, c1)}:{make_address(r2, c2)}"
        if normalized in self._merged:
            self._merged.remove(normalized)

    @property
    def merged_cells(self) -> list[str]:
        return list(self._merged)

    @property
    def freeze_panes(self) -> str | None:
        return self._freeze_panes

    @freeze_panes.setter
    def freeze_panes(self, value: str | tuple[int, int] | None) -> None:
        if value is None:
            self._freeze_panes = None
        elif isinstance(value, tuple):
            self._freeze_panes = make_address(value[0], value[1])
        else:
            row, column = parse_ref(value)
            self._freeze_panes = make_address(row, column)

    def set_column_width(self, column: str | int, width: float) -> None:
        letter = column_to_letter(column) if isinstance(column, int) else column.upper()
        self.column_widths[letter] = float(width)

    # -- insert / delete rows & columns ------------------------------------

    def insert_rows(self, at: int, count: int = 1) -> None:
        self._shift("row", at, count, insert=True)

    def delete_rows(self, at: int, count: int = 1) -> None:
        self._shift("row", at, count, insert=False)

    def insert_columns(self, at: int | str, count: int = 1) -> None:
        index = letter_to_column(at) if isinstance(at, str) else at
        self._shift("column", index, count, insert=True)

    def delete_columns(self, at: int | str, count: int = 1) -> None:
        index = letter_to_column(at) if isinstance(at, str) else at
        self._shift("column", index, count, insert=False)

    def _shift(self, axis: str, at: int, count: int, *, insert: bool) -> None:
        if at < 1 or count < 1:
            raise ValueError("position and count must be >= 1")
        delta = count if insert else -count

        def moved(position: int) -> int | None:
            if insert:
                return position + delta if position >= at else position
            if at <= position < at + count:
                return None
            return position + delta if position >= at + count else position

        new_cells: dict[str, Cell] = {}
        for cell in self.cells.values():
            position = cell.row if axis == "row" else cell.column
            new_position = moved(position)
            if new_position is None:
                continue
            if axis == "row":
                cell.row = new_position
            else:
                cell.column = new_position
            new_cells[cell.address] = cell
        self.cells = new_cells

        def shift_range(range_ref: str) -> str | None:
            sheet, r1, c1, r2, c2 = parse_range_ref(range_ref)
            start = r1 if axis == "row" else c1
            end = r2 if axis == "row" else c2
            if insert:
                if start >= at:
                    start += count
                    end += count
                elif end >= at:
                    end += count
            else:
                if end < at:
                    pass
                elif start >= at + count:
                    start -= count
                    end -= count
                elif start >= at and end < at + count:
                    return None
                else:
                    if start >= at:
                        start = at
                    end -= count
                    if end < start:
                        return None
            if axis == "row":
                r1, r2 = start, end
            else:
                c1, c2 = start, end
            prefix = f"{quote_sheet(sheet)}!" if sheet else ""
            return f"{prefix}{make_address(r1, c1)}:{make_address(r2, c2)}"

        self._merged = [r for r in (shift_range(m) for m in self._merged) if r]
        rules: list[DataValidationRule | ConditionalFormatRule] = [
            *self.validations,
            *self.conditional_formats,
        ]
        for rule in rules:
            shifted = shift_range(rule.range_ref)
            if shifted:
                rule.range_ref = shifted
        if self._freeze_panes:
            row, column = parse_ref(self._freeze_panes)
            position = row if axis == "row" else column
            new_position = moved(position)
            if new_position is not None:
                if axis == "row":
                    row = new_position
                else:
                    column = new_position
                self._freeze_panes = make_address(row, column)
        if axis == "column":
            new_widths: dict[str, float] = {}
            for letter, width in self.column_widths.items():
                new_position = moved(letter_to_column(letter))
                if new_position is not None:
                    new_widths[column_to_letter(new_position)] = width
            self.column_widths = new_widths

        # Rewrite formula references (this sheet and, via the workbook,
        # references to this sheet from other sheets) plus named ranges.
        sheets = self._workbook.sheets if self._workbook else [self]
        for sheet in sheets:
            for cell in sheet.cells.values():
                if cell.formula:
                    cell.formula = _shift_formula_refs(
                        cell.formula,
                        formula_sheet=sheet.name,
                        target_sheet=self.name,
                        axis=axis,
                        at=at,
                        count=count,
                        insert=insert,
                    )
            sheet._mark_dirty()
        if self._workbook:
            for name, ref in list(self._workbook._named_ranges.items()):
                sheet_name, _ = split_sheet_ref(ref)
                if sheet_name == self.name:
                    shifted = shift_range(ref)
                    if shifted:
                        # shift_range preserves the sheet prefix.
                        self._workbook._named_ranges[name] = shifted
        self._mark_dirty()

    # -- validation & conditional formatting --------------------------------

    def add_validation(self, rule: DataValidationRule) -> DataValidationRule:
        self.validations.append(rule)
        return rule

    def validate(self) -> list[dict[str, Any]]:
        """Return a list of validation error dicts (empty when valid)."""
        self._ensure_calculated()
        errors: list[dict[str, Any]] = []
        for rule in self.validations:
            _, r1, c1, r2, c2 = parse_range_ref(rule.range_ref)
            for row in range(r1, r2 + 1):
                for column in range(c1, c2 + 1):
                    address = make_address(row, column)
                    value = self.cells[address]._computed if address in self.cells else None
                    problem = self._validate_value(rule, value)
                    if problem:
                        errors.append(
                            {
                                "sheet": self.name,
                                "cell": address,
                                "value": value,
                                "rule_type": rule.type,
                                "message": rule.error_message or problem,
                            }
                        )
        return errors

    @staticmethod
    def _validate_value(rule: DataValidationRule, value: Any) -> str | None:
        if value is None or value == "":
            return None if rule.allow_blank else "value is required"
        kind = rule.type.lower()
        if kind == "list":
            options = rule.values
            if not options and isinstance(rule.formula1, str):
                options = [part.strip().strip('"') for part in rule.formula1.split(",")]
            if value not in options and str(value) not in [str(o) for o in options]:
                return f"{value!r} is not one of {options}"
            return None
        if kind in ("whole", "decimal", "date", "number"):
            if kind == "whole":
                try:
                    if to_number(value) != int(to_number(value)):
                        return f"{value!r} is not a whole number"
                except FormulaError:
                    return f"{value!r} is not a number"
            operator = _normalize_operator(rule.operator)
            if not _check_bounds(value, operator, rule.formula1, rule.formula2):
                return f"{value!r} violates {operator} {rule.formula1} {rule.formula2 or ''}"
            return None
        if kind == "text_length":
            operator = _normalize_operator(rule.operator)
            if not _check_bounds(len(str(value)), operator, rule.formula1, rule.formula2):
                return f"text length violates {operator} {rule.formula1}"
            return None
        return None

    def add_conditional_format(self, rule: ConditionalFormatRule) -> ConditionalFormatRule:
        self.conditional_formats.append(rule)
        return rule

    def conditional_formats_for(self, ref: str) -> list[dict[str, Any]]:
        """Conditional-format rules matching ``ref``, as style dicts."""
        self._ensure_calculated()
        _, rest = split_sheet_ref(ref)
        row, column = parse_ref(rest)
        value = self.value(ref)
        matches: list[dict[str, Any]] = []
        for rule in self.conditional_formats:
            _, r1, c1, r2, c2 = parse_range_ref(rule.range_ref)
            if not (r1 <= row <= r2 and c1 <= column <= c2):
                continue
            if self._conditional_matches(rule, row, column, value, r1, c1):
                matches.append(
                    {
                        "range_ref": rule.range_ref,
                        "type": rule.type,
                        "operator": rule.operator,
                        "value": rule.value,
                        "style": rule.effective_style().to_dict(),
                    }
                )
        return matches

    def _conditional_matches(
        self,
        rule: ConditionalFormatRule,
        row: int,
        column: int,
        value: Any,
        anchor_row: int,
        anchor_column: int,
    ) -> bool:
        kind = rule.type.lower()
        if kind in ("color_scale", "data_bar", "icon_set"):
            return value is not None
        if kind == "text_contains":
            return isinstance(value, str) and str(rule.value).lower() in value.lower()
        if kind == "formula" and rule.formula:
            shifted = (
                _shift_formula_refs(
                    rule.formula if rule.formula.startswith("=") else "=" + rule.formula,
                    formula_sheet=self.name,
                    target_sheet=self.name,
                    axis="row",
                    at=anchor_row,
                    count=row - anchor_row,
                    insert=True,
                    respect_absolute=True,
                )
                if row != anchor_row
                else rule.formula
            )
            if column != anchor_column:
                shifted = _shift_formula_refs(
                    shifted if shifted.startswith("=") else "=" + shifted,
                    formula_sheet=self.name,
                    target_sheet=self.name,
                    axis="column",
                    at=anchor_column,
                    count=column - anchor_column,
                    insert=True,
                    respect_absolute=True,
                )
            evaluator = _make_evaluator([self], {}, self.name)
            try:
                result = evaluator.evaluate(parse_formula(shifted))
            except FormulaError:
                return False
            return bool(result) and result != 0
        # cell_is (default)
        operator = _normalize_operator(rule.operator or "=")
        if operator == "between":
            return _check_bounds(value, "between", rule.value, getattr(rule, "value2", None))
        from spanstack_data.formula import _compare

        try:
            return _compare(operator, value, rule.value)
        except FormulaError:
            return False

    # -- table conversion -----------------------------------------------------

    def to_table(self, header: bool = True) -> Table:
        from spanstack_data.table import Table

        max_row, max_column = self.max_row, self.max_column
        if max_row == 0 or max_column == 0:
            return Table([], [])
        self._ensure_calculated()
        grid = [
            [
                self.cells[make_address(r, c)]._computed
                if make_address(r, c) in self.cells
                else None
                for c in range(1, max_column + 1)
            ]
            for r in range(1, max_row + 1)
        ]
        if header:
            columns: list[str] = []
            seen: dict[str, int] = {}
            for index, raw in enumerate(grid[0]):
                name = str(raw) if raw not in (None, "") else f"column_{index + 1}"
                if name in seen:
                    seen[name] += 1
                    name = f"{name}_{seen[name]}"
                else:
                    seen[name] = 1
                columns.append(name)
            return Table(columns, grid[1:])
        columns = [column_to_letter(c) for c in range(1, max_column + 1)]
        return Table(columns, grid)

    @classmethod
    def from_table(cls, table: Table, name: str = "Sheet1") -> Sheet:
        sheet = cls(name)
        for index, column in enumerate(table.columns, start=1):
            sheet.set(make_address(1, index), column)
        for row_index, record in enumerate(table.rows, start=2):
            for column_index, column in enumerate(table.columns, start=1):
                value = record.get(column)
                if value is not None:
                    sheet.set(make_address(row_index, column_index), value)
        return sheet

    # -- serialization --------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "cells": [self.cells[addr].to_dict() for addr in sorted(self.cells)],
            "merged_cells": list(self._merged),
            "freeze_panes": self._freeze_panes,
            "column_widths": dict(self.column_widths),
            "row_heights": {str(k): v for k, v in self.row_heights.items()},
            "validations": [rule.to_dict() for rule in self.validations],
            "conditional_formats": [rule.to_dict() for rule in self.conditional_formats],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Sheet:
        sheet = cls(data.get("name", "Sheet1"))
        for cell_data in data.get("cells", []):
            address = cell_data["address"]
            style = CellStyle.from_dict(cell_data.get("style"))
            if "formula" in cell_data:
                cell = sheet.set(address, cell_data["formula"], style=style)
            else:
                cell = sheet.set(address, _decode_value(cell_data.get("value")), style=style)
            if cell_data.get("hyperlink"):
                cell.hyperlink = cell_data["hyperlink"]
        for merged in data.get("merged_cells", []):
            sheet.merge(merged)
        if data.get("freeze_panes"):
            sheet.freeze_panes = data["freeze_panes"]
        sheet.column_widths = {k: float(v) for k, v in data.get("column_widths", {}).items()}
        sheet.row_heights = {int(k): float(v) for k, v in data.get("row_heights", {}).items()}
        sheet.validations = [DataValidationRule.from_dict(v) for v in data.get("validations", [])]
        sheet.conditional_formats = [
            ConditionalFormatRule.from_dict(v) for v in data.get("conditional_formats", [])
        ]
        return sheet

    # -- recalculation plumbing ----------------------------------------------

    def _mark_dirty(self) -> None:
        self._dirty = True
        if self._workbook is not None:
            self._workbook._dirty = True

    def _ensure_calculated(self) -> None:
        if self._workbook is not None:
            if self._workbook._dirty and not self._workbook._recalculating:
                self._workbook.recalculate()
        elif self._dirty:
            _recalculate_sheets([self], {})
            self._dirty = False

    def recalculate(self) -> Sheet:
        if self._workbook is not None:
            self._workbook.recalculate()
        else:
            _recalculate_sheets([self], {})
            self._dirty = False
        return self

    def __repr__(self) -> str:
        return f"Sheet({self.name!r}, cells={len(self.cells)})"


class Workbook:
    """An ordered collection of sheets plus named ranges."""

    def __init__(self) -> None:
        self._sheets: list[Sheet] = []
        self._named_ranges: dict[str, str] = {}
        self._dirty = True
        self._recalculating = False
        self.properties: dict[str, Any] = {}

    def add_sheet(self, name: str | None = None) -> Sheet:
        if name is None:
            index = len(self._sheets) + 1
            while f"Sheet{index}" in self.sheet_names:
                index += 1
            name = f"Sheet{index}"
        if name in self.sheet_names:
            raise ValueError(f"sheet {name!r} already exists")
        if len(name) > 31 or any(ch in name for ch in "[]:*?/\\"):
            raise ValueError(f"invalid sheet name {name!r}")
        sheet = Sheet(name)
        sheet._workbook = self
        self._sheets.append(sheet)
        self._dirty = True
        return sheet

    def sheet(self, name: str) -> Sheet:
        for sheet in self._sheets:
            if sheet.name == name:
                return sheet
        raise KeyError(f"no sheet named {name!r}")

    def get_sheet(self, name: str) -> Sheet | None:
        for sheet in self._sheets:
            if sheet.name == name:
                return sheet
        return None

    @property
    def sheets(self) -> list[Sheet]:
        return list(self._sheets)

    @property
    def sheet_names(self) -> list[str]:
        return [sheet.name for sheet in self._sheets]

    @property
    def active_sheet(self) -> Sheet:
        if not self._sheets:
            return self.add_sheet()
        return self._sheets[0]

    def remove_sheet(self, name: str) -> None:
        sheet = self.sheet(name)
        self._sheets.remove(sheet)
        sheet._workbook = None
        self._dirty = True

    def __getitem__(self, name: str) -> Sheet:
        return self.sheet(name)

    def __contains__(self, name: str) -> bool:
        return name in self.sheet_names

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self.sheets)

    def __len__(self) -> int:
        return len(self._sheets)

    def define_name(self, name: str, ref: str) -> None:
        """Define a named range, e.g. ``define_name('Sales', 'Sheet1!A1:B2')``."""
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name):
            raise ValueError(f"invalid defined name {name!r}")
        self._named_ranges[name] = ref
        self._dirty = True

    @property
    def named_ranges(self) -> dict[str, str]:
        return self._named_ranges

    def recalculate(self) -> Workbook:
        """Recompute all formula cells in dependency order.

        Circular references compute to ``#CIRC!``; other failures to their
        Excel error code.  Returns ``self`` for chaining.
        """
        if self._recalculating:
            return self
        self._recalculating = True
        try:
            _recalculate_sheets(self._sheets, self._named_ranges)
        finally:
            self._recalculating = False
        self._dirty = False
        for sheet in self._sheets:
            sheet._dirty = False
        return self

    def validate(self) -> list[dict[str, Any]]:
        errors: list[dict[str, Any]] = []
        for sheet in self._sheets:
            errors.extend(sheet.validate())
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "sheets": [sheet.to_dict() for sheet in self._sheets],
            "named_ranges": dict(self._named_ranges),
            "properties": dict(self.properties),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Workbook:
        workbook = cls()
        for sheet_data in data.get("sheets", []):
            sheet = Sheet.from_dict(sheet_data)
            sheet._workbook = workbook
            workbook._sheets.append(sheet)
        workbook._named_ranges = dict(data.get("named_ranges", {}))
        workbook.properties = dict(data.get("properties", {}))
        workbook._dirty = True
        return workbook

    def __repr__(self) -> str:
        return f"Workbook(sheets={self.sheet_names!r})"


# --------------------------------------------------------------------------
# Recalculation
# --------------------------------------------------------------------------


def _make_evaluator(
    sheets: list[Sheet], named_ranges: dict[str, str], current_sheet: str
) -> Evaluator:
    by_name = {sheet.name: sheet for sheet in sheets}

    def resolve(sheet_name: str | None) -> Sheet:
        name = sheet_name or current_sheet
        sheet = by_name.get(name)
        if sheet is None:
            raise FormulaError(ERR_REF, f"no sheet named {name!r}")
        return sheet

    def cell_value(sheet_name: str | None, row: int, column: int) -> Any:
        sheet = resolve(sheet_name)
        cell = sheet.cells.get(make_address(row, column))
        return cell._computed if cell is not None else None

    def range_values(sheet_name: str | None, r1: int, c1: int, r2: int, c2: int) -> list[list[Any]]:
        sheet = resolve(sheet_name)
        return [
            [
                sheet.cells[make_address(r, c)]._computed
                if make_address(r, c) in sheet.cells
                else None
                for c in range(c1, c2 + 1)
            ]
            for r in range(r1, r2 + 1)
        ]

    return Evaluator(cell_value, range_values, named_ranges)


def _recalculate_sheets(sheets: list[Sheet], named_ranges: dict[str, str]) -> None:
    """Dependency-ordered recalculation with circular-reference detection."""
    if sys.getrecursionlimit() < 10000:
        sys.setrecursionlimit(10000)
    by_name = {sheet.name: sheet for sheet in sheets}
    formula_cells: dict[tuple[str, int, int], Cell] = {}
    for sheet in sheets:
        for cell in sheet.cells.values():
            if cell.formula:
                formula_cells[(sheet.name, cell.row, cell.column)] = cell
            else:
                cell._computed = cell.value

    parsed: dict[tuple[str, int, int], tuple | FormulaError] = {}
    for key, cell in formula_cells.items():
        try:
            parsed[key] = parse_formula(cell.formula or "")
        except FormulaError as error:
            parsed[key] = error

    state: dict[tuple[str, int, int], str] = {}  # visiting | done

    def dependencies(key: tuple[str, int, int]) -> list[tuple[str, int, int]]:
        node = parsed[key]
        if isinstance(node, FormulaError):
            return []
        result: list[tuple[str, int, int]] = []
        for sheet_name, r1, c1, r2, c2 in extract_dependencies(node, named_ranges):
            target = sheet_name or key[0]
            if target not in by_name:
                continue
            for other in formula_cells:
                if other[0] == target and r1 <= other[1] <= r2 and c1 <= other[2] <= c2:
                    result.append(other)
        return result

    def compute(key: tuple[str, int, int], stack: list[tuple[str, int, int]]) -> None:
        status = state.get(key)
        if status == "done":
            return
        if status == "visiting":
            # Mark every cell in the cycle; dependents propagate #CIRC!.
            cycle = stack[stack.index(key) :] if key in stack else [key]
            for member in cycle:
                formula_cells[member]._computed = ERR_CIRC
                state[member] = "done"
            raise FormulaError(ERR_CIRC)
        state[key] = "visiting"
        cell = formula_cells[key]
        node = parsed[key]
        try:
            if isinstance(node, FormulaError):
                raise node
            for dependency in dependencies(key):
                if dependency != key:
                    compute(dependency, [*stack, key])
                elif state.get(key) == "visiting":
                    raise FormulaError(ERR_CIRC)
            if state.get(key) == "done":  # was marked as part of a cycle
                return
            evaluator = _make_evaluator(sheets, named_ranges, key[0])
            result = evaluator.evaluate(node)
            from spanstack_data.formula import RangeValue

            if isinstance(result, RangeValue):
                flat = result.flat()
                result = flat[0] if len(flat) == 1 else ERR_VALUE if len(flat) > 1 else None
            cell._computed = result
        except FormulaError as error:
            if state.get(key) != "done":
                cell._computed = error.code
            if error.code == ERR_CIRC and key in stack:
                state[key] = "done"
                raise
        state[key] = "done"

    for key in list(formula_cells):
        # Circular references already carry #CIRC! on their cells.
        with contextlib.suppress(FormulaError):
            compute(key, [])
    # Any formula cell left uncomputed (cycle members) gets #CIRC!.
    for key, cell in formula_cells.items():
        if state.get(key) != "done":
            cell._computed = ERR_CIRC
            state[key] = "done"


# --------------------------------------------------------------------------
# Formula reference shifting (insert/delete rows/columns, CF translation)
# --------------------------------------------------------------------------

_REF_TOKEN_RE = re.compile(
    r"""
    (?P<string>"(?:[^"]|"")*")
  | (?P<sheet>'(?:[^']|'')*'|[A-Za-z_][A-Za-z0-9_.]*)!
    (?P<sref>\$?[A-Za-z]{1,3}\$?[0-9]+)
    (?:\s*:\s*(?:(?:'(?:[^']|'')*'|[A-Za-z_][A-Za-z0-9_.]*)!)?(?P<sref2>\$?[A-Za-z]{1,3}\$?[0-9]+))?
  | (?<![A-Za-z0-9_.$])(?P<ref>\$?[A-Za-z]{1,3}\$?[0-9]+)
    (?:\s*:\s*(?P<ref2>\$?[A-Za-z]{1,3}\$?[0-9]+))?
    (?![A-Za-z0-9_(])
    """,
    re.VERBOSE,
)


def _shift_one_ref(
    ref: str,
    axis: str,
    at: int,
    count: int,
    insert: bool,
    *,
    is_range_end: bool = False,
    respect_absolute: bool = False,
) -> str | None:
    match = re.fullmatch(r"(\$?)([A-Za-z]{1,3})(\$?)([0-9]+)", ref)
    if not match:
        return ref
    col_dollar, letters, row_dollar, digits = match.groups()
    row, column = int(digits), letter_to_column(letters)
    position = row if axis == "row" else column
    absolute = (row_dollar if axis == "row" else col_dollar) == "$"
    if respect_absolute:
        # Relative-reference translation (conditional formatting): every
        # non-absolute coordinate moves by the offset.
        if not absolute:
            position += count
        if axis == "row":
            row = position
        else:
            column = position
        return f"{col_dollar}{column_to_letter(column)}{row_dollar}{row}"
    if insert:
        # Range ends expand when inserting inside/at the end boundary;
        # plain refs and range starts shift when at-or-after the insert point.
        threshold = at if not is_range_end else at - 1
        if position > threshold if is_range_end else position >= at:
            position += count
    else:
        if at <= position < at + count:
            if is_range_end:
                position = at - 1
                if position < 1:
                    return None
            else:
                return None
        elif position >= at + count:
            position -= count
    if axis == "row":
        row = position
    else:
        column = position
    return f"{col_dollar}{column_to_letter(column)}{row_dollar}{row}"


def _shift_formula_refs(
    formula: str,
    *,
    formula_sheet: str,
    target_sheet: str,
    axis: str,
    at: int,
    count: int,
    insert: bool,
    respect_absolute: bool = False,
) -> str:
    if count == 0:
        return formula

    def replace(match: re.Match[str]) -> str:
        if match.group("string"):
            return match.group("string")
        sheet_token = match.group("sheet")
        if sheet_token:
            sheet_name = (
                sheet_token[1:-1].replace("''", "'") if sheet_token.startswith("'") else sheet_token
            )
            if sheet_name != target_sheet:
                return match.group(0)
            first, second = match.group("sref"), match.group("sref2")
            prefix = sheet_token + "!"
        else:
            if formula_sheet != target_sheet:
                return match.group(0)
            first, second = match.group("ref"), match.group("ref2")
            prefix = ""
        # A bare identifier followed by '(' is a function name, not a ref;
        # the regex lookahead already excludes that.  Names like LOG10 are
        # refs in Excel too, so treating them as refs matches Excel.
        new_first = _shift_one_ref(
            first, axis, at, count, insert, respect_absolute=respect_absolute
        )
        if new_first is None:
            return ERR_REF
        if second:
            new_second = _shift_one_ref(
                second,
                axis,
                at,
                count,
                insert,
                is_range_end=True,
                respect_absolute=respect_absolute,
            )
            if new_second is None:
                return ERR_REF
            return f"{prefix}{new_first}:{new_second}"
        return f"{prefix}{new_first}"

    return _REF_TOKEN_RE.sub(replace, formula)


__all__ = [
    "Cell",
    "CellStyle",
    "ConditionalFormatRule",
    "DataValidationRule",
    "Sheet",
    "Workbook",
    "is_error_value",
]
