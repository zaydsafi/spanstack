import pytest
from spanstack_core import Application
from spanstack_enterprise.admin import (
    AdminField,
    AdminModel,
    AdminSite,
    AdminValidationError,
)
from spanstack_http import TestClient


class FakeAudit:
    def __init__(self):
        self.entries = []

    def record(self, actor, action, resource, result="success", details=None):
        self.entries.append(
            {
                "actor": actor,
                "action": action,
                "resource": resource,
                "result": result,
                "details": details,
            }
        )


def make_site(audit=None, auth_checker=None, **settings):
    site = AdminSite(audit=audit, settings=settings or {"site_name": "Demo"})
    site.register(
        AdminModel(
            "authors",
            [AdminField("name", required=True)],
            records=[{"name": "Ada"}, {"name": "Grace"}],
        )
    )
    site.register(
        AdminModel(
            "posts",
            [
                AdminField("title", required=True),
                AdminField("views", type="int"),
                AdminField("rating", type="float"),
                AdminField("published", type="bool"),
                AdminField("day", type="date"),
                AdminField("status", choices=[("draft", "Draft"), ("live", "Live")]),
                AdminField("author_id", type="relation", relation="authors"),
                AdminField("body", type="text"),
            ],
            records=[
                {"title": "Hello", "views": 10, "status": "live", "author_id": 1},
                {"title": "World", "views": 30, "status": "draft", "author_id": 2},
                {"title": "Hello again", "views": 20, "status": "live", "author_id": 1},
            ],
            search_fields=["title"],
            ordering="-views",
        )
    )
    app = Application("admin-test", env="testing")
    site.mount(app, auth_checker=auth_checker)
    return site, TestClient(app)


# -- model unit behaviour ----------------------------------------------------


def test_model_crud_and_auto_id():
    model = AdminModel("things", [AdminField("name", required=True)])
    first = model.create({"name": "one"})
    second = model.create({"name": "two"})
    assert (first["id"], second["id"]) == (1, 2)
    assert model.get(1)["name"] == "one"
    assert model.update(1, {"name": "uno"})["name"] == "uno"
    assert model.update(99, {"name": "x"}) is None
    assert model.delete(2) is True
    assert model.delete(2) is False
    assert model.bulk_delete([1, 99]) == 1
    assert len(model) == 0


def test_model_list_search_filter_sort_pagination():
    site, _ = make_site()
    posts = site.models["posts"]
    rows, total = posts.list(search="hello")
    assert total == 2
    rows, total = posts.list(filters={"status": "live"})
    assert total == 2
    rows, _ = posts.list(sort="views")
    assert [row["views"] for row in rows] == [10, 20, 30]
    rows, _ = posts.list()  # ordering="-views"
    assert [row["views"] for row in rows] == [30, 20, 10]
    rows, total = posts.list(page=2, per_page=2)
    assert total == 3 and len(rows) == 1


def test_model_validation_and_coercion():
    site, _ = make_site()
    posts = site.models["posts"]
    record = posts.create(
        {
            "title": "T",
            "views": "42",
            "rating": "4.5",
            "published": "true",
            "day": "2026-01-15",
            "status": "live",
            "author_id": "1",
        }
    )
    assert record["views"] == 42 and record["rating"] == 4.5
    assert record["published"] is True and record["author_id"] == 1
    with pytest.raises(AdminValidationError) as excinfo:
        posts.create({"views": "not-a-number"})
    assert "title" in excinfo.value.errors
    assert "views" in excinfo.value.errors
    with pytest.raises(AdminValidationError):
        posts.create({"title": "T", "status": "bogus"})
    with pytest.raises(AdminValidationError):
        posts.create({"title": "T", "day": "15/01/2026"})
    with pytest.raises(AdminValidationError) as excinfo:
        posts.create({"title": "T", "author_id": 999})
    assert "author_id" in excinfo.value.errors


def test_relation_options():
    site, _ = make_site()
    posts = site.models["posts"]
    field = posts.field_map["author_id"]
    assert posts.relation_options(field) == [(1, "Ada"), (2, "Grace")]


# -- HTTP behaviour ------------------------------------------------------------


def test_dashboard_json_and_html():
    audit = FakeAudit()
    site, client = make_site(audit=audit)
    client.post("/admin/posts", json_data={"title": "New"})
    data = client.get("/admin/api/dashboard").json()
    assert data["counts"] == {"authors": 2, "posts": 4}
    assert data["settings"]["site_name"] == "Demo"
    assert data["recent_activity"][0]["action"] == "create"
    page = client.get("/admin")
    assert page.status_code == 200
    assert "#101426" in page.text and "<svg" in page.text
    assert "Posts" in page.text


def test_list_json_and_html_pagination():
    _, client = make_site()
    data = client.get("/admin/posts?format=json&per_page=2&page=1").json()
    assert data["total"] == 3 and data["pages"] == 2 and len(data["rows"]) == 2
    data = client.get("/admin/posts?format=json&q=hello").json()
    assert data["total"] == 2
    data = client.get("/admin/posts?format=json&status=draft").json()
    assert data["total"] == 1
    page = client.get("/admin/posts")
    assert page.status_code == 200 and "Hello" in page.text
    assert 'name="q"' in page.text
    assert client.get("/admin/nope?format=json").status_code == 404


def test_create_update_delete_bulk_over_http():
    audit = FakeAudit()
    site, client = make_site(audit=audit)
    created = client.post("/admin/posts", json_data={"title": "Made", "views": 5})
    assert created.status_code == 201
    record_id = created.json()["id"]
    detail = client.get(f"/admin/posts/{record_id}?format=json")
    assert detail.json()["title"] == "Made"
    updated = client.put(f"/admin/posts/{record_id}", json_data={"views": 7})
    assert updated.json()["views"] == 7
    patched = client.patch(f"/admin/posts/{record_id}", json_data={"views": 8})
    assert patched.json()["views"] == 8
    bulk = client.post("/admin/posts/bulk", json_data={"action": "delete", "ids": [1, 2]})
    assert bulk.json() == {"deleted": 2}
    deleted = client.delete(f"/admin/posts/{record_id}")
    assert deleted.json()["deleted"] is True
    assert client.get(f"/admin/posts/{record_id}?format=json").status_code == 404
    actions = [entry["action"] for entry in audit.entries]
    assert actions == ["create", "update", "update", "bulk_delete", "delete"]
    assert [entry["action"] for entry in site.activity] == actions


def test_validation_error_422_json_and_form():
    _, client = make_site()
    response = client.post("/admin/posts", json_data={"views": "x"})
    assert response.status_code == 422
    assert "title" in response.json()["errors"]
    form = client.post("/admin/posts", data={"title": "", "views": "x"})
    assert form.status_code == 422
    assert "is required" in form.text


def test_form_create_redirects_and_new_form_has_relation_options():
    _, client = make_site()
    form_page = client.get("/admin/posts/new")
    assert form_page.status_code == 200
    assert '<option value="1">Ada</option>' in form_page.text
    assert '<option value="live">Live</option>' in form_page.text
    response = client.post(
        "/admin/posts", data={"title": "From form", "views": "3", "author_id": "2"}
    )
    assert response.status_code == 303
    assert response.headers.get("location") == "/admin/posts"
    rows = client.get("/admin/posts?format=json&q=From").json()["rows"]
    assert rows[0]["author_id"] == 2
    edit = client.get(f"/admin/posts/{rows[0]['id']}")
    assert "From form" in edit.text and "Save" in edit.text


def test_export_csv_and_xlsx():
    site, client = make_site()
    site.models["posts"].create({"title": "=2+2 formula", "views": 1})
    csv_response = client.get("/admin/posts/export.csv")
    assert csv_response.status_code == 200
    assert "text/csv" in csv_response.headers.get("content-type")
    assert "id,title,views" in csv_response.text
    assert "'=2+2 formula" in csv_response.text  # formula injection neutralised
    xlsx = client.get("/admin/posts/export.xlsx")
    # spanstack-data is installed in this workspace, so export must succeed.
    assert xlsx.status_code == 200
    assert xlsx.content[:2] == b"PK"  # zip container
    assert "spreadsheetml" in xlsx.headers.get("content-type")


def test_auth_401_and_403_and_role_ok():
    _, client = make_site(auth_checker=lambda request: None)
    assert client.get("/admin/api/dashboard").status_code == 401
    assert client.get("/admin").status_code == 401
    assert "sign in" in client.get("/admin").text.lower()

    _, client = make_site(auth_checker=lambda request: {"username": "bob", "roles": ["viewer"]})
    assert client.get("/admin/api/dashboard").status_code == 403

    audit = FakeAudit()
    _, client = make_site(
        audit=audit,
        auth_checker=lambda request: {"username": "ada", "roles": ["admin"]},
    )
    assert client.get("/admin/api/dashboard").status_code == 200
    client.post("/admin/posts", json_data={"title": "By ada"})
    assert audit.entries[0]["actor"] == "ada"

    _, client = make_site(auth_checker=lambda request: {"roles": ["*"]})
    assert client.get("/admin/api/dashboard").status_code == 200


def test_users_roles_tenants_empty_state_and_registered():
    _, client = make_site()
    for special in ("users", "roles", "tenants"):
        data = client.get(f"/admin/{special}?format=json").json()
        assert data["rows"] == [] and "register" in data["message"].lower()
        assert client.get(f"/admin/{special}").status_code == 200

    site, client = make_site()
    site.register(
        AdminModel(
            "users", [AdminField("email", required=True)], records=[{"email": "ada@example.com"}]
        )
    )
    data = client.get("/admin/users?format=json").json()
    assert data["total"] == 1
    assert "ada@example.com" in client.get("/admin/users").text


def test_settings_get_put_and_masking():
    audit = FakeAudit()
    site, client = make_site(audit=audit, site_name="Demo", api_token="shh-secret")
    data = client.get("/admin/settings?format=json").json()
    assert data["settings"]["site_name"] == "Demo"
    assert data["settings"]["api_token"] == "********"
    updated = client.put("/admin/settings", json_data={"site_name": "Renamed"})
    assert updated.json()["settings"]["site_name"] == "Renamed"
    assert site.settings["api_token"] == "shh-secret"
    assert audit.entries[-1]["action"] == "settings.update"
    page = client.get("/admin/settings")
    assert page.status_code == 200 and "Renamed" in page.text
    assert "shh-secret" not in page.text


def test_html_escaping_xss():
    site, client = make_site()
    site.models["posts"].create({"title": "<script>alert(1)</script>"})
    for path in ("/admin/posts", "/admin", f"/admin/posts/{site.models['posts'].count}"):
        text = client.get(path).text
        assert "<script>alert(1)</script>" not in text
    assert "&lt;script&gt;" in client.get("/admin/posts").text
