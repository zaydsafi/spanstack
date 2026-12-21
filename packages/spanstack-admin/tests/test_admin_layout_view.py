"""Admin page shell is a .spans view; title escaped, body/nav/alert raw."""

from __future__ import annotations

from pathlib import Path

import spanstack_admin
from spanstack_admin import AdminSite, InMemoryRepository


def test_layout_view_file_ships():
    view = Path(spanstack_admin.__file__).parent / "views" / "layout.spans"
    source = view.read_text(encoding="utf-8")
    assert source.splitlines()[0] == "@view"
    assert "{{ title }}" in source
    assert "{!! body !!}" in source


def test_dashboard_shell_structure_and_escaping():
    site = AdminSite(title="Admin <b>Panel</b>")
    site.register("posts", InMemoryRepository([{"id": 1, "title": "Hello"}]))
    page = site.render_dashboard(message="Saved <i>ok</i>")
    assert page.startswith("<!DOCTYPE html>")
    assert "<title>Dashboard · Admin &lt;b&gt;Panel&lt;/b&gt;</title>" in page
    assert '<main class="ss-container ss-stack">' in page
    assert "Dashboard" in page and "posts" in page.lower()
    # Alert/body are pre-rendered trusted HTML: message text itself is
    # escaped by the Alert component, the markup around it stays raw.
    assert "Saved &lt;i&gt;ok&lt;/i&gt;" in page
    assert "@view" not in page
