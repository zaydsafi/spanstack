"""Connection wrapper around a raw DB-API connection.

A Connection is a pooled checkout: ``close()`` (or exiting the ``with``
block) returns the raw connection to the pool instead of closing it. For
in-memory SQLite every checkout wraps the same shared raw connection.
"""

from __future__ import annotations

import contextlib
import random
import time
from collections.abc import Callable, Iterator, Sequence
from typing import Any, TypeVar

from .dialects import Dialect
from .errors import DatabaseError

T = TypeVar("T")

_ISOLATION_LEVELS = {
    "read uncommitted",
    "read committed",
    "repeatable read",
    "serializable",
}
_SQLITE_BEGIN = {"deferred", "immediate", "exclusive"}


class _TxState:
    """Transaction depth shared by wrappers of one raw connection."""

    def __init__(self) -> None:
        self.depth = 0
        self.savepoint_seq = 0


class Connection:
    _is_connection = True

    def __init__(
        self,
        raw: Any,
        dialect: Dialect,
        name: str = "default",
        release: Callable[[Connection], None] | None = None,
        tx_state: _TxState | None = None,
    ) -> None:
        self._raw = raw
        self.dialect = dialect
        self.name = name
        self._release = release
        self._tx = tx_state or _TxState()
        self._closed = False
        self.query_count = 0
        self.query_log: list[str] = []

    # -- lifecycle ---------------------------------------------------------
    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def raw(self) -> Any:
        """The underlying DB-API connection (escape hatch)."""
        return self._raw

    def close(self) -> None:
        """Return this checkout to the pool (idempotent)."""
        if self._closed:
            return
        self._closed = True
        if self._release is not None:
            self._release(self)
        else:
            with contextlib.suppress(Exception):
                self._raw.close()

    def __enter__(self) -> Connection:
        self._ensure_open()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def __del__(self) -> None:  # best-effort pool return if caller forgets
        with contextlib.suppress(Exception):
            self.close()

    def _ensure_open(self) -> None:
        if self._closed:
            raise DatabaseError(f"Connection {self.name!r} is closed")

    def __repr__(self) -> str:
        return f"<Connection {self.name!r} dialect={self.dialect.name}>"

    # -- execution ----------------------------------------------------------
    def _adapt(self, params: Sequence[Any] | None) -> tuple[Any, ...]:
        if not params:
            return ()
        return tuple(self.dialect.adapt_value(p) for p in params)

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        """Execute SQL with bound params; returns the DB-API cursor."""
        self._ensure_open()
        self.query_count += 1
        self.query_log.append(sql)
        try:
            cursor = self._raw.cursor()
            cursor.execute(sql, self._adapt(params))
            return cursor
        except Exception as exc:
            raise DatabaseError(str(exc)) from exc

    def executemany(self, sql: str, seq_params: Sequence[Sequence[Any]]) -> Any:
        self._ensure_open()
        self.query_count += 1
        self.query_log.append(sql)
        try:
            cursor = self._raw.cursor()
            cursor.executemany(sql, [self._adapt(p) for p in seq_params])
            return cursor
        except Exception as exc:
            raise DatabaseError(str(exc)) from exc

    @staticmethod
    def _row_to_dict(cursor: Any, row: Any) -> dict[str, Any]:
        if row is None:
            return {}
        if isinstance(row, dict):
            return dict(row)
        keys = getattr(row, "keys", None)
        if callable(keys):  # sqlite3.Row
            return {key: row[key] for key in keys()}
        description = cursor.description or []
        return {col[0]: value for col, value in zip(description, row, strict=False)}

    def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        cursor = self.execute(sql, params)
        try:
            rows = cursor.fetchall()
        except Exception as exc:
            raise DatabaseError(str(exc)) from exc
        return [self._row_to_dict(cursor, row) for row in rows]

    def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        cursor = self.execute(sql, params)
        try:
            row = cursor.fetchone()
        except Exception as exc:
            raise DatabaseError(str(exc)) from exc
        if row is None:
            return None
        return self._row_to_dict(cursor, row)

    def fetch_value(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = self.fetch_one(sql, params)
        if not row:
            return None
        return next(iter(row.values()))

    # Aliases mirroring the Database manager vocabulary.
    def select(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        return self.fetch_all(sql, params)

    def select_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        return self.fetch_one(sql, params)

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        return self.fetch_value(sql, params)

    def last_insert_id(self, cursor: Any = None) -> int | None:
        if cursor is not None:
            lastrowid = getattr(cursor, "lastrowid", None)
            if lastrowid:
                return int(lastrowid)
        if self.dialect.name == "sqlite":
            value = self.fetch_value("SELECT last_insert_rowid()")
            return int(value) if value else None
        if self.dialect.name == "mysql":
            value = self.fetch_value("SELECT LAST_INSERT_ID()")
            return int(value) if value else None
        return None

    def ping(self) -> bool:
        if self._closed:
            return False
        try:
            cursor = self._raw.cursor()
            cursor.execute("SELECT 1")
            cursor.fetchone()
            cursor.close()
            return True
        except Exception:
            return False

    def reset_query_log(self) -> None:
        self.query_count = 0
        self.query_log.clear()

    # -- builders ------------------------------------------------------------
    def table(self, name: str) -> Any:
        from .query import QueryBuilder

        return QueryBuilder(self, name)

    def schema(self) -> Any:
        from .schema import SchemaBuilder

        return SchemaBuilder(self)

    # -- transactions ----------------------------------------------------------
    def begin(self, isolation: str | None = None) -> None:
        self._ensure_open()
        if self._tx.depth > 0:
            raise DatabaseError("Transaction already in progress; use transaction()")
        self._begin(isolation)
        self._tx.depth = 1

    def _begin(self, isolation: str | None) -> None:
        if self.dialect.name == "sqlite":
            mode = (isolation or "deferred").lower()
            if mode in _ISOLATION_LEVELS:
                mode = "deferred"  # SQLite has a single isolation model
            if mode not in _SQLITE_BEGIN:
                raise DatabaseError(f"Invalid SQLite transaction mode: {isolation!r}")
            self.execute(f"BEGIN {mode.upper()}")
            return
        self.execute("BEGIN")
        if isolation:
            level = isolation.lower()
            if level not in _ISOLATION_LEVELS:
                raise DatabaseError(f"Invalid isolation level: {isolation!r}")
            self.execute(f"SET TRANSACTION ISOLATION LEVEL {level.upper()}")

    def commit(self) -> None:
        self._ensure_open()
        if self._tx.depth == 0:
            raise DatabaseError("No transaction in progress")
        self.execute("COMMIT")
        self._tx.depth = 0

    def rollback(self) -> None:
        self._ensure_open()
        if self._tx.depth == 0:
            raise DatabaseError("No transaction in progress")
        self.execute("ROLLBACK")
        self._tx.depth = 0

    @contextlib.contextmanager
    def transaction(self, isolation: str | None = None) -> Iterator[Connection]:
        """Transaction context manager; nesting uses savepoints.

        Commits on clean exit, rolls back (to the savepoint when nested) on
        exception, and re-raises.
        """
        self._ensure_open()
        if self._tx.depth == 0:
            self._begin(isolation)
            self._tx.depth = 1
            try:
                yield self
            except BaseException:
                self._tx.depth = 0
                with contextlib.suppress(Exception):
                    self.execute("ROLLBACK")
                raise
            else:
                self._tx.depth = 0
                self.execute("COMMIT")
        else:
            self._tx.savepoint_seq += 1
            savepoint = f"spanstack_sp_{self._tx.savepoint_seq}"
            self.execute(f"SAVEPOINT {savepoint}")
            self._tx.depth += 1
            try:
                yield self
            except BaseException:
                self._tx.depth -= 1
                with contextlib.suppress(Exception):
                    self.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    self.execute(f"RELEASE SAVEPOINT {savepoint}")
                raise
            else:
                self._tx.depth -= 1
                self.execute(f"RELEASE SAVEPOINT {savepoint}")

    def atransaction(self, isolation: str | None = None) -> _AsyncTransaction:
        """Async wrapper around :meth:`transaction`.

        The underlying driver calls are synchronous (documented limitation);
        this exists so async code can use ``async with conn.atransaction():``
        with identical commit/rollback/savepoint semantics.
        """
        return _AsyncTransaction(self.transaction(isolation))


class _AsyncTransaction:
    def __init__(self, sync_cm: Any) -> None:
        self._cm = sync_cm

    async def __aenter__(self) -> Connection:
        return self._cm.__enter__()

    async def __aexit__(self, *exc: Any) -> bool:
        return bool(self._cm.__exit__(*exc))


def retry_on_locked(fn: Callable[[], T], attempts: int = 5, base_delay: float = 0.05) -> T:
    """Call ``fn``, retrying SQLite "database is locked/busy" failures.

    Exponential backoff with jitter: ``base_delay * 2**i``. Non-lock errors
    propagate immediately; after ``attempts`` tries the last error raises.
    """
    if attempts < 1:
        raise DatabaseError("attempts must be >= 1")
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            message = str(exc).lower()
            if "locked" not in message and "busy" not in message:
                raise
            last_error = exc
            if attempt == attempts - 1:
                break
            delay = base_delay * (2**attempt)
            time.sleep(delay + random.uniform(0, delay * 0.1))
    assert last_error is not None
    raise last_error
