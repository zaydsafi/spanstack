# Spanstack Testing: FakerLite, factories, snapshots, SQLite refresh
# helpers and response assertions.  The ASGI TestClient already exists
# in spanstack_http and is re-exported here (lazily, so the rest of the
# package imports without spanstack_http installed).
from typing import Any

from spanstack_testing.assertions import (
    assert_header,
    assert_json_contains,
    assert_json_equals,
    assert_status,
    assert_text_contains,
)
from spanstack_testing.database import (
    RefreshDatabase,
    create_schema,
    drop_schema,
    refresh_database,
    sqlite_memory,
    transaction_rollback,
)
from spanstack_testing.factory import Factory
from spanstack_testing.faker import FakerLite
from spanstack_testing.snapshot import assert_snapshot, snapshot_path

__version__ = "0.17.0-alpha"

__all__ = [
    "Factory",
    "FakerLite",
    "RefreshDatabase",
    "TestClient",
    "TestResponse",
    "__version__",
    "assert_header",
    "assert_json_contains",
    "assert_json_equals",
    "assert_snapshot",
    "assert_status",
    "assert_text_contains",
    "create_schema",
    "drop_schema",
    "refresh_database",
    "snapshot_path",
    "sqlite_memory",
    "transaction_rollback",
]


def __getattr__(name: str) -> Any:
    # Lazy re-export of the existing spanstack_http test client.
    if name in ("TestClient", "TestResponse"):
        from spanstack_http import TestClient, TestResponse

        return {"TestClient": TestClient, "TestResponse": TestResponse}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
