# Optional ready-made templates: registry, CLI, generation completeness.
# Templates are opt-in (`new --template <id>`); default `new` is MVC.
from __future__ import annotations

import os
import py_compile
import subprocess
import sys
from pathlib import Path

import pytest
from spanstack_cli.app_templates import create_from_template, get_template, list_templates
from spanstack_cli.main import main

EXPECTED_IDS = ["saas", "store", "booking", "lms", "helpdesk", "social"]
PLACEHOLDERS = ("__APP_NAME__", "__APP_TITLE__", "__TEMPLATE_ID__", "__TEMPLATE_TITLE__")


def test_registry_lists_six_optional_templates() -> None:
    specs = list_templates()
    assert [spec.id for spec in specs] == EXPECTED_IDS
    for spec in specs:
        assert spec.title and spec.description and spec.features
        assert spec.demo_accounts
        # Every template vendors the shared MVC core + its domain pkg.
        assert "spanstack_auth" in spec.all_vendor_modules
        assert "spanstack_core" in spec.all_vendor_modules
        assert "spanstack_mvc" in spec.all_vendor_modules


def test_unknown_template_error_lists_available() -> None:
    with pytest.raises(ValueError, match="unknown template 'nope'.*saas.*social"):
        get_template("nope")


def test_templates_command_lists_catalog(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["templates"]) == 0
    out = capsys.readouterr().out
    for template_id in EXPECTED_IDS:
        assert template_id in out
    assert "OPTIONAL" in out or "Optional" in out
    assert "spanstack new my-app --template" in out


def test_new_with_unknown_template_fails_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["new", "myapp", "--template", "nope", "--directory", str(tmp_path)]) == 1
    assert "unknown template" in capsys.readouterr().err
    assert not (tmp_path / "myapp").exists()


def test_default_new_mvc_no_template_files(tmp_path: Path) -> None:
    assert main(["new", "plainapp", "--directory", str(tmp_path)]) == 0
    root = tmp_path / "plainapp"
    assert (root / "app" / "main.py").exists()  # default MVC project
    assert (root / "app" / "views" / "welcome.spans").exists()
    assert not (root / "vendor").exists()
    assert not (root / "backend").exists()
    assert not (root / "frontend").exists()


@pytest.mark.parametrize("template_id", EXPECTED_IDS)
def test_generate_template_complete_standalone(tmp_path: Path, template_id: str) -> None:
    root, spec, _written = create_from_template(f"demo-{template_id}", template_id, tmp_path)
    for expected in (
        "run.py",
        "routes.py",
        "README.md",
        ".env.example",
        "spanstack.toml",
        "app/__init__.py",
        "app/models/__init__.py",
        "app/controllers/__init__.py",
        "app/controllers/main.py",
        "app/support/__init__.py",
        "app/support/common.py",
        "app/views/layouts/app.spans",
        "app/views/home.spans",
        "public/css/styles.css",
        "public/js/shared.js",
        "public/js/main.js",
        "tests/conftest.py",
        "tests/test_app.py",
        "sdk/client/src/index.js",
        "sdk/auth/src/index.js",
        "sdk/i18n/src/index.js",
        "vendor/spanstack_cli/devserver.py",
        "vendor/spanstack_mvc/__init__.py",
    ):
        assert (root / expected).is_file(), expected
    # MVC restructure: no legacy backend/frontend trees.
    assert not (root / "backend").exists()
    assert not (root / "frontend").exists()
    for module in spec.all_vendor_modules:
        assert (root / "vendor" / module / "__init__.py").is_file(), module
    # No leftover placeholders outside vendored/SDK code.
    for path in root.rglob("*"):
        if not path.is_file() or "vendor" in path.parts or "sdk" in path.parts:
            continue
        if path.suffix in {
            ".py",
            ".js",
            ".html",
            ".spans",
            ".md",
            ".toml",
            ".css",
        } or path.name in {
            ".env.example",
            ".gitignore",
        }:
            text = path.read_text(encoding="utf-8")
            for token in PLACEHOLDERS:
                assert token not in text, f"{token} left in {path}"
    assert f"demo-{template_id}" in (root / "README.md").read_text(encoding="utf-8") or (
        spec.title in (root / "README.md").read_text(encoding="utf-8")
    )
    # Controller/support/models/routes + tests compile; public JS
    # uses the Spanstack SDKs; .spans views carry the shell markup.
    for source in (
        "routes.py",
        "app/controllers/main.py",
        "app/support/common.py",
        "app/models/__init__.py",
        "tests/test_app.py",
    ):
        py_compile.compile(str(root / source), doraise=True)
    main_js = (root / "public" / "js" / "main.js").read_text(encoding="utf-8")
    assert "/shared.js" in main_js
    shared_js = (root / "public" / "js" / "shared.js").read_text(encoding="utf-8")
    assert "@spanstack/client" in shared_js or "/sdk/client/" in shared_js
    layout = (root / "app" / "views" / "layouts" / "app.spans").read_text(encoding="utf-8")
    home = (root / "app" / "views" / "home.spans").read_text(encoding="utf-8")
    assert layout.lstrip().startswith("@view")
    assert '@yield("content")' in layout
    assert "language-switcher" in layout
    assert f"demo-{template_id}" in layout or spec.title in layout
    assert home.lstrip().startswith("@view")
    assert '@extends("layouts/app")' in home
    assert '@section("content")' in home
    assert 'id="app"' in home
    # routes.py builds the app from the main controller.
    routes = (root / "routes.py").read_text(encoding="utf-8")
    assert "from app.controllers.main import create_app" in routes


def test_generate_refuses_nonempty_and_invalid(tmp_path: Path) -> None:
    create_from_template("taken", "saas", tmp_path)
    with pytest.raises(FileExistsError):
        create_from_template("taken", "saas", tmp_path)
    with pytest.raises(ValueError, match="invalid project name"):
        create_from_template("9bad name!", "saas", tmp_path)


@pytest.mark.parametrize("template_id", EXPECTED_IDS)
def test_generated_home_view_renders(tmp_path: Path, template_id: str) -> None:
    """The generated app serves home.spans + public assets (subprocess,
    so each template imports its own vendored framework + app package)."""
    root, _spec, _written = create_from_template(f"demo-{template_id}", template_id, tmp_path)
    script = (
        "import sys; sys.path.insert(0, 'vendor'); sys.path.insert(0, '.');"
        "from routes import app;"
        "from spanstack_http import TestClient;"
        "c = TestClient(app);"
        "home = c.get('/'); assert home.status_code == 200, home.text;"
        "assert 'language-switcher' in home.text and 'id=\"app\"' in home.text;"
        "assert '/main.js' in home.text and '/styles.css' in home.text;"
        "spa = c.get('/some/client/route'); assert spa.status_code == 200;"
        "assert 'language-switcher' in spa.text;"
        "css = c.get('/styles.css'); assert css.status_code == 200;"
        "assert 'text/css' in css.headers.get('content-type', '');"
        "assert c.get('/main.js').status_code == 200;"
        "assert c.get('/shared.js').status_code == 200;"
        "assert c.get('/api/health').status_code == 200;"
        "assert c.get('/api/nope').status_code == 404;"
        "print('render-ok')"
    )
    env = {**os.environ, "SPANSTACK_AUTH_SECRET": "template-test-secret"}
    env.pop("SPANSTACK_SEED_DEMO", None)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "render-ok" in result.stdout
