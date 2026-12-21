# Web-mode Studio UI assets are served and wired to the backend APIs.
from spanstack_http import TestClient
from spanstack_studio import create_studio_app


def test_web_ui_shell_and_assets(tmp_path):
    (tmp_path / "main.spans").write_text("function main() { print(1) }\n", encoding="utf-8")
    app = create_studio_app(tmp_path, token="t", config_dir=tmp_path / "config")
    try:
        http = TestClient(app)
        index = http.get("/")
        assert index.status_code == 200
        for marker in (
            "Spanstack Studio",
            'id="tree"',
            'id="editor"',
            'id="terminal-out"',
            'id="palette"',
            "/static/app.js",
            "/static/styles.css",
            'id="data-area"',
            'data-view="data"',
        ):
            assert marker in index.text
        app_js = http.get("/static/app.js")
        assert app_js.status_code == 200
        for endpoint in (
            "/api/files/tree",
            "/api/editor/diagnostics",
            "/api/git/status",
            "/ws/terminal",
            "/ws/debug",
            "/ws/events",
        ):
            assert endpoint in app_js.text
        css = http.get("/static/styles.css")
        assert "#101426" in css.text and "#6366f1" in css.text
        data_js = http.get("/static/data.js")
        assert data_js.status_code == 200
        assert "/api/data/workbooks" in data_js.text
        assert "data.js" in app_js.text
        # Globalization: English default, language switcher, rtl handling.
        assert '<html lang="en" dir="ltr"' in index.text
        assert 'id="locale-switcher"' in index.text
        assert '<option value="en" selected>English</option>' in index.text
        for loc in ("es", "ar", "fa", "ps"):
            assert f'value="{loc}"' in index.text
        i18n_js = http.get("/static/i18n.js")
        assert i18n_js.status_code == 200
        assert 'DEFAULT_LOCALE = "en"' in i18n_js.text
        assert "documentElement" in i18n_js.text and '"rtl"' in i18n_js.text
        assert "applyLocale(DEFAULT_LOCALE)" in app_js.text
        assert "locale-switcher" in app_js.text
        lib = http.get("/static/lib.js")
        assert "highlight" in lib.text and "fuzzyFilter" in lib.text
        # Static traversal stays confined.
        assert http.get("/static/../app.py").status_code in (400, 404)
    finally:
        app.state["studio"].close()
