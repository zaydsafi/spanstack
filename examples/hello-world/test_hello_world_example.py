"""Hello-world MVC example: JSON endpoints unchanged, HTML pages new."""

import importlib.util
from pathlib import Path

from spanstack_http import TestClient

_spec = importlib.util.spec_from_file_location(
    "hello_world_example_app", Path(__file__).parent / "main.py"
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
app = _module.app


def test_original_json_endpoints_unchanged():
    client = TestClient(app)
    assert client.get("/").json() == {"message": "Welcome to Spanstack"}
    assert client.get("/users/42").json() == {"user_id": 42}
    assert client.get("/hello/world?lang=en").json() == {
        "hello": "world",
        "query": {"lang": "en"},
    }


def test_html_home_and_user_pages_render_spans_views():
    client = TestClient(app)
    home = client.get("/home")
    assert home.status_code == 200
    assert "Welcome to Spanstack" in home.text
    assert "Salahuddin" in home.text  # sample users from the User model
    assert 'href="/users/42/page"' in home.text

    page = client.get("/users/42/page")
    assert page.status_code == 200
    assert "Hello, Ada!" in page.text

    guest = client.get("/users/7/page")
    assert guest.status_code == 200
    assert "User 7" in guest.text
