# Generator for OPTIONAL ready-made templates.
#
# `create_from_template(name, template_id, parent)` writes a complete,
# standalone application:
#
#   <name>/app/models/         Profile/Notification record models
#   <name>/app/views/          .spans views (layouts/app + home)
#   <name>/app/controllers/    main.py: template routes/logic
#   <name>/app/support/        common.py shared shell (auth, store, views)
#   <name>/routes.py           builds the app from the main controller
#   <name>/public/             css/js assets (vanilla JS, no build step)
#   <name>/sdk/                copied @spanstack/client|auth|i18n sources
#   <name>/vendor/             vendored framework packages (auto-synced
#                              from the installed framework at generation
#                              time, so `python3 run.py` works anywhere
#                              with only Python 3.11+)
#   <name>/tests/              the template's own test suite
#   <name>/run.py, README.md, .env.example, spanstack.toml
#
# Template sources live in files/common/ + files/<id>/ next to this
# module.  Python sources carry a `.py.tmpl` suffix so the framework's
# own pytest/ruff/mypy never collect them; generation strips the suffix
# and substitutes __APP_NAME__ / __APP_TITLE__ / __TEMPLATE_ID__.
from __future__ import annotations

import importlib.util
import re
import shutil
from pathlib import Path

from spanstack_cli.app_templates.registry import JS_SDKS, TemplateSpec, get_template

_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]*$")
_FILES_DIR = Path(__file__).resolve().parent / "files"
_TEXT_SUFFIXES = {
    ".py",
    ".js",
    ".css",
    ".html",
    ".spans",
    ".md",
    ".toml",
    ".txt",
    ".example",
    ".gitignore",
}


def _title_for(name: str, spec: TemplateSpec) -> str:
    pretty = re.sub(r"[-_]+", " ", name).strip().title()
    return f"{pretty} ({spec.title})" if pretty else spec.title


def _substitute(text: str, name: str, spec: TemplateSpec) -> str:
    return (
        text.replace("__APP_NAME__", name)
        .replace("__APP_TITLE__", _title_for(name, spec))
        .replace("__TEMPLATE_ID__", spec.id)
        .replace("__TEMPLATE_TITLE__", spec.title)
    )


def _copy_tree(source: Path, target: Path, name: str, spec: TemplateSpec) -> list[str]:
    """Copy a template source tree, substituting placeholders."""
    written: list[str] = []
    for path in sorted(source.rglob("*")):
        if path.is_dir() or "__pycache__" in path.parts:
            continue
        relative = path.relative_to(source)
        if relative.name.endswith(".py.tmpl"):
            relative = relative.with_name(relative.name[: -len(".tmpl")])
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if (
            path.suffix in _TEXT_SUFFIXES
            or path.name.endswith(".py.tmpl")
            or path.name in {".gitignore", ".env.example"}
        ):
            destination.write_text(
                _substitute(path.read_text(encoding="utf-8"), name, spec), encoding="utf-8"
            )
        else:
            shutil.copy2(path, destination)
        written.append(str(relative))
    return written


def _module_dir(module: str) -> Path:
    spec = importlib.util.find_spec(module)
    if spec is None or not spec.submodule_search_locations:
        raise ValueError(
            f"cannot vendor {module}: package is not installed. "
            "Install the full Spanstack framework (all spanstack-* packages) "
            "to generate ready-made templates."
        )
    return Path(next(iter(spec.submodule_search_locations)))


def _vendor_framework(target: Path, spec: TemplateSpec) -> list[str]:
    """Vendor the framework packages the template needs.

    Copied fresh from the installed framework sources at generation
    time, so vendored code can never drift from the generating
    framework version.  Only the dev server is taken from
    spanstack_cli (not the whole CLI / template catalog).
    """
    vendor = target / "vendor"
    vendor.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for module in spec.all_vendor_modules:
        source = _module_dir(module)
        destination = vendor / module
        shutil.copytree(
            source,
            destination,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        written.append(f"vendor/{module}/")
    cli_dir = _module_dir("spanstack_cli")
    cli_target = vendor / "spanstack_cli"
    cli_target.mkdir(parents=True, exist_ok=True)
    (cli_target / "__init__.py").write_text(
        (cli_dir / "__init__.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    shutil.copy2(cli_dir / "devserver.py", cli_target / "devserver.py")
    written.append("vendor/spanstack_cli/ (dev server only)")
    return written


def _vendor_js_sdks(target: Path) -> list[str]:
    """Copy @spanstack/client|auth|i18n sources into sdk/."""
    frontend_dir = _module_dir("spanstack_frontend")
    # Repo layout: packages/spanstack-frontend/js; installed layout may
    # ship js/ inside the package.  Support both.
    candidates = [frontend_dir / "js", frontend_dir.parent.parent / "js"]
    js_root = next((c for c in candidates if (c / "client").is_dir()), None)
    if js_root is None:
        raise ValueError(
            "cannot find the @spanstack JS SDK sources (spanstack-frontend/js). "
            "Install the full Spanstack framework to generate ready-made templates."
        )
    written: list[str] = []
    for sdk in JS_SDKS:
        shutil.copytree(
            js_root / sdk,
            target / "sdk" / sdk,
            ignore=shutil.ignore_patterns("__pycache__", "node_modules"),
        )
        written.append(f"sdk/{sdk}/")
    return written


def create_from_template(
    name: str, template_id: str, parent: Path | None = None
) -> tuple[Path, TemplateSpec, list[str]]:
    """Generate a ready-made app. Returns (root, spec, written paths)."""
    if not _NAME_RE.match(name):
        raise ValueError(
            f"invalid project name {name!r}: use letters, digits, '-' or '_' "
            "and start with a letter"
        )
    spec = get_template(template_id)
    root = (parent or Path.cwd()) / name
    if root.exists() and any(root.iterdir()):
        raise FileExistsError(f"directory {root} already exists and is not empty")
    common = _FILES_DIR / "common"
    specific = _FILES_DIR / spec.id
    if not specific.is_dir():
        raise ValueError(f"template {spec.id!r} sources are missing from this installation")
    root.mkdir(parents=True, exist_ok=True)
    written = _copy_tree(common, root, name, spec)
    written += _copy_tree(specific, root, name, spec)
    written += _vendor_framework(root, spec)
    written += _vendor_js_sdks(root)
    (root / "data").mkdir(exist_ok=True)
    (root / "data" / ".gitkeep").write_text("", encoding="utf-8")
    return root, spec, written
