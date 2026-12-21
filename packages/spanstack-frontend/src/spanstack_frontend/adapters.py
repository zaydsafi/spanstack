# Frontend adapter registry (Milestone 5).
#
# Status honesty: "template" = the generator ships a hand-written
# starter and detect/dev/build commands are real, but the template
# was not npm-installed in CI (no network); "planned" = recognised
# by detection/matrix only, with no fake commands.
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STATUS_TEMPLATE = "template"
STATUS_TESTED = "tested"
STATUS_PLANNED = "planned"


@dataclass(frozen=True)
class FrontendAdapter:
    name: str  # canonical id, e.g. "react"
    framework: str  # display name, e.g. "React (Vite)"
    status: str  # tested | template | planned
    detect_packages: tuple[str, ...] = ()
    dev_command: tuple[str, ...] | None = None  # may contain {port}/{host}
    build_command: tuple[str, ...] | None = None
    output_dir: str = "dist"
    default_port: int = 5173
    api_url_env: str | None = None  # env var the frontend reads for the API base
    notes: str = ""

    def detect(self, directory: str | Path) -> bool:
        packages = read_package_json(directory)
        if packages is None:
            return self.name == "vanilla" and (Path(directory) / "index.html").exists()
        deps = all_dependencies(packages)
        return any(package in deps for package in self.detect_packages)

    def dev_argv(self, port: int | None = None, host: str = "127.0.0.1") -> list[str] | None:
        if not self.dev_command:
            return None
        return [part.format(port=port or self.default_port, host=host) for part in self.dev_command]

    def build_argv(self) -> list[str] | None:
        return list(self.build_command) if self.build_command else None

    def env_vars(self, api_url: str) -> dict[str, str]:
        return {self.api_url_env: api_url} if self.api_url_env else {}


def read_package_json(directory: str | Path) -> dict[str, Any] | None:
    path = Path(directory) / "package.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    return data if isinstance(data, dict) else None


def all_dependencies(package_json: dict[str, Any]) -> dict[str, str]:
    deps: dict[str, str] = {}
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        values = package_json.get(section)
        if isinstance(values, dict):
            deps.update({str(k): str(v) for k, v in values.items()})
    return deps


# Detection order matters: meta-frameworks before their base library
# (next before react, nuxt before vue, sveltekit before svelte).
ADAPTERS: tuple[FrontendAdapter, ...] = (
    FrontendAdapter(
        name="next",
        framework="Next.js",
        status=STATUS_TEMPLATE,
        detect_packages=("next",),
        dev_command=("npm", "run", "dev", "--", "-p", "{port}", "-H", "{host}"),
        build_command=("npm", "run", "build"),
        output_dir=".next",
        default_port=3000,
        api_url_env="NEXT_PUBLIC_API_URL",
    ),
    FrontendAdapter(
        name="nuxt",
        framework="Nuxt",
        status=STATUS_TEMPLATE,
        detect_packages=("nuxt",),
        dev_command=("npm", "run", "dev", "--", "--port", "{port}", "--host", "{host}"),
        build_command=("npm", "run", "build"),
        output_dir=".output/public",
        default_port=3000,
        api_url_env="NUXT_PUBLIC_API_URL",
    ),
    FrontendAdapter(
        name="angular",
        framework="Angular",
        status=STATUS_PLANNED,
        detect_packages=("@angular/core",),
        default_port=4200,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="sveltekit",
        framework="SvelteKit",
        status=STATUS_PLANNED,
        detect_packages=("@sveltejs/kit",),
        default_port=5173,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="remix",
        framework="Remix",
        status=STATUS_PLANNED,
        detect_packages=("@remix-run/react", "@remix-run/node", "@remix-run/dev"),
        default_port=3000,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="astro",
        framework="Astro",
        status=STATUS_PLANNED,
        detect_packages=("astro",),
        default_port=4321,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="qwik",
        framework="Qwik",
        status=STATUS_PLANNED,
        detect_packages=("@qwik.dev/router", "@builder.io/qwik"),
        default_port=5173,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="ember",
        framework="Ember",
        status=STATUS_PLANNED,
        detect_packages=("ember-source",),
        default_port=4200,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="solid",
        framework="SolidJS",
        status=STATUS_PLANNED,
        detect_packages=("solid-js",),
        default_port=5173,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="svelte",
        framework="Svelte",
        status=STATUS_PLANNED,
        detect_packages=("svelte",),
        default_port=5173,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="preact",
        framework="Preact",
        status=STATUS_PLANNED,
        detect_packages=("preact",),
        default_port=5173,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="lit",
        framework="Lit",
        status=STATUS_PLANNED,
        detect_packages=("lit",),
        default_port=5173,
        notes="Detection only; generator/dev integration planned.",
    ),
    FrontendAdapter(
        name="htmx",
        framework="htmx",
        status=STATUS_PLANNED,
        detect_packages=("htmx.org",),
        default_port=8000,
        notes="Detection only; usually served by the backend templates.",
    ),
    FrontendAdapter(
        name="vue",
        framework="Vue (Vite)",
        status=STATUS_TEMPLATE,
        detect_packages=("vue",),
        dev_command=("npm", "run", "dev", "--", "--port", "{port}", "--host", "{host}"),
        build_command=("npm", "run", "build"),
        output_dir="dist",
        default_port=5173,
        api_url_env="VITE_API_URL",
    ),
    FrontendAdapter(
        name="react",
        framework="React (Vite)",
        status=STATUS_TEMPLATE,
        detect_packages=("react",),
        dev_command=("npm", "run", "dev", "--", "--port", "{port}", "--host", "{host}"),
        build_command=("npm", "run", "build"),
        output_dir="dist",
        default_port=5173,
        api_url_env="VITE_API_URL",
    ),
    FrontendAdapter(
        name="vanilla",
        framework="Vanilla (HTML/JS)",
        status=STATUS_TEMPLATE,
        detect_packages=(),
        dev_command=None,  # served statically by the backend in dev
        build_command=None,
        output_dir=".",
        default_port=8000,
        api_url_env=None,
        notes="No build step; spanstack dev serves it from the backend.",
    ),
)

ALIASES = {
    "nextjs": "next",
    "next.js": "next",
    "vuejs": "vue",
    "reactjs": "react",
    "svelte-kit": "sveltekit",
    "solidjs": "solid",
    "html": "vanilla",
    "plain": "vanilla",
}

GENERATOR_FRAMEWORKS = ("react", "next", "vue", "nuxt", "vanilla")


def get_adapter(name: str) -> FrontendAdapter | None:
    canonical = ALIASES.get(name.lower(), name.lower())
    for adapter in ADAPTERS:
        if adapter.name == canonical:
            return adapter
    return None


def detect_adapter(directory: str | Path) -> FrontendAdapter | None:
    for adapter in ADAPTERS:
        if adapter.name == "vanilla":
            continue
        if adapter.detect(directory):
            return adapter
    vanilla = get_adapter("vanilla")
    if vanilla is not None and vanilla.detect(directory):
        return vanilla
    return None


def detect_package_manager(directory: str | Path) -> str:
    root = Path(directory)
    if (root / "pnpm-lock.yaml").exists():
        return "pnpm"
    if (root / "yarn.lock").exists():
        return "yarn"
    if (root / "bun.lockb").exists() or (root / "bun.lock").exists():
        return "bun"
    return "npm"


def detect_styling(directory: str | Path) -> list[str]:
    root = Path(directory)
    found: list[str] = []
    package_json = read_package_json(root) or {}
    deps = all_dependencies(package_json)
    if "tailwindcss" in deps or any(
        (root / name).exists()
        for name in ("tailwind.config.js", "tailwind.config.ts", "tailwind.config.cjs")
    ):
        found.append("tailwind")
    if "bootstrap" in deps:
        found.append("bootstrap")
    return found


@dataclass
class Detection:
    directory: Path
    adapter: FrontendAdapter | None
    styling: list[str] = field(default_factory=list)
    package_manager: str = "npm"
    has_package_json: bool = False
    has_node_modules: bool = False

    @property
    def framework(self) -> str | None:
        return self.adapter.name if self.adapter else None


def detect_frontend(directory: str | Path) -> Detection:
    root = Path(directory)
    return Detection(
        directory=root,
        adapter=detect_adapter(root),
        styling=detect_styling(root),
        package_manager=detect_package_manager(root),
        has_package_json=(root / "package.json").is_file(),
        has_node_modules=(root / "node_modules").is_dir(),
    )


def compatibility_matrix() -> list[dict[str, Any]]:
    """Rows for docs/CLI: framework, status, commands, ports, env."""
    rows: list[dict[str, Any]] = []
    for adapter in ADAPTERS:
        rows.append(
            {
                "name": adapter.name,
                "framework": adapter.framework,
                "status": adapter.status,
                "generator": adapter.name in GENERATOR_FRAMEWORKS,
                "dev_command": " ".join(adapter.dev_command) if adapter.dev_command else None,
                "build_command": (
                    " ".join(adapter.build_command) if adapter.build_command else None
                ),
                "output_dir": adapter.output_dir,
                "default_port": adapter.default_port,
                "api_url_env": adapter.api_url_env,
                "notes": adapter.notes,
            }
        )
    return rows
