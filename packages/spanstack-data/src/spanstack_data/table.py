"""Analytics ``Table``: columnar records with pandas-style operations and a
safe query mini-language (parsed, never ``eval``-ed)."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import statistics
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from spanstack_data.workbook import Workbook

Row = dict[str, Any]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _numeric(values: Iterable[Any]) -> list[float]:
    return [float(v) for v in values if _is_number(v)]


def _quantile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("quantile of empty data")
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = q * (len(sorted_values) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return sorted_values[int(position)]
    return sorted_values[low] * (high - position) + sorted_values[high] * (position - low)


AGGREGATIONS: dict[str, Callable[[list[Any]], Any]] = {
    "count": lambda values: sum(1 for v in values if v is not None),
    "sum": lambda values: sum(_numeric(values)),
    "mean": lambda values: (
        (sum(_numeric(values)) / len(_numeric(values))) if _numeric(values) else None
    ),
    "avg": lambda values: AGGREGATIONS["mean"](values),
    "average": lambda values: AGGREGATIONS["mean"](values),
    "median": lambda values: statistics.median(_numeric(values)) if _numeric(values) else None,
    "min": lambda values: min((v for v in values if v is not None), default=None),
    "max": lambda values: max((v for v in values if v is not None), default=None),
    "std": lambda values: statistics.stdev(_numeric(values)) if len(_numeric(values)) > 1 else 0.0,
    "var": lambda values: (
        statistics.variance(_numeric(values)) if len(_numeric(values)) > 1 else 0.0
    ),
    "first": lambda values: values[0] if values else None,
    "last": lambda values: values[-1] if values else None,
    "nunique": lambda values: len({v for v in values if v is not None}),
    "count_distinct": lambda values: len({v for v in values if v is not None}),
    "q25": lambda values: _quantile(sorted(_numeric(values)), 0.25) if _numeric(values) else None,
    "q75": lambda values: _quantile(sorted(_numeric(values)), 0.75) if _numeric(values) else None,
    "quantile25": lambda values: AGGREGATIONS["q25"](values),
    "quantile75": lambda values: AGGREGATIONS["q75"](values),
}


def _aggregate(func: str | Callable[[list[Any]], Any], values: list[Any]) -> Any:
    if callable(func):
        return func(values)
    handler = AGGREGATIONS.get(func.lower())
    if handler is None:
        raise ValueError(f"unknown aggregation {func!r}")
    return handler(values)


def _sort_key(value: Any) -> tuple[int, Any]:
    if value is None:
        return (2, 0)
    if isinstance(value, bool):
        return (0, float(value))
    if _is_number(value):
        return (0, float(value))
    if isinstance(value, (datetime, date)):
        return (0, value.isoformat())
    return (1, str(value).lower())


class Table:
    """A rectangular table: ``columns`` (list[str]) + ``rows`` (list[dict]).

    ``Table(columns, rows)`` where rows may be dicts or sequences aligned
    with ``columns``.  Most operations return a new ``Table``.
    """

    def __init__(
        self,
        columns: Sequence[str] | None = None,
        rows: Iterable[Row | Sequence[Any]] | None = None,
    ) -> None:
        # Table(list_of_dicts) convenience.
        if rows is None and columns is not None and columns and isinstance(columns[0], dict):
            rows = columns  # type: ignore[assignment]
            columns = None
        records: list[Row] = []
        raw_rows = list(rows or [])
        if columns is None:
            derived: list[str] = []
            for row in raw_rows:
                if isinstance(row, dict):
                    for key in row:
                        if key not in derived:
                            derived.append(str(key))
            columns = derived
        self.columns: list[str] = [str(c) for c in columns]
        for row in raw_rows:
            if isinstance(row, dict):
                records.append({column: row.get(column) for column in self.columns})
            else:
                values = list(row)
                records.append(
                    {
                        column: values[i] if i < len(values) else None
                        for i, column in enumerate(self.columns)
                    }
                )
        self.rows: list[Row] = records

    # -- constructors -------------------------------------------------------

    @classmethod
    def from_records(cls, records: Iterable[Row]) -> Table:
        return cls(None, list(records))

    def to_records(self) -> list[Row]:
        return [dict(row) for row in self.rows]

    @classmethod
    def from_csv(cls, source: Any) -> Table:
        from spanstack_data.formats import read_csv

        return read_csv(source)

    @classmethod
    def from_json(cls, source: Any) -> Table:
        from spanstack_data.formats import read_json

        return read_json(source)

    @classmethod
    def from_sqlite(cls, db_path: str | Path, query: str, params: Sequence[Any] = ()) -> Table:
        connection = sqlite3.connect(str(db_path))
        try:
            cursor = connection.execute(query, tuple(params))
            columns = [description[0] for description in cursor.description or []]
            return cls(columns, [list(row) for row in cursor.fetchall()])
        finally:
            connection.close()

    @classmethod
    def from_orm(cls, model_cls: Any) -> Table:
        """Duck-typed ORM import: ``model_cls.query().get()``/``.all()``
        returning objects with ``to_dict()`` (or plain dicts/objects)."""
        items: Any = None
        query_factory = getattr(model_cls, "query", None)
        if callable(query_factory):
            query = query_factory()
            for method in ("get", "all", "fetchall", "list"):
                getter = getattr(query, method, None)
                if callable(getter):
                    items = getter()
                    break
            if items is None and isinstance(query, Iterable):
                items = list(query)
        if items is None:
            for method in ("all", "get", "fetchall"):
                getter = getattr(model_cls, method, None)
                if callable(getter):
                    items = getter()
                    break
        if items is None:
            raise TypeError("model class exposes no query()/all() interface")
        records: list[Row] = []
        for item in items:
            if isinstance(item, dict):
                records.append(dict(item))
            elif hasattr(item, "to_dict") and callable(item.to_dict):
                records.append(dict(item.to_dict()))
            elif hasattr(item, "__dict__"):
                records.append({k: v for k, v in vars(item).items() if not k.startswith("_")})
            else:
                raise TypeError(f"cannot convert ORM item {type(item).__name__} to a record")
        return cls.from_records(records)

    # -- basics ---------------------------------------------------------------

    @property
    def shape(self) -> tuple[int, int]:
        return (len(self.rows), len(self.columns))

    def __len__(self) -> int:
        return len(self.rows)

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self.rows)

    def __getitem__(self, column: str) -> list[Any]:
        if column not in self.columns:
            raise KeyError(column)
        return [row.get(column) for row in self.rows]

    def __repr__(self) -> str:
        return f"Table(columns={self.columns!r}, rows={len(self.rows)})"

    def _check_columns(self, columns: Iterable[str]) -> None:
        for column in columns:
            if column not in self.columns:
                raise KeyError(f"unknown column {column!r}")

    def select(self, *columns: str) -> Table:
        flat: list[str] = []
        for column in columns:
            if isinstance(column, (list, tuple)):
                flat.extend(column)
            else:
                flat.append(column)
        self._check_columns(flat)
        return Table(flat, [{c: row.get(c) for c in flat} for row in self.rows])

    def rename(self, mapping: dict[str, str]) -> Table:
        columns = [mapping.get(c, c) for c in self.columns]
        rows = [{mapping.get(k, k): v for k, v in row.items()} for row in self.rows]
        return Table(columns, rows)

    def filter(self, predicate: Callable[[Row], bool] | str) -> Table:
        if isinstance(predicate, str):
            expression = _parse_expression(predicate)
            return Table(self.columns, [r for r in self.rows if _eval_expression(expression, r)])
        return Table(self.columns, [r for r in self.rows if predicate(r)])

    def sort(self, by: str | Sequence[str], reverse: bool = False) -> Table:
        keys = [by] if isinstance(by, str) else list(by)
        self._check_columns(keys)
        rows = sorted(
            self.rows,
            key=lambda row: tuple(_sort_key(row.get(k)) for k in keys),
            reverse=reverse,
        )
        return Table(self.columns, rows)

    def limit(self, count: int) -> Table:
        return Table(self.columns, self.rows[:count])

    def offset(self, count: int) -> Table:
        return Table(self.columns, self.rows[count:])

    def head(self, count: int = 5) -> Table:
        return self.limit(count)

    def tail(self, count: int = 5) -> Table:
        return Table(self.columns, self.rows[-count:] if count else [])

    def distinct(self, subset: Sequence[str] | None = None) -> Table:
        keys = list(subset) if subset else self.columns
        self._check_columns(keys)
        seen: set[tuple[Any, ...]] = set()
        rows: list[Row] = []
        for row in self.rows:
            marker = tuple(_hashable(row.get(k)) for k in keys)
            if marker not in seen:
                seen.add(marker)
                rows.append(row)
        return Table(self.columns, rows)

    # -- grouping / reshaping -------------------------------------------------

    def group_by(
        self,
        keys: str | Sequence[str],
        aggregations: dict[str, Any] | None = None,
    ) -> Table:
        """Group rows; ``aggregations`` maps column -> func name, list of
        func names, or callable.  ``{"total": ("amount", "sum")}`` names the
        output column explicitly.  Output columns: keys, then
        ``<column>_<func>`` (``count`` for ``*``)."""
        key_list = [keys] if isinstance(keys, str) else list(keys)
        self._check_columns(key_list)
        groups: dict[tuple[Any, ...], list[Row]] = {}
        order: list[tuple[Any, ...]] = []
        for row in self.rows:
            marker = tuple(_hashable(row.get(k)) for k in key_list)
            if marker not in groups:
                groups[marker] = []
                order.append(marker)
            groups[marker].append(row)
        specs: list[tuple[str, str, Any]] = []  # output, column, func
        for column, func in (aggregations or {}).items():
            if isinstance(func, tuple) and len(func) == 2:
                specs.append((column, func[0], func[1]))
            elif isinstance(func, (list, tuple)):
                for item in func:
                    specs.append((f"{column}_{item}", column, item))
            elif callable(func):
                specs.append((f"{column}_{getattr(func, '__name__', 'agg')}", column, func))
            elif column == "*":
                specs.append((str(func), column, func))
            else:
                specs.append((f"{column}_{func}", column, func))
        out_columns = [*key_list, *[spec[0] for spec in specs]]
        out_rows: list[Row] = []
        for marker in order:
            members = groups[marker]
            record: Row = {k: members[0].get(k) for k in key_list}
            for output, column, func in specs:
                if column == "*":
                    values: list[Any] = [1] * len(members)
                else:
                    values = [member.get(column) for member in members]
                record[output] = _aggregate(func, values)
            out_rows.append(record)
        return Table(out_columns, out_rows)

    def join(
        self,
        other: Table,
        on: str | Sequence[str],
        how: str = "inner",
    ) -> Table:
        """Join on shared key column(s).  Overlapping non-key columns are
        suffixed ``_x`` (left) and ``_y`` (right)."""
        if how not in ("inner", "left", "right", "full"):
            raise ValueError(f"unknown join type {how!r}")
        keys = [on] if isinstance(on, str) else list(on)
        self._check_columns(keys)
        other._check_columns(keys)
        overlap = [c for c in self.columns if c in other.columns and c not in keys]
        left_names = {c: (f"{c}_x" if c in overlap else c) for c in self.columns}
        right_names = {c: (f"{c}_y" if c in overlap else c) for c in other.columns if c not in keys}
        out_columns = [left_names[c] for c in self.columns] + list(right_names.values())
        right_index: dict[tuple[Any, ...], list[Row]] = {}
        for row in other.rows:
            marker = tuple(_hashable(row.get(k)) for k in keys)
            right_index.setdefault(marker, []).append(row)
        out_rows: list[Row] = []
        matched_right: set[int] = set()

        def merged(left: Row | None, right: Row | None) -> Row:
            record: Row = {}
            for column in self.columns:
                if left is not None:
                    record[left_names[column]] = left.get(column)
                elif column in keys and right is not None:
                    record[left_names[column]] = right.get(column)
                else:
                    record[left_names[column]] = None
            for column, name in right_names.items():
                record[name] = right.get(column) if right is not None else None
            return record

        for left in self.rows:
            marker = tuple(_hashable(left.get(k)) for k in keys)
            matches = right_index.get(marker, [])
            if matches:
                for right in matches:
                    matched_right.add(id(right))
                    out_rows.append(merged(left, right))
            elif how in ("left", "full"):
                out_rows.append(merged(left, None))
        if how in ("right", "full"):
            for right in other.rows:
                if id(right) not in matched_right:
                    out_rows.append(merged(None, right))
        return Table(out_columns, out_rows)

    def pivot(
        self,
        index: str,
        columns: str,
        values: str,
        aggfunc: str | Callable[[list[Any]], Any] = "sum",
        margins: bool = False,
    ) -> Table:
        self._check_columns([index, columns, values])
        index_values: list[Any] = []
        column_values: list[Any] = []
        cells: dict[tuple[Any, Any], list[Any]] = {}
        for row in self.rows:
            i, c = row.get(index), row.get(columns)
            if i not in index_values:
                index_values.append(i)
            if c not in column_values:
                column_values.append(c)
            cells.setdefault((_hashable(i), _hashable(c)), []).append(row.get(values))
        index_values.sort(key=_sort_key)
        column_values.sort(key=_sort_key)
        out_columns = [index, *[str(c) for c in column_values]]
        if margins:
            out_columns.append("All")
        out_rows: list[Row] = []
        column_totals: dict[Any, list[Any]] = {c: [] for c in column_values}
        grand: list[Any] = []
        for i in index_values:
            record: Row = {index: i}
            row_values: list[Any] = []
            for c in column_values:
                members = cells.get((_hashable(i), _hashable(c)), [])
                record[str(c)] = _aggregate(aggfunc, members) if members else None
                row_values.extend(members)
                column_totals[c].extend(members)
                grand.extend(members)
            if margins:
                record["All"] = _aggregate(aggfunc, row_values) if row_values else None
            out_rows.append(record)
        if margins:
            record = {index: "All"}
            for c in column_values:
                members = column_totals[c]
                record[str(c)] = _aggregate(aggfunc, members) if members else None
            record["All"] = _aggregate(aggfunc, grand) if grand else None
            out_rows.append(record)
        return Table(out_columns, out_rows)

    def melt(
        self,
        id_vars: str | Sequence[str],
        value_vars: Sequence[str] | None = None,
        var_name: str = "variable",
        value_name: str = "value",
    ) -> Table:
        ids = [id_vars] if isinstance(id_vars, str) else list(id_vars)
        values = list(value_vars) if value_vars else [c for c in self.columns if c not in ids]
        self._check_columns([*ids, *values])
        out_rows: list[Row] = []
        for row in self.rows:
            for column in values:
                record = {k: row.get(k) for k in ids}
                record[var_name] = column
                record[value_name] = row.get(column)
                out_rows.append(record)
        return Table([*ids, var_name, value_name], out_rows)

    def rolling(
        self,
        column: str,
        window: int,
        func: str = "mean",
        output: str | None = None,
    ) -> Table:
        """Add a trailing-window aggregate column (partial windows at start)."""
        self._check_columns([column])
        if window < 1:
            raise ValueError("window must be >= 1")
        output = output or f"{column}_rolling_{func}"
        values = [row.get(column) for row in self.rows]
        out_rows: list[Row] = []
        for i, row in enumerate(self.rows):
            record = dict(row)
            record[output] = _aggregate(func, values[max(0, i - window + 1) : i + 1])
            out_rows.append(record)
        columns = self.columns if output in self.columns else [*self.columns, output]
        return Table(columns, out_rows)

    # -- statistics -------------------------------------------------------------

    def _numeric_columns(self) -> list[str]:
        return [
            column
            for column in self.columns
            if any(_is_number(row.get(column)) for row in self.rows)
        ]

    def describe(self) -> Table:
        """Summary statistics: one row per statistic, one column per
        numeric column (count/mean/std/min/25%/50%/75%/max)."""
        numeric = self._numeric_columns()
        stats: dict[str, dict[str, Any]] = {}
        for column in numeric:
            values = sorted(_numeric(row.get(column) for row in self.rows))
            stats[column] = {
                "count": len(values),
                "mean": sum(values) / len(values) if values else None,
                "std": statistics.stdev(values) if len(values) > 1 else 0.0,
                "min": values[0] if values else None,
                "25%": _quantile(values, 0.25) if values else None,
                "50%": _quantile(values, 0.5) if values else None,
                "75%": _quantile(values, 0.75) if values else None,
                "max": values[-1] if values else None,
            }
        rows = [
            {"statistic": name, **{c: stats[c][name] for c in numeric}}
            for name in ("count", "mean", "std", "min", "25%", "50%", "75%", "max")
        ]
        return Table(["statistic", *numeric], rows)

    def correlation(self) -> Table:
        """Pearson correlation matrix over numeric columns."""
        numeric = self._numeric_columns()
        rows: list[Row] = []
        for left in numeric:
            record: Row = {"column": left}
            for right in numeric:
                pairs = [
                    (float(row[left]), float(row[right]))
                    for row in self.rows
                    if _is_number(row.get(left)) and _is_number(row.get(right))
                ]
                record[right] = _pearson(pairs)
            rows.append(record)
        return Table(["column", *numeric], rows)

    def histogram(self, column: str, bins: int = 10) -> Table:
        self._check_columns([column])
        values = _numeric(row.get(column) for row in self.rows)
        if not values:
            return Table(["bin_start", "bin_end", "count"], [])
        low, high = min(values), max(values)
        if low == high:
            return Table(
                ["bin_start", "bin_end", "count"],
                [{"bin_start": low, "bin_end": high, "count": len(values)}],
            )
        width = (high - low) / bins
        counts = [0] * bins
        for value in values:
            index = min(int((value - low) / width), bins - 1)
            counts[index] += 1
        rows = [
            {
                "bin_start": low + i * width,
                "bin_end": low + (i + 1) * width,
                "count": counts[i],
            }
            for i in range(bins)
        ]
        return Table(["bin_start", "bin_end", "count"], rows)

    def outliers(self, column: str, method: str = "iqr") -> Table:
        """Return a copy of the table with an ``is_outlier`` flag column.

        ``method='iqr'`` flags values outside 1.5*IQR; ``'zscore'`` flags
        |z| > 3.  Filter the result on ``is_outlier`` for just the outliers.
        """
        self._check_columns([column])
        values = sorted(_numeric(row.get(column) for row in self.rows))
        if not values:
            return Table(
                [*self.columns, "is_outlier"], [{**r, "is_outlier": False} for r in self.rows]
            )
        if method == "iqr":
            q1, q3 = _quantile(values, 0.25), _quantile(values, 0.75)
            spread = q3 - q1
            low, high = q1 - 1.5 * spread, q3 + 1.5 * spread
            flag = lambda v: _is_number(v) and (v < low or v > high)  # noqa: E731
        elif method == "zscore":
            mean = sum(values) / len(values)
            deviation = statistics.pstdev(values) if len(values) > 1 else 0.0
            flag = lambda v: _is_number(v) and deviation > 0 and abs(v - mean) / deviation > 3  # noqa: E731
        else:
            raise ValueError(f"unknown outlier method {method!r}")
        rows = [{**row, "is_outlier": bool(flag(row.get(column)))} for row in self.rows]
        columns = self.columns if "is_outlier" in self.columns else [*self.columns, "is_outlier"]
        return Table(columns, rows)

    # -- cleaning -----------------------------------------------------------------

    def fillna(self, value: Any) -> Table:
        if isinstance(value, dict):
            rows = [
                {
                    c: (value.get(c) if row.get(c) is None and c in value else row.get(c))
                    for c in self.columns
                }
                for row in self.rows
            ]
        else:
            rows = [
                {c: (value if row.get(c) is None else row.get(c)) for c in self.columns}
                for row in self.rows
            ]
        return Table(self.columns, rows)

    def dropna(self, subset: Sequence[str] | None = None) -> Table:
        keys = list(subset) if subset else self.columns
        self._check_columns(keys)
        return Table(
            self.columns,
            [row for row in self.rows if all(row.get(k) is not None for k in keys)],
        )

    def clean(self) -> Table:
        """Trim strings, coerce numeric strings, drop exact duplicate rows."""
        rows: list[Row] = []
        for row in self.rows:
            record: Row = {}
            for column in self.columns:
                value = row.get(column)
                if isinstance(value, str):
                    value = value.strip()
                    if value == "":
                        value = None
                    else:
                        coerced = _coerce_number(value)
                        if coerced is not None:
                            value = coerced
                record[column] = value
            rows.append(record)
        return Table(self.columns, rows).distinct()

    # -- query DSL ------------------------------------------------------------------

    def query(self, dsl: str) -> Table:
        """Run the safe query mini-language, e.g.::

            where amount > 100 and region == 'North'
            | group by region agg sum(amount) as total, count(*) as n
            | sort total desc | limit 10

        Stages: ``where``/``filter``, ``select``, ``group by ... agg ...``,
        ``sort``/``order by``, ``limit``, ``offset``, ``distinct``.
        Expressions support comparisons, ``and``/``or``/``not``, ``in (...)``,
        ``contains``, ``is null`` / ``is not null``.  No ``eval`` is used.
        """
        table = self
        for stage in _split_stages(dsl):
            table = _apply_stage(table, stage.strip())
        return table

    # -- export -----------------------------------------------------------------------

    def to_workbook(self, name: str = "Sheet1") -> Workbook:
        """Workbook with one sheet named ``name`` holding this table."""
        from spanstack_data.workbook import Sheet, Workbook

        workbook = Workbook()
        sheet = Sheet.from_table(self, name=name)
        sheet._workbook = workbook
        workbook._sheets.append(sheet)
        return workbook

    def to_csv(self) -> str:
        from spanstack_data.formats import write_csv

        result = write_csv(self)
        assert isinstance(result, str)
        return result

    def to_json(self) -> str:
        from spanstack_data.formats import write_json

        result = write_json(self)
        assert isinstance(result, str)
        return result

    def to_html(self) -> str:
        from spanstack_data.formats import table_to_html

        return table_to_html(self)

    def to_markdown(self) -> str:
        from spanstack_data.formats import table_to_markdown

        return table_to_markdown(self)


def _hashable(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return json.dumps(value, sort_keys=True, default=str)
    return value


def _coerce_number(text: str) -> int | float | None:
    if re.fullmatch(r"-?[0-9]+", text) and not re.fullmatch(r"-?0[0-9]+", text):
        return int(text)
    if re.fullmatch(r"-?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
        return float(text)
    return None


def _pearson(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 2:
        return None
    mean_x = sum(p[0] for p in pairs) / len(pairs)
    mean_y = sum(p[1] for p in pairs) / len(pairs)
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in pairs)
    denominator = math.sqrt(
        sum((x - mean_x) ** 2 for x, _ in pairs) * sum((y - mean_y) ** 2 for _, y in pairs)
    )
    if denominator == 0:
        return None
    return numerator / denominator


# --------------------------------------------------------------------------
# Query DSL: tokenizer / expression parser / stage application
# --------------------------------------------------------------------------

_DSL_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<string>'(?:[^']|'')*'|"(?:[^"]|"")*")
  | (?P<number>-?(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)(?:[eE][+-]?[0-9]+)?)
  | (?P<op>==|!=|>=|<=|>|<|=)
  | (?P<punct>[(),*])
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*|\[[^\]]+\]|`[^`]+`)
    """,
    re.VERBOSE,
)


def _split_stages(dsl: str) -> list[str]:
    stages: list[str] = []
    current: list[str] = []
    quote: str | None = None
    for ch in dsl:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            current.append(ch)
        elif ch == "|":
            stages.append("".join(current))
            current = []
        else:
            current.append(ch)
    stages.append("".join(current))
    return [stage for stage in stages if stage.strip()]


class _DslParser:
    def __init__(self, text: str) -> None:
        self.tokens: list[tuple[str, str]] = []
        pos = 0
        while pos < len(text):
            match = _DSL_TOKEN_RE.match(text, pos)
            if not match:
                raise ValueError(f"unexpected character {text[pos]!r} in query")
            pos = match.end()
            if match.lastgroup != "ws":
                self.tokens.append((match.lastgroup or "", match.group()))
        self.pos = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def next(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise ValueError("unexpected end of query")
        self.pos += 1
        return token

    def accept_keyword(self, *words: str) -> bool:
        token = self.peek()
        if token and token[0] == "ident" and token[1].lower() in words:
            self.pos += 1
            return True
        return False

    def accept_punct(self, punct: str) -> bool:
        token = self.peek()
        if token and token == ("punct", punct):
            self.pos += 1
            return True
        return False

    def expect_punct(self, punct: str) -> None:
        if not self.accept_punct(punct):
            raise ValueError(f"expected {punct!r} in query")

    def parse_expression(self) -> tuple:
        return self._parse_or()

    def _parse_or(self) -> tuple:
        node = self._parse_and()
        while self.accept_keyword("or"):
            node = ("or", node, self._parse_and())
        return node

    def _parse_and(self) -> tuple:
        node = self._parse_not()
        while self.accept_keyword("and"):
            node = ("and", node, self._parse_not())
        return node

    def _parse_not(self) -> tuple:
        if self.accept_keyword("not"):
            return ("not", self._parse_not())
        return self._parse_comparison()

    def _parse_comparison(self) -> tuple:
        node = self._parse_operand()
        token = self.peek()
        if token and token[0] == "op":
            self.next()
            op = "==" if token[1] == "=" else token[1]
            return ("cmp", op, node, self._parse_operand())
        if self.accept_keyword("in"):
            self.expect_punct("(")
            values = [self._parse_operand()]
            while self.accept_punct(","):
                values.append(self._parse_operand())
            self.expect_punct(")")
            return ("in", node, tuple(values))
        if self.accept_keyword("contains"):
            return ("contains", node, self._parse_operand())
        if self.accept_keyword("is"):
            negated = self.accept_keyword("not")
            if not self.accept_keyword("null", "none"):
                raise ValueError("expected 'null' after 'is' in query")
            return ("isnull", node, negated)
        return node

    def _parse_operand(self) -> tuple:
        token = self.next()
        kind, text = token
        if kind == "punct" and text == "(":
            node = self.parse_expression()
            self.expect_punct(")")
            return node
        if kind == "string":
            return ("lit", text[1:-1].replace(text[0] * 2, text[0]))
        if kind == "number":
            return ("lit", float(text) if ("." in text or "e" in text.lower()) else int(text))
        if kind == "ident":
            lowered = text.lower()
            if lowered == "true":
                return ("lit", True)
            if lowered == "false":
                return ("lit", False)
            if lowered in ("null", "none"):
                return ("lit", None)
            name = text[1:-1] if text[0] in "[`" else text
            return ("col", name)
        raise ValueError(f"unexpected token {text!r} in query")


def _parse_expression(text: str) -> tuple:
    parser = _DslParser(text)
    node = parser.parse_expression()
    if parser.pos != len(parser.tokens):
        raise ValueError("trailing tokens in query expression")
    return node


def _eval_expression(node: tuple, row: Row) -> Any:
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "col":
        if node[1] not in row:
            raise KeyError(f"unknown column {node[1]!r} in query")
        return row[node[1]]
    if kind == "and":
        return bool(_eval_expression(node[1], row)) and bool(_eval_expression(node[2], row))
    if kind == "or":
        return bool(_eval_expression(node[1], row)) or bool(_eval_expression(node[2], row))
    if kind == "not":
        return not _eval_expression(node[1], row)
    if kind == "cmp":
        left = _eval_expression(node[2], row)
        right = _eval_expression(node[3], row)
        op = node[1]
        if left is None or right is None:
            if op == "==":
                return left is None and right is None
            if op == "!=":
                return not (left is None and right is None)
            return False
        try:
            return {
                "==": left == right,
                "!=": left != right,
                ">": left > right,
                "<": left < right,
                ">=": left >= right,
                "<=": left <= right,
            }[op]
        except TypeError:
            return False
    if kind == "in":
        value = _eval_expression(node[1], row)
        return any(value == _eval_expression(item, row) for item in node[2])
    if kind == "contains":
        haystack = _eval_expression(node[1], row)
        needle = _eval_expression(node[2], row)
        if isinstance(haystack, str) and isinstance(needle, str):
            return needle.lower() in haystack.lower()
        if isinstance(haystack, (list, tuple, set)):
            return needle in haystack
        return False
    if kind == "isnull":
        result = _eval_expression(node[1], row) is None
        return not result if node[2] else result
    raise ValueError(f"bad query node {kind!r}")


def _apply_stage(table: Table, stage: str) -> Table:
    lowered = stage.lower()
    if lowered.startswith(("where ", "filter ")):
        expression = _parse_expression(stage.split(None, 1)[1])
        return Table(
            table.columns,
            [row for row in table.rows if _eval_expression(expression, row)],
        )
    if lowered.startswith("select "):
        columns = [part.strip().strip("[]`") for part in stage[7:].split(",")]
        return table.select(*[c for c in columns if c])
    if lowered.startswith("group by "):
        return _apply_group_stage(table, stage)
    if lowered.startswith(("sort ", "order by ")):
        rest = stage.split(None, 2)[-1] if lowered.startswith("order") else stage[5:]
        parts = rest.strip().split()
        column = parts[0].strip("[]`")
        reverse = len(parts) > 1 and parts[1].lower() == "desc"
        return table.sort(column, reverse=reverse)
    if lowered.startswith("limit "):
        return table.limit(int(stage.split()[1]))
    if lowered.startswith("offset "):
        return table.offset(int(stage.split()[1]))
    if lowered.startswith("head"):
        parts = stage.split()
        return table.head(int(parts[1]) if len(parts) > 1 else 5)
    if lowered == "distinct":
        return table.distinct()
    # A bare expression stage acts as a filter.
    expression = _parse_expression(stage)
    return Table(table.columns, [r for r in table.rows if _eval_expression(expression, r)])


def _apply_group_stage(table: Table, stage: str) -> Table:
    match = re.match(r"group\s+by\s+(.+?)\s+agg\s+(.+)$", stage, re.IGNORECASE | re.DOTALL)
    if not match:
        raise ValueError("group stage must look like: group by <cols> agg <func(col) as name, ...>")
    keys = [part.strip().strip("[]`") for part in match.group(1).split(",")]
    aggregations: dict[str, Any] = {}
    for item in _split_top_level_commas(match.group(2)):
        agg_match = re.match(
            r"(\w+)\s*\(\s*([^)]*?)\s*\)(?:\s+as\s+(\w+))?$", item.strip(), re.IGNORECASE
        )
        if not agg_match:
            raise ValueError(f"invalid aggregation {item!r}")
        func, column, alias = agg_match.groups()
        column = column.strip("[]`")
        if alias:
            aggregations[alias] = (column, func.lower())
        elif column == "*":
            aggregations["*"] = func.lower()
        else:
            existing = aggregations.get(column)
            if existing is None:
                aggregations[column] = func.lower()
            elif isinstance(existing, list):
                existing.append(func.lower())
            else:
                aggregations[column] = [existing, func.lower()]
    return table.group_by(keys, aggregations)


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return [part for part in parts if part.strip()]


__all__ = ["AGGREGATIONS", "Table"]
