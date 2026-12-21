"""Core debug error page ships as a .spans view and stays escaped."""

from __future__ import annotations

from pathlib import Path

import spanstack_core
from spanstack_core import Application
from spanstack_http import TestClient


def test_debug_view_file_ships():
    view = Path(spanstack_core.__file__).parent / "views" / "errors" / "debug.spans"
    source = view.read_text(encoding="utf-8")
    assert source.splitlines()[0] == "@view"
    assert "{{ title }}" in source
    assert "@extends" not in source


def test_debug_page_branding_and_escaping():
    app = Application("debug-<app>", debug=True)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("<script>alert(1)</script>")

    response = TestClient(app).get("/boom")
    assert response.status_code == 500
    assert "Spanstack debug — debug-&lt;app&gt;" in response.text
    assert "RuntimeError: &lt;script&gt;alert(1)&lt;/script&gt;" in response.text
    assert "<script>alert(1)</script>" not in response.text
    assert "Traceback" in response.text
    assert "Never enable it in production." in response.text
    assert "@view" not in response.text
