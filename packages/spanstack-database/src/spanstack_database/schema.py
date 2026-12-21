"""Schema builder: Column, TableBlueprint, SchemaBuilder.

DDL is generated per-dialect by :meth:`TableBlueprint.to_sql`, so PostgreSQL
and MySQL DDL can be inspected/tested without a live server; SQLite DDL is
executed directly.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from .dialects import Dialect
from .errors import DatabaseError

_FK_ACTIONS = {"CASCADE", "SET NULL", "SET DEFAULT", "RESTRICT", "NO ACTION"}


class _CallableBool(int):
    """A bool that is also a fluent setter.

    ``Column.nullable`` must be readable as a bool *and* callable as
    ``column.nullable(False)`` for chaining; this satisfies both.
    """

    _setter: Callable[[bool], Any]

    def __new__(cls, value: bool, setter: Callable[[bool], Any]) -> _CallableBool:
        obj = super().__new__(cls, 1 if value else 0)
        obj._setter = setter
        return obj

    def __call__(self, value: bool = True) -> Any:
        return self._setter(value)

    def __repr__(self) -> str:
        return "True" if self else "False"


class _CallableDefault:
    """A default value that is also a fluent setter (``column.default(5)``)."""

    def __init__(self, value: Any, setter: Callable[[Any], Any]) -> None:
        self._value = value
        self._setter = setter

    def __call__(self, value: Any) -> Any:
        return self._setter(value)

    def __eq__(self, other: Any) -> bool:
        return bool(self._value == other)

    def __bool__(self) -> bool:
        return bool(self._value)

    def __repr__(self) -> str:
        return repr(self._value)

    __hash__ = None  # type: ignore[assignment]


class _BoolAttr:
    """Descriptor exposing ``_nullable`` etc. as callable bools."""

    def __init__(self, private: str) -> None:
        self.private = private

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self

        def setter(value: bool = True) -> Any:
            setattr(obj, self.private, bool(value))
            return obj

        return _CallableBool(bool(getattr(obj, self.private)), setter)

    def __set__(self, obj: Any, value: bool) -> None:
        setattr(obj, self.private, bool(value))


class _DefaultAttr:
    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self

        def setter(value: Any) -> Any:
            obj._default = value
            return obj

        return _CallableDefault(obj._default, setter)

    def __set__(self, obj: Any, value: Any) -> None:
        obj._default = value


class Column:
    """One column definition.

    ``nullable``/``unique``/``index``/``default`` are readable attributes
    and fluent setters: ``blueprint.string("name").nullable(False).unique()``.
    ``references`` may be ``("users", "id")``, ``"users.id"`` or ``"users"``
    (defaults to ``id``).
    """

    nullable = _BoolAttr("_nullable")
    unique = _BoolAttr("_unique")
    index = _BoolAttr("_index")
    default = _DefaultAttr()

    def __init__(
        self,
        name: str,
        kind: str,
        primary_key: bool = False,
        auto_increment: bool = False,
        nullable: bool = True,
        unique: bool = False,
        default: Any = None,
        length: Any = None,
        index: bool = False,
        references: Any = None,
        on_delete: str | None = None,
        on_update: str | None = None,
    ) -> None:
        self.name = name
        self.kind = kind
        self.primary_key = primary_key
        self.auto_increment = auto_increment
        self._nullable = nullable
        self._unique = unique
        self._default = default
        self.length = length
        self._index = index
        self.references = references
        self.on_delete = on_delete
        self.on_update = on_update

    # Extra fluent helpers beyond the callable attributes above.
    def primary(self) -> Column:
        self.primary_key = True
        return self

    def references_table(self, table: str, column: str = "id") -> Column:
        self.references = (table, column)
        return self

    def __repr__(self) -> str:
        return f"Column({self.name!r}, {self.kind!r})"


def _fk_action(action: str | None) -> str:
    if action is None:
        return ""
    normalized = str(action).upper().replace("_", " ")
    if normalized not in _FK_ACTIONS:
        raise DatabaseError(f"Invalid foreign key action: {action!r}")
    return normalized


def _default_literal(value: Any, dialect: Dialect) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    raise DatabaseError(f"Unsupported column default value: {value!r}")


def _references_parts(references: Any) -> tuple[str, str]:
    if isinstance(references, (tuple, list)) and len(references) == 2:
        return str(references[0]), str(references[1])
    if isinstance(references, str):
        if "." in references:
            table, _, column = references.partition(".")
            return table, column
        return references, "id"
    raise DatabaseError(f"Invalid references value: {references!r}")


def column_sql(column: Column, dialect: Dialect, *, inline_primary: bool = True) -> str:
    """Render one column definition for CREATE/ALTER TABLE."""
    q = dialect.quote_identifier
    parts = [q(column.name)]
    is_identity = column.auto_increment and column.kind in ("integer", "bigint")
    if is_identity and dialect.name == "sqlite":
        # Must be exactly INTEGER PRIMARY KEY for rowid aliasing.
        parts.append("INTEGER")
        if column.primary_key and inline_primary:
            parts.append("PRIMARY KEY AUTOINCREMENT")
    else:
        parts.append(dialect.column_type(column.kind, column.length))
        if is_identity and dialect.auto_increment_sql:
            parts.append(dialect.auto_increment_sql)
        if column.primary_key and inline_primary:
            parts.append("PRIMARY KEY")
    if not column._nullable and not column.primary_key:
        parts.append("NOT NULL")
    if column._unique and not column.primary_key:
        parts.append("UNIQUE")
    if column._default is not None:
        parts.append(f"DEFAULT {_default_literal(column._default, dialect)}")
    if column.references is not None:
        ref_table, ref_column = _references_parts(column.references)
        parts.append(f"REFERENCES {q(ref_table)} ({q(ref_column)})")
        on_delete = _fk_action(column.on_delete)
        on_update = _fk_action(column.on_update)
        if on_delete:
            parts.append(f"ON DELETE {on_delete}")
        if on_update:
            parts.append(f"ON UPDATE {on_update}")
    return " ".join(parts)


class TableBlueprint:
    """Collects columns/constraints for one table; renders DDL via to_sql."""

    def __init__(self) -> None:
        self.columns: list[Column] = []
        self._foreign_keys: list[tuple[str, str, str, str | None, str | None]] = []
        self._indexes: list[tuple[list[str], bool, str | None]] = []
        self._primary: list[str] | None = None
        self._uniques: list[list[str]] = []

    def _add(self, column: Column) -> Column:
        self.columns.append(column)
        return column

    # -- column factories (each returns the Column for fluent modifiers) --
    def id(self, name: str = "id") -> Column:
        return self._add(
            Column(name, "bigint", primary_key=True, auto_increment=True, nullable=False)
        )

    def increments(self, name: str = "id") -> Column:
        return self._add(
            Column(name, "integer", primary_key=True, auto_increment=True, nullable=False)
        )

    def string(self, name: str, length: int = 255) -> Column:
        return self._add(Column(name, "string", length=length))

    def text(self, name: str) -> Column:
        return self._add(Column(name, "text"))

    def integer(self, name: str) -> Column:
        return self._add(Column(name, "integer"))

    def bigint(self, name: str) -> Column:
        return self._add(Column(name, "bigint"))

    def boolean(self, name: str) -> Column:
        return self._add(Column(name, "boolean", default=False))

    def float_(self, name: str) -> Column:
        return self._add(Column(name, "float"))

    def decimal(self, name: str, precision: int = 10, scale: int = 2) -> Column:
        return self._add(Column(name, "decimal", length=(precision, scale)))

    def date(self, name: str) -> Column:
        return self._add(Column(name, "date"))

    def datetime(self, name: str) -> Column:
        return self._add(Column(name, "datetime"))

    def json_(self, name: str) -> Column:
        return self._add(Column(name, "json"))

    def uuid(self, name: str) -> Column:
        return self._add(Column(name, "uuid"))

    def binary(self, name: str) -> Column:
        return self._add(Column(name, "binary"))

    def timestamps(self) -> None:
        self.datetime("created_at").nullable(True)
        self.datetime("updated_at").nullable(True)

    def soft_deletes(self) -> Column:
        return self.datetime("deleted_at").nullable(True)

    # -- constraints -------------------------------------------------------
    def foreign(
        self,
        column: str,
        references_table: str,
        references_column: str = "id",
        on_delete: str | None = None,
        on_update: str | None = None,
    ) -> None:
        self._foreign_keys.append(
            (column, references_table, references_column, on_delete, on_update)
        )

    def index(
        self, columns: str | Iterable[str], unique: bool = False, name: str | None = None
    ) -> None:
        cols = [columns] if isinstance(columns, str) else list(columns)
        self._indexes.append((cols, unique, name))

    def unique(self, columns: str | Iterable[str]) -> None:
        cols = [columns] if isinstance(columns, str) else list(columns)
        self._uniques.append(cols)

    def primary(self, columns: str | Iterable[str]) -> None:
        self._primary = [columns] if isinstance(columns, str) else list(columns)

    # -- DDL rendering ------------------------------------------------------
    def to_sql(self, dialect: Dialect, table_name: str, if_not_exists: bool = False) -> list[str]:
        """CREATE TABLE statement plus any CREATE INDEX statements."""
        q = dialect.quote_identifier
        if not self.columns:
            raise DatabaseError(f"Table {table_name!r} has no columns")
        composite_primary = self._primary is not None
        definitions = [
            column_sql(col, dialect, inline_primary=not composite_primary) for col in self.columns
        ]
        if composite_primary:
            cols = ", ".join(q(c) for c in self._primary or [])
            definitions.append(f"PRIMARY KEY ({cols})")
        for cols_list in self._uniques:
            cols = ", ".join(q(c) for c in cols_list)
            definitions.append(f"UNIQUE ({cols})")
        for col, ref_table, ref_col, on_delete, on_update in self._foreign_keys:
            clause = f"FOREIGN KEY ({q(col)}) REFERENCES {q(ref_table)} ({q(ref_col)})"
            delete_action = _fk_action(on_delete)
            update_action = _fk_action(on_update)
            if delete_action:
                clause += f" ON DELETE {delete_action}"
            if update_action:
                clause += f" ON UPDATE {update_action}"
            definitions.append(clause)
        ine = "IF NOT EXISTS " if if_not_exists else ""
        statements = [f"CREATE TABLE {ine}{q(table_name)} ({', '.join(definitions)})"]
        for column in self.columns:
            if column._index:
                statements.append(index_sql(dialect, table_name, [column.name]))
        for cols_list, unique, name in self._indexes:
            statements.append(index_sql(dialect, table_name, cols_list, unique=unique, name=name))
        return statements


def default_index_name(table: str, columns: list[str], unique: bool = False) -> str:
    prefix = "uniq" if unique else "idx"
    return "_".join([prefix, table, *columns])


def index_sql(
    dialect: Dialect,
    table: str,
    columns: list[str],
    unique: bool = False,
    name: str | None = None,
) -> str:
    q = dialect.quote_identifier
    index_name = name or default_index_name(table, columns, unique)
    unique_sql = "UNIQUE " if unique else ""
    cols = ", ".join(q(c) for c in columns)
    if_not_exists = "IF NOT EXISTS " if dialect.name in ("sqlite", "postgres") else ""
    return f"CREATE {unique_sql}INDEX {if_not_exists}{q(index_name)} ON {q(table)} ({cols})"


class SchemaBuilder:
    """Executes DDL against a Connection or a Database (write routing)."""

    def __init__(self, source: Any, connection_name: str | None = None) -> None:
        self._source = source
        self._connection_name = connection_name

    @property
    def dialect(self) -> Dialect:
        if getattr(self._source, "_is_database", False):
            return self._source._dialect_for(self._connection_name, purpose="write")
        return self._source.dialect

    def _run(self, fn: Callable[[Any], Any]) -> Any:
        if getattr(self._source, "_is_database", False):
            with self._source.connection(self._connection_name, purpose="write") as conn:
                return fn(conn)
        return fn(self._source)

    def create_table(
        self,
        name: str,
        blueprint: Callable[[TableBlueprint], Any] | TableBlueprint | Iterable[Column],
        if_not_exists: bool = False,
    ) -> None:
        if isinstance(blueprint, TableBlueprint):
            bp = blueprint
        elif callable(blueprint):
            bp = TableBlueprint()
            blueprint(bp)
        else:
            bp = TableBlueprint()
            bp.columns.extend(blueprint)

        def _create(conn: Any) -> None:
            statements = bp.to_sql(conn.dialect, name, if_not_exists=if_not_exists)
            with conn.transaction():
                for statement in statements:
                    conn.execute(statement)

        self._run(_create)

    def drop_table(self, name: str, if_exists: bool = False) -> None:
        def _drop(conn: Any) -> None:
            q = conn.dialect.quote_identifier
            ine = "IF EXISTS " if if_exists else ""
            conn.execute(f"DROP TABLE {ine}{q(name)}")

        self._run(_drop)

    def has_table(self, name: str) -> bool:
        def _check(conn: Any) -> bool:
            sql, params = conn.dialect.has_table_sql(name)
            return conn.fetch_one(sql, params) is not None

        return bool(self._run(_check))

    def table_names(self) -> list[str]:
        def _names(conn: Any) -> list[str]:
            sql, params = conn.dialect.table_names_sql()
            return [str(row["name"]) for row in conn.fetch_all(sql, params)]

        return self._run(_names)

    def columns(self, table: str) -> list[dict[str, Any]]:
        def _columns(conn: Any) -> list[dict[str, Any]]:
            sql, params = conn.dialect.columns_sql(table)
            rows = conn.fetch_all(sql, params)
            return conn.dialect.normalize_columns(rows)

        return self._run(_columns)

    def has_column(self, table: str, column: str) -> bool:
        return any(col["name"] == column for col in self.columns(table))

    def add_column(self, table: str, column: Column) -> None:
        def _add(conn: Any) -> None:
            q = conn.dialect.quote_identifier
            # SQLite forbids PRIMARY KEY / UNIQUE in ADD COLUMN.
            stripped = Column(
                column.name,
                column.kind,
                nullable=column._nullable,
                default=column._default,
                length=column.length,
                references=column.references,
                on_delete=column.on_delete,
                on_update=column.on_update,
            )
            with conn.transaction():
                conn.execute(
                    f"ALTER TABLE {q(table)} ADD COLUMN {column_sql(stripped, conn.dialect)}"
                )
                if column._index or column._unique:
                    conn.execute(
                        index_sql(conn.dialect, table, [column.name], unique=column._unique)
                    )

        self._run(_add)

    def drop_column(self, table: str, column: str) -> None:
        def _drop(conn: Any) -> None:
            q = conn.dialect.quote_identifier
            # SQLite refuses to drop an indexed column; remove the
            # conventionally-named index first when present.
            index_name = default_index_name(table, [column])
            try:
                if conn.dialect.name == "mysql":
                    conn.execute(f"DROP INDEX {q(index_name)} ON {q(table)}")
                else:
                    conn.execute(f"DROP INDEX IF EXISTS {q(index_name)}")
            except DatabaseError:
                pass
            conn.execute(f"ALTER TABLE {q(table)} DROP COLUMN {q(column)}")

        self._run(_drop)

    def create_index(
        self,
        table: str,
        columns: str | Iterable[str],
        unique: bool = False,
        name: str | None = None,
    ) -> None:
        cols = [columns] if isinstance(columns, str) else list(columns)

        def _create(conn: Any) -> None:
            conn.execute(index_sql(conn.dialect, table, cols, unique=unique, name=name))

        self._run(_create)

    def drop_index(self, name: str, table: str | None = None) -> None:
        def _drop(conn: Any) -> None:
            q = conn.dialect.quote_identifier
            if conn.dialect.name == "mysql":
                if not table:
                    raise DatabaseError("MySQL drop_index requires the table name")
                conn.execute(f"DROP INDEX {q(name)} ON {q(table)}")
            else:
                conn.execute(f"DROP INDEX IF EXISTS {q(name)}")

        self._run(_drop)

    def rename_table(self, old: str, new: str) -> None:
        def _rename(conn: Any) -> None:
            q = conn.dialect.quote_identifier
            conn.execute(f"ALTER TABLE {q(old)} RENAME TO {q(new)}")

        self._run(_rename)
