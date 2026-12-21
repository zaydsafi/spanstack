"""Spanstack database layer.

Connections with pooling and read/write routing, a fluent query builder,
schema builder, migrations, seeders and factories. SQLite works out of the
box (stdlib); PostgreSQL/MySQL drivers are optional lazy imports
(``spanstack-database[postgres]`` / ``spanstack-database[mysql]``).
"""

from .connection import Connection, retry_on_locked
from .database import Database
from .dialects import Dialect, MySQLDialect, PostgresDialect, SQLiteDialect
from .errors import DatabaseError, MigrationError, PoolTimeoutError
from .migrations import Migration, Migrator, make_migration
from .query import QueryBuilder
from .schema import Column, SchemaBuilder, TableBlueprint
from .seeding import Factory, Fake, Seeder, run_seeders
from .urls import parse_database_url

__version__ = "0.15.0-alpha"

__all__ = [
    "Column",
    "Connection",
    "Database",
    "DatabaseError",
    "Dialect",
    "Factory",
    "Fake",
    "Migration",
    "MigrationError",
    "Migrator",
    "MySQLDialect",
    "PoolTimeoutError",
    "PostgresDialect",
    "QueryBuilder",
    "SQLiteDialect",
    "SchemaBuilder",
    "Seeder",
    "TableBlueprint",
    "__version__",
    "make_migration",
    "parse_database_url",
    "retry_on_locked",
    "run_seeders",
]
