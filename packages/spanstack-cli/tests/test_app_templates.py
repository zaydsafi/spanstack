# Optional ready-made templates: registry, CLI, generation completeness.
# Templates are opt-in (`new --template <id>`); default `new` is MVC.
from __future__ import annotations

import py_compile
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
        # Every template vendors the shared backend core + its domain pkg.
        assert "spanstack_auth" in spec.all_vendor_modules
        assert "spanstack_core" in spec.all_vendor_modules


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
    assert not (root / "backend" / "app.py").exists()
    assert not (root / "frontend" / "main.js").exists()


@pytest.mark.parametrize("template_id", EXPECTED_IDS)
def test_generate_template_complete_standalone(tmp_path: Path, template_id: str) -> None:
    root, spec, _written = create_from_template(f"demo-{template_id}", template_id, tmp_path)
    for expected in (
        "run.py",
        "README.md",
        ".env.example",
        "spanstack.toml",
        "backend/app.py",
        "backend/common.py",
        "frontend/index.html",
        "frontend/styles.css",
        "frontend/shared.js",
        "frontend/main.js",
        "tests/conftest.py",
        "tests/test_app.py",
        "sdk/client/src/index.js",
        "sdk/auth/src/index.js",
        "sdk/i18n/src/index.js",
        "vendor/spanstack_cli/devserver.py",
    ):
        assert (root / expected).is_file(), expected
    for module in spec.all_vendor_modules:
        assert (root / "vendor" / module / "__init__.py").is_file(), module
    # No leftover placeholders outside vendored/SDK code.
    for path in root.rglob("*"):
        if not path.is_file() or "vendor" in path.parts or "sdk" in path.parts:
            continue
        if path.suffix in {".py", ".js", ".html", ".md", ".toml", ".css"} or path.name in {
            ".env.example",
            ".gitignore",
        }:
            text = path.read_text(encoding="utf-8")
            for token in PLACEHOLDERS:
                assert token not in text, f"{token} left in {path}"
    assert f"demo-{template_id}" in (root / "README.md").read_text(encoding="utf-8") or (
        spec.title in (root / "README.md").read_text(encoding="utf-8")
    )
    # Backend + tests compile; frontend uses the Spanstack SDKs.
    py_compile.compile(str(root / "backend" / "app.py"), doraise=True)
    py_compile.compile(str(root / "backend" / "common.py"), doraise=True)
    py_compile.compile(str(root / "tests" / "test_app.py"), doraise=True)
    main_js = (root / "frontend" / "main.js").read_text(encoding="utf-8")
    assert "/shared.js" in main_js
    shared_js = (root / "frontend" / "shared.js").read_text(encoding="utf-8")
    assert "@spanstack/client" in shared_js or "/sdk/client/" in shared_js
    assert "language-switcher" in (root / "frontend" / "index.html").read_text(encoding="utf-8")


def test_generate_refuses_nonempty_and_invalid(tmp_path: Path) -> None:
    create_from_template("taken", "saas", tmp_path)
    with pytest.raises(FileExistsError):
        create_from_template("taken", "saas", tmp_path)
    with pytest.raises(ValueError, match="invalid project name"):
        create_from_template("9bad name!", "saas", tmp_path)
