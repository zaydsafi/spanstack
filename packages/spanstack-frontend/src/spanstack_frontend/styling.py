# Styling manager: Tailwind CSS (v4) + Bootstrap first-class.
#
# add/remove are idempotent and operate on package.json + config/CSS
# files in place. Tailwind uses the v4 CSS-first setup
# (@import "tailwindcss" + @theme brand colors, compiled through
# @tailwindcss/postcss; no tailwind.config.js, content is
# auto-detected) with pinned versions; Bootstrap adds the dependency
# and an import in the entry file.
# Other styling systems are registered as PLANNED and refuse clearly.
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from spanstack_frontend.adapters import all_dependencies, detect_frontend, read_package_json

# Pinned to current stable (verified on npm 2026-12-21).
TAILWIND_VERSION = "4.3.5"
TAILWIND_POSTCSS_VERSION = "4.3.5"
POSTCSS_VERSION = "8.5.35"
BOOTSTRAP_VERSION = "5.3.9"

# Legacy v3 artifacts, cleaned up by remove_styling.
TAILWIND_DIRECTIVES = "@tailwind base;\n@tailwind components;\n@tailwind utilities;\n"
TAILWIND_IMPORT = '@import "tailwindcss";\n'
TAILWIND_THEME = (
    "@theme {\n"
    "  --color-spanstack-indigo: #6366F1;\n"
    "  --color-spanstack-violet: #8B5CF6;\n"
    "  --color-spanstack-cyan: #06B6D4;\n"
    "  --color-spanstack-ink: #101426;\n"
    "}\n"
)
TAILWIND_CSS = TAILWIND_IMPORT + TAILWIND_THEME
BOOTSTRAP_IMPORT_CSS = '@import "bootstrap/dist/css/bootstrap.min.css";\n'
BOOTSTRAP_IMPORT_JS = "import 'bootstrap/dist/css/bootstrap.min.css';\n"


@dataclass(frozen=True)
class StylingOption:
    name: str
    display: str
    status: str  # supported | planned
    notes: str = ""


STYLING_OPTIONS: tuple[StylingOption, ...] = (
    StylingOption(
        "tailwind", "Tailwind CSS v4", "supported", "CSS-first @import + @tailwindcss/postcss"
    ),
    StylingOption("bootstrap", "Bootstrap 5", "supported", "CSS import in the entry file"),
    StylingOption("none", "No styling framework", "supported"),
    StylingOption("sass", "Sass/SCSS", "planned"),
    StylingOption("styled-components", "styled-components", "planned"),
    StylingOption("emotion", "Emotion", "planned"),
    StylingOption("mui", "Material UI", "planned"),
    StylingOption("chakra", "Chakra UI", "planned"),
    StylingOption("antd", "Ant Design", "planned"),
    StylingOption("bulma", "Bulma", "planned"),
    StylingOption("unocss", "UnoCSS", "planned"),
)


class StylingError(RuntimeError):
    pass


def get_styling_option(name: str) -> StylingOption | None:
    lowered = name.lower()
    for option in STYLING_OPTIONS:
        if option.name == lowered:
            return option
    return None


def list_styling() -> list[dict[str, str]]:
    return [
        {"name": o.name, "display": o.display, "status": o.status, "notes": o.notes}
        for o in STYLING_OPTIONS
    ]


def _require_supported(name: str) -> StylingOption:
    option = get_styling_option(name)
    if option is None:
        known = ", ".join(o.name for o in STYLING_OPTIONS)
        raise StylingError(f"Unknown styling {name!r}. Known: {known}")
    if option.status != "supported":
        raise StylingError(
            f"Styling {option.display!r} is planned but not supported yet; "
            "supported today: tailwind, bootstrap, none"
        )
    return option


def _load_package_json(root: Path) -> dict[str, Any]:
    data = read_package_json(root)
    if data is None:
        raise StylingError(f"No readable package.json in {root}")
    return data


def _write_package_json(root: Path, data: dict[str, Any]) -> None:
    (root / "package.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def find_entry_css(root: Path) -> Path | None:
    candidates = [
        "src/index.css",
        "src/main.css",
        "src/style.css",
        "src/styles.css",
        "src/app.css",
        "app/globals.css",
        "src/app/globals.css",
        "app/assets/css/main.css",
        "assets/css/main.css",
        "style.css",
        "styles.css",
    ]
    for candidate in candidates:
        path = root / candidate
        if path.is_file():
            return path
    css_files = sorted(root.glob("src/**/*.css"))
    return css_files[0] if css_files else None


def find_entry_js(root: Path) -> Path | None:
    candidates = [
        "src/main.tsx",
        "src/main.ts",
        "src/main.jsx",
        "src/main.js",
        "src/index.tsx",
        "src/index.jsx",
        "src/index.js",
        "app/layout.tsx",
        "app/layout.jsx",
        "main.js",
        "src/main.vue",
    ]
    for candidate in candidates:
        path = root / candidate
        if path.is_file():
            return path
    return None


def _ensure_css(root: Path) -> Path:
    existing = find_entry_css(root)
    if existing is not None:
        return existing
    target = root / "src" / "index.css"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("", encoding="utf-8")
    return target


@dataclass
class StylingResult:
    action: str
    styling: str
    directory: Path
    changed: list[str]
    warnings: list[str]
    dry_run: bool = False


def _prepend_tailwind(css_text: str) -> str:
    """@import must precede other rules; @theme goes after leading imports."""
    lines = css_text.splitlines(keepends=True)
    index = 0
    while index < len(lines) and (
        lines[index].strip().startswith("@import") or not lines[index].strip()
    ):
        index += 1
    return TAILWIND_IMPORT + "".join(lines[:index]) + TAILWIND_THEME + "".join(lines[index:])


def _css_has_tailwind(root: Path) -> bool:
    css_path = find_entry_css(root)
    if css_path is None:
        return False
    text = css_path.read_text(encoding="utf-8", errors="ignore")
    return '@import "tailwindcss"' in text or "@tailwind base" in text


def check_styling(directory: str | Path) -> dict[str, Any]:
    root = Path(directory)
    detection = detect_frontend(root)
    package_json = read_package_json(root) or {}
    deps = all_dependencies(package_json)
    return {
        "directory": str(root),
        "framework": detection.framework,
        "styling": detection.styling,
        "tailwind": {
            "installed": "tailwindcss" in deps,
            "version": deps.get("tailwindcss"),
            # v4 is CSS-first: the @import in the entry CSS is the config
            # (a legacy tailwind.config.* also counts).
            "config": any(
                (root / name).exists()
                for name in ("tailwind.config.js", "tailwind.config.ts", "tailwind.config.cjs")
            )
            or _css_has_tailwind(root),
            "postcss_config": any(
                (root / name).exists()
                for name in ("postcss.config.js", "postcss.config.cjs", "postcss.config.mjs")
            ),
        },
        "bootstrap": {
            "installed": "bootstrap" in deps,
            "version": deps.get("bootstrap"),
        },
        "conflict": "tailwind" in detection.styling and "bootstrap" in detection.styling,
    }


_POSTCSS_CONFIG = "export default {\n  plugins: {\n    '@tailwindcss/postcss': {},\n  },\n};\n"


def add_styling(directory: str | Path, name: str, *, dry_run: bool = False) -> StylingResult:
    option = _require_supported(name)
    root = Path(directory)
    changed: list[str] = []
    warnings: list[str] = []
    if option.name == "none":
        return StylingResult("add", "none", root, changed, warnings, dry_run)
    package_json = _load_package_json(root)
    deps = all_dependencies(package_json)
    other = "bootstrap" if option.name == "tailwind" else "tailwind"
    other_package = "bootstrap" if other == "bootstrap" else "tailwindcss"
    if other_package in deps:
        warnings.append(
            f"warning: {other} is already installed; using tailwind + bootstrap "
            "together usually causes conflicting preflight/reset styles"
        )
    if option.name == "tailwind":
        dev = package_json.setdefault("devDependencies", {})
        for package, version in (
            ("tailwindcss", TAILWIND_VERSION),
            ("@tailwindcss/postcss", TAILWIND_POSTCSS_VERSION),
            ("postcss", POSTCSS_VERSION),
        ):
            if dev.get(package) != version:
                dev[package] = version
                changed.append(f"package.json: devDependencies.{package}={version}")
        postcss_path = root / "postcss.config.js"
        if not postcss_path.exists():
            changed.append("postcss.config.js (created)")
            if not dry_run:
                postcss_path.write_text(_POSTCSS_CONFIG, encoding="utf-8")
        elif "@tailwindcss/postcss" not in postcss_path.read_text(
            encoding="utf-8", errors="ignore"
        ):
            warnings.append(
                "warning: existing postcss.config.js does not reference "
                "@tailwindcss/postcss; add it to plugins for Tailwind v4"
            )
        css_path = find_entry_css(root)
        css_text = css_path.read_text(encoding="utf-8") if css_path else ""
        if '@import "tailwindcss"' not in css_text and "@tailwind base" not in css_text:
            target = css_path or (root / "src" / "index.css")
            changed.append(f"{target.relative_to(root)}: tailwindcss @import + @theme")
            if not dry_run:
                target = _ensure_css(root)
                # @import must precede other rules in the stylesheet.
                target.write_text(_prepend_tailwind(css_text), encoding="utf-8")
    else:  # bootstrap
        dependencies = package_json.setdefault("dependencies", {})
        if dependencies.get("bootstrap") != BOOTSTRAP_VERSION:
            dependencies["bootstrap"] = BOOTSTRAP_VERSION
            changed.append(f"package.json: dependencies.bootstrap={BOOTSTRAP_VERSION}")
        css_path = find_entry_css(root)
        entry_js = find_entry_js(root)
        css_text = css_path.read_text(encoding="utf-8") if css_path else ""
        js_text = (
            entry_js.read_text(encoding="utf-8") if entry_js and entry_js.suffix != ".vue" else ""
        )
        if "bootstrap/dist/css" not in css_text and "bootstrap/dist/css" not in js_text:
            if css_path is not None:
                changed.append(f"{css_path.relative_to(root)}: bootstrap @import")
                if not dry_run:
                    css_path.write_text(BOOTSTRAP_IMPORT_CSS + css_text, encoding="utf-8")
            elif entry_js is not None and entry_js.suffix != ".vue":
                changed.append(f"{entry_js.relative_to(root)}: bootstrap import")
                if not dry_run:
                    entry_js.write_text(BOOTSTRAP_IMPORT_JS + js_text, encoding="utf-8")
            else:
                target = root / "src" / "index.css"
                changed.append(
                    "src/index.css: bootstrap @import (created; import it from your entry)"
                )
                if not dry_run:
                    target = _ensure_css(root)
                    target.write_text(BOOTSTRAP_IMPORT_CSS, encoding="utf-8")
    if changed and not dry_run:
        _write_package_json(root, package_json)
    return StylingResult("add", option.name, root, changed, warnings, dry_run)


def remove_styling(directory: str | Path, name: str, *, dry_run: bool = False) -> StylingResult:
    option = _require_supported(name)
    root = Path(directory)
    changed: list[str] = []
    warnings: list[str] = []
    if option.name == "none":
        return StylingResult("remove", "none", root, changed, warnings, dry_run)
    package_json = _load_package_json(root)
    if option.name == "tailwind":
        for section in ("devDependencies", "dependencies"):
            values = package_json.get(section)
            if isinstance(values, dict):
                for package in ("tailwindcss", "@tailwindcss/postcss", "postcss", "autoprefixer"):
                    if package in values:
                        del values[package]
                        changed.append(f"package.json: removed {section}.{package}")
        for filename in ("tailwind.config.js", "postcss.config.js"):
            path = root / filename
            if path.exists() and (
                filename == "tailwind.config.js"
                or "tailwind" in path.read_text(encoding="utf-8", errors="ignore")
            ):
                changed.append(f"{filename} (deleted)")
                if not dry_run:
                    path.unlink()
        css_path = find_entry_css(root)
        if css_path is not None:
            text = css_path.read_text(encoding="utf-8")
            cleaned = text.replace(TAILWIND_CSS, "").replace(TAILWIND_DIRECTIVES, "")
            cleaned = cleaned.replace(TAILWIND_IMPORT, "").replace(TAILWIND_THEME, "")
            for directive in (
                "@tailwind base;\n",
                "@tailwind components;\n",
                "@tailwind utilities;\n",
            ):
                cleaned = cleaned.replace(directive, "")
            if cleaned != text:
                changed.append(f"{css_path.relative_to(root)}: tailwindcss @import removed")
                if not dry_run:
                    css_path.write_text(cleaned, encoding="utf-8")
    else:
        for section in ("dependencies", "devDependencies"):
            values = package_json.get(section)
            if isinstance(values, dict) and "bootstrap" in values:
                del values["bootstrap"]
                changed.append(f"package.json: removed {section}.bootstrap")
        for entry_path in (find_entry_css(root), find_entry_js(root)):
            if entry_path is None or not entry_path.is_file():
                continue
            text = entry_path.read_text(encoding="utf-8")
            cleaned = text.replace(BOOTSTRAP_IMPORT_CSS, "").replace(BOOTSTRAP_IMPORT_JS, "")
            if cleaned != text:
                changed.append(f"{entry_path.relative_to(root)}: bootstrap import removed")
                if not dry_run:
                    entry_path.write_text(cleaned, encoding="utf-8")
    if changed and not dry_run:
        _write_package_json(root, package_json)
    return StylingResult("remove", option.name, root, changed, warnings, dry_run)
