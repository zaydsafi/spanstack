# spanstack.toml [frontend] configuration parsing/writing.
#
#   [frontend]
#   framework = "react"
#   directory = "frontend"
#   styling = "tailwind"
#   package_manager = "npm"
#   port = 5173
#   locale = "en"          # default locale (global default: English)
#   locales = ["en", "es", "ar", "fa", "ps"]
#   # dev_command = "npm run dev"   (optional override)
#   # output_dir = "dist"
#
# Named frontends ([frontend.admin]) are also read; the first/single
# one is the default for `spanstack dev`.
from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spanstack_frontend.locale import DEFAULT_LOCALE, SUPPORTED_LOCALES, normalize_locale


@dataclass
class FrontendConfig:
    framework: str = "vanilla"
    directory: str = "frontend"
    styling: str = "none"
    package_manager: str = "npm"
    port: int | None = None
    dev_command: str | None = None
    build_command: str | None = None
    output_dir: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    name: str = "default"
    locale: str = DEFAULT_LOCALE  # "en" unless the app opts into another
    locales: tuple[str, ...] = SUPPORTED_LOCALES

    @classmethod
    def from_dict(cls, data: dict[str, Any], name: str = "default") -> FrontendConfig:
        raw_env = data.get("env")
        env: dict[str, Any] = raw_env if isinstance(raw_env, dict) else {}
        return cls(
            framework=str(data.get("framework", "vanilla")),
            directory=str(data.get("directory", "frontend")),
            styling=str(data.get("styling", "none")),
            package_manager=str(data.get("package_manager", "npm")),
            port=int(data["port"]) if data.get("port") is not None else None,
            dev_command=str(data["dev_command"]) if data.get("dev_command") else None,
            build_command=str(data["build_command"]) if data.get("build_command") else None,
            output_dir=str(data["output_dir"]) if data.get("output_dir") else None,
            env={str(k): str(v) for k, v in env.items()},
            name=name,
            locale=normalize_locale(str(data["locale"])) if data.get("locale") else DEFAULT_LOCALE,
            locales=tuple(
                normalize_locale(str(loc)) for loc in (data.get("locales") or SUPPORTED_LOCALES)
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "framework": self.framework,
            "directory": self.directory,
            "styling": self.styling,
            "package_manager": self.package_manager,
            "locale": self.locale,
            "locales": list(self.locales),
        }
        if self.port is not None:
            data["port"] = self.port
        if self.dev_command:
            data["dev_command"] = self.dev_command
        if self.build_command:
            data["build_command"] = self.build_command
        if self.output_dir:
            data["output_dir"] = self.output_dir
        if self.env:
            data["env"] = dict(self.env)
        return data


def find_project_root(start: str | Path | None = None) -> Path:
    """Nearest ancestor containing spanstack.toml (or ``start`` itself)."""
    current = Path(start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "spanstack.toml").is_file():
            return candidate
    return current


def load_spanstack_toml(root: str | Path) -> dict[str, Any]:
    path = Path(root)
    if path.is_dir():
        path = path / "spanstack.toml"
    if not path.is_file():
        return {}
    with path.open("rb") as handle:
        return tomllib.load(handle)


def load_frontend_configs(root: str | Path) -> dict[str, FrontendConfig]:
    data = load_spanstack_toml(root)
    frontend = data.get("frontend")
    if not isinstance(frontend, dict) or not frontend:
        return {}
    if any(isinstance(value, dict) for value in frontend.values()):
        configs: dict[str, FrontendConfig] = {}
        scalar = {k: v for k, v in frontend.items() if not isinstance(v, dict)}
        if scalar:
            configs["default"] = FrontendConfig.from_dict(scalar)
        for name, value in frontend.items():
            if isinstance(value, dict) and name != "env":
                configs[name] = FrontendConfig.from_dict(value, name=name)
        return configs
    return {"default": FrontendConfig.from_dict(frontend)}


def load_frontend_config(root: str | Path) -> FrontendConfig | None:
    configs = load_frontend_configs(root)
    if not configs:
        return None
    return configs.get("default") or next(iter(configs.values()))


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    return json.dumps(str(value))


def dump_toml(data: dict[str, Any]) -> str:
    """Serialize a small TOML document (tables + scalar/list values)."""
    lines: list[str] = []

    def write_table(table: dict[str, Any], prefix: str) -> None:
        scalars = {k: v for k, v in table.items() if not isinstance(v, dict)}
        tables = {k: v for k, v in table.items() if isinstance(v, dict)}
        if prefix:
            if lines and lines[-1] != "":
                lines.append("")
            lines.append(f"[{prefix}]")
        for key, value in scalars.items():
            lines.append(f"{key} = {_toml_value(value)}")
        for key, value in tables.items():
            write_table(value, f"{prefix}.{key}" if prefix else key)

    write_table(data, "")
    return "\n".join(lines).strip() + "\n"


def write_frontend_config(
    root: str | Path, config: FrontendConfig, *, name: str | None = None
) -> Path:
    """Write/update the [frontend] section, preserving other sections.

    Note: comments in an existing spanstack.toml are not preserved
    (tomllib does not retain them).
    """
    root_path = Path(root)
    path = root_path / "spanstack.toml" if root_path.is_dir() or not root_path.suffix else root_path
    data = load_spanstack_toml(path.parent) if path.exists() else {}
    section_name = name or config.name
    if section_name in ("default", ""):
        existing = data.get("frontend")
        named = (
            {k: v for k, v in existing.items() if isinstance(v, dict) and k != "env"}
            if isinstance(existing, dict)
            else {}
        )
        data["frontend"] = {**config.to_dict(), **named}
    else:
        frontend = data.get("frontend")
        if not isinstance(frontend, dict):
            frontend = {}
        frontend[section_name] = config.to_dict()
        data["frontend"] = frontend
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_toml(data), encoding="utf-8")
    return path
