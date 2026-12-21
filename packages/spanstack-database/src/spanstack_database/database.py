"""Database manager: named connections, pooling, read/write routing.

Config shapes accepted::

    Database("sqlite:///app.db")
    Database("postgres://user:pass@host:5432/app")
    Database({"driver": "sqlite", "database": ":memory:"})
    Database({
        "default": "main",
        "connections": {
            "main": {"driver": "sqlite", "database": "app.db"},
            "replica1": {"driver": "sqlite", "database": "replica.db"},
        },
        "read": ["replica1"],   # round-robin for reads
        "write": "main",
    })
    Database.from_env()  # reads DATABASE_URL
"""

from __future__ import annotations

import contextlib
import itertools
import os
import threading
import time
from collections.abc import Iterator, Sequence
from typing import Any

from .connection import Connection, _TxState
from .dialects import Dialect, dialect_for_driver
from .errors import DatabaseError, PoolTimeoutError
from .query import QueryBuilder
from .schema import SchemaBuilder
from .urls import parse_database_url


def _is_memory_sqlite(config: dict[str, Any]) -> bool:
    if str(config.get("driver", "")).lower() != "sqlite":
        return False
    database = str(config.get("database") or ":memory:")
    return database == ":memory:" or "mode=memory" in database


class _Pool:
    """Bounded pool of raw DB-API connections for one named connection.

    In-memory SQLite is special: one shared raw connection, unlimited
    wrappers, so data persists across checkouts and a held connection never
    deadlocks the manager's own queries.
    """

    def __init__(self, name: str, config: dict[str, Any]) -> None:
        self.name = name
        self.config = config
        self.dialect: Dialect = dialect_for_driver(str(config.get("driver", "sqlite")))
        self.memory = _is_memory_sqlite(config)
        self.size = 1 if self.memory else max(1, int(config.get("pool_size", 5)))
        self.timeout = float(config.get("pool_timeout", config.get("checkout_timeout", 5.0)))
        self._idle: list[tuple[Any, _TxState]] = []
        self._created = 0
        self._closed = False
        self._shared: tuple[Any, _TxState] | None = None
        self._condition = threading.Condition()

    def checkout(self) -> Connection:
        if self.memory:
            with self._condition:
                if self._closed:
                    raise DatabaseError(f"Connection pool {self.name!r} is closed")
                if self._shared is None:
                    self._shared = (self.dialect.connect(self.config), _TxState())
                raw, tx_state = self._shared
            return Connection(
                raw, self.dialect, self.name, release=self._release_shared, tx_state=tx_state
            )

        deadline = time.monotonic() + self.timeout
        with self._condition:
            while True:
                if self._closed:
                    raise DatabaseError(f"Connection pool {self.name!r} is closed")
                if self._idle:
                    raw, tx_state = self._idle.pop()
                    break
                if self._created < self.size:
                    self._created += 1
                    try:
                        raw = self.dialect.connect(self.config)
                    except BaseException:
                        self._created -= 1
                        self._condition.notify()
                        raise
                    tx_state = _TxState()
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise PoolTimeoutError(
                        f"Timed out after {self.timeout}s waiting for a connection "
                        f"from pool {self.name!r} (size {self.size})"
                    )
                self._condition.wait(remaining)

        # Health check outside the lock; replace a dead connection once.
        if not self._ping_raw(raw):
            with contextlib.suppress(Exception):
                raw.close()
            raw = self.dialect.connect(self.config)
            tx_state = _TxState()
        return Connection(raw, self.dialect, self.name, release=self._release, tx_state=tx_state)

    @staticmethod
    def _ping_raw(raw: Any) -> bool:
        try:
            cursor = raw.cursor()
            cursor.execute("SELECT 1")
            cursor.fetchone()
            cursor.close()
            return True
        except Exception:
            return False

    def _release(self, conn: Connection) -> None:
        with self._condition:
            if self._closed:
                self._created -= 1
                with contextlib.suppress(Exception):
                    conn._raw.close()
            else:
                # Roll back any transaction the borrower left open.
                if conn._tx.depth > 0:
                    with contextlib.suppress(Exception):
                        cursor = conn._raw.cursor()
                        cursor.execute("ROLLBACK")
                        cursor.close()
                    conn._tx.depth = 0
                self._idle.append((conn._raw, conn._tx))
            self._condition.notify()

    def _release_shared(self, conn: Connection) -> None:
        # Shared in-memory connection stays open until the pool closes.
        return None

    def close(self) -> None:
        with self._condition:
            self._closed = True
            idle, self._idle = self._idle, []
            shared, self._shared = self._shared, None
            self._condition.notify_all()
        for raw, _ in idle:
            with contextlib.suppress(Exception):
                raw.close()
        if shared is not None:
            with contextlib.suppress(Exception):
                shared[0].close()


class Database:
    """Manager over one or more named, pooled connections."""

    _is_database = True
    _default_instance: Database | None = None

    def __init__(self, url_or_config: str | dict[str, Any] | None = None) -> None:
        config = self._normalize(url_or_config)
        self._connections_config: dict[str, dict[str, Any]] = config["connections"]
        self._default_name: str = config["default"]
        self._write_name: str = config["write"]
        self._read_names: list[str] = config["read"]
        self._read_cycle = itertools.cycle(self._read_names)
        self._read_lock = threading.Lock()
        self._pools: dict[str, _Pool] = {}
        self._pools_lock = threading.Lock()

    # -- config ---------------------------------------------------------------
    @staticmethod
    def _normalize(url_or_config: str | dict[str, Any] | None) -> dict[str, Any]:
        if url_or_config is None:
            env_url = os.environ.get("DATABASE_URL")
            if env_url:
                return Database._normalize(env_url)
            url_or_config = {"driver": "sqlite", "database": ":memory:"}
        if isinstance(url_or_config, str):
            parsed = parse_database_url(url_or_config)
            return {
                "default": "default",
                "connections": {"default": parsed},
                "read": ["default"],
                "write": "default",
            }
        if not isinstance(url_or_config, dict):
            raise DatabaseError(
                f"Database config must be a URL string or dict, got {type(url_or_config).__name__}"
            )
        if "connections" in url_or_config:
            connections = {
                str(name): dict(cfg) for name, cfg in dict(url_or_config["connections"]).items()
            }
            if not connections:
                raise DatabaseError("Database config has no connections")
            default = str(url_or_config.get("default") or next(iter(connections)))
            write = str(url_or_config.get("write") or default)
            read_raw = url_or_config.get("read") or [default]
            read = [read_raw] if isinstance(read_raw, str) else [str(r) for r in read_raw]
            for name in [default, write, *read]:
                if name not in connections:
                    raise DatabaseError(f"Unknown connection name in config: {name!r}")
            return {
                "default": default,
                "connections": connections,
                "read": read,
                "write": write,
            }
        if "driver" in url_or_config:
            return {
                "default": "default",
                "connections": {"default": dict(url_or_config)},
                "read": ["default"],
                "write": "default",
            }
        # Bare {name: config} mapping.
        if url_or_config and all(
            isinstance(v, dict) and "driver" in v for v in url_or_config.values()
        ):
            connections = {str(k): dict(v) for k, v in url_or_config.items()}
            default = next(iter(connections))
            return {
                "default": default,
                "connections": connections,
                "read": [default],
                "write": default,
            }
        raise DatabaseError(
            "Unrecognized database config: expected a URL, a connection dict "
            "with 'driver', or {'connections': {...}}"
        )

    @classmethod
    def from_env(cls, var: str = "DATABASE_URL") -> Database:
        url = os.environ.get(var)
        if not url:
            raise DatabaseError(f"Environment variable {var} is not set")
        return cls(url)

    # -- default registry --------------------------------------------------------
    def set_as_default(self) -> Database:
        Database._default_instance = self
        return self

    @classmethod
    def set_default(cls, database: Database | None) -> None:
        cls._default_instance = database

    @classmethod
    def default(cls) -> Database | None:
        """The registered default Database, or None if none was set."""
        return cls._default_instance

    @classmethod
    def clear_default(cls) -> None:
        cls._default_instance = None

    # -- routing -------------------------------------------------------------------
    def _resolve_name(self, name: str | None, purpose: str | None) -> str:
        if name is not None:
            if name not in self._connections_config:
                raise DatabaseError(f"Unknown connection: {name!r}")
            return name
        if purpose == "read":
            with self._read_lock:
                return next(self._read_cycle)
        if purpose == "write":
            return self._write_name
        if purpose is not None:
            raise DatabaseError(f"Invalid purpose: {purpose!r} (expected 'read'/'write')")
        return self._default_name

    def _pool(self, name: str) -> _Pool:
        with self._pools_lock:
            pool = self._pools.get(name)
            if pool is None:
                pool = _Pool(name, self._connections_config[name])
                self._pools[name] = pool
            return pool

    def _dialect_for(self, name: str | None, purpose: str | None = None) -> Dialect:
        # For read routing, peek without advancing the round-robin cycle.
        if name is None and purpose == "read":
            resolved = self._read_names[0]
        else:
            resolved = self._resolve_name(name, purpose)
        return dialect_for_driver(str(self._connections_config[resolved].get("driver", "sqlite")))

    @property
    def dialect(self) -> Dialect:
        return self._dialect_for(None, purpose="write")

    # -- public API ------------------------------------------------------------------
    def connection(self, name: str | None = None, purpose: str | None = None) -> Connection:
        """Check out a pooled connection.

        Use as ``with db.connection() as conn:`` to return it to the pool on
        exit, or hold it and call ``conn.close()`` when done.
        ``purpose="read"`` round-robins replicas; ``purpose="write"`` uses
        the write connection; no purpose uses the default connection.
        """
        resolved = self._resolve_name(name, purpose)
        return self._pool(resolved).checkout()

    def table(self, name: str) -> QueryBuilder:
        return QueryBuilder(self, name)

    def schema(self, name: str | None = None) -> SchemaBuilder:
        return SchemaBuilder(self, connection_name=name)

    @contextlib.contextmanager
    def transaction(
        self, name: str | None = None, isolation: str | None = None
    ) -> Iterator[Connection]:
        """Transaction on the write (or named) connection; yields it."""
        conn = self.connection(name, purpose="write" if name is None else None)
        try:
            with conn.transaction(isolation=isolation):
                yield conn
        finally:
            conn.close()

    def atransaction(self, name: str | None = None, isolation: str | None = None) -> Any:
        """Async wrapper around :meth:`transaction` (sync driver calls)."""
        from .connection import _AsyncTransaction

        return _AsyncTransaction(self.transaction(name, isolation=isolation))

    def execute(self, sql: str, params: Sequence[Any] = (), purpose: str = "write") -> Any:
        with self.connection(purpose=purpose) as conn:
            return conn.execute(sql, params)

    def select(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self.connection(purpose="read") as conn:
            return conn.fetch_all(sql, params)

    def select_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        with self.connection(purpose="read") as conn:
            return conn.fetch_one(sql, params)

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        with self.connection(purpose="read") as conn:
            return conn.fetch_value(sql, params)

    def ping(self, name: str | None = None) -> bool:
        try:
            with self.connection(name) as conn:
                return conn.ping()
        except Exception:
            return False

    def tables(self, name: str | None = None) -> list[str]:
        return self.schema(name).table_names()

    def close(self) -> None:
        self.close_all()

    def close_all(self) -> None:
        with self._pools_lock:
            pools = list(self._pools.values())
            self._pools.clear()
        for pool in pools:
            pool.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close_all()

    def __repr__(self) -> str:
        # Never include credentials: names and drivers only.
        summary = ", ".join(
            f"{name}:{cfg.get('driver', 'sqlite')}"
            for name, cfg in self._connections_config.items()
        )
        return f"<Database {summary} default={self._default_name!r}>"
