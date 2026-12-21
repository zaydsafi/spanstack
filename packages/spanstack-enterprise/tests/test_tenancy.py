# Milestone 11 tenancy: registry, resolution, middleware, isolation, quotas.
import asyncio

import pytest
from spanstack_enterprise.tenancy import (
    QuotaExceeded,
    TenancyError,
    TenantDatabaseRouter,
    TenantIsolationError,
    TenantMiddleware,
    TenantScopedMixin,
    TenantScopedStore,
    TenantStore,
    check_quota,
    current_tenant,
    resolve_tenant,
    schema_per_tenant_sql,
    tag_job,
    tenant_cache_key,
    tenant_context,
    tenant_file_path,
    validate_slug,
)


def make_store():
    store = TenantStore()
    acme = store.create(
        "acme", "Acme", quotas={"users": 2}, feature_flags={"beta": True}, branding={"color": "red"}
    )
    globex = store.create("globex", "Globex")
    return store, acme, globex


def run_asgi(app, scope):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, body


def test_slug_validation():
    assert validate_slug("acme-1") == "acme-1"
    for bad in ["", "Acme", "-acme", "acme-", "a b", "a_b", "www", "a" * 64, "../etc"]:
        with pytest.raises(ValueError):
            validate_slug(bad)


def test_store_crud_settings_export():
    store, acme, _ = make_store()
    assert store.get_by_slug("acme").id == acme.id
    assert store.get_by_id(acme.id).slug == "acme"
    assert [t.slug for t in store.list()] == ["acme", "globex"]
    updated = store.update_settings(
        "acme", settings={"tz": "UTC"}, feature_flags={"beta": False, "new": True}
    )
    assert updated.settings == {"tz": "UTC"}
    assert updated.feature_flags == {"beta": False, "new": True}
    assert updated.branding == {"color": "red"}  # untouched dicts preserved
    exported = store.export_tenant("acme", data_rows=[{"id": 1}])
    assert exported["slug"] == "acme" and exported["data"] == [{"id": 1}]
    with pytest.raises(TenancyError):
        store.create("acme", "Duplicate")
    store.suspend("acme")
    assert store.get_by_slug("acme").status == "suspended"
    assert [t.slug for t in store.list(status="suspended")] == ["acme"]
    store.activate("acme")
    assert store.delete("globex") is True
    assert store.get_by_slug("globex") is None


def test_resolution_strategies():
    store, acme, globex = make_store()
    assert (
        resolve_tenant(store, host="acme.example.com:443", base_domain="example.com").slug == "acme"
    )
    assert resolve_tenant(store, headers={"X-Tenant": "globex"}).slug == "globex"
    assert resolve_tenant(store, path="/t/acme/dashboard").slug == "acme"
    assert resolve_tenant(store, jwt_claims={"tenant": "globex"}).slug == "globex"
    assert resolve_tenant(store, jwt_claims={"tenant": acme.id}).slug == "acme"
    assert resolve_tenant(store, api_key_tenant="acme").slug == "acme"
    # Unknown explicit identifiers do not fall through to another tenant.
    assert resolve_tenant(store, headers={"X-Tenant": "nope"}, path="/t/acme/x") is None
    assert resolve_tenant(store, host="unknown.example.com", base_domain="example.com") is None
    assert resolve_tenant(store) is None


def test_middleware_404_403_and_context():
    store, acme, _ = make_store()
    seen = {}

    async def app(scope, receive, send):
        tenant = scope["state"].get("tenant")
        seen["tenant"] = tenant.slug if tenant else None
        ctx = current_tenant()
        seen["ctx"] = ctx.slug if ctx else None
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    wrapped = TenantMiddleware(app, store)
    scope = {"type": "http", "path": "/", "headers": [(b"x-tenant", b"acme")]}
    status, _ = run_asgi(wrapped, scope)
    assert status == 200 and seen == {"tenant": "acme", "ctx": "acme"}
    assert current_tenant() is None  # contextvar reset after request

    status, _ = run_asgi(
        wrapped, {"type": "http", "path": "/", "headers": [(b"x-tenant", b"ghost")]}
    )
    assert status == 404
    store.suspend("acme")
    status, _ = run_asgi(
        wrapped, {"type": "http", "path": "/", "headers": [(b"x-tenant", b"acme")]}
    )
    assert status == 403

    optional = TenantMiddleware(app, store, required=False)
    status, _ = run_asgi(optional, {"type": "http", "path": "/", "headers": []})
    assert status == 200


def test_context_manager_and_quota():
    _, acme, _ = make_store()
    assert current_tenant() is None
    with tenant_context(acme):
        assert current_tenant().slug == "acme"
    assert current_tenant() is None
    check_quota(acme, "users", 1)
    with pytest.raises(QuotaExceeded):
        check_quota(acme, "users", 2)
    check_quota(acme, "unlimited-resource", 10**9)


def test_scoped_store_isolation_no_leak():
    _, acme, globex = make_store()
    scoped = TenantScopedStore()
    with tenant_context(acme):
        rec = scoped.insert("note", {"text": "acme secret"})
        assert scoped.get(rec["id"])["data"]["text"] == "acme secret"
        assert len(scoped.list("note")) == 1
    with tenant_context(globex):
        # Tenant B cannot read, update, delete, or even see tenant A's row.
        assert scoped.get(rec["id"]) is None
        assert scoped.list() == []
        assert scoped.update(rec["id"], {"text": "pwned"}) is None
        assert scoped.delete(rec["id"]) is False
    with tenant_context(acme):
        assert scoped.get(rec["id"])["data"]["text"] == "acme secret"
        updated = scoped.update(rec["id"], {"text": "edited"})
        assert updated["data"]["text"] == "edited"
        assert scoped.delete(rec["id"]) is True
    # Unscoped access is refused outright.
    with pytest.raises(TenantIsolationError):
        scoped.list()
    with pytest.raises(TenantIsolationError):
        scoped.insert("note", {})
    with pytest.raises(TenantIsolationError):
        TenantScopedMixin().tenant_filter()
    with tenant_context(acme):
        assert TenantScopedMixin().tenant_filter() == {"tenant_id": acme.id}


def test_database_router_provision_and_confinement(tmp_path):
    router = TenantDatabaseRouter(tmp_path / "dbs")

    def migrate(conn):
        conn.execute("CREATE TABLE t (id INTEGER)")

    def seed(conn):
        conn.execute("INSERT INTO t VALUES (1)")

    path = router.provision("acme", migrate=migrate, seed=seed)
    assert path.exists() and router.exists("acme")
    conn = router.connection("acme")
    assert conn.execute("SELECT id FROM t").fetchone()[0] == 1
    conn.close()
    assert router.delete("acme") is True
    for hostile in ["../escape", "..", "a/b", "ACME"]:
        with pytest.raises(ValueError):
            router.database_path(hostile)


def test_schema_sql_and_namespacing(tmp_path):
    assert schema_per_tenant_sql("acme") == [
        'CREATE SCHEMA IF NOT EXISTS "acme"',
        'SET search_path TO "acme", public',
    ]
    with pytest.raises(ValueError):
        schema_per_tenant_sql('acme"; DROP TABLE users; --')
    assert tenant_cache_key("acme", "users:1") == "tenant:acme:users:1"
    assert tenant_cache_key("acme", "k") != tenant_cache_key("globex", "k")
    assert (
        tenant_file_path(tmp_path, "acme", "docs/a.txt")
        == (tmp_path / "acme" / "docs" / "a.txt").resolve()
    )
    with pytest.raises(TenantIsolationError):
        tenant_file_path(tmp_path, "acme", "../globex/secret.txt")
    with pytest.raises(TenantIsolationError):
        tenant_file_path(tmp_path, "acme", "/etc/passwd")
    assert tag_job({"task": "email"}, "acme") == {"task": "email", "tenant": "acme"}
