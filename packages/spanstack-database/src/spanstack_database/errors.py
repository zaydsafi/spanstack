"""Exceptions for spanstack-database."""

from __future__ import annotations


class DatabaseError(Exception):
    """Base error for all database-layer failures.

    Driver errors are wrapped in this type (with the original exception as
    ``__cause__``) so callers never need to import a DB-API driver just to
    handle failures.
    """


class PoolTimeoutError(DatabaseError):
    """Raised when a pooled connection cannot be checked out in time."""


class MigrationError(DatabaseError):
    """Raised for migration loading / application problems."""
