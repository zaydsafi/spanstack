"""Blog example: HTML templates + JSON API + validation + CSRF."""

import re

import pytest
from spanstack_cli.loader import load_app
from spanstack_http import TestClient


@pytest.fixture()
def client():
    app = load_app("examples/blog/main.py:app")
    return TestClient(app)


def test_blog_home_lists_posts(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Welcome to Spanstack" in response.text
    assert response.headers.get("x-content-type-options") == "nosniff"


def test_blog_api_crud_and_validation(client):
    listing = client.get("/api/posts")
    assert listing.status_code == 200
    assert listing.json()["meta"]["total"] >= 2

    created = client.post(
        "/api/posts",
        json_data={"title": "New post", "body": "A sufficiently long body.", "author": "S"},
    )
    assert created.status_code == 201
    post_id = created.json()["data"]["id"]

    assert client.get(f"/api/posts/{post_id}").json()["data"]["title"] == "New post"

    invalid = client.post("/api/posts", json_data={"title": "Hi", "body": "short"})
    assert invalid.status_code == 422
    assert "title" in invalid.json()["errors"]

    updated = client.put(
        f"/api/posts/{post_id}",
        json_data={"title": "Updated title", "body": "A sufficiently long body."},
    )
    assert updated.json()["data"]["title"] == "Updated title"

    assert client.delete(f"/api/posts/{post_id}").json()["data"]["deleted"] is True
    assert client.get(f"/api/posts/{post_id}").status_code == 404


def test_blog_form_requires_csrf(client):
    # No token -> 403
    rejected = client.post(
        "/posts",
        data={"title": "Form post", "body": "A sufficiently long body."},
    )
    assert rejected.status_code == 403

    # Fetch the form, extract the token, submit with it (cookies persist).
    home = client.get("/")
    match = re.search(r'name="_csrf" value="([^"]+)"', home.text)
    assert match, "CSRF token not rendered in form"
    accepted = client.post(
        "/posts",
        data={
            "_csrf": match.group(1),
            "title": "Form post",
            "body": "A sufficiently long body.",
            "author": "Salahuddin",
        },
    )
    assert accepted.status_code == 303
    location = accepted.headers.get("location", "")
    assert location.startswith("/posts/")
    page = client.get(location)
    assert "Form post" in page.text


def test_blog_cors_preflight(client):
    response = client.options(
        "/api/posts",
        headers={
            "origin": "https://example.com",
            "access-control-request-method": "POST",
        },
    )
    assert response.status_code in (200, 204)
    assert response.headers.get("access-control-allow-origin") is not None


def test_blog_comments_and_author_relationship(client):
    created = client.post(
        "/api/posts",
        json_data={"title": "Commented post", "body": "A sufficiently long body.", "author": "S"},
    )
    post_id = created.json()["data"]["id"]
    assert created.json()["data"]["author"] == "S"

    comment = client.post(
        f"/api/posts/{post_id}/comments",
        json_data={"body": "Nice post!", "author": "Reader"},
    )
    assert comment.status_code == 200
    assert comment.json()["data"]["author"] == "Reader"

    listing = client.get(f"/api/posts/{post_id}/comments")
    assert [c["body"] for c in listing.json()["data"]] == ["Nice post!"]

    show = client.get(f"/api/posts/{post_id}")
    assert show.json()["data"]["comments"][0]["body"] == "Nice post!"

    page = client.get(f"/posts/{post_id}")
    assert "Nice post!" in page.text

    assert client.delete(f"/api/posts/{post_id}").json()["data"]["deleted"] is True
