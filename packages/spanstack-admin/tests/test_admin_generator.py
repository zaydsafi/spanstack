"""Tests for spanstack-admin."""

from __future__ import annotations

import re

import pytest
from spanstack_http import TestClient

from spanstack_admin import (
    AdminField,
    AdminNotFound,
    AdminPermissionDenied,
    AdminResource,
    AdminSite,
    BulkAction,
    InMemoryAuditStore,
    InMemoryRepository,
    SQLiteRepository,
    mount_admin,
)

POSTS = [
    {"id": 1, "title": "Hello World", "status": "published", "views": 50},
    {"id": 2, "title": "Draft notes", "status": "draft", "views": 5},
    {"id": 3, "title": "Hello Again", "status": "published", "views": 200},
    {"id": 4, "title": "Other", "status": "archived", "views": 1},
]


def make_site(**site_kwargs: object) -> tuple[AdminSite, InMemoryRepository]:
    repo = InMemoryRepository([dict(post) for post in POSTS])
    site = AdminSite(**site_kwargs)  # type: ignore[arg-type]
    site.register(
        "posts",
        repo,
        fields=[
            AdminField("title", required=True),
            AdminField(
                "status", type="select", required=True, choices=["draft", "published", "archived"]
            ),
            AdminField("views", type="number"),
        ],
        list_display=["id", "title", "status", "views"],
        search_fields=["title"],
        filters=["status"],
        ordering=["-views"],
        page_size=2,
    )
    return site, repo


def client_for(site: AdminSite) -> TestClient:
    return TestClient(site.asgi_app("/admin"))


def test_inmemory_repository_crud() -> None:
    repo = InMemoryRepository([{"name": "a"}])
    created = repo.create({"name": "b"})
    assert created["id"] == 2
    assert repo.get("2")["name"] == "b"  # type: ignore[index]
    assert repo.update(2, {"name": "c"})["name"] == "c"  # type: ignore[index]
    assert repo.delete(2) is True
    assert repo.get(2) is None
    with pytest.raises(ValueError):
        repo.create({"id": 1, "name": "dup"})


def test_sqlite_repository_roundtrip_types(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "admin.db"
    with SQLiteRepository(path, table="posts", columns=["title", "views"]) as repo:
        created = repo.create({"title": "Hi", "views": 7, "extra": "x"})
        assert created["views"] == 7 and isinstance(created["views"], int)
        assert created["extra"] == "x"  # column added dynamically
        assert repo.get(str(created["id"]))["title"] == "Hi"  # type: ignore[index]
        repo.update(created["id"], {"views": 8})
    with SQLiteRepository(path, table="posts") as reopened:
        assert reopened.count() == 1
        assert reopened.list()[0]["views"] == 8
        assert reopened.delete(1) is True


def test_list_search_filter_sort_paginate() -> None:
    site, _repo = make_site()
    page = site.list_records("posts", {})
    assert page.total == 4 and page.total_pages == 2
    assert [r["id"] for r in page.records] == [3, 1]  # -views ordering
    page2 = site.list_records("posts", {"page": "2"})
    assert [r["id"] for r in page2.records] == [2, 4]
    searched = site.list_records("posts", {"q": "hello"})
    assert searched.total == 2
    filtered = site.list_records("posts", {"filter_status": "published"})
    assert {r["id"] for r in filtered.records} == {1, 3}
    sorted_page = site.list_records("posts", {"ordering": "title", "per_page": "10"})
    assert sorted_page.records[0]["title"] == "Draft notes"
    clamped = site.list_records("posts", {"page": "99"})
    assert clamped.page == clamped.total_pages


def test_dashboard_widgets_counts_and_recent() -> None:
    audit = InMemoryAuditStore()
    site, _repo = make_site(audit_store=audit)
    site.create_record("posts", {"title": "New", "status": "draft", "views": "0"})
    data = site.dashboard()
    assert data.widgets[0].title == "Posts"
    assert data.widgets[0].value == 5
    assert data.recent_records["posts"]
    assert data.recent_audit[0].action == "create"
    html = client_for(site).get("/admin/").text
    assert "Dashboard" in html and "Posts" in html and "ss-nav" in html


def test_create_update_delete_via_site_and_audit() -> None:
    audit = InMemoryAuditStore()
    seen: list[str] = []
    site, repo = make_site(
        audit_store=audit, audit_callback=lambda entry: seen.append(entry.action)
    )
    record, errors = site.create_record(
        "posts", {"title": "Fresh", "status": "draft", "views": "3"}, user="ada"
    )
    assert record is not None and not errors
    assert record["views"] == 3
    bad, errors = site.create_record("posts", {"title": "", "status": "nope"})
    assert bad is None and "title" in errors and "status" in errors
    updated, _ = site.update_record(
        "posts", record["id"], {"title": "Fresh 2", "status": "published", "views": ""}
    )
    assert updated is not None
    assert updated["title"] == "Fresh 2" and updated["views"] is None
    assert site.delete_record("posts", record["id"], user="ada") is True
    assert repo.get(record["id"]) is None
    assert [entry.action for entry in audit.list()] == ["create", "update", "delete"]
    assert audit.list()[0].user == "ada"
    assert seen == ["create", "update", "delete"]


def test_permission_denial_pure_and_http() -> None:
    def only_view(user: object, action: str, resource: object, record: object) -> bool:
        return action == "view"

    audit = InMemoryAuditStore()
    site, _repo = make_site(permission=only_view, audit_store=audit)
    with pytest.raises(AdminPermissionDenied):
        site.create_record("posts", {"title": "X", "status": "draft"}, user="bob")
    with pytest.raises(AdminPermissionDenied):
        site.delete_record("posts", 1, user="bob")
    client = client_for(site)
    assert client.get("/admin/posts/").status_code == 200
    denied = client.get("/admin/posts/new/")
    assert denied.status_code == 403
    assert "do not have permission" in denied.text
    assert client.post("/admin/posts/1/delete/", data={}).status_code == 403
    assert any(e.action == "permission_denied" for e in audit.list())


def test_per_resource_permission_overrides_site() -> None:
    site = AdminSite(permission=lambda u, a, r, rec: False)
    site.register(
        AdminResource(
            "open",
            InMemoryRepository([{"id": 1, "name": "x"}]),
            permissions=lambda u, a, r, rec: True,
        )
    )
    assert site.list_records("open", {}).total == 1
    # Dashboard hides resources the user cannot view.
    site.register("closed", InMemoryRepository([{"id": 1}]))
    titles = [widget.title for widget in site.dashboard().widgets]
    assert titles == ["Open"]


def test_bulk_delete_and_custom_action() -> None:
    audit = InMemoryAuditStore()
    site, repo = make_site(audit_store=audit)
    site.get_resource("posts").actions = (
        BulkAction(
            "publish",
            "Publish selected",
            handler=lambda resource, records, user: (
                [resource.repository.update(r["id"], {"status": "published"}) for r in records],
                f"Published {len(records)}.",
            )[1],
        ),
    )
    count, message = site.run_bulk_action("posts", "publish", [2, 4], user="ada")
    assert count == 2 and message == "Published 2."
    assert repo.get(2)["status"] == "published"  # type: ignore[index]
    count, _ = site.run_bulk_action("posts", "delete_selected", [1, 999])
    assert count == 1 and repo.get(1) is None
    assert [e.action for e in audit.list()] == ["bulk:publish", "bulk:delete_selected"]
    with pytest.raises(AdminNotFound):
        site.run_bulk_action("posts", "nope", [2])


def test_http_list_page_search_filter_pagination_links() -> None:
    site, _repo = make_site()
    client = client_for(site)
    response = client.get("/admin/posts/?q=hello")
    assert response.status_code == 200
    assert "Hello World" in response.text and "Draft notes" not in response.text
    filtered = client.get("/admin/posts/?filter_status=draft")
    assert "Draft notes" in filtered.text and "Hello World" not in filtered.text
    assert "ss-pagination" in client.get("/admin/posts/").text
    assert 'name="selected"' in response.text
    assert "Delete selected" in response.text


def test_http_create_edit_delete_flow() -> None:
    site, repo = make_site()
    client = client_for(site)
    form_page = client.get("/admin/posts/new/")
    assert form_page.status_code == 200 and 'name="title"' in form_page.text
    created = client.post(
        "/admin/posts/new/",
        data={"title": "Via HTTP", "status": "draft", "views": "9"},
    )
    assert created.status_code == 303
    assert "/admin/posts/" in (created.headers.get("location") or "")
    new_id = max(r["id"] for r in repo.list())
    edit_page = client.get(f"/admin/posts/{new_id}/")
    assert 'value="Via HTTP"' in edit_page.text
    updated = client.post(
        f"/admin/posts/{new_id}/",
        data={"title": "Edited", "status": "published", "views": "10"},
    )
    assert updated.status_code == 303
    assert repo.get(new_id)["title"] == "Edited"  # type: ignore[index]
    confirm = client.get(f"/admin/posts/{new_id}/delete/")
    assert "Confirm delete" in confirm.text
    deleted = client.post(f"/admin/posts/{new_id}/delete/", data={})
    assert deleted.status_code == 303
    assert repo.get(new_id) is None


def test_http_validation_error_rerenders_422() -> None:
    site, _repo = make_site()
    client = client_for(site)
    response = client.post("/admin/posts/new/", data={"title": "", "status": "bogus", "views": "x"})
    assert response.status_code == 422
    assert "This field is required." in response.text
    assert "Select a valid choice." in response.text


def test_http_bulk_action_post() -> None:
    site, repo = make_site()
    client = client_for(site)
    response = client.post(
        "/admin/posts/bulk/",
        data={"action": "delete_selected", "selected": ["1", "2"]},
    )
    assert response.status_code == 303
    assert repo.get(1) is None and repo.get(2) is None
    assert repo.count() == 2


def test_http_xss_escaped_in_list_and_form() -> None:
    repo = InMemoryRepository(
        [{"id": 1, "title": '"><script>alert(1)</script>', "status": "draft", "views": 0}]
    )
    site = AdminSite()
    site.register(
        "posts",
        repo,
        fields=[
            AdminField("title", required=True),
            AdminField("status", type="select", choices=["draft"]),
        ],
        list_display=["id", "title"],
        search_fields=["title"],
    )
    client = client_for(site)
    for path in ("/admin/posts/", "/admin/posts/1/", "/admin/posts/1/delete/", "/admin/"):
        text = client.get(path).text
        assert "<script>alert(1)</script>" not in text, path


def test_http_not_found_and_unknown_resource() -> None:
    site, _repo = make_site()
    client = client_for(site)
    assert client.get("/admin/nope/").status_code == 404
    assert client.get("/admin/posts/999/").status_code == 404
    assert client.get("/elsewhere/").status_code == 404


def test_csrf_required_when_secret_set() -> None:
    site, repo = make_site(csrf_secret="topsecret")
    client = client_for(site)
    blocked = client.post("/admin/posts/new/", data={"title": "X", "status": "draft", "views": "0"})
    assert blocked.status_code == 403
    form_page = client.get("/admin/posts/new/").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', form_page)
    assert token is not None
    allowed = client.post(
        "/admin/posts/new/",
        data={
            "title": "X",
            "status": "draft",
            "views": "0",
            "csrf_token": token.group(1),
        },
    )
    assert allowed.status_code == 303
    assert repo.count() == 5


def test_mount_on_spanstack_application() -> None:
    from spanstack_core import Application

    app = Application("admintest")

    @app.get("/")
    async def home() -> dict[str, str]:
        return {"ok": "yes"}

    site, _repo = make_site()
    mounted = mount_admin(app, prefix="/admin", site=site)
    assert mounted is site
    client = TestClient(app)
    assert client.get("/").status_code == 200
    dashboard = client.get("/admin")
    assert dashboard.status_code == 200 and "Dashboard" in dashboard.text
    listing = client.get("/admin/posts")
    assert listing.status_code == 200 and "Hello Again" in listing.text
    created = client.post(
        "/admin/posts/new", data={"title": "Mounted", "status": "draft", "views": "1"}
    )
    assert created.status_code == 303


def test_mount_admin_creates_site_from_kwargs() -> None:
    from spanstack_routing import Router

    router = Router()
    site = mount_admin(router, prefix="/backoffice", title="Backoffice")
    site.register("things", InMemoryRepository([{"id": 1, "name": "a"}]))
    names = [route["name"] for route in router.list_routes()]
    assert any(name and name.startswith("admin_backoffice") for name in names)


def test_inferred_fields_from_records() -> None:
    site = AdminSite()
    site.register(
        "items",
        InMemoryRepository([{"id": 1, "name": "a", "qty": 3, "active": True}]),
    )
    resource = site.get_resource("items")
    types = {field.name: field.type for field in resource.form_fields()}
    assert types == {"name": "text", "qty": "number", "active": "checkbox"}
    record, errors = site.create_record("items", {"name": "b", "qty": "4", "active": "on"})
    assert not errors
    assert record is not None and record["qty"] == 4 and record["active"] is True


def test_readonly_fields_shown_not_editable() -> None:
    site = AdminSite()
    site.register(
        "users",
        InMemoryRepository([{"id": 1, "name": "ada", "created": "2026-01-01"}]),
        fields=["name", "created"],
        readonly_fields=["created"],
    )
    client = client_for(site)
    edit = client.get("/admin/users/1/").text
    assert "2026-01-01" in edit
    assert 'name="created"' not in edit
    updated, _ = site.update_record("users", 1, {"name": "ada2", "created": "1999-01-01"})
    assert updated is not None
    assert updated["created"] == "2026-01-01"


def test_duplicate_registration_and_bad_slug() -> None:
    site, _repo = make_site()
    with pytest.raises(ValueError):
        site.register("posts", InMemoryRepository())
    with pytest.raises(ValueError):
        AdminResource("Bad Slug!", InMemoryRepository())


def test_user_provider_feeds_permissions_and_audit() -> None:
    audit = InMemoryAuditStore()
    site, _repo = make_site(
        audit_store=audit,
        user_provider=lambda request: {"username": "root"},
        permission=lambda user, action, resource, record: user == {"username": "root"},
    )
    client = client_for(site)
    response = client.post(
        "/admin/posts/new/", data={"title": "X", "status": "draft", "views": "0"}
    )
    assert response.status_code == 303
    assert audit.list()[0].user == "root"
