"""DATABASE_URL parsing. Passwords are parsed but never logged or repr'd."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, unquote, urlparse

from .errors import DatabaseError

_SCHEME_DRIVERS = {
    "sqlite": "sqlite",
    "postgres": "postgres",
    "postgresql": "postgres",
    "pgsql": "postgres",
    "mysql": "mysql",
    "mariadb": "mysql",
}

_DEFAULT_PORTS = {"postgres": 5432, "mysql": 3306}


def parse_database_url(url: str) -> dict[str, Any]:
    """Parse a database URL into a connection config dict.

    Supported: ``sqlite:///:memory:``, ``sqlite:///relative.db``,
    ``sqlite:////absolute/path.db``, ``postgres://user:pass@host:5432/db``,
    ``mysql://...`` (plus ``postgresql``/``mariadb`` aliases). Query-string
    options land in ``config["options"]``. Unknown schemes raise
    :class:`DatabaseError` naming only the scheme (never the full URL, which
    may contain a password).
    """
    if not isinstance(url, str) or "://" not in url:
        raise DatabaseError("Invalid database URL: expected '<scheme>://...'")
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in _SCHEME_DRIVERS:
        raise DatabaseError(f"Unsupported database URL scheme: {scheme!r}")
    driver = _SCHEME_DRIVERS[scheme]
    options = dict(parse_qsl(parsed.query, keep_blank_values=True))

    config: dict[str, Any] = {
        "driver": driver,
        "database": None,
        "host": None,
        "port": None,
        "username": None,
        "password": None,
        "options": options,
    }

    if driver == "sqlite":
        config["database"] = _sqlite_database(parsed)
        return config

    config["host"] = parsed.hostname or "localhost"
    try:
        config["port"] = parsed.port or _DEFAULT_PORTS[driver]
    except ValueError:
        raise DatabaseError(f"Invalid port in {scheme} database URL") from None
    config["username"] = unquote(parsed.username) if parsed.username else None
    config["password"] = unquote(parsed.password) if parsed.password else None
    database = unquote(parsed.path.lstrip("/"))
    if not database:
        raise DatabaseError(f"{scheme} database URL must include a database name")
    config["database"] = database
    return config


def _sqlite_database(parsed: Any) -> str:
    # SQLAlchemy-style: sqlite:///:memory:, sqlite:///relative/path.db,
    # sqlite:////absolute/path.db, sqlite://relative.db
    if parsed.netloc == ":memory:" or parsed.path in ("/:memory:", ":memory:"):
        return ":memory:"
    path = unquote(parsed.path)
    if path.startswith("//"):
        return path[1:]  # absolute path
    if path.startswith("/"):
        return path[1:] or ":memory:"
    if parsed.netloc:
        return unquote(parsed.netloc)
    return ":memory:"
