# Multi-tenancy (Milestone 11): tenant registry, resolution strategies,
# ASGI middleware, row-level isolation, database/schema-per-tenant helpers,
# quotas, and tenant-namespaced cache/file/job helpers. Stdlib only.
from __future__ import annotations

import contextvars
import json
import re
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Any]
Send = Callable[[Message], Any]
ASGIApp = Callable[[Scope, Receive, Send], Any]

_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
RESERVED_SLUGS = frozenset({"www", "api", "admin", "app", "static", "mail", "system"})


class TenancyError(Exception):
    """Base error for tenancy failures."""


class TenantNotFoundError(TenancyError):
    """No tenant matches the given id/slug."""


class TenantSuspendedError(TenancyError):
    """The tenant exists but is suspended."""


class TenantIsolationError(TenancyError):
    """Unscoped or cross-tenant data access was attempted."""


class QuotaExceeded(TenancyError):  # noqa: N818 - name specified by brief
    """A tenant quota would be exceeded."""


def validate_slug(slug: str) -> str:
    """Return ``slug`` if valid, else raise ValueError.

    Slugs are lowercase DNS labels: 1-63 chars, alphanumerics and interior
    hyphens. Reserved labels are rejected.
    """
    if not isinstance(slug, str) or not _SLUG_RE.match(slug):
        raise ValueError(f"invalid tenant slug: {slug!r}")
    if slug in RESERVED_SLUGS:
        raise ValueError(f"reserved tenant slug: {slug!r}")
    return slug


@dataclass
class Tenant:
    id: str
    slug: str
    name: str
    status: str = "active"  # "active" | "suspended"
    settings: dict[str, Any] = field(default_factory=dict)
    branding: dict[str, Any] = field(default_factory=dict)
    feature_flags: dict[str, Any] = field(default_factory=dict)
    quotas: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    @property
    def is_active(self) -> bool:
        return self.status == "active"

    def feature_enabled(self, flag: str, default: bool = False) -> bool:
        return bool(self.feature_flags.get(flag, default))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "status": self.status,
            "settings": dict(self.settings),
            "branding": dict(self.branding),
            "feature_flags": dict(self.feature_flags),
            "quotas": dict(self.quotas),
            "created_at": self.created_at,
        }


class TenantStore:
    """SQLite-backed tenant registry (``path`` or ``":memory:"``)."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS tenants ("
            " id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL,"
            " status TEXT NOT NULL DEFAULT 'active', settings TEXT NOT NULL DEFAULT '{}',"
            " branding TEXT NOT NULL DEFAULT '{}', feature_flags TEXT NOT NULL DEFAULT '{}',"
            " quotas TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL)"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _row_to_tenant(row: sqlite3.Row) -> Tenant:
        return Tenant(
            id=row["id"],
            slug=row["slug"],
            name=row["name"],
            status=row["status"],
            settings=json.loads(row["settings"]),
            branding=json.loads(row["branding"]),
            feature_flags=json.loads(row["feature_flags"]),
            quotas=json.loads(row["quotas"]),
            created_at=row["created_at"],
        )

    def create(
        self,
        slug: str,
        name: str,
        *,
        settings: Mapping[str, Any] | None = None,
        branding: Mapping[str, Any] | None = None,
        feature_flags: Mapping[str, Any] | None = None,
        quotas: Mapping[str, Any] | None = None,
        tenant_id: str | None = None,
    ) -> Tenant:
        validate_slug(slug)
        tenant = Tenant(
            id=tenant_id or uuid.uuid4().hex,
            slug=slug,
            name=name,
            settings=dict(settings or {}),
            branding=dict(branding or {}),
            feature_flags=dict(feature_flags or {}),
            quotas=dict(quotas or {}),
        )
        try:
            self._conn.execute(
                "INSERT INTO tenants VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    tenant.id,
                    tenant.slug,
                    tenant.name,
                    tenant.status,
                    json.dumps(tenant.settings),
                    json.dumps(tenant.branding),
                    json.dumps(tenant.feature_flags),
                    json.dumps(tenant.quotas),
                    tenant.created_at,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise TenancyError(f"tenant slug or id already exists: {slug!r}") from exc
        self._conn.commit()
        return tenant

    def get_by_id(self, tenant_id: str) -> Tenant | None:
        row = self._conn.execute("SELECT * FROM tenants WHERE id=?", (tenant_id,)).fetchone()
        return self._row_to_tenant(row) if row else None

    def get_by_slug(self, slug: str) -> Tenant | None:
        row = self._conn.execute("SELECT * FROM tenants WHERE slug=?", (slug,)).fetchone()
        return self._row_to_tenant(row) if row else None

    def list(self, *, status: str | None = None) -> list[Tenant]:
        if status is None:
            rows = self._conn.execute("SELECT * FROM tenants ORDER BY slug").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM tenants WHERE status=? ORDER BY slug", (status,)
            ).fetchall()
        return [self._row_to_tenant(r) for r in rows]

    def _set_status(self, slug: str, status: str) -> Tenant:
        cur = self._conn.execute("UPDATE tenants SET status=? WHERE slug=?", (status, slug))
        self._conn.commit()
        if cur.rowcount == 0:
            raise TenantNotFoundError(slug)
        tenant = self.get_by_slug(slug)
        assert tenant is not None
        return tenant

    def suspend(self, slug: str) -> Tenant:
        return self._set_status(slug, "suspended")

    def activate(self, slug: str) -> Tenant:
        return self._set_status(slug, "active")

    def delete(self, slug: str) -> bool:
        cur = self._conn.execute("DELETE FROM tenants WHERE slug=?", (slug,))
        self._conn.commit()
        return cur.rowcount > 0

    def update_settings(
        self,
        slug: str,
        *,
        settings: Mapping[str, Any] | None = None,
        branding: Mapping[str, Any] | None = None,
        feature_flags: Mapping[str, Any] | None = None,
        quotas: Mapping[str, Any] | None = None,
        name: str | None = None,
    ) -> Tenant:
        """Merge the given dicts into the tenant's stored dicts (shallow)."""
        tenant = self.get_by_slug(slug)
        if tenant is None:
            raise TenantNotFoundError(slug)
        if settings:
            tenant.settings.update(settings)
        if branding:
            tenant.branding.update(branding)
        if feature_flags:
            tenant.feature_flags.update(feature_flags)
        if quotas:
            tenant.quotas.update(quotas)
        if name is not None:
            tenant.name = name
        self._conn.execute(
            "UPDATE tenants SET name=?, settings=?, branding=?, feature_flags=?, quotas=?"
            " WHERE slug=?",
            (
                tenant.name,
                json.dumps(tenant.settings),
                json.dumps(tenant.branding),
                json.dumps(tenant.feature_flags),
                json.dumps(tenant.quotas),
                slug,
            ),
        )
        self._conn.commit()
        return tenant

    def export_tenant(
        self, slug: str, *, data_rows: Sequence[Mapping[str, Any]] | None = None
    ) -> dict[str, Any]:
        """Export a tenant as a plain dict, optionally including data rows."""
        tenant = self.get_by_slug(slug)
        if tenant is None:
            raise TenantNotFoundError(slug)
        out = tenant.to_dict()
        if data_rows is not None:
            out["data"] = [dict(r) for r in data_rows]
        return out


# --- current-tenant context (async-safe via contextvars) ---------------------

_current: contextvars.ContextVar[Tenant | None] = contextvars.ContextVar(
    "spanstack_current_tenant", default=None
)


def current_tenant() -> Tenant | None:
    return _current.get()


def set_current_tenant(tenant: Tenant | None) -> contextvars.Token[Tenant | None]:
    return _current.set(tenant)


def reset_current_tenant(token: contextvars.Token[Tenant | None]) -> None:
    _current.reset(token)


@contextmanager
def tenant_context(tenant: Tenant | None) -> Iterator[Tenant | None]:
    token = _current.set(tenant)
    try:
        yield tenant
    finally:
        _current.reset(token)


# --- resolution ---------------------------------------------------------------

STRATEGIES = ("subdomain", "header", "path", "jwt", "api_key")


def resolve_tenant(
    store: TenantStore,
    *,
    host: str | None = None,
    headers: Mapping[str, str] | None = None,
    path: str | None = None,
    jwt_claims: Mapping[str, Any] | None = None,
    api_key_tenant: str | None = None,
    base_domain: str | None = None,
    strategies: Sequence[str] = STRATEGIES,
) -> Tenant | None:
    """Resolve a tenant from the first matching strategy, else None.

    Strategies: ``subdomain`` (``{slug}.{base_domain}`` host), ``header``
    (``X-Tenant`` slug), ``path`` (``/t/{slug}/...`` prefix), ``jwt``
    (``tenant`` claim, slug or id), ``api_key`` (pre-mapped slug/id from an
    API-key lookup). Unknown slugs yield None (the middleware turns that
    into 404); resolution never invents a tenant.
    """
    headers_l = {k.lower(): v for k, v in (headers or {}).items()}
    for strategy in strategies:
        slug: str | None = None
        if strategy == "subdomain" and host and base_domain:
            hostname = host.split(":")[0].lower()
            suffix = "." + base_domain.lower()
            if hostname.endswith(suffix):
                label = hostname[: -len(suffix)]
                if label and "." not in label:
                    slug = label
        elif strategy == "header":
            slug = headers_l.get("x-tenant") or None
        elif strategy == "path" and path:
            parts = path.split("/")
            if len(parts) >= 3 and parts[1] == "t" and parts[2]:
                slug = parts[2]
        elif strategy == "jwt" and jwt_claims:
            claim = jwt_claims.get("tenant")
            slug = str(claim) if claim else None
        elif strategy == "api_key":
            slug = api_key_tenant or None
        if slug:
            tenant = store.get_by_slug(slug) or store.get_by_id(slug)
            if tenant is not None:
                return tenant
            # A strategy produced an identifier but no tenant: keep trying
            # later strategies only if this one was implicit (subdomain);
            # explicit identifiers that miss are a hard miss.
            if strategy != "subdomain":
                return None
    return None


async def _send_json(send: Send, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class TenantMiddleware:
    """ASGI middleware resolving the tenant per request.

    Unknown tenant -> 404, suspended -> 403 (when ``required``; otherwise
    the request proceeds with no tenant). Sets ``scope["state"]["tenant"]``
    and the :func:`current_tenant` contextvar, resetting it afterwards.
    """

    def __init__(
        self,
        app: ASGIApp,
        store: TenantStore,
        *,
        strategies: Sequence[str] = ("header", "subdomain", "path"),
        required: bool = True,
        base_domain: str | None = None,
    ) -> None:
        self.app = app
        self.store = store
        self.strategies = tuple(strategies)
        self.required = required
        self.base_domain = base_domain

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        tenant = resolve_tenant(
            self.store,
            host=headers.get("host"),
            headers=headers,
            path=scope.get("path"),
            jwt_claims=scope.get("state", {}).get("jwt_claims"),
            api_key_tenant=scope.get("state", {}).get("api_key_tenant"),
            base_domain=self.base_domain,
            strategies=self.strategies,
        )
        if tenant is None:
            if self.required:
                await _send_json(send, 404, {"error": "unknown tenant"})
                return
            scope.setdefault("state", {})["tenant"] = None
            await self.app(scope, receive, send)
            return
        if not tenant.is_active:
            if self.required:
                await _send_json(send, 403, {"error": "tenant suspended"})
                return
            scope.setdefault("state", {})["tenant"] = None
            await self.app(scope, receive, send)
            return
        scope.setdefault("state", {})["tenant"] = tenant
        token = _current.set(tenant)
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)


# --- quotas -------------------------------------------------------------------


def check_quota(tenant: Tenant, resource: str, current: float) -> None:
    """Raise QuotaExceeded if ``current`` is at/over the tenant's quota.

    A missing quota means unlimited. Call before creating one more unit:
    ``check_quota(tenant, "users", current_count)``.
    """
    limit = tenant.quotas.get(resource)
    if limit is not None and current >= float(limit):
        raise QuotaExceeded(f"tenant {tenant.slug!r} quota exceeded for {resource!r}")


# --- row-level isolation --------------------------------------------------------


class TenantScopedStore:
    """Generic SQLite records table, always filtered by tenant.

    Every operation requires a tenant (explicit or the current context);
    unscoped access raises :class:`TenantIsolationError`. A record id from
    another tenant is indistinguishable from a missing record.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS records ("
            " id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, kind TEXT NOT NULL,"
            " data TEXT NOT NULL, created_at REAL NOT NULL)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS records_tenant_kind ON records(tenant_id, kind)"
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _tenant_id(tenant: Tenant | str | None) -> str:
        resolved = tenant if tenant is not None else current_tenant()
        if resolved is None:
            raise TenantIsolationError("no tenant in scope; refusing unscoped access")
        return resolved.id if isinstance(resolved, Tenant) else str(resolved)

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "tenant_id": row["tenant_id"],
            "kind": row["kind"],
            "data": json.loads(row["data"]),
            "created_at": row["created_at"],
        }

    def insert(
        self, kind: str, data: Mapping[str, Any], *, tenant: Tenant | str | None = None
    ) -> dict[str, Any]:
        tenant_id = self._tenant_id(tenant)
        record = {
            "id": uuid.uuid4().hex,
            "tenant_id": tenant_id,
            "kind": kind,
            "data": dict(data),
            "created_at": time.time(),
        }
        self._conn.execute(
            "INSERT INTO records VALUES (?,?,?,?,?)",
            (record["id"], tenant_id, kind, json.dumps(record["data"]), record["created_at"]),
        )
        self._conn.commit()
        return record

    def list(
        self, kind: str | None = None, *, tenant: Tenant | str | None = None
    ) -> list[dict[str, Any]]:
        tenant_id = self._tenant_id(tenant)
        if kind is None:
            rows = self._conn.execute(
                "SELECT * FROM records WHERE tenant_id=? ORDER BY created_at", (tenant_id,)
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM records WHERE tenant_id=? AND kind=? ORDER BY created_at",
                (tenant_id, kind),
            ).fetchall()
        return [self._row(r) for r in rows]

    def get(self, record_id: str, *, tenant: Tenant | str | None = None) -> dict[str, Any] | None:
        tenant_id = self._tenant_id(tenant)
        row = self._conn.execute(
            "SELECT * FROM records WHERE id=? AND tenant_id=?", (record_id, tenant_id)
        ).fetchone()
        return self._row(row) if row else None

    def update(
        self,
        record_id: str,
        data: Mapping[str, Any],
        *,
        tenant: Tenant | str | None = None,
    ) -> dict[str, Any] | None:
        tenant_id = self._tenant_id(tenant)
        cur = self._conn.execute(
            "UPDATE records SET data=? WHERE id=? AND tenant_id=?",
            (json.dumps(dict(data)), record_id, tenant_id),
        )
        self._conn.commit()
        if cur.rowcount == 0:
            return None
        return self.get(record_id, tenant=tenant_id)

    def delete(self, record_id: str, *, tenant: Tenant | str | None = None) -> bool:
        tenant_id = self._tenant_id(tenant)
        cur = self._conn.execute(
            "DELETE FROM records WHERE id=? AND tenant_id=?", (record_id, tenant_id)
        )
        self._conn.commit()
        return cur.rowcount > 0


class TenantScopedMixin:
    """Mixin for query builders/models: refuses to run without a tenant."""

    tenant_field = "tenant_id"

    def tenant_filter(self, tenant: Tenant | str | None = None) -> dict[str, str]:
        resolved = tenant if tenant is not None else current_tenant()
        if resolved is None:
            raise TenantIsolationError("no tenant in scope; refusing unscoped query")
        tenant_id = resolved.id if isinstance(resolved, Tenant) else str(resolved)
        return {self.tenant_field: tenant_id}


# --- database / schema per tenant ----------------------------------------------


class TenantDatabaseRouter:
    """Database-per-tenant: one SQLite file per slug under ``base_dir``.

    Slugs are validated and the resolved path is confined to ``base_dir``,
    so a hostile slug cannot escape the directory.
    """

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def database_path(self, slug: str) -> Path:
        validate_slug(slug)
        path = (self.base_dir / f"{slug}.sqlite3").resolve()
        if path.parent != self.base_dir.resolve():
            raise TenantIsolationError(f"tenant path escapes base dir: {slug!r}")
        return path

    def connection(self, slug: str) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.database_path(slug)), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def provision(
        self,
        slug: str,
        *,
        migrate: Callable[[sqlite3.Connection], None] | None = None,
        seed: Callable[[sqlite3.Connection], None] | None = None,
    ) -> Path:
        """Create the tenant database, running migrate/seed callbacks."""
        path = self.database_path(slug)
        conn = self.connection(slug)
        try:
            if migrate is not None:
                migrate(conn)
            if seed is not None:
                seed(conn)
            conn.commit()
        finally:
            conn.close()
        return path

    def exists(self, slug: str) -> bool:
        return self.database_path(slug).exists()

    def delete(self, slug: str) -> bool:
        path = self.database_path(slug)
        if path.exists():
            path.unlink()
            return True
        return False


def schema_per_tenant_sql(slug: str, dialect: str = "postgresql") -> list[str]:
    """Safe quoted DDL for schema-per-tenant setups.

    The slug is validated as a DNS label and additionally quoted as an
    identifier (embedded quotes doubled), so it can never break out.
    """
    validate_slug(slug)
    ident = '"' + slug.replace('"', '""') + '"'
    if dialect == "postgresql":
        return [
            f"CREATE SCHEMA IF NOT EXISTS {ident}",
            f"SET search_path TO {ident}, public",
        ]
    if dialect == "sqlite":
        return [f"ATTACH DATABASE '{slug}.sqlite3' AS {ident}"]
    raise ValueError(f"unsupported dialect: {dialect!r}")


# --- namespaced helpers ----------------------------------------------------------


def _slug_of(tenant: Tenant | str) -> str:
    return validate_slug(tenant.slug if isinstance(tenant, Tenant) else tenant)


def tenant_cache_key(tenant: Tenant | str, key: str) -> str:
    """Namespace a cache key so tenants can never collide/read each other."""
    return f"tenant:{_slug_of(tenant)}:{key}"


def tenant_file_path(base: str | Path, tenant: Tenant | str, rel: str) -> Path:
    """Path under ``base/{slug}/``; traversal outside raises."""
    root = (Path(base) / _slug_of(tenant)).resolve()
    path = (root / rel).resolve()
    if path != root and root not in path.parents:
        raise TenantIsolationError(f"path escapes tenant directory: {rel!r}")
    return path


def tag_job(payload: Mapping[str, Any], tenant: Tenant | str) -> dict[str, Any]:
    """Return a copy of a job payload tagged with its tenant slug."""
    out = dict(payload)
    out["tenant"] = _slug_of(tenant)
    return out


__all__ = [
    "RESERVED_SLUGS",
    "STRATEGIES",
    "QuotaExceeded",
    "Tenant",
    "TenantDatabaseRouter",
    "TenantIsolationError",
    "TenantMiddleware",
    "TenantNotFoundError",
    "TenantScopedMixin",
    "TenantScopedStore",
    "TenantStore",
    "TenantSuspendedError",
    "TenancyError",
    "check_quota",
    "current_tenant",
    "reset_current_tenant",
    "resolve_tenant",
    "schema_per_tenant_sql",
    "set_current_tenant",
    "tag_job",
    "tenant_cache_key",
    "tenant_context",
    "tenant_file_path",
    "validate_slug",
]
