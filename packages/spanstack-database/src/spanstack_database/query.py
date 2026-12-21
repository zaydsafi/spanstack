"""Fluent query builder. Values are ALWAYS bound parameters; identifiers
are validated and quoted through the dialect. Operators are whitelisted.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from .dialects import Dialect
from .errors import DatabaseError

_OPERATORS = {"=", "!=", "<>", "<", "<=", ">", ">=", "like", "not like", "is", "is not"}
_JOIN_OPERATORS = {"=", "!=", "<>", "<", "<=", ">", ">="}
_UNSET = object()


def _validate_operator(operator: str) -> str:
    normalized = " ".join(str(operator).strip().lower().split())
    if normalized not in _OPERATORS:
        raise DatabaseError(f"Unsupported operator: {operator!r}")
    return normalized.upper() if normalized in ("like", "not like", "is", "is not") else normalized


def _quote_maybe_alias(dialect: Dialect, identifier: str) -> str:
    """Quote ``col``, ``table.col``, ``table.*`` or ``col AS alias``."""
    text = str(identifier).strip()
    lowered = text.lower()
    if " as " in lowered:
        idx = lowered.index(" as ")
        left, alias = text[:idx].strip(), text[idx + 4 :].strip()
        return f"{dialect.quote_identifier(left)} AS {dialect.quote_identifier(alias)}"
    return dialect.quote_identifier(text)


class _Condition:
    __slots__ = ("connector", "kind", "data")

    def __init__(self, connector: str, kind: str, data: Any) -> None:
        self.connector = connector  # "AND" | "OR"
        self.kind = kind
        self.data = data


class QueryBuilder:
    """Fluent builder bound to a Connection or a Database manager.

    When bound to a Database, reads (get/first/count/exists/paginate/
    aggregates) route to a read connection and writes (insert/update/
    delete/upsert) to the write connection.
    """

    def __init__(self, source: Any, table_name: str) -> None:
        self._source = source
        self._table = table_name
        self._columns: list[str] = ["*"]
        self._distinct = False
        self._wheres: list[_Condition] = []
        self._joins: list[tuple[str, str, str, str, str]] = []
        self._groups: list[str] = []
        self._havings: list[_Condition] = []
        self._orders: list[tuple[str, str]] = []
        self._limit: int | None = None
        self._offset: int | None = None

    # -- plumbing ------------------------------------------------------------
    @property
    def _is_database_source(self) -> bool:
        return bool(getattr(self._source, "_is_database", False))

    @property
    def dialect(self) -> Dialect:
        if self._is_database_source:
            return self._source._dialect_for(None, purpose="write")
        return self._source.dialect

    def _run(self, purpose: str, fn: Callable[[Any], Any]) -> Any:
        if self._is_database_source:
            with self._source.connection(purpose=purpose) as conn:
                return fn(conn)
        return fn(self._source)

    def clone(self) -> QueryBuilder:
        # Share the source (Database/Connection); copy only builder state.
        new = QueryBuilder(self._source, self._table)
        new._columns = list(self._columns)
        new._distinct = self._distinct
        new._wheres = copy.deepcopy(self._wheres)
        new._joins = list(self._joins)
        new._groups = list(self._groups)
        new._havings = copy.deepcopy(self._havings)
        new._orders = list(self._orders)
        new._limit = self._limit
        new._offset = self._offset
        return new

    def __repr__(self) -> str:
        try:
            sql, params = self.to_sql()
        except Exception:
            return f"<QueryBuilder table={self._table!r}>"
        return f"<QueryBuilder {sql} params={params!r}>"

    # -- selection -------------------------------------------------------------
    def select(self, *columns: str) -> QueryBuilder:
        if columns:
            flat: list[str] = []
            for col in columns:
                if isinstance(col, (list, tuple)):
                    flat.extend(str(c) for c in col)
                else:
                    flat.append(str(col))
            self._columns = flat
        return self

    def distinct(self) -> QueryBuilder:
        self._distinct = True
        return self

    # -- where clauses -----------------------------------------------------------
    def _add_where(self, connector: str, args: tuple[Any, ...]) -> QueryBuilder:
        if len(args) == 1 and isinstance(args[0], dict):
            for column, value in args[0].items():
                self._add_basic(connector, column, "=", value)
            return self
        if len(args) == 2:
            column, value = args
            self._add_basic(connector, column, "=", value)
            return self
        if len(args) == 3:
            column, operator, value = args
            self._add_basic(connector, column, operator, value)
            return self
        raise DatabaseError("where() expects (dict), (column, value) or (column, op, value)")

    def _add_basic(self, connector: str, column: str, operator: str, value: Any) -> None:
        op = _validate_operator(operator)
        if value is None and op in ("=", "IS"):
            self._wheres.append(_Condition(connector, "null", (column, False)))
        elif value is None and op in ("!=", "<>", "IS NOT"):
            self._wheres.append(_Condition(connector, "null", (column, True)))
        elif op in ("IS", "IS NOT"):
            raise DatabaseError("IS / IS NOT only support None values")
        else:
            self._wheres.append(_Condition(connector, "basic", (column, op, value)))

    def where(self, *args: Any) -> QueryBuilder:
        return self._add_where("AND", args)

    def or_where(self, *args: Any) -> QueryBuilder:
        return self._add_where("OR", args)

    def where_in(self, column: str, values: Iterable[Any]) -> QueryBuilder:
        self._wheres.append(_Condition("AND", "in", (column, list(values), False)))
        return self

    def where_not_in(self, column: str, values: Iterable[Any]) -> QueryBuilder:
        self._wheres.append(_Condition("AND", "in", (column, list(values), True)))
        return self

    def or_where_in(self, column: str, values: Iterable[Any]) -> QueryBuilder:
        self._wheres.append(_Condition("OR", "in", (column, list(values), False)))
        return self

    def where_between(self, column: str, low: Any, high: Any) -> QueryBuilder:
        self._wheres.append(_Condition("AND", "between", (column, low, high, False)))
        return self

    def where_not_between(self, column: str, low: Any, high: Any) -> QueryBuilder:
        self._wheres.append(_Condition("AND", "between", (column, low, high, True)))
        return self

    def where_like(self, column: str, pattern: str, *, escape: str | None = None) -> QueryBuilder:
        return self._add_like("AND", column, pattern, escape)

    def or_where_like(
        self, column: str, pattern: str, *, escape: str | None = None
    ) -> QueryBuilder:
        return self._add_like("OR", column, pattern, escape)

    def _add_like(
        self, connector: str, column: str, pattern: str, escape: str | None
    ) -> QueryBuilder:
        if escape is not None and (len(escape) != 1 or escape in "'\\\""):
            raise DatabaseError("LIKE escape must be a single character other than a quote")
        self._wheres.append(_Condition(connector, "like", (column, pattern, escape)))
        return self

    def where_null(self, column: str) -> QueryBuilder:
        self._wheres.append(_Condition("AND", "null", (column, False)))
        return self

    def where_not_null(self, column: str) -> QueryBuilder:
        self._wheres.append(_Condition("AND", "null", (column, True)))
        return self

    def where_group(self, callback: Callable[[QueryBuilder], Any]) -> QueryBuilder:
        return self._group("AND", callback)

    def or_where_group(self, callback: Callable[[QueryBuilder], Any]) -> QueryBuilder:
        return self._group("OR", callback)

    def _group(self, connector: str, callback: Callable[[QueryBuilder], Any]) -> QueryBuilder:
        sub = QueryBuilder(self._source, self._table)
        callback(sub)
        if sub._wheres:
            self._wheres.append(_Condition(connector, "group", sub._wheres))
        return self

    # -- joins / grouping / ordering ---------------------------------------------
    def join(self, table: str, left: str, operator: str, right: str) -> QueryBuilder:
        return self._join("INNER", table, left, operator, right)

    def left_join(self, table: str, left: str, operator: str, right: str) -> QueryBuilder:
        return self._join("LEFT", table, left, operator, right)

    def right_join(self, table: str, left: str, operator: str, right: str) -> QueryBuilder:
        return self._join("RIGHT", table, left, operator, right)

    def _join(self, kind: str, table: str, left: str, operator: str, right: str) -> QueryBuilder:
        op = _validate_operator(operator)
        if op.lower() not in _JOIN_OPERATORS:
            raise DatabaseError(f"Unsupported join operator: {operator!r}")
        self._joins.append((kind, table, left, op, right))
        return self

    def group_by(self, *columns: str) -> QueryBuilder:
        self._groups.extend(str(c) for c in columns)
        return self

    def having(self, *args: Any) -> QueryBuilder:
        if len(args) == 2:
            column, value = args
            operator = "="
        elif len(args) == 3:
            column, operator, value = args
        else:
            raise DatabaseError("having() expects (column, value) or (column, op, value)")
        op = _validate_operator(operator)
        self._havings.append(_Condition("AND", "basic", (column, op, value)))
        return self

    def order_by(self, column: str, direction: str = "asc") -> QueryBuilder:
        normalized = str(direction).lower()
        if normalized not in ("asc", "desc"):
            raise DatabaseError(f"Invalid order direction: {direction!r}")
        self._orders.append((column, normalized.upper()))
        return self

    def limit(self, count: int) -> QueryBuilder:
        if int(count) < 0:
            raise DatabaseError("limit must be >= 0")
        self._limit = int(count)
        return self

    def offset(self, count: int) -> QueryBuilder:
        if int(count) < 0:
            raise DatabaseError("offset must be >= 0")
        self._offset = int(count)
        return self

    # -- compilation ---------------------------------------------------------------
    def _compile_conditions(
        self, dialect: Dialect, conditions: list[_Condition]
    ) -> tuple[str, list[Any]]:
        parts: list[str] = []
        params: list[Any] = []
        for index, condition in enumerate(conditions):
            fragment, frag_params = self._compile_condition(dialect, condition)
            if index == 0:
                parts.append(fragment)
            else:
                parts.append(f"{condition.connector} {fragment}")
            params.extend(frag_params)
        return " ".join(parts), params

    def _compile_condition(self, dialect: Dialect, condition: _Condition) -> tuple[str, list[Any]]:
        q = dialect.quote_identifier
        ph = dialect.placeholder
        kind, data = condition.kind, condition.data
        if kind == "basic":
            column, operator, value = data
            return f"{q(column)} {operator} {ph}", [value]
        if kind == "like":
            column, pattern, escape = data
            sql = f"{q(column)} LIKE {ph}"
            if escape is not None:
                sql += f" ESCAPE '{escape}'"
            return sql, [pattern]
        if kind == "null":
            column, negated = data
            return f"{q(column)} IS {'NOT ' if negated else ''}NULL", []
        if kind == "in":
            column, values, negated = data
            if not values:
                return ("1 = 1" if negated else "1 = 0"), []
            placeholders = dialect.placeholders(len(values))
            not_sql = "NOT " if negated else ""
            return f"{q(column)} {not_sql}IN ({placeholders})", list(values)
        if kind == "between":
            column, low, high, negated = data
            not_sql = "NOT " if negated else ""
            return f"{q(column)} {not_sql}BETWEEN {ph} AND {ph}", [low, high]
        if kind == "group":
            inner, params = self._compile_conditions(dialect, data)
            return f"({inner})", params
        raise DatabaseError(f"Unknown condition kind: {kind!r}")

    def _compile_select(self, dialect: Dialect) -> tuple[str, list[Any]]:
        q = dialect.quote_identifier
        columns = ", ".join(_quote_maybe_alias(dialect, c) for c in self._columns)
        distinct = "DISTINCT " if self._distinct else ""
        sql = f"SELECT {distinct}{columns} FROM {_quote_maybe_alias(dialect, self._table)}"
        params: list[Any] = []
        for kind, table, left, operator, right in self._joins:
            sql += (
                f" {kind} JOIN {_quote_maybe_alias(dialect, table)} "
                f"ON {q(left)} {operator} {q(right)}"
            )
        if self._wheres:
            where_sql, where_params = self._compile_conditions(dialect, self._wheres)
            sql += f" WHERE {where_sql}"
            params.extend(where_params)
        if self._groups:
            sql += " GROUP BY " + ", ".join(q(c) for c in self._groups)
        if self._havings:
            having_sql, having_params = self._compile_conditions(dialect, self._havings)
            sql += f" HAVING {having_sql}"
            params.extend(having_params)
        if self._orders:
            sql += " ORDER BY " + ", ".join(
                f"{q(col)} {direction}" for col, direction in self._orders
            )
        limit_sql, params = dialect.limit_offset_sql(self._limit, self._offset, params)
        if limit_sql:
            sql += f" {limit_sql}"
        return sql, params

    def to_sql(self) -> tuple[str, list[Any]]:
        """Compiled SELECT SQL and bound params (for inspection/tests)."""
        return self._compile_select(self.dialect)

    def _compile_where(self, dialect: Dialect) -> tuple[str, list[Any]]:
        if not self._wheres:
            return "", []
        where_sql, params = self._compile_conditions(dialect, self._wheres)
        return f" WHERE {where_sql}", params

    # -- read terminals ---------------------------------------------------------------
    def get(self) -> list[dict[str, Any]]:
        def _get(conn: Any) -> list[dict[str, Any]]:
            sql, params = self._compile_select(conn.dialect)
            return conn.fetch_all(sql, params)

        return self._run("read", _get)

    def first(self) -> dict[str, Any] | None:
        rows = self.clone().limit(1).get()
        return rows[0] if rows else None

    def value(self, column: str) -> Any:
        row = self.clone().select(column).first()
        if not row:
            return None
        return next(iter(row.values()))

    def pluck(self, column: str) -> list[Any]:
        return [next(iter(row.values())) for row in self.clone().select(column).get()]

    def count(self) -> int:
        def _count(conn: Any) -> int:
            dialect = conn.dialect
            if self._groups or self._distinct:
                inner_builder = self.clone()
                inner_builder._orders = []
                inner_builder._limit = None
                inner_builder._offset = None
                inner_sql, inner_params = inner_builder._compile_select(dialect)
                sql = f"SELECT COUNT(*) AS aggregate FROM ({inner_sql}) AS subquery"
                return int(conn.fetch_value(sql, inner_params) or 0)
            q = dialect.quote_identifier
            sql = f"SELECT COUNT(*) AS aggregate FROM {_quote_maybe_alias(dialect, self._table)}"
            params: list[Any] = []
            for kind, table, left, operator, right in self._joins:
                sql += (
                    f" {kind} JOIN {_quote_maybe_alias(dialect, table)} "
                    f"ON {q(left)} {operator} {q(right)}"
                )
            where_sql, where_params = self._compile_where(dialect)
            sql += where_sql
            params.extend(where_params)
            return int(conn.fetch_value(sql, params) or 0)

        return self._run("read", _count)

    def exists(self) -> bool:
        return (
            self.clone().select(self._columns[0] if self._columns else "*").limit(1).first()
            is not None
        )

    def paginate(self, page: int = 1, per_page: int = 20) -> dict[str, Any]:
        if page < 1 or per_page < 1:
            raise DatabaseError("page and per_page must be >= 1")
        total = self.clone().count()
        data = self.clone().limit(per_page).offset((page - 1) * per_page).get()
        pages = math.ceil(total / per_page) if total else 0
        return {
            "data": data,
            "total": total,
            "page": page,
            "per_page": per_page,
            "pages": pages,
            "has_next": page < pages,
            "has_previous": page > 1,
        }

    def _aggregate(self, function: str, column: str) -> Any:
        def _run_agg(conn: Any) -> Any:
            dialect = conn.dialect
            q = dialect.quote_identifier
            col_sql = "*" if column == "*" else q(column)
            sql = (
                f"SELECT {function}({col_sql}) AS aggregate "
                f"FROM {_quote_maybe_alias(dialect, self._table)}"
            )
            params: list[Any] = []
            for kind, table, left, operator, right in self._joins:
                sql += (
                    f" {kind} JOIN {_quote_maybe_alias(dialect, table)} "
                    f"ON {q(left)} {operator} {q(right)}"
                )
            where_sql, where_params = self._compile_where(dialect)
            sql += where_sql
            params.extend(where_params)
            return conn.fetch_value(sql, params)

        return self._run("read", _run_agg)

    def sum(self, column: str) -> Any:
        return self._aggregate("SUM", column)

    def avg(self, column: str) -> Any:
        return self._aggregate("AVG", column)

    def min(self, column: str) -> Any:
        return self._aggregate("MIN", column)

    def max(self, column: str) -> Any:
        return self._aggregate("MAX", column)

    # -- write terminals ---------------------------------------------------------------
    def insert(self, data: dict[str, Any]) -> int:
        """Insert one row; returns the last insert id (or rowcount)."""
        if not data:
            raise DatabaseError("insert() requires a non-empty dict")

        def _insert(conn: Any) -> int:
            dialect = conn.dialect
            q = dialect.quote_identifier
            columns = list(data.keys())
            quoted = ", ".join(q(c) for c in columns)
            sql = (
                f"INSERT INTO {q(self._table)} ({quoted}) "
                f"VALUES ({dialect.placeholders(len(columns))})"
            )
            values = [data[c] for c in columns]
            if dialect.name == "postgres":
                cursor = conn.execute(f"{sql} RETURNING *", values)
                row = cursor.fetchone()
                if isinstance(row, dict) and row.get("id") is not None:
                    return int(row["id"])
                return int(cursor.rowcount or 0)
            cursor = conn.execute(sql, values)
            last_id = conn.last_insert_id(cursor)
            if last_id is not None:
                return last_id
            return int(cursor.rowcount or 0)

        return self._run("write", _insert)

    def insert_many(self, rows: Sequence[dict[str, Any]]) -> int:
        """Insert many rows; returns the number of rows inserted."""
        if not rows:
            return 0
        columns: list[str] = []
        for row in rows:
            for key in row:
                if key not in columns:
                    columns.append(key)
        if not columns:
            raise DatabaseError("insert_many() rows must be non-empty dicts")

        def _insert_many(conn: Any) -> int:
            dialect = conn.dialect
            q = dialect.quote_identifier
            quoted = ", ".join(q(c) for c in columns)
            sql = (
                f"INSERT INTO {q(self._table)} ({quoted}) "
                f"VALUES ({dialect.placeholders(len(columns))})"
            )
            seq = [[row.get(c) for c in columns] for row in rows]
            cursor = conn.executemany(sql, seq)
            rowcount = cursor.rowcount
            return int(rowcount) if rowcount is not None and rowcount >= 0 else len(rows)

        return self._run("write", _insert_many)

    def update(self, data: dict[str, Any]) -> int:
        if not data:
            raise DatabaseError("update() requires a non-empty dict")

        def _update(conn: Any) -> int:
            dialect = conn.dialect
            q = dialect.quote_identifier
            assignments = ", ".join(f"{q(col)} = {dialect.placeholder}" for col in data)
            where_sql, where_params = self._compile_where(dialect)
            sql = f"UPDATE {q(self._table)} SET {assignments}{where_sql}"
            cursor = conn.execute(sql, [*data.values(), *where_params])
            return int(cursor.rowcount or 0)

        return self._run("write", _update)

    def delete(self) -> int:
        def _delete(conn: Any) -> int:
            dialect = conn.dialect
            where_sql, where_params = self._compile_where(dialect)
            sql = f"DELETE FROM {dialect.quote_identifier(self._table)}{where_sql}"
            cursor = conn.execute(sql, where_params)
            return int(cursor.rowcount or 0)

        return self._run("write", _delete)

    def upsert(
        self,
        data: dict[str, Any] | Sequence[dict[str, Any]],
        conflict_columns: Sequence[str],
        update_columns: Sequence[str] | None = None,
    ) -> int:
        """Insert-or-update on conflict; returns affected row count."""
        rows = [data] if isinstance(data, dict) else list(data)
        if not rows:
            return 0
        total = 0
        for row in rows:
            total += self._upsert_one(row, list(conflict_columns), update_columns)
        return total

    def _upsert_one(
        self,
        row: dict[str, Any],
        conflict_columns: list[str],
        update_columns: Sequence[str] | None,
    ) -> int:
        if not row:
            raise DatabaseError("upsert() requires a non-empty dict")

        def _run_upsert(conn: Any) -> int:
            dialect = conn.dialect
            columns = list(row.keys())
            sql = dialect.upsert_sql(
                self._table,
                columns,
                conflict_columns,
                list(update_columns) if update_columns is not None else None,
            )
            cursor = conn.execute(sql, [row[c] for c in columns])
            return int(cursor.rowcount or 0)

        return self._run("write", _run_upsert)
