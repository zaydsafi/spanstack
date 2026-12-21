"""Blog example MVC: .spans views, web + API controllers, CSRF, escaping."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest
from spanstack_cli.loader import load_app
from spanstack_http import TestClient

BLOG_DIR = Path(__file__).resolve().parents[1]
VIEWS_DIR = BLOG_DIR / "app" / "views"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # Fresh seeded database per test (main reads DATABASE_URL at load).
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'blog.sqlite3'}")
    return TestClient(load_app("examples/blog/main.py:app"))


def _unique_title(prefix: str) -> str:
    return f"{prefix} {uuid.uuid4().hex[:8]}"


def _create_via_api(client, title=None, body="A sufficiently long body."):
    response = client.post(
        "/api/posts",
        json_data={"title": title or _unique_title("Post"), "body": body, "author": "S"},
    )
    assert response.status_code == 201
    return response.json()["data"]


def test_view_files_are_spans_not_html():
    expected = [
        "layouts/app.spans",
        "posts/index.spans",
        "posts/show.spans",
        "partials/post_card.spans",
        "components/alert.spans",
    ]
    for relative in expected:
        source = (VIEWS_DIR / relative).read_text(encoding="utf-8")
        assert source.splitlines()[0] == "@view", relative
    assert not list(BLOG_DIR.rglob("*.html"))
    assert not (BLOG_DIR / "templates").exists()


def test_home_html_lists_posts_and_csrf_form(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "Welcome to Spanstack" in response.text
    assert "Spanstack Blog" in response.text
    assert re.search(r'name="_csrf" value="[^"]+"', response.text)
    assert "@view" not in response.text and "@extends" not in response.text


def test_posts_index_alias(client):
    response = client.get("/posts")
    assert response.status_code == 200
    assert "Welcome to Spanstack" in response.text
    create = client.get("/posts/create")
    assert create.status_code == 200
    assert 'class="alert alert-success"' in create.text
    assert "Write a new post below." in create.text


def test_post_page_shows_post_and_comments(client):
    post = _create_via_api(client)
    try:
        comment = client.post(
            f"/api/posts/{post['id']}/comments",
            json_data={"body": "Nice MVC post!", "author": "Reader"},
        )
        assert comment.status_code == 200
        page = client.get(f"/posts/{post['id']}")
        assert page.status_code == 200
        assert post["title"] in page.text
        assert "Nice MVC post!" in page.text
        assert "Reader" in page.text
    finally:
        client.delete(f"/api/posts/{post['id']}")


def test_create_form_redirects_303_to_post_page(client):
    home = client.get("/")
    match = re.search(r'name="_csrf" value="([^"]+)"', home.text)
    assert match, "CSRF token not rendered in form"
    title = _unique_title("Form post")
    accepted = client.post(
        "/posts",
        data={
            "_csrf": match.group(1),
            "title": title,
            "body": "A sufficiently long body.",
            "author": "Salahuddin",
        },
    )
    assert accepted.status_code == 303
    location = accepted.headers.get("location", "")
    assert location.startswith("/posts/")
    try:
        page = client.get(location)
        assert title in page.text
    finally:
        client.delete(f"/api{location}")


def test_create_form_without_csrf_is_403(client):
    rejected = client.post(
        "/posts", data={"title": "No token post", "body": "A sufficiently long body."}
    )
    assert rejected.status_code == 403


def test_api_crud_envelope_and_validation(client):
    listing = client.get("/api/posts")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["success"] is True
    assert payload["meta"]["total"] >= 2

    post = _create_via_api(client)
    assert client.get(f"/api/posts/{post['id']}").json()["data"]["title"] == post["title"]

    invalid = client.post("/api/posts", json_data={"title": "Hi", "body": "short"})
    assert invalid.status_code == 422
    assert "title" in invalid.json()["errors"]

    updated = client.put(
        f"/api/posts/{post['id']}",
        json_data={"title": "Updated title", "body": "A sufficiently long body."},
    )
    assert updated.json()["data"]["title"] == "Updated title"

    assert client.delete(f"/api/posts/{post['id']}").json()["data"]["deleted"] is True
    assert client.get(f"/api/posts/{post['id']}").status_code == 404


def test_api_and_web_404(client):
    assert client.get("/api/posts/999999999").status_code == 404
    assert client.get("/posts/999999999").status_code == 404
    assert client.get("/api/posts/999999999/comments").status_code == 404


def test_comments_api(client):
    post = _create_via_api(client)
    try:
        created = client.post(
            f"/api/posts/{post['id']}/comments",
            json_data={"body": "First!", "author": "Reader"},
        )
        assert created.status_code == 200
        assert created.json()["data"]["author"] == "Reader"
        listing = client.get(f"/api/posts/{post['id']}/comments")
        assert [c["body"] for c in listing.json()["data"]] == ["First!"]
        invalid = client.post(f"/api/posts/{post['id']}/comments", json_data={"body": "x"})
        assert invalid.status_code == 422
    finally:
        client.delete(f"/api/posts/{post['id']}")


def test_xss_title_is_escaped_in_html(client):
    post = _create_via_api(client, title="<script>alert(1)</script>")
    try:
        page = client.get(f"/posts/{post['id']}")
        assert "<script>alert(1)</script>" not in page.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page.text
        home = client.get("/")
        assert "<script>alert(1)</script>" not in home.text
    finally:
        client.delete(f"/api/posts/{post['id']}")


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
