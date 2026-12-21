# SQLite test-database helpers: in-memory schema, refresh, rollback.
#
# Stdlib sqlite3 only.  For other databases, wrap your own connection in
# the same shape (execute/commit/rollback) — refresh/rollback here are
# SQLite-specific (sqlite_master, savepoints) and say so.
from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

__all__ = [
    "RefreshDatabase",
    "create_schema",
    "drop_schema",
    "refresh_database",
    "sqlite_memory",
    "transaction_rollback",
]

Schema = str | Sequence[str]


def _statements(schema: Schema) -> list[str]:
    if isinstance(schema, str):
        return [part.strip() for part in schema.split(";") if part.strip()]
    return [statement.strip().rstrip(";") for statement in schema if statement.strip()]


def create_schema(connection: sqlite3.Connection, schema: Schema) -> None:
    for statement in _statements(schema):
        connection.execute(statement)
    connection.commit()


def drop_schema(connection: sqlite3.Connection) -> None:
    """Drop every user table/view (foreign keys suspended during the drop)."""
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        rows = connection.execute(
            "SELECT type, name FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' AND type IN ('table', 'view')"
        ).fetchall()
        for kind, name in rows:
            connection.execute(f'DROP {kind.upper()} IF EXISTS "{name}"')
        connection.commit()
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def refresh_database(connection: sqlite3.Connection, schema: Schema) -> None:
    """Drop everything and recreate ``schema`` — a clean slate per test."""
    drop_schema(connection)
    create_schema(connection, schema)


@contextmanager
def sqlite_memory(schema: Schema | None = None) -> Iterator[sqlite3.Connection]:
    """Yield an in-memory SQLite connection (optionally with schema)."""
    connection = sqlite3.connect(":memory:")
    try:
        if schema is not None:
            create_schema(connection, schema)
        yield connection
    finally:
        connection.close()


@contextmanager
def transaction_rollback(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run the block in a transaction that is always rolled back.

    Uses a SAVEPOINT when a transaction is already open, so it nests
    inside refresh/fixtures without committing their work.
    """
    if connection.in_transaction:
        connection.execute("SAVEPOINT spanstack_test_rollback")
        try:
            yield connection
        finally:
            connection.execute("ROLLBACK TO SAVEPOINT spanstack_test_rollback")
            connection.execute("RELEASE SAVEPOINT spanstack_test_rollback")
    else:
        connection.execute("BEGIN")
        try:
            yield connection
        finally:
            connection.rollback()


class RefreshDatabase:
    """Context manager: fresh schema on entry, dropped on exit.

    with RefreshDatabase(schema_sql) as db:
        db.execute(...)
    """

    def __init__(self, schema: Schema, connection: sqlite3.Connection | None = None) -> None:
        self.schema = schema
        self._own_connection = connection is None
        self.connection = connection or sqlite3.connect(":memory:")

    def __enter__(self) -> sqlite3.Connection:
        refresh_database(self.connection, self.schema)
        return self.connection

    def __exit__(self, *exc_info: object) -> None:
        drop_schema(self.connection)
        if self._own_connection:
            self.connection.close()
