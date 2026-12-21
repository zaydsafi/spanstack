"""Spreadsheet formula engine: tokenizer, parser, evaluator, dependencies.

Formulas use Excel-style syntax (``=SUM(A1:B2)``).  Evaluation errors are
raised as :class:`FormulaError` carrying an Excel error code such as
``#DIV/0!``; the workbook stores that code string as the cell's computed
value, so errors propagate through dependent cells exactly like a real
spreadsheet.  Circular references produce ``#CIRC!``.

The evaluator is resolver-driven: callers supply callbacks that fetch cell
and range values, which keeps this module independent of the workbook model.
"""

from __future__ import annotations

import contextlib
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

ERR_DIV0 = "#DIV/0!"
ERR_VALUE = "#VALUE!"
ERR_REF = "#REF!"
ERR_NAME = "#NAME?"
ERR_NA = "#N/A"
ERR_CIRC = "#CIRC!"
ERROR_CODES = frozenset({ERR_DIV0, ERR_VALUE, ERR_REF, ERR_NAME, ERR_NA, ERR_CIRC, "#NUM!"})


class FormulaError(Exception):
    """A spreadsheet error value (``#DIV/0!`` etc.) raised during evaluation."""

    def __init__(self, code: str = ERR_VALUE, message: str = "") -> None:
        self.code = code
        super().__init__(message or code)


# --------------------------------------------------------------------------
# Cell reference helpers
# --------------------------------------------------------------------------

_REF_RE = re.compile(r"^(\$?)([A-Za-z]{1,3})(\$?)([0-9]+)$")


def column_to_letter(column: int) -> str:
    """1 -> 'A', 27 -> 'AA'."""
    if column < 1:
        raise ValueError("column must be >= 1")
    letters = ""
    while column:
        column, rem = divmod(column - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def letter_to_column(letters: str) -> int:
    result = 0
    for ch in letters.upper():
        if not ("A" <= ch <= "Z"):
            raise ValueError(f"invalid column letters: {letters!r}")
        result = result * 26 + (ord(ch) - 64)
    return result


def make_address(row: int, column: int) -> str:
    return f"{column_to_letter(column)}{row}"


def parse_ref(ref: str) -> tuple[int, int]:
    """Parse 'B12' / '$B$12' -> (row, column), both 1-based."""
    match = _REF_RE.match(ref.strip())
    if not match:
        raise ValueError(f"invalid cell reference: {ref!r}")
    return int(match.group(4)), letter_to_column(match.group(2))


def is_ref(text: str) -> bool:
    return bool(_REF_RE.match(text.strip()))


def split_sheet_ref(ref: str) -> tuple[str | None, str]:
    """Split ``'My Sheet'!A1`` / ``Sheet2!A1:B2`` into (sheet, rest)."""
    ref = ref.strip()
    if ref.startswith("'"):
        end = 1
        name = ""
        while end < len(ref):
            if ref[end] == "'":
                if end + 1 < len(ref) and ref[end + 1] == "'":
                    name += "'"
                    end += 2
                    continue
                break
            name += ref[end]
            end += 1
        if end + 1 < len(ref) and ref[end + 1] == "!":
            return name, ref[end + 2 :]
        return None, ref
    if "!" in ref:
        sheet, rest = ref.split("!", 1)
        return sheet, rest
    return None, ref


def parse_range_ref(ref: str) -> tuple[str | None, int, int, int, int]:
    """Parse a range/single ref -> (sheet, r1, c1, r2, c2) normalized."""
    sheet, rest = split_sheet_ref(ref)
    parts = rest.split(":")
    if len(parts) == 1:
        row, col = parse_ref(parts[0])
        return sheet, row, col, row, col
    if len(parts) == 2:
        sheet2, second = split_sheet_ref(parts[1])
        r1, c1 = parse_ref(parts[0])
        r2, c2 = parse_ref(second)
        return sheet or sheet2, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)
    raise ValueError(f"invalid range reference: {ref!r}")


def quote_sheet(name: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    return "'" + name.replace("'", "''") + "'"


# Excel serial dates: day 1 = 1900-01-01 with the historic leap-year bug;
# using the 1899-12-30 epoch reproduces Excel serials for dates >= 1900-03-01.
_EXCEL_EPOCH = datetime(1899, 12, 30)


def datetime_to_serial(value: datetime | date) -> float:
    if isinstance(value, datetime):
        delta = value - _EXCEL_EPOCH
    else:
        delta = datetime(value.year, value.month, value.day) - _EXCEL_EPOCH
    return delta.days + delta.seconds / 86400.0


def serial_to_datetime(serial: float) -> datetime:
    return _EXCEL_EPOCH + timedelta(days=serial)


# --------------------------------------------------------------------------
# Tokenizer
# --------------------------------------------------------------------------


@dataclass
class _Token:
    kind: str  # num, str, ident, sheet, op, err
    text: str


_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<err>\#DIV/0!|\#VALUE!|\#REF!|\#NAME\?|\#N/A|\#CIRC!|\#NUM!)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<sheet>'(?:[^']|'')*')
  | (?P<num>(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)(?:[eE][+-]?[0-9]+)?)
  | (?P<ident>\$?[A-Za-z_][A-Za-z0-9_.$]*)
  | (?P<op><=|>=|<>|[-+*/^&%(),:!<>=;])
    """,
    re.VERBOSE,
)


def _tokenize(formula: str) -> list[_Token]:
    tokens: list[_Token] = []
    pos = 0
    while pos < len(formula):
        match = _TOKEN_RE.match(formula, pos)
        if not match:
            raise FormulaError(ERR_NAME, f"unexpected character {formula[pos]!r}")
        pos = match.end()
        kind = match.lastgroup or ""
        if kind == "ws":
            continue
        tokens.append(_Token(kind, match.group()))
    return tokens


# --------------------------------------------------------------------------
# Parser (recursive descent).  AST nodes are tuples.
# --------------------------------------------------------------------------


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> _Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def next(self) -> _Token:
        token = self.peek()
        if token is None:
            raise FormulaError(ERR_VALUE, "unexpected end of formula")
        self.pos += 1
        return token

    def accept_op(self, *ops: str) -> str | None:
        token = self.peek()
        if token and token.kind == "op" and token.text in ops:
            self.pos += 1
            return token.text
        return None

    def expect_op(self, op: str) -> None:
        if not self.accept_op(op):
            raise FormulaError(ERR_VALUE, f"expected {op!r} in formula")

    def parse(self) -> tuple:
        node = self.parse_comparison()
        if self.pos != len(self.tokens):
            raise FormulaError(ERR_VALUE, "trailing tokens in formula")
        return node

    def parse_comparison(self) -> tuple:
        node = self.parse_concat()
        while True:
            op = self.accept_op("=", "<>", "<", ">", "<=", ">=")
            if not op:
                return node
            node = ("bin", op, node, self.parse_concat())

    def parse_concat(self) -> tuple:
        node = self.parse_additive()
        while self.accept_op("&"):
            node = ("bin", "&", node, self.parse_additive())
        return node

    def parse_additive(self) -> tuple:
        node = self.parse_multiplicative()
        while True:
            op = self.accept_op("+", "-")
            if not op:
                return node
            node = ("bin", op, node, self.parse_multiplicative())

    def parse_multiplicative(self) -> tuple:
        node = self.parse_power()
        while True:
            op = self.accept_op("*", "/")
            if not op:
                return node
            node = ("bin", op, node, self.parse_power())

    def parse_power(self) -> tuple:
        node = self.parse_unary()
        if self.accept_op("^"):
            node = ("bin", "^", node, self.parse_power())
        return node

    def parse_unary(self) -> tuple:
        if self.accept_op("-"):
            return ("un", "-", self.parse_unary())
        if self.accept_op("+"):
            return self.parse_unary()
        return self.parse_postfix()

    def parse_postfix(self) -> tuple:
        node = self.parse_primary()
        while self.accept_op("%"):
            node = ("pct", node)
        return node

    def _ref_or_range(self, sheet: str | None, first: str) -> tuple:
        row, col = parse_ref(first)
        if self.accept_op(":"):
            token = self.next()
            # Second endpoint may repeat the sheet qualifier.
            if token.kind in ("ident", "sheet"):
                following = self.peek()
                if following and following.kind == "op" and following.text == "!":
                    self.next()
                    sheet = (
                        token.text.strip("'").replace("''", "'")
                        if token.kind == "sheet"
                        else token.text
                    )
                    token = self.next()
            if token.kind != "ident" or not is_ref(token.text):
                raise FormulaError(ERR_REF, "invalid range endpoint")
            row2, col2 = parse_ref(token.text)
            return (
                "range",
                sheet,
                min(row, row2),
                min(col, col2),
                max(row, row2),
                max(col, col2),
            )
        return ("ref", sheet, row, col)

    def parse_primary(self) -> tuple:
        token = self.next()
        if token.kind == "num":
            text = token.text
            return ("num", float(text) if ("." in text or "e" in text.lower()) else int(text))
        if token.kind == "str":
            return ("str", token.text[1:-1].replace('""', '"'))
        if token.kind == "err":
            return ("err", token.text)
        if token.kind == "op" and token.text == "(":
            node = self.parse_comparison()
            self.expect_op(")")
            return node
        if token.kind == "sheet":
            sheet = token.text[1:-1].replace("''", "'")
            self.expect_op("!")
            ref_token = self.next()
            if ref_token.kind != "ident" or not is_ref(ref_token.text):
                raise FormulaError(ERR_REF, f"invalid reference after sheet {sheet!r}")
            return self._ref_or_range(sheet, ref_token.text)
        if token.kind == "ident":
            following = self.peek()
            if following and following.kind == "op" and following.text == "!":
                self.next()
                ref_token = self.next()
                if ref_token.kind != "ident" or not is_ref(ref_token.text):
                    raise FormulaError(ERR_REF, "invalid reference after sheet name")
                return self._ref_or_range(token.text, ref_token.text)
            if following and following.kind == "op" and following.text == "(":
                self.next()
                args: list[tuple] = []
                if not self.accept_op(")"):
                    while True:
                        # Allow omitted arguments: IF(a,,b)
                        nxt = self.peek()
                        if nxt and nxt.kind == "op" and nxt.text in (",", ";", ")"):
                            args.append(("empty",))
                        else:
                            args.append(self.parse_comparison())
                        if self.accept_op(",", ";"):
                            continue
                        self.expect_op(")")
                        break
                return ("call", token.text.upper(), tuple(args))
            upper = token.text.upper()
            if upper == "TRUE":
                return ("bool", True)
            if upper == "FALSE":
                return ("bool", False)
            if is_ref(token.text):
                return self._ref_or_range(None, token.text)
            return ("name", token.text)
        raise FormulaError(ERR_VALUE, f"unexpected token {token.text!r}")


def parse_formula(formula: str) -> tuple:
    """Parse a formula (with or without leading ``=``) into an AST tuple."""
    text = formula[1:] if formula.startswith("=") else formula
    return _Parser(_tokenize(text)).parse()


def extract_dependencies(
    node: tuple, named_ranges: dict[str, str] | None = None, _depth: int = 0
) -> list[tuple[str | None, int, int, int, int]]:
    """Return (sheet, r1, c1, r2, c2) boxes a formula depends on."""
    deps: list[tuple[str | None, int, int, int, int]] = []
    kind = node[0]
    if kind == "ref":
        deps.append((node[1], node[2], node[3], node[2], node[3]))
    elif kind == "range":
        deps.append((node[1], node[2], node[3], node[4], node[5]))
    elif kind == "name" and named_ranges and _depth < 8:
        ref = _lookup_named(named_ranges, node[1])
        if ref is not None:
            try:
                deps.append(parse_range_ref(ref))
            except ValueError:
                with contextlib.suppress(FormulaError):
                    deps.extend(extract_dependencies(parse_formula(ref), named_ranges, _depth + 1))
    elif kind == "bin":
        deps.extend(extract_dependencies(node[2], named_ranges, _depth))
        deps.extend(extract_dependencies(node[3], named_ranges, _depth))
    elif kind == "un":
        deps.extend(extract_dependencies(node[2], named_ranges, _depth))
    elif kind == "pct":
        deps.extend(extract_dependencies(node[1], named_ranges, _depth))
    elif kind == "call":
        for arg in node[2]:
            deps.extend(extract_dependencies(arg, named_ranges, _depth))
    return deps


def _lookup_named(named_ranges: dict[str, str], name: str) -> str | None:
    if name in named_ranges:
        return named_ranges[name]
    lowered = name.lower()
    for key, value in named_ranges.items():
        if key.lower() == lowered:
            return value
    return None


# --------------------------------------------------------------------------
# Evaluator
# --------------------------------------------------------------------------


@dataclass
class RangeValue:
    """A rectangular block of computed values (list of rows)."""

    rows: list[list[Any]] = field(default_factory=list)

    def flat(self) -> list[Any]:
        return [value for row in self.rows for value in row]


# Resolver callbacks supplied by the workbook:
#   cell_value(sheet_name_or_None, row, column) -> computed value
#   range_values(sheet_name_or_None, r1, c1, r2, c2) -> list[list[value]]
CellResolver = Callable[[str | None, int, int], Any]
RangeResolver = Callable[[str | None, int, int, int, int], list[list[Any]]]


def is_error_value(value: Any) -> bool:
    return isinstance(value, str) and value in ERROR_CODES


def to_number(value: Any) -> float:
    """Coerce a scalar to a number using spreadsheet rules."""
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (datetime, date)):
        return datetime_to_serial(value)
    if isinstance(value, time):
        return (value.hour * 3600 + value.minute * 60 + value.second) / 86400.0
    if isinstance(value, str):
        if value in ERROR_CODES:
            raise FormulaError(value)
        text = value.strip().rstrip("%")
        try:
            number = float(text.replace(",", ""))
        except ValueError:
            raise FormulaError(ERR_VALUE, f"cannot convert {value!r} to number") from None
        return number / 100.0 if value.strip().endswith("%") else number
    raise FormulaError(ERR_VALUE, f"cannot convert {type(value).__name__} to number")


def to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        if value in ERROR_CODES:
            raise FormulaError(value)
        if value.strip().upper() == "TRUE":
            return True
        if value.strip().upper() == "FALSE":
            return False
    raise FormulaError(ERR_VALUE, f"cannot convert {value!r} to boolean")


def to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return repr(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, str) and value in ERROR_CODES:
        raise FormulaError(value)
    return str(value)


def _scalar(value: Any) -> Any:
    """Unwrap a 1x1 range; error on larger ranges used as scalars."""
    if isinstance(value, RangeValue):
        flat = value.flat()
        if len(flat) == 1:
            return flat[0]
        raise FormulaError(ERR_VALUE, "range used where a single value is required")
    if isinstance(value, str) and value in ERROR_CODES:
        raise FormulaError(value)
    return value


def _numbers(args: list[Any], *, coerce_text: bool = True) -> list[float]:
    """Collect numbers from arguments; text/bools inside ranges are ignored."""
    result: list[float] = []
    for arg in args:
        if isinstance(arg, RangeValue):
            for value in arg.flat():
                if isinstance(value, str) and value in ERROR_CODES:
                    raise FormulaError(value)
                if isinstance(value, bool) or value is None or isinstance(value, str):
                    continue
                if isinstance(value, (int, float, datetime, date)):
                    result.append(to_number(value))
        else:
            if arg is None:
                continue
            if isinstance(arg, str) and not coerce_text:
                continue
            result.append(to_number(_scalar(arg)))
    return result


def _all_values(args: list[Any]) -> list[Any]:
    values: list[Any] = []
    for arg in args:
        if isinstance(arg, RangeValue):
            values.extend(arg.flat())
        else:
            values.append(arg)
    return values


def _compare(op: str, left: Any, right: Any) -> bool:
    left = _scalar(left)
    right = _scalar(right)
    if left is None:
        left = 0 if isinstance(right, (int, float)) and not isinstance(right, bool) else ""
    if right is None:
        right = 0 if isinstance(left, (int, float)) and not isinstance(left, bool) else ""
    if isinstance(left, (datetime, date)) and isinstance(right, (int, float, datetime, date)):
        left = datetime_to_serial(left)
    if isinstance(right, (datetime, date)) and isinstance(left, (int, float)):
        right = datetime_to_serial(right)
    if isinstance(left, bool) or isinstance(right, bool):
        if not (isinstance(left, bool) and isinstance(right, bool)):
            if op == "=":
                return False
            if op == "<>":
                return True
            # Excel ordering: numbers < text < booleans.
            rank = lambda v: 2 if isinstance(v, bool) else (1 if isinstance(v, str) else 0)  # noqa: E731
            left, right = rank(left), rank(right)
    elif isinstance(left, str) and isinstance(right, str):
        left, right = left.lower(), right.lower()
    elif isinstance(left, str) != isinstance(right, str):
        if op == "=":
            return False
        if op == "<>":
            return True
        left, right = (1, 0) if isinstance(left, str) else (0, 1)
    try:
        if op == "=":
            return bool(left == right)
        if op == "<>":
            return bool(left != right)
        if op == "<":
            return bool(left < right)
        if op == ">":
            return bool(left > right)
        if op == "<=":
            return bool(left <= right)
        return bool(left >= right)
    except TypeError:
        raise FormulaError(ERR_VALUE, "incomparable values") from None


def _criteria_match(value: Any, criteria: Any) -> bool:
    """COUNTIF-style criteria: operators, wildcards, plain equality."""
    if isinstance(criteria, str):
        text = criteria.strip()
        for op in (">=", "<=", "<>", ">", "<", "="):
            if text.startswith(op):
                operand: Any = text[len(op) :].strip()
                try:
                    operand = float(operand)
                    if operand == int(operand):
                        operand = int(operand)
                except ValueError:
                    pass
                if op == "<>" and operand == "":
                    return value is not None and value != ""
                return _compare(op, value, operand)
        if "*" in text or "?" in text:
            if not isinstance(value, str):
                return False
            pattern = ""
            i = 0
            while i < len(text):
                ch = text[i]
                if ch == "~" and i + 1 < len(text):
                    pattern += re.escape(text[i + 1])
                    i += 2
                elif ch == "*":
                    pattern += ".*"
                    i += 1
                elif ch == "?":
                    pattern += "."
                    i += 1
                else:
                    pattern += re.escape(ch)
                    i += 1
            return re.fullmatch(pattern, value, re.IGNORECASE | re.DOTALL) is not None
        # Numeric-looking text criteria match numbers.
        try:
            number = float(text)
        except ValueError:
            return isinstance(value, str) and value.lower() == text.lower()
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value == number
    return _compare("=", value, criteria)


def format_with_pattern(value: Any, pattern: str) -> str:
    """TEXT() format subset: 0.00, #,##0, 0%, yyyy-mm-dd and friends."""
    fmt = pattern.strip()
    lowered = fmt.lower()
    if any(tok in lowered for tok in ("yyyy", "yy", "dd", "mmm")) or (
        "mm" in lowered and any(c in fmt for c in "-/ :")
    ):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            moment = serial_to_datetime(float(value))
        elif isinstance(value, datetime):
            moment = value
        elif isinstance(value, date):
            moment = datetime(value.year, value.month, value.day)
        else:
            raise FormulaError(ERR_VALUE, "date format requires a date value")
        result = fmt
        replacements = [
            ("yyyy", f"{moment.year:04d}"),
            ("yy", f"{moment.year % 100:02d}"),
            ("mmmm", moment.strftime("%B")),
            ("mmm", moment.strftime("%b")),
            ("mm", f"{moment.month:02d}"),
            ("m", str(moment.month)),
            ("dd", f"{moment.day:02d}"),
            ("d", str(moment.day)),
            ("hh", f"{moment.hour:02d}"),
            ("ss", f"{moment.second:02d}"),
        ]
        # Replace longest tokens first via placeholders to avoid re-matching.
        placeholders: dict[str, str] = {}
        for index, (token, replacement) in enumerate(replacements):
            marker = f"\x00{index}\x00"
            new = re.sub(token, marker, result, flags=re.IGNORECASE)
            if new != result:
                placeholders[marker] = replacement
                result = new
        for marker, replacement in placeholders.items():
            result = result.replace(marker, replacement)
        return result
    number = to_number(_scalar(value))
    percent = "%" in fmt
    if percent:
        number *= 100.0
    decimals = 0
    if "." in fmt:
        tail = fmt.split(".", 1)[1]
        decimals = len(re.findall(r"[0#]", tail.split("%")[0].split(";")[0]))
    grouping = "," in fmt
    prefix_match = re.match(r"^[^0#.,%]*", fmt)
    prefix = prefix_match.group() if prefix_match else ""
    suffix = "%" if percent else ""
    body = f"{number:,.{decimals}f}" if grouping else f"{number:.{decimals}f}"
    return f"{prefix}{body}{suffix}"


class Evaluator:
    """Evaluates parsed formulas against resolver callbacks."""

    def __init__(
        self,
        cell_value: CellResolver,
        range_values: RangeResolver,
        named_ranges: dict[str, str] | None = None,
    ) -> None:
        self.cell_value = cell_value
        self.range_values = range_values
        self.named_ranges = named_ranges or {}

    def evaluate(self, node: tuple) -> Any:
        kind = node[0]
        if kind in ("num", "str", "bool"):
            return node[1]
        if kind == "empty":
            return None
        if kind == "err":
            raise FormulaError(node[1])
        if kind == "ref":
            value = self.cell_value(node[1], node[2], node[3])
            if isinstance(value, str) and value in ERROR_CODES:
                raise FormulaError(value)
            return value
        if kind == "range":
            return RangeValue(self.range_values(node[1], node[2], node[3], node[4], node[5]))
        if kind == "name":
            ref = _lookup_named(self.named_ranges, node[1])
            if ref is None:
                raise FormulaError(ERR_NAME, f"unknown name {node[1]!r}")
            try:
                sheet, r1, c1, r2, c2 = parse_range_ref(ref)
            except ValueError:
                return self.evaluate(parse_formula(ref))
            if r1 == r2 and c1 == c2:
                return self.evaluate(("ref", sheet, r1, c1))
            return RangeValue(self.range_values(sheet, r1, c1, r2, c2))
        if kind == "pct":
            return to_number(_scalar(self.evaluate(node[1]))) / 100.0
        if kind == "un":
            return -to_number(_scalar(self.evaluate(node[2])))
        if kind == "bin":
            return self._binary(node[1], node[2], node[3])
        if kind == "call":
            return self._call(node[1], node[2])
        raise FormulaError(ERR_VALUE, f"bad formula node {kind!r}")

    def _binary(self, op: str, left_node: tuple, right_node: tuple) -> Any:
        left = self.evaluate(left_node)
        right = self.evaluate(right_node)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            return _compare(op, left, right)
        if op == "&":
            return to_text(_scalar(left)) + to_text(_scalar(right))
        a = to_number(_scalar(left))
        b = to_number(_scalar(right))
        if op == "+":
            result = a + b
        elif op == "-":
            result = a - b
        elif op == "*":
            result = a * b
        elif op == "/":
            if b == 0:
                raise FormulaError(ERR_DIV0)
            result = a / b
        elif op == "^":
            try:
                result = a**b
            except (OverflowError, ZeroDivisionError, ValueError):
                raise FormulaError(ERR_VALUE, "invalid power") from None
            if isinstance(result, complex):
                raise FormulaError(ERR_VALUE, "invalid power")
        else:  # pragma: no cover - parser only emits known ops
            raise FormulaError(ERR_VALUE, f"unknown operator {op}")
        if isinstance(result, float) and result == int(result) and abs(result) < 1e15:
            # Keep integral results integral for clean display/serialization,
            # but division keeps float semantics in Excel; equality is unaffected.
            return int(result) if op in ("+", "-", "*") else result
        return result

    # -- functions ---------------------------------------------------------

    def _args(self, arg_nodes: tuple) -> list[Any]:
        return [self.evaluate(node) for node in arg_nodes]

    def _call(self, name: str, arg_nodes: tuple) -> Any:
        # Lazy / special forms first.
        if name == "IF":
            if len(arg_nodes) < 2:
                raise FormulaError(ERR_VALUE, "IF needs at least 2 arguments")
            condition = to_bool(_scalar(self.evaluate(arg_nodes[0])))
            if condition:
                return _scalar(self.evaluate(arg_nodes[1]))
            if len(arg_nodes) > 2:
                return _scalar(self.evaluate(arg_nodes[2]))
            return False
        if name == "IFERROR":
            if len(arg_nodes) != 2:
                raise FormulaError(ERR_VALUE, "IFERROR needs 2 arguments")
            try:
                return _scalar(self.evaluate(arg_nodes[0]))
            except FormulaError:
                return _scalar(self.evaluate(arg_nodes[1]))
        if name in ("TRUE", "FALSE"):
            return name == "TRUE"
        if name == "TODAY":
            return date.today()
        if name == "NOW":
            return datetime.now().replace(microsecond=0)
        if name == "PI":
            return math.pi
        handler = _FUNCTIONS.get(name)
        if handler is None:
            raise FormulaError(ERR_NAME, f"unknown function {name}")
        return handler(self, self._args(arg_nodes))


def _need(args: list[Any], count: int, name: str) -> None:
    if len(args) < count:
        raise FormulaError(ERR_VALUE, f"{name} needs at least {count} argument(s)")


def _fn_sum(_ev: Evaluator, args: list[Any]) -> float:
    total = sum(_numbers(args))
    return int(total) if total == int(total) and abs(total) < 1e15 else total


def _fn_average(_ev: Evaluator, args: list[Any]) -> float:
    numbers = _numbers(args)
    if not numbers:
        raise FormulaError(ERR_DIV0)
    return sum(numbers) / len(numbers)


def _fn_min(_ev: Evaluator, args: list[Any]) -> float:
    numbers = _numbers(args)
    return min(numbers) if numbers else 0


def _fn_max(_ev: Evaluator, args: list[Any]) -> float:
    numbers = _numbers(args)
    return max(numbers) if numbers else 0


def _fn_count(_ev: Evaluator, args: list[Any]) -> int:
    count = 0
    for value in _all_values(args):
        if isinstance(value, str) and value in ERROR_CODES:
            raise FormulaError(value)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float, datetime, date)):
            count += 1
    return count


def _fn_counta(_ev: Evaluator, args: list[Any]) -> int:
    return sum(1 for value in _all_values(args) if value is not None and value != "")


def _fn_and(_ev: Evaluator, args: list[Any]) -> bool:
    values = [v for v in _all_values(args) if v is not None and not isinstance(v, str)]
    if not values:
        raise FormulaError(ERR_VALUE, "AND needs logical values")
    return all(to_bool(v) for v in values)


def _fn_or(_ev: Evaluator, args: list[Any]) -> bool:
    values = [v for v in _all_values(args) if v is not None and not isinstance(v, str)]
    if not values:
        raise FormulaError(ERR_VALUE, "OR needs logical values")
    return any(to_bool(v) for v in values)


def _fn_not(_ev: Evaluator, args: list[Any]) -> bool:
    _need(args, 1, "NOT")
    return not to_bool(_scalar(args[0]))


def _fn_round(_ev: Evaluator, args: list[Any]) -> float:
    _need(args, 1, "ROUND")
    number = to_number(_scalar(args[0]))
    digits = int(to_number(_scalar(args[1]))) if len(args) > 1 else 0
    factor = 10.0**digits
    return math.floor(abs(number) * factor + 0.5) / factor * (1 if number >= 0 else -1)


def _fn_abs(_ev: Evaluator, args: list[Any]) -> float:
    _need(args, 1, "ABS")
    return abs(to_number(_scalar(args[0])))


def _fn_sqrt(_ev: Evaluator, args: list[Any]) -> float:
    _need(args, 1, "SQRT")
    number = to_number(_scalar(args[0]))
    if number < 0:
        raise FormulaError(ERR_VALUE, "SQRT of negative number")
    return math.sqrt(number)


def _fn_power(_ev: Evaluator, args: list[Any]) -> float:
    _need(args, 2, "POWER")
    try:
        result = to_number(_scalar(args[0])) ** to_number(_scalar(args[1]))
    except (OverflowError, ZeroDivisionError, ValueError):
        raise FormulaError(ERR_VALUE, "invalid POWER") from None
    if isinstance(result, complex):
        raise FormulaError(ERR_VALUE, "invalid POWER")
    return float(result)


def _fn_log(_ev: Evaluator, args: list[Any]) -> float:
    _need(args, 1, "LOG")
    number = to_number(_scalar(args[0]))
    base = to_number(_scalar(args[1])) if len(args) > 1 else 10.0
    if number <= 0 or base <= 0 or base == 1:
        raise FormulaError(ERR_VALUE, "invalid LOG")
    result = math.log(number, base)
    if abs(result - round(result)) < 1e-12:
        return float(round(result))
    return result


def _fn_exp(_ev: Evaluator, args: list[Any]) -> float:
    _need(args, 1, "EXP")
    return math.exp(to_number(_scalar(args[0])))


def _fn_int(_ev: Evaluator, args: list[Any]) -> int:
    _need(args, 1, "INT")
    return math.floor(to_number(_scalar(args[0])))


def _fn_mod(_ev: Evaluator, args: list[Any]) -> float:
    _need(args, 2, "MOD")
    divisor = to_number(_scalar(args[1]))
    if divisor == 0:
        raise FormulaError(ERR_DIV0)
    return to_number(_scalar(args[0])) % divisor


def _fn_len(_ev: Evaluator, args: list[Any]) -> int:
    _need(args, 1, "LEN")
    return len(to_text(_scalar(args[0])))


def _fn_upper(_ev: Evaluator, args: list[Any]) -> str:
    _need(args, 1, "UPPER")
    return to_text(_scalar(args[0])).upper()


def _fn_lower(_ev: Evaluator, args: list[Any]) -> str:
    _need(args, 1, "LOWER")
    return to_text(_scalar(args[0])).lower()


def _fn_trim(_ev: Evaluator, args: list[Any]) -> str:
    _need(args, 1, "TRIM")
    return " ".join(to_text(_scalar(args[0])).split())


def _fn_concat(_ev: Evaluator, args: list[Any]) -> str:
    return "".join(to_text(value) for value in _all_values(args))


def _fn_left(_ev: Evaluator, args: list[Any]) -> str:
    _need(args, 1, "LEFT")
    count = int(to_number(_scalar(args[1]))) if len(args) > 1 else 1
    if count < 0:
        raise FormulaError(ERR_VALUE, "LEFT count must be >= 0")
    return to_text(_scalar(args[0]))[:count]


def _fn_right(_ev: Evaluator, args: list[Any]) -> str:
    _need(args, 1, "RIGHT")
    count = int(to_number(_scalar(args[1]))) if len(args) > 1 else 1
    if count < 0:
        raise FormulaError(ERR_VALUE, "RIGHT count must be >= 0")
    text = to_text(_scalar(args[0]))
    return text[len(text) - count :] if count else ""


def _fn_mid(_ev: Evaluator, args: list[Any]) -> str:
    _need(args, 3, "MID")
    text = to_text(_scalar(args[0]))
    start = int(to_number(_scalar(args[1])))
    count = int(to_number(_scalar(args[2])))
    if start < 1 or count < 0:
        raise FormulaError(ERR_VALUE, "invalid MID arguments")
    return text[start - 1 : start - 1 + count]


def _fn_find(_ev: Evaluator, args: list[Any]) -> int:
    _need(args, 2, "FIND")
    needle = to_text(_scalar(args[0]))
    haystack = to_text(_scalar(args[1]))
    start = int(to_number(_scalar(args[2]))) if len(args) > 2 else 1
    index = haystack.find(needle, max(start - 1, 0))
    if index < 0:
        raise FormulaError(ERR_VALUE, "FIND text not found")
    return index + 1


def _fn_substitute(_ev: Evaluator, args: list[Any]) -> str:
    _need(args, 3, "SUBSTITUTE")
    text = to_text(_scalar(args[0]))
    old = to_text(_scalar(args[1]))
    new = to_text(_scalar(args[2]))
    if not old:
        return text
    if len(args) > 3:
        instance = int(to_number(_scalar(args[3])))
        parts = text.split(old)
        if instance < 1 or instance > len(parts) - 1:
            return text
        return old.join(parts[:instance]) + new + old.join(parts[instance:])
    return text.replace(old, new)


def _fn_text(_ev: Evaluator, args: list[Any]) -> str:
    _need(args, 2, "TEXT")
    return format_with_pattern(_scalar(args[0]), to_text(_scalar(args[1])))


def _fn_value(_ev: Evaluator, args: list[Any]) -> float:
    _need(args, 1, "VALUE")
    return to_number(_scalar(args[0]))


def _as_range(value: Any, name: str) -> RangeValue:
    if isinstance(value, RangeValue):
        return value
    return RangeValue([[value]])


def _lookup_index(keys: list[Any], target: Any, exact: bool) -> int:
    if exact:
        for index, key in enumerate(keys):
            if _compare("=", key, target):
                return index
        raise FormulaError(ERR_NA)
    best = -1
    for index, key in enumerate(keys):
        if key is None:
            continue
        if _compare("<=", key, target):
            best = index
        else:
            break
    if best < 0:
        raise FormulaError(ERR_NA)
    return best


def _fn_vlookup(_ev: Evaluator, args: list[Any]) -> Any:
    _need(args, 3, "VLOOKUP")
    target = _scalar(args[0])
    table = _as_range(args[1], "VLOOKUP")
    column = int(to_number(_scalar(args[2])))
    exact = len(args) > 3 and not to_bool(_scalar(args[3]))
    if column < 1 or (table.rows and column > len(table.rows[0])):
        raise FormulaError(ERR_REF, "VLOOKUP column out of range")
    keys = [row[0] if row else None for row in table.rows]
    index = _lookup_index(keys, target, exact)
    return table.rows[index][column - 1]


def _fn_hlookup(_ev: Evaluator, args: list[Any]) -> Any:
    _need(args, 3, "HLOOKUP")
    target = _scalar(args[0])
    table = _as_range(args[1], "HLOOKUP")
    row_index = int(to_number(_scalar(args[2])))
    exact = len(args) > 3 and not to_bool(_scalar(args[3]))
    if row_index < 1 or row_index > len(table.rows):
        raise FormulaError(ERR_REF, "HLOOKUP row out of range")
    keys = table.rows[0] if table.rows else []
    index = _lookup_index(keys, target, exact)
    return table.rows[row_index - 1][index]


def _fn_index(_ev: Evaluator, args: list[Any]) -> Any:
    _need(args, 2, "INDEX")
    table = _as_range(args[0], "INDEX")
    row = int(to_number(_scalar(args[1])))
    column = int(to_number(_scalar(args[2]))) if len(args) > 2 else None
    if column is None:
        # Single row/column vector form.
        if len(table.rows) == 1:
            if row < 1 or row > len(table.rows[0]):
                raise FormulaError(ERR_REF, "INDEX out of range")
            return table.rows[0][row - 1]
        if row < 1 or row > len(table.rows):
            raise FormulaError(ERR_REF, "INDEX out of range")
        return table.rows[row - 1][0]
    if row < 1 or row > len(table.rows) or column < 1 or column > len(table.rows[row - 1]):
        raise FormulaError(ERR_REF, "INDEX out of range")
    return table.rows[row - 1][column - 1]


def _fn_match(_ev: Evaluator, args: list[Any]) -> int:
    _need(args, 2, "MATCH")
    target = _scalar(args[0])
    values = _as_range(args[1], "MATCH").flat()
    match_type = int(to_number(_scalar(args[2]))) if len(args) > 2 else 1
    if match_type == 0:
        return _lookup_index(values, target, exact=True) + 1
    if match_type == 1:
        return _lookup_index(values, target, exact=False) + 1
    # match_type -1: descending order, smallest value >= target.
    best = -1
    for index, value in enumerate(values):
        if value is not None and _compare(">=", value, target):
            best = index
        else:
            break
    if best < 0:
        raise FormulaError(ERR_NA)
    return best + 1


def _conditional_values(args: list[Any], name: str) -> tuple[list[Any], Any, list[Any]]:
    _need(args, 2, name)
    criteria_range = _as_range(args[0], name).flat()
    criteria = _scalar(args[1])
    value_range = _as_range(args[2], name).flat() if len(args) > 2 else criteria_range
    return criteria_range, criteria, value_range


def _fn_countif(_ev: Evaluator, args: list[Any]) -> int:
    criteria_range, criteria, _ = _conditional_values(args, "COUNTIF")
    return sum(1 for value in criteria_range if _criteria_match(value, criteria))


def _fn_sumif(_ev: Evaluator, args: list[Any]) -> float:
    criteria_range, criteria, value_range = _conditional_values(args, "SUMIF")
    total = 0.0
    for index, value in enumerate(criteria_range):
        if _criteria_match(value, criteria) and index < len(value_range):
            candidate = value_range[index]
            if isinstance(candidate, (int, float)) and not isinstance(candidate, bool):
                total += float(candidate)
    return int(total) if total == int(total) else total


def _fn_averageif(_ev: Evaluator, args: list[Any]) -> float:
    criteria_range, criteria, value_range = _conditional_values(args, "AVERAGEIF")
    numbers = [
        float(value_range[i])
        for i, value in enumerate(criteria_range)
        if _criteria_match(value, criteria)
        and i < len(value_range)
        and isinstance(value_range[i], (int, float))
        and not isinstance(value_range[i], bool)
    ]
    if not numbers:
        raise FormulaError(ERR_DIV0)
    return sum(numbers) / len(numbers)


def _fn_date(_ev: Evaluator, args: list[Any]) -> date:
    _need(args, 3, "DATE")
    year = int(to_number(_scalar(args[0])))
    month = int(to_number(_scalar(args[1])))
    day = int(to_number(_scalar(args[2])))
    # Excel rolls overflow months/days forward.
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    try:
        return date(year, month, 1) + timedelta(days=day - 1)
    except ValueError:
        raise FormulaError(ERR_VALUE, "invalid DATE") from None


def _date_part(value: Any, part: str) -> int:
    if isinstance(value, (datetime, date)):
        moment = value
    elif isinstance(value, (int, float)):
        moment = serial_to_datetime(float(value))
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value)
        except ValueError:
            raise FormulaError(ERR_VALUE, f"invalid date {value!r}") from None
    else:
        raise FormulaError(ERR_VALUE, "date value required")
    return int(getattr(moment, part))


def _fn_year(_ev: Evaluator, args: list[Any]) -> int:
    _need(args, 1, "YEAR")
    return _date_part(_scalar(args[0]), "year")


def _fn_month(_ev: Evaluator, args: list[Any]) -> int:
    _need(args, 1, "MONTH")
    return _date_part(_scalar(args[0]), "month")


def _fn_day(_ev: Evaluator, args: list[Any]) -> int:
    _need(args, 1, "DAY")
    return _date_part(_scalar(args[0]), "day")


def _fn_iserror(_ev: Evaluator, args: list[Any]) -> bool:
    _need(args, 1, "ISERROR")
    return isinstance(args[0], str) and args[0] in ERROR_CODES


_FUNCTIONS: dict[str, Callable[[Evaluator, list[Any]], Any]] = {
    "SUM": _fn_sum,
    "AVERAGE": _fn_average,
    "MIN": _fn_min,
    "MAX": _fn_max,
    "COUNT": _fn_count,
    "COUNTA": _fn_counta,
    "AND": _fn_and,
    "OR": _fn_or,
    "NOT": _fn_not,
    "ROUND": _fn_round,
    "ABS": _fn_abs,
    "SQRT": _fn_sqrt,
    "POWER": _fn_power,
    "LOG": _fn_log,
    "EXP": _fn_exp,
    "INT": _fn_int,
    "MOD": _fn_mod,
    "LEN": _fn_len,
    "UPPER": _fn_upper,
    "LOWER": _fn_lower,
    "TRIM": _fn_trim,
    "CONCAT": _fn_concat,
    "CONCATENATE": _fn_concat,
    "LEFT": _fn_left,
    "RIGHT": _fn_right,
    "MID": _fn_mid,
    "FIND": _fn_find,
    "SUBSTITUTE": _fn_substitute,
    "TEXT": _fn_text,
    "VALUE": _fn_value,
    "VLOOKUP": _fn_vlookup,
    "HLOOKUP": _fn_hlookup,
    "INDEX": _fn_index,
    "MATCH": _fn_match,
    "COUNTIF": _fn_countif,
    "SUMIF": _fn_sumif,
    "AVERAGEIF": _fn_averageif,
    "DATE": _fn_date,
    "YEAR": _fn_year,
    "MONTH": _fn_month,
    "DAY": _fn_day,
    "ISERROR": _fn_iserror,
}

SUPPORTED_FUNCTIONS = tuple(
    sorted([*_FUNCTIONS, "IF", "IFERROR", "TODAY", "NOW", "TRUE", "FALSE", "PI"])
)
