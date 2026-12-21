# Audit + privacy (Milestone 11): hash-chained append-only audit log,
# audit middleware, change diffs with redaction, GDPR consent/export/
# erasure helpers, and a compliance report builder (not a certification).
# Stdlib only.
from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import time
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from pathlib import Path
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Any]
Send = Callable[[Message], Any]
ASGIApp = Callable[[Scope, Receive, Send], Any]

GENESIS_HASH = "0" * 64
_ENTRY_FIELDS = (
    "id",
    "at",
    "actor",
    "action",
    "resource",
    "result",
    "tenant",
    "ip",
    "user_agent",
    "details",
    "prev_hash",
    "hash",
)


def _canonical(entry: Mapping[str, Any]) -> str:
    payload = {k: entry[k] for k in _ENTRY_FIELDS if k not in ("id", "hash")}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _entry_hash(entry: Mapping[str, Any]) -> str:
    return hashlib.sha256((str(entry["prev_hash"]) + _canonical(entry)).encode()).hexdigest()


class AuditLog:
    """Append-only, hash-chained audit log in SQLite.

    Each entry hashes the previous entry's hash plus its own canonical
    JSON, so editing/deleting history is detectable via :meth:`verify`.
    Retention uses :meth:`prune_before`, which exports old entries and
    leaves an anchor entry referencing the last pruned hash so the chain
    still verifies.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS audit_log ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL,"
            " actor TEXT NOT NULL, action TEXT NOT NULL, resource TEXT NOT NULL,"
            " result TEXT NOT NULL, tenant TEXT, ip TEXT, user_agent TEXT,"
            " details TEXT NOT NULL DEFAULT '{}', prev_hash TEXT NOT NULL,"
            " hash TEXT NOT NULL)"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def _last_hash(self) -> str:
        row = self._conn.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        return str(row["hash"]) if row else GENESIS_HASH

    def record(
        self,
        actor: str,
        action: str,
        resource: str,
        *,
        result: str = "success",
        tenant: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        details: Mapping[str, Any] | None = None,
        at: float | None = None,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "at": float(time.time() if at is None else at),
            "actor": actor,
            "action": action,
            "resource": resource,
            "result": result,
            "tenant": tenant,
            "ip": ip,
            "user_agent": user_agent,
            "details": dict(details or {}),
            "prev_hash": self._last_hash(),
        }
        entry["hash"] = _entry_hash(entry)
        cur = self._conn.execute(
            "INSERT INTO audit_log"
            " (at, actor, action, resource, result, tenant, ip, user_agent,"
            "  details, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                entry["at"],
                actor,
                action,
                resource,
                result,
                tenant,
                ip,
                user_agent,
                json.dumps(entry["details"], sort_keys=True),
                entry["prev_hash"],
                entry["hash"],
            ),
        )
        self._conn.commit()
        entry["id"] = cur.lastrowid
        return entry

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "at": row["at"],
            "actor": row["actor"],
            "action": row["action"],
            "resource": row["resource"],
            "result": row["result"],
            "tenant": row["tenant"],
            "ip": row["ip"],
            "user_agent": row["user_agent"],
            "details": json.loads(row["details"]),
            "prev_hash": row["prev_hash"],
            "hash": row["hash"],
        }

    def entries(
        self,
        *,
        actor: str | None = None,
        action: str | None = None,
        tenant: str | None = None,
        since: float | None = None,
        until: float | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (("actor", actor), ("action", action), ("tenant", tenant)):
            if value is not None:
                clauses.append(f"{column}=?")
                params.append(value)
        if since is not None:
            clauses.append("at>=?")
            params.append(since)
        if until is not None:
            clauses.append("at<=?")
            params.append(until)
        sql = "SELECT * FROM audit_log"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row(r) for r in rows]

    def verify(self) -> tuple[bool, int | None]:
        """Return (ok, first_bad_entry_id). Detects edits and deletions.

        An anchor entry (from prune_before) is trusted as the chain start:
        its prev_hash references the pruned history's last hash.
        """
        rows = self._conn.execute("SELECT * FROM audit_log ORDER BY id").fetchall()
        prev_hash = GENESIS_HASH
        for index, row in enumerate(rows):
            entry = self._row(row)
            is_anchor = entry["action"] == "audit.anchor" and index == 0
            if not is_anchor and entry["prev_hash"] != prev_hash:
                return False, int(entry["id"])
            if _entry_hash(entry) != entry["hash"]:
                return False, int(entry["id"])
            prev_hash = str(entry["hash"])
        return True, None

    def export(self, format: str = "json") -> str:  # noqa: A002 - brief's name
        entries = self.entries()
        if format == "json":
            return json.dumps(entries, indent=2, sort_keys=True)
        if format == "csv":
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=list(_ENTRY_FIELDS))
            writer.writeheader()
            for entry in entries:
                row = dict(entry)
                row["details"] = json.dumps(entry["details"], sort_keys=True)
                writer.writerow(row)
            return buffer.getvalue()
        raise ValueError(f"unsupported export format: {format!r}")

    def prune_before(self, timestamp: float) -> str:
        """Export entries older than ``timestamp`` as JSON, delete them, and
        insert an anchor referencing the last pruned hash (chain verifies).

        Remaining entries are re-anchored: the first remaining entry's
        prev_hash is rewritten to the anchor hash and its hash recomputed,
        cascading forward — done here, in one place, so verify() stays a
        pure check. Returns the exported JSON ("" if nothing pruned).
        """
        old = self.entries(until=timestamp - 1e-9)
        old = [e for e in old if e["at"] < timestamp]
        if not old:
            return ""
        exported = json.dumps(old, indent=2, sort_keys=True)
        last_pruned_hash = str(old[-1]["hash"])
        self._conn.execute("DELETE FROM audit_log WHERE at<?", (timestamp,))
        self._conn.commit()
        remaining = self.entries()
        # Anchor first (oldest), then re-chain the remainder onto it.
        anchor: dict[str, Any] = {
            "at": float(timestamp),
            "actor": "system",
            "action": "audit.anchor",
            "resource": "audit_log",
            "result": "success",
            "tenant": None,
            "ip": None,
            "user_agent": None,
            "details": {"pruned_count": len(old), "pruned_until": timestamp},
            "prev_hash": last_pruned_hash,
        }
        anchor["hash"] = _entry_hash(anchor)
        # Insert anchor with an id below the remaining entries.
        if remaining:
            anchor_id = int(remaining[0]["id"]) - 1
            self._conn.execute(
                "INSERT INTO audit_log"
                " (id, at, actor, action, resource, result, tenant, ip,"
                "  user_agent, details, prev_hash, hash)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    anchor_id,
                    anchor["at"],
                    "system",
                    "audit.anchor",
                    "audit_log",
                    "success",
                    None,
                    None,
                    None,
                    json.dumps(anchor["details"], sort_keys=True),
                    anchor["prev_hash"],
                    anchor["hash"],
                ),
            )
        else:
            self._conn.execute(
                "INSERT INTO audit_log"
                " (at, actor, action, resource, result, tenant, ip, user_agent,"
                "  details, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    anchor["at"],
                    "system",
                    "audit.anchor",
                    "audit_log",
                    "success",
                    None,
                    None,
                    None,
                    json.dumps(anchor["details"], sort_keys=True),
                    anchor["prev_hash"],
                    anchor["hash"],
                ),
            )
        prev_hash = str(anchor["hash"])
        for entry in remaining:
            entry["prev_hash"] = prev_hash
            entry["hash"] = _entry_hash(entry)
            self._conn.execute(
                "UPDATE audit_log SET prev_hash=?, hash=? WHERE id=?",
                (entry["prev_hash"], entry["hash"], entry["id"]),
            )
            prev_hash = str(entry["hash"])
        self._conn.commit()
        return exported

    # Backwards-friendly alias matching the brief's wording.
    def archive_before(self, timestamp: float) -> str:
        return self.prune_before(timestamp)


class AuditMiddleware:
    """ASGI middleware recording method/path/status per request.

    Actor comes from the ``actor_header`` request header (default
    ``x-actor``, falling back to "anonymous"); tenant slug is read from
    ``scope["state"]["tenant"]`` when TenantMiddleware ran first.
    """

    def __init__(self, app: ASGIApp, log: AuditLog, *, actor_header: str = "x-actor") -> None:
        self.app = app
        self.log = log
        self.actor_header = actor_header.lower()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        status_holder: dict[str, int] = {}

        async def send_wrapper(message: Message) -> None:
            if message.get("type") == "http.response.start":
                status_holder["status"] = int(message.get("status", 0))
            await send(message)

        await self.app(scope, receive, send_wrapper)
        status = status_holder.get("status", 0)
        tenant_obj = scope.get("state", {}).get("tenant")
        tenant = getattr(tenant_obj, "slug", None) or (str(tenant_obj) if tenant_obj else None)
        client = scope.get("client") or ("", 0)
        self.log.record(
            headers.get(self.actor_header, "anonymous"),
            f"http.{str(scope.get('method', 'GET')).lower()}",
            str(scope.get("path", "/")),
            result="success" if status < 400 else "failure",
            tenant=tenant,
            ip=str(client[0]) or None,
            user_agent=headers.get("user-agent"),
            details={"status": status},
        )


def audit_change(
    log: AuditLog,
    actor: str,
    resource: str,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    sensitive_fields: Sequence[str] = (),
    tenant: str | None = None,
) -> dict[str, Any] | None:
    """Record a field-level diff; sensitive values are redacted to '***'.

    Returns the audit entry, or None when nothing changed.
    """
    sensitive = set(sensitive_fields)
    diff: dict[str, dict[str, Any]] = {}
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        if old != new:
            if key in sensitive:
                diff[key] = {"before": "***", "after": "***"}
            else:
                diff[key] = {"before": old, "after": new}
    if not diff:
        return None
    return log.record(actor, "change", resource, tenant=tenant, details={"diff": diff})


# --- GDPR / privacy ---------------------------------------------------------------


class ConsentStore:
    """Per-user purpose consent with grant/withdraw history (in memory)."""

    def __init__(self) -> None:
        self._consents: dict[tuple[str, str], dict[str, Any]] = {}

    def record(self, user_id: str, purpose: str, *, granted: bool = True) -> dict[str, Any]:
        entry = {
            "user_id": user_id,
            "purpose": purpose,
            "granted": granted,
            "at": time.time(),
        }
        self._consents[(user_id, purpose)] = entry
        return entry

    def has(self, user_id: str, purpose: str) -> bool:
        entry = self._consents.get((user_id, purpose))
        return bool(entry and entry["granted"])

    def withdraw(self, user_id: str, purpose: str) -> dict[str, Any]:
        return self.record(user_id, purpose, granted=False)

    def for_user(self, user_id: str) -> list[dict[str, Any]]:
        return [e for (u, _), e in self._consents.items() if u == user_id]


def export_user_data(
    user_id: str,
    sources: Mapping[str, Callable[[str], Any] | Any],
) -> dict[str, Any]:
    """Bundle a user's data from named sources (callables take user_id)."""
    bundle: dict[str, Any] = {"user_id": user_id, "exported_at": time.time(), "data": {}}
    for name, source in sources.items():
        bundle["data"][name] = source(user_id) if callable(source) else source
    return bundle


def erase_user(
    user_id: str,
    anonymizers: Mapping[str, Callable[[str], Any]],
) -> dict[str, Any]:
    """Run per-source anonymizers; report per-source outcome, never raise
    for one failing source (it is reported as an error to retry)."""
    report: dict[str, Any] = {"user_id": user_id, "erased_at": time.time(), "sources": {}}
    for name, anonymizer in anonymizers.items():
        try:
            result = anonymizer(user_id)
            report["sources"][name] = {"status": "erased", "result": result}
        except Exception as exc:  # reported, not swallowed silently
            report["sources"][name] = {"status": "error", "error": str(exc)}
    report["complete"] = all(s["status"] == "erased" for s in report["sources"].values())
    return report


def compliance_report(
    controls: Mapping[str, bool | Mapping[str, Any]],
) -> dict[str, Any]:
    """Summarize control status. This is a self-assessment aid only —
    it is not a certification and makes no compliance claim."""
    items: dict[str, dict[str, Any]] = {}
    for name, value in controls.items():
        if isinstance(value, Mapping):
            items[name] = {
                "status": "pass" if value.get("passed") else "fail",
                "evidence": value.get("evidence", ""),
            }
        else:
            items[name] = {"status": "pass" if value else "fail", "evidence": ""}
    passed = sum(1 for i in items.values() if i["status"] == "pass")
    return {
        "controls": items,
        "passed": passed,
        "failed": len(items) - passed,
        "total": len(items),
        "disclaimer": (
            "Self-assessment summary only; not a certification and not a "
            "claim of compliance with any standard."
        ),
    }


__all__ = [
    "GENESIS_HASH",
    "AuditLog",
    "AuditMiddleware",
    "ConsentStore",
    "audit_change",
    "compliance_report",
    "erase_user",
    "export_user_data",
]
