"""SQLite persistence for workflow instances (stdlib ``sqlite3``).

    store = SqliteWorkflowStore("workflows.sqlite3")
    instance = order.create_instance("order-1", on_save=store.save)
    instance.apply("pay", actor="ada", amount=42)   # auto-saved
    restored = store.load(order, "order-1")         # on_save re-bound

Instance ``data`` and audit payloads must be JSON-serializable to use
this store; a clear :class:`PersistenceError` is raised otherwise.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from spanstack_workflow.core import (
    PersistenceError,
    WorkflowDefinition,
    WorkflowInstance,
)

__all__ = ["SqliteWorkflowStore"]

_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SqliteWorkflowStore:
    """Save/load workflow instances in one SQLite table."""

    def __init__(self, path: str | Path = ":memory:", *, table: str = "workflow_instances") -> None:
        if not _TABLE_RE.match(table):
            raise PersistenceError(f"invalid table name {table!r}")
        self.path = str(path)
        self.table = table
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute(
                f"CREATE TABLE IF NOT EXISTS {table} ("
                "workflow TEXT NOT NULL, id TEXT NOT NULL, state TEXT NOT NULL, "
                "data TEXT NOT NULL, audit TEXT NOT NULL, version INTEGER NOT NULL, "
                "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
                "PRIMARY KEY (workflow, id))"
            )

    def save(self, instance: WorkflowInstance) -> WorkflowInstance:
        """Upsert an instance; usable directly as an ``on_save`` callback."""
        try:
            data_json = json.dumps(instance.data)
            audit_json = json.dumps([entry.to_dict() for entry in instance.audit])
        except (TypeError, ValueError) as exc:
            raise PersistenceError(
                f"instance {instance.id!r} is not JSON-serializable: {exc}"
            ) from exc
        with self._lock, self._conn:
            self._conn.execute(
                f"INSERT INTO {self.table} "
                "(workflow, id, state, data, audit, version, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(workflow, id) DO UPDATE SET state=excluded.state, "
                "data=excluded.data, audit=excluded.audit, "
                "version=excluded.version, updated_at=excluded.updated_at",
                (
                    instance.definition.name,
                    instance.id,
                    instance.state,
                    data_json,
                    audit_json,
                    instance.version,
                    instance.created_at,
                    instance.updated_at,
                ),
            )
        return instance

    def load(
        self,
        definition: WorkflowDefinition,
        instance_id: str,
        *,
        bind: bool = True,
    ) -> WorkflowInstance:
        """Load an instance; ``bind`` re-attaches this store as ``on_save``."""
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM {self.table} WHERE workflow = ? AND id = ?",
                (definition.name, str(instance_id)),
            ).fetchone()
        if row is None:
            raise PersistenceError(f"no saved instance {instance_id!r} for {definition.name!r}")
        return WorkflowInstance.from_dict(
            definition,
            {
                "id": row["id"],
                "workflow": row["workflow"],
                "state": row["state"],
                "data": json.loads(row["data"]),
                "audit": json.loads(row["audit"]),
                "version": row["version"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            },
            on_save=self.save if bind else None,
        )

    def exists(self, definition: WorkflowDefinition | str, instance_id: str) -> bool:
        workflow = definition.name if isinstance(definition, WorkflowDefinition) else definition
        with self._lock:
            row = self._conn.execute(
                f"SELECT 1 FROM {self.table} WHERE workflow = ? AND id = ?",
                (workflow, str(instance_id)),
            ).fetchone()
        return row is not None

    def delete(self, definition: WorkflowDefinition | str, instance_id: str) -> bool:
        workflow = definition.name if isinstance(definition, WorkflowDefinition) else definition
        with self._lock, self._conn:
            cursor = self._conn.execute(
                f"DELETE FROM {self.table} WHERE workflow = ? AND id = ?",
                (workflow, str(instance_id)),
            )
        return cursor.rowcount > 0

    def list_ids(self, workflow: str | None = None) -> list[str]:
        with self._lock:
            if workflow is None:
                rows = self._conn.execute(
                    f"SELECT id FROM {self.table} ORDER BY workflow, id"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT id FROM {self.table} WHERE workflow = ? ORDER BY id",
                    (workflow,),
                ).fetchall()
        return [row["id"] for row in rows]

    def count(self, workflow: str | None = None) -> int:
        with self._lock:
            if workflow is None:
                row = self._conn.execute(f"SELECT COUNT(*) AS n FROM {self.table}").fetchone()
            else:
                row = self._conn.execute(
                    f"SELECT COUNT(*) AS n FROM {self.table} WHERE workflow = ?",
                    (workflow,),
                ).fetchone()
        return int(row["n"])

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> SqliteWorkflowStore:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
