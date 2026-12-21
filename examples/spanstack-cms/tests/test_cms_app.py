# Tests for the Spanstack CMS example (public site, roles, content engine).
# Run: uv run pytest examples/spanstack-cms/tests -q
from __future__ import annotations

import itertools
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("SPANSTACK_AUTH_SECRET", "cms-app-module-test-secret")

from spanstack_http import TestClient  # noqa: E402

_EXAMPLE_DIR = Path(__file__).resolve().parents[1]
if str(_EXAMPLE_DIR) not in sys.path:
    sys.path.insert(0, str(_EXAMPLE_DIR))

# The example package is named ``app`` (MVC convention); evict another
# project's ``app`` package (e.g. in the full test suite) so
# ``app.controllers.main`` resolves to this example.
_existing_app = sys.modules.get("app")
if _existing_app is not None:
    _paths = [Path(p) for p in getattr(_existing_app, "__path__", [])]
    if _EXAMPLE_DIR / "app" not in _paths:
        for _name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
            del sys.modules[_name]

from app.controllers.main import create_app as _create_app  # noqa: E402

_counter = itertools.count(1)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    app = _create_app(
        f"sqlite:///{tmp_path / 'cms.sqlite3'}",
        secret="cms-test-secret",
        env="development",
        media_dir=tmp_path / "media",
        seed_demo_flag=False,
    )
    return TestClient(app)


@pytest.fixture()
def seeded(tmp_path: Path) -> TestClient:
    app = _create_app(
        f"sqlite:///{tmp_path / 'cms.sqlite3'}",
        secret="cms-test-secret",
        env="development",
        media_dir=tmp_path / "media",
        seed_demo_flag=True,
    )
    return TestClient(app)


def _register(client: TestClient, name: str = "User") -> dict:
    n = next(_counter)
    response = client.post(
        "/api/auth/register",
        json_data={
            "name": f"{name} {n}",
            "email": f"cms-user{n}@example.com",
            "password": "secret-password",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _auth(data: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {data['access_token']}"}


def _admin(client: TestClient) -> dict:
    """First registered user is admin."""
    return _register(client, "Admin")


def _make_post(client: TestClient, data: dict, **overrides: object) -> dict:
    payload: dict[str, object] = {
        "title": "Hello CMS",
        "body": "## Hi\n\nBody **text**.",
        "status": "published",
    }
    payload.update(overrides)
    response = client.post("/api/admin/posts", json_data=payload, headers=_auth(data))
    assert response.status_code == 201, response.text
    return response.json()["data"]["post"]


def test_public_site_and_seed(seeded: TestClient) -> None:
    home = seeded.get("/")
    assert home.status_code == 200
    assert "Welcome to Spanstack CMS" in home.text
    assert 'property="og:title"' in home.text
    assert seeded.get("/blog").status_code == 200
    post = seeded.get("/post/welcome-to-spanstack-cms")
    assert post.status_code == 200
    assert "Build Anything" in post.text
    assert seeded.get("/page/about").status_code == 200
    assert seeded.get("/category/tutorials").status_code == 200
    assert seeded.get("/tag/spanstack").status_code == 200
    assert seeded.get("/author/1").status_code == 200
    assert seeded.get("/admin").status_code == 200
    assert "Spanstack" in seeded.get("/admin").text
    # .spans admin shell rendered through ViewEngine, assets from public/.
    assert "@view" not in seeded.get("/admin").text
    assert "@extends" not in seeded.get("/admin").text
    assert seeded.get("/admin/styles.css").status_code == 200
    assert "text/css" in seeded.get("/admin/styles.css").headers.get("content-type", "")
    assert seeded.get("/admin/main.js").status_code == 200
    assert "javascript" in seeded.get("/admin/main.js").headers.get("content-type", "")
    assert seeded.get("/sdk/client/src/index.js").status_code == 200
    missing = seeded.get("/no-such-thing")
    assert missing.status_code == 404 and "404" in missing.text
    # Seeded draft is never public.
    assert seeded.get("/post/draft-roadmap-notes").status_code == 404
    assert seeded.get("/api/posts/draft-roadmap-notes").status_code == 404


def test_rss_sitemap_robots(seeded: TestClient) -> None:
    rss = seeded.get("/rss.xml")
    assert rss.status_code == 200
    assert "<rss" in rss.text and "Welcome to Spanstack CMS" in rss.text
    assert "draft-roadmap" not in rss.text
    sitemap = seeded.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "/post/welcome-to-spanstack-cms" in sitemap.text
    assert "/page/about" in sitemap.text
    robots = seeded.get("/robots.txt")
    assert robots.status_code == 200 and "Sitemap:" in robots.text


def test_first_user_admin_and_roles_matrix(client: TestClient) -> None:
    admin = _admin(client)
    # Promotion happens right after registration; /me reflects it.
    me = client.get("/api/auth/me", headers=_auth(admin)).json()["data"]["user"]
    assert "admin" in me["roles"]
    sub = _register(client, "Sub")
    assert sub["user"]["roles"] == ["subscriber"]
    # Subscriber: every admin API is 403, unauthenticated is 401.
    for path in [
        "/api/admin/dashboard",
        "/api/admin/posts",
        "/api/admin/pages",
        "/api/admin/media",
        "/api/admin/comments",
        "/api/admin/users",
        "/api/admin/settings",
        "/api/admin/menus",
        "/api/admin/activity",
    ]:
        assert client.get(path, headers=_auth(sub)).status_code == 403, path
        assert client.get(path).status_code == 401, path
    assert (
        client.post("/api/admin/posts", json_data={"title": "x"}, headers=_auth(sub)).status_code
        == 403
    )
    # Promote sub -> author: posts OK, pages/users/settings still 403.
    promoted = client.put(
        f"/api/admin/users/{sub['user']['id']}/role",
        json_data={"role": "author"},
        headers=_auth(admin),
    )
    assert promoted.status_code == 200
    assert client.get("/api/admin/posts", headers=_auth(sub)).status_code == 200
    assert client.get("/api/admin/pages", headers=_auth(sub)).status_code == 403
    assert client.get("/api/admin/users", headers=_auth(sub)).status_code == 403
    # Editor: pages/comments/menus OK, users/settings still 403.
    client.put(
        f"/api/admin/users/{sub['user']['id']}/role",
        json_data={"role": "editor"},
        headers=_auth(admin),
    )
    assert client.get("/api/admin/pages", headers=_auth(sub)).status_code == 200
    assert client.get("/api/admin/comments", headers=_auth(sub)).status_code == 200
    assert client.get("/api/admin/settings", headers=_auth(sub)).status_code == 403
    # Admin cannot demote/deactivate self; invalid role is 422.
    assert (
        client.put(
            f"/api/admin/users/{admin['user']['id']}/role",
            json_data={"role": "subscriber"},
            headers=_auth(admin),
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/admin/users/{admin['user']['id']}/deactivate", json_data={}, headers=_auth(admin)
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/admin/users/{sub['user']['id']}/role",
            json_data={"role": "superuser"},
            headers=_auth(admin),
        ).status_code
        == 422
    )


def test_auth_flow_refresh_logout(client: TestClient) -> None:
    data = _admin(client)
    login = client.post(
        "/api/auth/login", json_data={"email": data["user"]["email"], "password": "secret-password"}
    )
    assert login.status_code == 200
    tokens = login.json()["data"]
    refreshed = client.post(
        "/api/auth/refresh", json_data={"refresh_token": tokens["refresh_token"]}
    )
    assert refreshed.status_code == 200
    rotated = refreshed.json()["data"]
    assert rotated["refresh_token"] != tokens["refresh_token"]
    reuse = client.post("/api/auth/refresh", json_data={"refresh_token": tokens["refresh_token"]})
    assert reuse.status_code in (400, 401)
    logout = client.post(
        "/api/auth/logout",
        json_data={"refresh_token": rotated["refresh_token"]},
        headers=_auth(rotated),
    )
    assert logout.status_code == 200


def test_post_lifecycle_visibility_and_slug(client: TestClient) -> None:
    admin = _admin(client)
    draft = _make_post(client, admin, title="My Post", status="draft")
    assert draft["slug"] == "my-post"
    assert client.get("/post/my-post").status_code == 404
    assert client.get("/api/posts").json()["data"]["posts"] == []
    # Slug uniqueness: same title again gets -2.
    second = _make_post(client, admin, title="My Post", status="draft")
    assert second["slug"] == "my-post-2"
    # Publish -> public; unpublish -> hidden; archive -> hidden.
    published = client.post(
        f"/api/admin/posts/{draft['id']}/publish", json_data={}, headers=_auth(admin)
    )
    assert published.json()["data"]["post"]["status"] == "published"
    assert client.get("/post/my-post").status_code == 200
    client.post(f"/api/admin/posts/{draft['id']}/unpublish", json_data={}, headers=_auth(admin))
    assert client.get("/post/my-post").status_code == 404
    # Scheduled in the future hidden; scheduled in the past visible.
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    _make_post(client, admin, title="Future Post", status="scheduled", publish_at=future)
    assert client.get("/post/future-post").status_code == 404
    _make_post(client, admin, title="Due Post", status="scheduled", publish_at=past)
    assert client.get("/post/due-post").status_code == 200
    # Scheduled without a date is a validation error.
    bad = client.post(
        "/api/admin/posts",
        headers=_auth(admin),
        json_data={"title": "No Date", "status": "scheduled"},
    )
    assert bad.status_code == 422 and "publish_at" in bad.json()["errors"]
    # Validation: empty title 422 with field errors.
    invalid = client.post("/api/admin/posts", headers=_auth(admin), json_data={"title": "  "})
    assert invalid.status_code == 422 and "title" in invalid.json()["errors"]
    # Delete removes publicly.
    client.delete(f"/api/admin/posts/{draft['id']}", headers=_auth(admin))
    assert client.get(f"/api/admin/posts/{draft['id']}", headers=_auth(admin)).status_code == 404


def test_author_owns_posts_editor_sees_all(client: TestClient) -> None:
    admin = _admin(client)
    author = _register(client, "Author")
    client.put(
        f"/api/admin/users/{author['user']['id']}/role",
        json_data={"role": "author"},
        headers=_auth(admin),
    )
    mine = _make_post(client, author, title="Author Post", status="draft")
    other = _make_post(client, admin, title="Admin Post", status="draft")
    listed = client.get("/api/admin/posts", headers=_auth(author)).json()["data"]["posts"]
    assert [p["id"] for p in listed] == [mine["id"]]
    assert client.get(f"/api/admin/posts/{other['id']}", headers=_auth(author)).status_code == 404
    assert (
        client.delete(f"/api/admin/posts/{other['id']}", headers=_auth(author)).status_code == 404
    )


def test_markdown_xss_safe(client: TestClient) -> None:
    admin = _admin(client)
    post = _make_post(
        client,
        admin,
        title="XSS Test",
        body=(
            "# Title\n\n<script>alert(1)</script>\n\n"
            "[click](javascript:alert(1)) and [ok](https://example.com)\n\n"
            "![x](data:text/html;base64,AAAA)\n\n**bold** `code <b>`"
        ),
    )
    page = client.get(f"/post/{post['slug']}")
    assert "<script>alert(1)</script>" not in page.text
    assert "&lt;script&gt;" in page.text
    assert "javascript:alert" not in page.text
    assert 'href="https://example.com"' in page.text
    assert "<strong>bold</strong>" in page.text
    preview = client.post(
        "/api/admin/preview",
        headers=_auth(admin),
        json_data={"body": "<img src=x onerror=alert(1)>"},
    )
    assert (
        "onerror" not in preview.json()["data"]["html"].replace("&lt;", "<")
        or "&lt;img" in preview.json()["data"]["html"]
    )


def test_categories_tags_pages_crud(client: TestClient) -> None:
    admin = _admin(client)
    cat = client.post(
        "/api/admin/categories",
        headers=_auth(admin),
        json_data={"name": "News", "description": "Latest"},
    )
    assert cat.status_code == 201, cat.text
    cat_id = cat.json()["data"]["category"]["id"]
    tag = client.post("/api/admin/tags", headers=_auth(admin), json_data={"name": "Python"})
    tag_id = tag.json()["data"]["tag"]["id"]
    post = _make_post(client, admin, title="Categorized", category_id=cat_id, tag_ids=[tag_id])
    assert post["category"]["slug"] == "news"
    assert post["tags"][0]["slug"] == "python"
    assert client.get("/blog?category=news").status_code == 200
    assert "Categorized" in client.get("/blog?category=news").text
    assert "Categorized" in client.get("/blog?tag=python").text
    assert "Categorized" not in client.get("/blog?tag=missing").text
    # Rename + delete taxonomy; post survives uncategorized.
    client.put(
        f"/api/admin/categories/{cat_id}", headers=_auth(admin), json_data={"name": "Headlines"}
    )
    assert client.get("/category/headlines").status_code == 200
    client.delete(f"/api/admin/categories/{cat_id}", headers=_auth(admin))
    client.delete(f"/api/admin/tags/{tag_id}", headers=_auth(admin))
    shown = client.get(f"/api/posts/{post['slug']}").json()["data"]["post"]
    assert shown["category"] is None and shown["tags"] == []
    # Pages CRUD + public visibility.
    page = client.post(
        "/api/admin/pages",
        headers=_auth(admin),
        json_data={"title": "About Us", "body": "We build.", "status": "published"},
    )
    assert page.status_code == 201
    assert "We build" in client.get("/page/about-us").text
    page_id = page.json()["data"]["page"]["id"]
    client.put(
        f"/api/admin/pages/{page_id}",
        headers=_auth(admin),
        json_data={"title": "About Us", "body": "Hidden now", "status": "draft"},
    )
    assert client.get("/page/about-us").status_code == 404
    client.delete(f"/api/admin/pages/{page_id}", headers=_auth(admin))


def test_comments_flow_and_moderation(client: TestClient) -> None:
    admin = _admin(client)
    post = _make_post(client, admin, title="Commentable")
    submitted = client.post(
        f"/api/posts/{post['slug']}/comments",
        json_data={
            "author_name": "Reader",
            "author_email": "r@example.com",
            "body": "Nice <b>post</b>",
        },
    )
    assert submitted.status_code == 201, submitted.text
    comment_id = submitted.json()["data"]["comment"]["id"]
    # Pending: not public yet.
    assert "Nice" not in client.get(f"/post/{post['slug']}").text
    approved = client.post(
        f"/api/admin/comments/{comment_id}/approve", json_data={}, headers=_auth(admin)
    )
    assert approved.json()["data"]["comment"]["status"] == "approved"
    page = client.get(f"/post/{post['slug']}").text
    assert "Nice &lt;b&gt;post&lt;/b&gt;" in page
    # Spam/reject hide it again; invalid comment is 422.
    client.post(f"/api/admin/comments/{comment_id}/spam", json_data={}, headers=_auth(admin))
    assert "Nice" not in client.get(f"/post/{post['slug']}").text
    bad = client.post(
        f"/api/posts/{post['slug']}/comments", json_data={"author_name": "", "body": ""}
    )
    assert bad.status_code == 422
    assert (
        client.post(
            "/api/posts/nope/comments", json_data={"author_name": "X", "body": "Y"}
        ).status_code
        == 404
    )
    client.delete(f"/api/admin/comments/{comment_id}", headers=_auth(admin))


def test_media_upload_validation_and_serve(client: TestClient, tmp_path: Path) -> None:
    admin = _admin(client)
    uploaded = client.post(
        "/api/admin/media",
        headers=_auth(admin),
        files={"file": ("hero.png", PNG, "image/png")},
        data={"alt_text": "Hero"},
    )
    assert uploaded.status_code == 201, uploaded.text
    media = uploaded.json()["data"]["media"]
    assert media["url"].startswith("/media/hero-")
    served = client.get(media["url"])
    assert served.status_code == 200
    assert served.headers.get("content-type") == "image/png"
    # Wrong extension, fake image content, traversal name.
    assert (
        client.post(
            "/api/admin/media",
            headers=_auth(admin),
            files={"file": ("evil.exe", b"MZ123", "application/octet-stream")},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/admin/media",
            headers=_auth(admin),
            files={"file": ("fake.png", b"not a png", "image/png")},
        ).status_code
        == 422
    )
    traversal = client.post(
        "/api/admin/media",
        headers=_auth(admin),
        files={"file": ("../../etc/hero.png", PNG, "image/png")},
    )
    assert traversal.status_code == 201
    assert ".." not in traversal.json()["data"]["media"]["filename"]
    assert client.get("/media/../app/controllers/main.py").status_code == 404
    assert client.get("/media/missing.png").status_code == 404
    # Use as featured image, then delete.
    post = _make_post(client, admin, title="With Image", featured_image=media["url"])
    assert media["url"] in client.get(f"/post/{post['slug']}").text
    assert client.delete(f"/api/admin/media/{media['id']}", headers=_auth(admin)).status_code == 200
    assert client.get(media["url"]).status_code == 404


def test_settings_menus_activity(client: TestClient) -> None:
    admin = _admin(client)
    _make_post(client, admin, title="Settings Post")
    updated = client.put(
        "/api/admin/settings",
        headers=_auth(admin),
        json_data={
            "site_title": "My Blog",
            "site_tagline": "Thoughts",
            "posts_per_page": 5,
            "comments_enabled": False,
            "registration_enabled": True,
        },
    )
    assert updated.status_code == 200, updated.text
    assert "My Blog" in client.get("/").text
    # Comments off: submission rejected, form hidden.
    assert (
        client.post(
            "/api/posts/settings-post/comments", json_data={"author_name": "X", "body": "Y"}
        ).status_code
        == 403
    )
    assert "Leave a comment" not in client.get("/post/settings-post").text
    # Registration off: new signups rejected (admin already exists).
    client.put(
        "/api/admin/settings", headers=_auth(admin), json_data={"registration_enabled": False}
    )
    blocked = client.post(
        "/api/auth/register",
        json_data={"name": "Late", "email": "late@example.com", "password": "secret-password"},
    )
    assert blocked.status_code == 403
    client.put(
        "/api/admin/settings",
        headers=_auth(admin),
        json_data={"registration_enabled": True, "comments_enabled": True},
    )
    # Menus appear in public header; bad URL rejected.
    menu = client.post(
        "/api/admin/menus",
        headers=_auth(admin),
        json_data={"label": "Docs", "url": "/page/about", "location": "header", "sort_order": 1},
    )
    assert menu.status_code == 201
    assert ">Docs<" in client.get("/").text
    assert (
        client.post(
            "/api/admin/menus",
            headers=_auth(admin),
            json_data={"label": "Bad", "url": "javascript:alert(1)"},
        ).status_code
        == 422
    )
    client.delete(f"/api/admin/menus/{menu.json()['data']['menu']['id']}", headers=_auth(admin))
    # Activity log recorded the work.
    activity = client.get("/api/admin/activity", headers=_auth(admin)).json()["data"]
    actions = {row["action"] for row in activity["activity"]}
    assert {"post.create", "settings.update", "menu.create"} <= actions
    dashboard = client.get("/api/admin/dashboard", headers=_auth(admin)).json()["data"]
    assert dashboard["stats"]["posts"] == 1
    assert len(dashboard["chart"]) == 14


def test_search_and_pagination(client: TestClient) -> None:
    admin = _admin(client)
    for i in range(5):
        _make_post(client, admin, title=f"Spanstack tip {i}", body="framework notes")
    _make_post(client, admin, title="Cooking", body="recipes")
    found = client.get("/api/posts?search=spanstack").json()["data"]
    assert found["pagination"]["total"] == 5
    page1 = client.get("/api/posts?per_page=2&page=1").json()["data"]
    page3 = client.get("/api/posts?per_page=2&page=3").json()["data"]
    assert len(page1["posts"]) == 2 and page1["pagination"]["pages"] == 3
    assert len(page3["posts"]) == 2
    assert "Spanstack tip" in client.get("/blog?search=spanstack").text
    # Injection attempt matches literally (nothing), does not error.
    evil = client.get("/api/posts?search=%27%20OR%201%3D1--")
    assert evil.status_code == 200
    assert evil.json()["data"]["pagination"]["total"] == 0


def test_persistence_across_restart(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'cms.sqlite3'}"
    first = TestClient(
        _create_app(
            url,
            secret="cms-test-secret",
            env="development",
            media_dir=tmp_path / "media",
            seed_demo_flag=True,
        )
    )
    login = first.post(
        "/api/auth/login",
        json_data={"email": "admin@spanstack.local", "password": "admin-password-123"},
    )
    assert login.status_code == 200
    _make_post(first, login.json()["data"], title="Persistent Post")
    second = TestClient(
        _create_app(
            url,
            secret="cms-test-secret",
            env="development",
            media_dir=tmp_path / "media",
            seed_demo_flag=False,
        )
    )
    assert "Persistent Post" in second.get("/").text
    assert second.get("/post/persistent-post").status_code == 200
