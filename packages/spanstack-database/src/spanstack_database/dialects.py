"""SQL dialects: SQLite (stdlib), PostgreSQL (psycopg), MySQL (PyMySQL).

Dialects own everything that differs between engines: placeholder style,
identifier quoting/validation, column types, LIMIT/OFFSET syntax, upsert
syntax, introspection queries, and how a raw DB-API connection is opened.
PostgreSQL/MySQL drivers are imported lazily so the package works with the
standard library alone.
"""

from __future__ import annotations

import importlib
import json
import re
import sqlite3
import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from .errors import DatabaseError

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

COLUMN_KINDS = (
    "integer",
    "bigint",
    "string",
    "text",
    "boolean",
    "float",
    "decimal",
    "date",
    "datetime",
    "json",
    "uuid",
    "binary",
)


class Dialect:
    """Base dialect. Subclasses set the class attributes below."""

    name: str = "base"
    placeholder: str = "?"
    quote_char: str = '"'
    supports_returning: bool = False
    auto_increment_sql: str = ""

    # -- identifiers -----------------------------------------------------
    def quote_identifier(self, name: str) -> str:
        """Quote a (possibly dotted) identifier after strict validation.

        Each dotted part must match ``^[A-Za-z_][A-Za-z0-9_]*$`` (or be
        ``*``); anything else raises :class:`DatabaseError`. This is the
        injection barrier for identifiers, which cannot be bound params.
        """
        if not isinstance(name, str) or not name:
            raise DatabaseError(f"Invalid identifier: {name!r}")
        parts = name.split(".")
        quoted: list[str] = []
        for part in parts:
            if part == "*":
                quoted.append("*")
            elif _IDENTIFIER_RE.match(part):
                q = self.quote_char
                quoted.append(f"{q}{part}{q}")
            else:
                raise DatabaseError(f"Invalid identifier: {name!r}")
        return ".".join(quoted)

    def placeholders(self, count: int) -> str:
        return ", ".join([self.placeholder] * count)

    # -- types -----------------------------------------------------------
    def column_type(self, kind: str, length: Any = None) -> str:
        raise NotImplementedError

    def _string_type(self, length: Any) -> str:
        n = int(length) if length else 255
        if n <= 0:
            raise DatabaseError(f"Invalid string length: {length!r}")
        return f"VARCHAR({n})"

    def _decimal_type(self, length: Any) -> str:
        if isinstance(length, (tuple, list)) and len(length) == 2:
            precision, scale = int(length[0]), int(length[1])
        elif length:
            precision, scale = int(length), 2
        else:
            precision, scale = 10, 2
        return f"DECIMAL({precision},{scale})"

    # -- value adaptation -------------------------------------------------
    def adapt_value(self, value: Any) -> Any:
        """Convert a Python value into something the driver can bind."""
        if isinstance(value, Enum):
            value = value.value
        if isinstance(value, (dict, list)):
            return json.dumps(value)
        if isinstance(value, uuid.UUID):
            return str(value)
        return value

    # -- clause fragments -------------------------------------------------
    def limit_offset_sql(
        self, limit: int | None, offset: int | None, params: Any = None
    ) -> tuple[str, list[Any]]:
        """Return (sql_fragment, params) with limit/offset bound as params."""
        out: list[Any] = list(params) if params else []
        parts: list[str] = []
        if limit is not None:
            parts.append(f"LIMIT {self.placeholder}")
            out.append(int(limit))
        elif offset is not None and self.name == "sqlite":
            parts.append("LIMIT -1")
        elif offset is not None and self.name == "mysql":
            parts.append("LIMIT 18446744073709551615")
        if offset is not None:
            parts.append(f"OFFSET {self.placeholder}")
            out.append(int(offset))
        return " ".join(parts), out

    def upsert_sql(
        self,
        table: str,
        columns: list[str],
        conflict_columns: list[str],
        update_columns: list[str] | None = None,
    ) -> str:
        raise NotImplementedError

    def _upsert_parts(
        self,
        table: str,
        columns: list[str],
        conflict_columns: list[str],
        update_columns: list[str] | None,
    ) -> tuple[str, list[str]]:
        if not columns:
            raise DatabaseError("upsert requires at least one column")
        if not conflict_columns:
            raise DatabaseError("upsert requires conflict_columns")
        quoted_table = self.quote_identifier(table)
        quoted_cols = ", ".join(self.quote_identifier(c) for c in columns)
        head = (
            f"INSERT INTO {quoted_table} ({quoted_cols}) VALUES ({self.placeholders(len(columns))})"
        )
        if update_columns is None:
            update = [c for c in columns if c not in conflict_columns]
        else:
            update = list(update_columns)
        return head, update

    # -- introspection ----------------------------------------------------
    def table_names_sql(self) -> tuple[str, tuple[Any, ...]]:
        raise NotImplementedError

    def has_table_sql(self, table: str) -> tuple[str, tuple[Any, ...]]:
        raise NotImplementedError

    def columns_sql(self, table: str) -> tuple[str, tuple[Any, ...]]:
        raise NotImplementedError

    def normalize_columns(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Normalize introspection rows to name/type/nullable/primary_key/default."""
        out = []
        for row in rows:
            out.append(
                {
                    "name": row.get("name"),
                    "type": row.get("type"),
                    "nullable": bool(row.get("nullable", True)),
                    "primary_key": bool(row.get("primary_key", False)),
                    "default": row.get("default"),
                }
            )
        return out

    # -- connection -------------------------------------------------------
    def connect(self, config: dict[str, Any]) -> Any:
        raise NotImplementedError


class SQLiteDialect(Dialect):
    name = "sqlite"
    placeholder = "?"
    quote_char = '"'
    supports_returning = True  # SQLite >= 3.35
    auto_increment_sql = "AUTOINCREMENT"

    _TYPES = {
        "integer": "INTEGER",
        "bigint": "INTEGER",
        "text": "TEXT",
        "boolean": "BOOLEAN",
        "float": "REAL",
        "date": "DATE",
        "datetime": "DATETIME",
        # TEXT (not JSON) so NUMERIC affinity never mangles stored JSON.
        "json": "TEXT",
        "uuid": "TEXT",
        "binary": "BLOB",
    }

    def column_type(self, kind: str, length: Any = None) -> str:
        if kind == "string":
            return self._string_type(length)
        if kind == "decimal":
            return self._decimal_type(length)
        try:
            return self._TYPES[kind]
        except KeyError:
            raise DatabaseError(f"Unknown column kind: {kind!r}") from None

    def adapt_value(self, value: Any) -> Any:
        value = super().adapt_value(value)
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        if isinstance(value, Decimal):
            return str(value)
        return value

    def upsert_sql(self, table, columns, conflict_columns, update_columns=None) -> str:
        head, update = self._upsert_parts(table, columns, conflict_columns, update_columns)
        conflict = ", ".join(self.quote_identifier(c) for c in conflict_columns)
        if not update:
            return f"{head} ON CONFLICT ({conflict}) DO NOTHING"
        assignments = ", ".join(
            f"{self.quote_identifier(c)} = excluded.{self.quote_identifier(c)}" for c in update
        )
        return f"{head} ON CONFLICT ({conflict}) DO UPDATE SET {assignments}"

    def table_names_sql(self):
        return (
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name",
            (),
        )

    def has_table_sql(self, table):
        return (
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name = ?",
            (table,),
        )

    def columns_sql(self, table):
        # PRAGMA cannot bind the table name; quote_identifier validates it.
        return (f"PRAGMA table_info({self.quote_identifier(table)})", ())

    def normalize_columns(self, rows):
        return [
            {
                "name": row.get("name"),
                "type": row.get("type"),
                "nullable": not bool(row.get("notnull")) and not bool(row.get("pk")),
                "primary_key": bool(row.get("pk")),
                "default": row.get("dflt_value"),
            }
            for row in rows
        ]

    def connect(self, config: dict[str, Any]) -> sqlite3.Connection:
        database = str(config.get("database") or ":memory:")
        busy_timeout_ms = int(config.get("busy_timeout", 5000))
        is_uri = database.startswith("file:")
        is_memory = database == ":memory:" or "mode=memory" in database
        if not is_memory and not is_uri:
            parent = Path(database).expanduser().parent
            if str(parent) not in ("", "."):
                parent.mkdir(parents=True, exist_ok=True)
        try:
            raw = sqlite3.connect(
                database,
                check_same_thread=False,
                isolation_level=None,  # autocommit; transactions are explicit
                timeout=busy_timeout_ms / 1000.0,
                uri=is_uri,
            )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not open SQLite database: {exc}") from exc
        raw.row_factory = sqlite3.Row
        raw.execute("PRAGMA foreign_keys = ON")
        raw.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
        if not is_memory:
            raw.execute("PRAGMA journal_mode = WAL")
        return raw


class PostgresDialect(Dialect):
    name = "postgres"
    placeholder = "%s"
    quote_char = '"'
    supports_returning = True
    auto_increment_sql = "GENERATED BY DEFAULT AS IDENTITY"

    _TYPES = {
        "integer": "INTEGER",
        "bigint": "BIGINT",
        "text": "TEXT",
        "boolean": "BOOLEAN",
        "float": "DOUBLE PRECISION",
        "date": "DATE",
        "datetime": "TIMESTAMP",
        "json": "JSONB",
        "uuid": "UUID",
        "binary": "BYTEA",
    }

    def column_type(self, kind: str, length: Any = None) -> str:
        if kind == "string":
            return self._string_type(length)
        if kind == "decimal":
            return self._decimal_type(length)
        try:
            return self._TYPES[kind]
        except KeyError:
            raise DatabaseError(f"Unknown column kind: {kind!r}") from None

    def upsert_sql(self, table, columns, conflict_columns, update_columns=None) -> str:
        head, update = self._upsert_parts(table, columns, conflict_columns, update_columns)
        conflict = ", ".join(self.quote_identifier(c) for c in conflict_columns)
        if not update:
            return f"{head} ON CONFLICT ({conflict}) DO NOTHING"
        assignments = ", ".join(
            f"{self.quote_identifier(c)} = EXCLUDED.{self.quote_identifier(c)}" for c in update
        )
        return f"{head} ON CONFLICT ({conflict}) DO UPDATE SET {assignments}"

    def table_names_sql(self):
        return (
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = current_schema() ORDER BY table_name",
            (),
        )

    def has_table_sql(self, table):
        return (
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name = %s",
            (table,),
        )

    def columns_sql(self, table):
        return (
            "SELECT c.column_name AS name, c.data_type AS type, "
            "(c.is_nullable = 'YES') AS nullable, c.column_default AS \"default\", "
            "EXISTS (SELECT 1 FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu "
            "ON kcu.constraint_name = tc.constraint_name "
            "AND kcu.table_schema = tc.table_schema "
            "WHERE tc.constraint_type = 'PRIMARY KEY' "
            "AND tc.table_schema = c.table_schema AND tc.table_name = c.table_name "
            "AND kcu.column_name = c.column_name) AS primary_key "
            "FROM information_schema.columns c "
            "WHERE c.table_schema = current_schema() AND c.table_name = %s "
            "ORDER BY c.ordinal_position",
            (table,),
        )

    def connect(self, config: dict[str, Any]) -> Any:
        try:
            psycopg = importlib.import_module("psycopg")
            rows = importlib.import_module("psycopg.rows")
        except ImportError:
            raise DatabaseError(
                "PostgreSQL support requires the psycopg driver; "
                "install it with: pip install 'spanstack-database[postgres]'"
            ) from None
        kwargs: dict[str, Any] = {
            "host": config.get("host") or "localhost",
            "port": int(config.get("port") or 5432),
            "dbname": config.get("database"),
            "user": config.get("username") or config.get("user"),
            "password": config.get("password"),
            "autocommit": True,
            "row_factory": rows.dict_row,
        }
        # Query-string options override URL parts (e.g. ?host=/run/postgresql
        # for a Unix socket, as libpq allows); driver-managed keys are fixed.
        options = config.get("options") or {}
        kwargs.update({k: v for k, v in options.items() if k not in ("autocommit", "row_factory")})
        if kwargs.get("port") is not None:
            kwargs["port"] = int(kwargs["port"])
        try:
            return psycopg.connect(**{k: v for k, v in kwargs.items() if v is not None})
        except Exception as exc:  # driver error type is driver-specific
            raise DatabaseError(f"Could not connect to PostgreSQL: {exc}") from exc


class MySQLDialect(Dialect):
    name = "mysql"
    placeholder = "%s"
    quote_char = "`"
    supports_returning = False
    auto_increment_sql = "AUTO_INCREMENT"

    _TYPES = {
        "integer": "INT",
        "bigint": "BIGINT",
        "text": "TEXT",
        "boolean": "BOOLEAN",
        "float": "DOUBLE",
        "date": "DATE",
        "datetime": "DATETIME",
        "json": "JSON",
        "uuid": "CHAR(36)",
        "binary": "BLOB",
    }

    def column_type(self, kind: str, length: Any = None) -> str:
        if kind == "string":
            return self._string_type(length)
        if kind == "decimal":
            return self._decimal_type(length)
        try:
            return self._TYPES[kind]
        except KeyError:
            raise DatabaseError(f"Unknown column kind: {kind!r}") from None

    def adapt_value(self, value: Any) -> Any:
        value = super().adapt_value(value)
        if isinstance(value, bool):
            return int(value)
        return value

    def upsert_sql(self, table, columns, conflict_columns, update_columns=None) -> str:
        head, update = self._upsert_parts(table, columns, conflict_columns, update_columns)
        if not update:
            # No-op update keeps INSERT IGNORE semantics without hiding errors.
            first = self.quote_identifier(conflict_columns[0])
            return f"{head} ON DUPLICATE KEY UPDATE {first} = {first}"
        assignments = ", ".join(
            f"{self.quote_identifier(c)} = VALUES({self.quote_identifier(c)})" for c in update
        )
        return f"{head} ON DUPLICATE KEY UPDATE {assignments}"

    def table_names_sql(self):
        return (
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = DATABASE() ORDER BY table_name",
            (),
        )

    def has_table_sql(self, table):
        return (
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_name = %s",
            (table,),
        )

    def columns_sql(self, table):
        return (
            "SELECT column_name AS name, data_type AS type, "
            "(is_nullable = 'YES') AS nullable, column_default AS `default`, "
            "(column_key = 'PRI') AS primary_key FROM information_schema.columns "
            "WHERE table_schema = DATABASE() AND table_name = %s "
            "ORDER BY ordinal_position",
            (table,),
        )

    def connect(self, config: dict[str, Any]) -> Any:
        try:
            pymysql = importlib.import_module("pymysql")
            cursors = importlib.import_module("pymysql.cursors")
        except ImportError:
            raise DatabaseError(
                "MySQL support requires the PyMySQL driver; "
                "install it with: pip install 'spanstack-database[mysql]'"
            ) from None
        kwargs: dict[str, Any] = {
            "host": config.get("host") or "localhost",
            "port": int(config.get("port") or 3306),
            "database": config.get("database"),
            "user": config.get("username") or config.get("user"),
            "password": config.get("password"),
            "autocommit": True,
            "cursorclass": cursors.DictCursor,
            "charset": config.get("charset") or "utf8mb4",
        }
        # Query-string options override URL parts (e.g. ?unix_socket=...);
        # driver-managed keys are fixed.
        options = config.get("options") or {}
        kwargs.update({k: v for k, v in options.items() if k not in ("autocommit", "cursorclass")})
        if kwargs.get("port") is not None:
            kwargs["port"] = int(kwargs["port"])
        try:
            return pymysql.connect(**{k: v for k, v in kwargs.items() if v is not None})
        except Exception as exc:  # driver error type is driver-specific
            raise DatabaseError(f"Could not connect to MySQL: {exc}") from exc


_DIALECTS: dict[str, type[Dialect]] = {
    "sqlite": SQLiteDialect,
    "postgres": PostgresDialect,
    "postgresql": PostgresDialect,
    "pgsql": PostgresDialect,
    "mysql": MySQLDialect,
    "mariadb": MySQLDialect,
}


def dialect_for_driver(driver: str) -> Dialect:
    try:
        return _DIALECTS[str(driver).lower()]()
    except KeyError:
        raise DatabaseError(f"Unknown database driver: {driver!r}") from None
