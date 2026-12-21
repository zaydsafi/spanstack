# Milestone 5 CLI: create frontend/fullstack, frontend detect/adopt,
# styling list/add/remove/check, openapi, generate:client.
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from spanstack_frontend import (
    FrontendConfig,
    StylingError,
    add_styling,
    check_styling,
    compatibility_matrix,
    detect_frontend,
    get_adapter,
    list_styling,
    load_frontend_config,
    remove_styling,
    write_frontend_config,
)

from spanstack_cli.frontend_templates import DEFAULT_SDK_PATH, create_frontend, write_frontend
from spanstack_cli.generator import create_project
from spanstack_cli.loader import load_app

_FRAMEWORKS = ("react", "next", "vue", "nuxt", "vanilla")
_STYLING = ("tailwind", "bootstrap", "none")


def _add_frontend_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--framework", default="react", choices=_FRAMEWORKS)
    parser.add_argument("--styling", default="none", choices=_STYLING)
    language = parser.add_mutually_exclusive_group()
    language.add_argument("--typescript", dest="typescript", action="store_true", default=True)
    language.add_argument("--javascript", dest="typescript", action="store_false")
    parser.add_argument("--directory", help="Parent directory (default: current directory)")
    parser.add_argument(
        "--sdk-path",
        default=DEFAULT_SDK_PATH,
        help="Path to packages/spanstack-frontend/js relative to the generated frontend",
    )


def _cmd_create_frontend(args: argparse.Namespace) -> int:
    try:
        root = create_frontend(
            args.name,
            Path(args.directory) if args.directory else None,
            framework=args.framework,
            styling=args.styling,
            typescript=args.typescript,
            sdk_path=args.sdk_path,
        )
    except (ValueError, FileExistsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Created Spanstack {args.framework} frontend '{args.name}' in {root}")
    print("Next steps:")
    print(f"  cd {args.name}")
    if args.framework == "vanilla":
        print("  spanstack dev   (from the project root; backend serves the frontend)")
    else:
        print("  npm install")
        print("  npm run dev")
    return 0


_FULLSTACK_MAIN = """# {name} — Spanstack fullstack app. Build Anything. Connect Everything.
import os

from spanstack_auth import current_user, mount_auth
from spanstack_core import Application
from spanstack_database import Database
from spanstack_validation import Schema, String

app = Application("{name}", env=os.environ.get("SPANSTACK_ENV", "development"))
db = Database(os.environ.get("DATABASE_URL", "sqlite:///database.sqlite3"))

# Auth endpoints under /api/auth (register/login/refresh/logout/me/...).
# Set SPANSTACK_AUTH_SECRET in production; dev uses an ephemeral secret.
auth = mount_auth(app, db)

app.mount_openapi()  # /openapi.json + /docs

# Example protected CRUD (in-memory; swap for ORM models as you grow).
_posts = [{{"id": 1, "title": "Welcome to Spanstack"}}]
post_schema = Schema({{"title": String(required=True, min_length=1, max_length=200)}})


@app.get("/")
async def home():
    return {{"message": "Welcome to Spanstack", "app": "{name}"}}


@app.get("/api/posts", middleware=[auth.require_auth()], name="posts.index",
         summary="List posts (protected)", tags=["posts"], security=True)
async def list_posts(request):
    return {{"success": True, "data": {{"posts": _posts, "user": current_user(request).email}}}}


@app.post("/api/posts", middleware=[auth.require_auth()], name="posts.store",
          schema=post_schema, summary="Create a post (protected)",
          tags=["posts"], security=True)
async def create_post(request):
    data = await app.validate(request, post_schema)
    post = {{"id": max((p["id"] for p in _posts), default=0) + 1, "title": data["title"]}}
    _posts.append(post)
    return {{"success": True, "data": {{"post": post}}}}


@app.delete("/api/posts/{{id:int}}", middleware=[auth.require_auth()],
            name="posts.destroy", summary="Delete a post (protected)",
            tags=["posts"], security=True)
async def delete_post(request, id: int):
    _posts[:] = [p for p in _posts if p["id"] != id]
    return {{"success": True, "data": {{"deleted": True}}}}
"""


def create_fullstack(
    name: str,
    destination: Path | None = None,
    *,
    framework: str = "react",
    styling: str = "none",
    typescript: bool = True,
    sdk_path: str = DEFAULT_SDK_PATH,
) -> Path:
    """Backend (auth + protected CRUD + OpenAPI) + frontend/ + spanstack.toml."""
    root = create_project(name, destination)
    (root / "app" / "main.py").write_text(_FULLSTACK_MAIN.format(name=name), encoding="utf-8")
    write_frontend(
        root / "frontend",
        f"{name}-frontend",
        framework=framework,
        styling=styling,
        typescript=typescript,
        sdk_path=sdk_path,
    )
    adapter = get_adapter(framework)
    write_frontend_config(
        root,
        FrontendConfig(
            framework=framework,
            directory="frontend",
            styling=styling,
            package_manager="npm",
            port=adapter.default_port if adapter else None,
        ),
    )
    env_example = root / ".env.example"
    env_example.write_text(
        env_example.read_text(encoding="utf-8") + "SPANSTACK_AUTH_SECRET=change-me-in-production\n",
        encoding="utf-8",
    )
    pyproject = root / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace(
            '"spanstack-templates", "spanstack-database", "spanstack-orm", "spanstack-language",',
            '"spanstack-templates", "spanstack-database", "spanstack-orm", "spanstack-language",\n'
            '    "spanstack-auth", "spanstack-frontend",',
        ),
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        f"""# {name} — Spanstack fullstack

Built with **Spanstack** — *Build Anything. Connect Everything.*

- Backend: `app/main.py` — auth (`/api/auth/*`), protected posts CRUD
  (`/api/posts`), OpenAPI (`/openapi.json`, `/docs`).
- Frontend: `frontend/` — {framework} + {styling}, using
  `@spanstack/client` + `@spanstack/auth` (see `frontend/README.md` for the
  `file:` SDK paths).

## Run everything

```bash
cd frontend && npm install && cd ..   # once (skip for vanilla)
spanstack dev                            # backend :8000 + frontend
```

`spanstack dev --backend-only` / `--frontend-only` run one side;
`spanstack dev --install` installs frontend dependencies first.

## Auth

Register, then call protected routes with the returned access token:

```bash
curl -X POST localhost:8000/api/auth/register \\
  -H 'content-type: application/json' \\
  -d '{{"name": "Ada", "email": "ada@example.com", "password": "password123"}}'
```

Set `SPANSTACK_AUTH_SECRET` in production (see `.env.example`).
""",
        encoding="utf-8",
    )
    return root


def _cmd_create_fullstack(args: argparse.Namespace) -> int:
    try:
        root = create_fullstack(
            args.name,
            Path(args.directory) if args.directory else None,
            framework=args.frontend,
            styling=args.styling,
            typescript=args.typescript,
            sdk_path=args.sdk_path,
        )
    except (ValueError, FileExistsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Created Spanstack fullstack project '{args.name}' in {root}")
    print("Next steps:")
    print(f"  cd {args.name}")
    if args.frontend != "vanilla":
        print("  cd frontend && npm install && cd ..")
    print("  spanstack dev")
    return 0


def _cmd_frontend_detect(args: argparse.Namespace) -> int:
    directory = Path(args.directory or ".")
    detection = detect_frontend(directory)
    if detection.adapter is None:
        print(f"No frontend framework detected in {directory}")
        return 1
    adapter = detection.adapter
    print(f"framework       {adapter.name} ({adapter.framework}, {adapter.status})")
    print(f"styling         {', '.join(detection.styling) or 'none'}")
    print(f"package manager {detection.package_manager}")
    print(f"package.json    {'yes' if detection.has_package_json else 'no'}")
    print(f"node_modules    {'installed' if detection.has_node_modules else 'missing'}")
    print(f"default port    {adapter.default_port}")
    return 0


def _cmd_frontend_adopt(args: argparse.Namespace) -> int:
    directory = Path(args.directory or ".").resolve()
    detection = detect_frontend(directory)
    if detection.adapter is None:
        print(f"error: no frontend framework detected in {directory}", file=sys.stderr)
        return 1
    root = Path(args.root).resolve() if args.root else directory.parent
    try:
        relative = directory.relative_to(root)
        directory_value = str(relative) if str(relative) != "." else "."
    except ValueError:
        directory_value = str(directory)
    styling = detection.styling[0] if detection.styling else "none"
    config = FrontendConfig(
        framework=detection.adapter.name,
        directory=directory_value,
        styling=styling,
        package_manager=detection.package_manager,
        port=detection.adapter.default_port,
    )
    path = write_frontend_config(root, config)
    print(
        f"Adopted {detection.adapter.framework} frontend at {directory_value} "
        f"into {path} ([frontend] framework={config.framework}, styling={styling})"
    )
    if len(detection.styling) > 1:
        print(
            "warning: both tailwind and bootstrap detected; recorded "
            f"{styling} — consider removing one (`spanstack styling check`)"
        )
    return 0


def _cmd_frontend_matrix(_args: argparse.Namespace) -> int:
    for row in compatibility_matrix():
        print(
            f"{row['name']:<12} {row['status']:<9} "
            f"generator={'yes' if row['generator'] else 'no':<4} "
            f"port={row['default_port']:<6} {row['framework']}"
        )
    return 0


def _cmd_styling_list(_args: argparse.Namespace) -> int:
    for option in list_styling():
        print(f"{option['name']:<20} {option['status']:<10} {option['display']}")
    return 0


def _cmd_styling_add_remove(args: argparse.Namespace, *, remove: bool) -> int:
    directory = Path(args.dir or ".")
    try:
        result = (
            remove_styling(directory, args.name, dry_run=args.dry_run)
            if remove
            else add_styling(directory, args.name, dry_run=args.dry_run)
        )
    except StylingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for warning in result.warnings:
        print(warning)
    verb = "Would change" if args.dry_run else "Changed"
    if result.changed:
        print(f"{verb} ({result.action} {result.styling} in {directory}):")
        for change in result.changed:
            print(f"  {change}")
    else:
        print(
            f"Nothing to do: {result.styling} already "
            f"{'removed' if remove else 'set up'} in {directory}"
        )
    if not args.dry_run and result.changed and not remove:
        print("Run your package manager install to fetch the new dependencies.")
    return 0


def _cmd_styling_check(args: argparse.Namespace) -> int:
    directory = Path(args.dir or ".")
    report = check_styling(directory)
    print(f"directory  {report['directory']}")
    print(f"framework  {report['framework'] or 'unknown'}")
    print(f"styling    {', '.join(report['styling']) or 'none'}")
    tailwind = report["tailwind"]
    print(
        "tailwind   "
        + (
            f"installed ({tailwind['version']}), config={'yes' if tailwind['config'] else 'no'}, "
            f"postcss={'yes' if tailwind['postcss_config'] else 'no'}"
            if tailwind["installed"]
            else "not installed"
        )
    )
    bootstrap = report["bootstrap"]
    print(
        "bootstrap  "
        + (f"installed ({bootstrap['version']})" if bootstrap["installed"] else "not installed")
    )
    if report["conflict"]:
        print("warning: tailwind + bootstrap both present (conflicting resets likely)")
    return 0


def _load_app_or_error(spec: str):  # type: ignore[no-untyped-def]
    try:
        return load_app(spec)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: cannot load app {spec!r}: {exc}", file=sys.stderr)
        return None


def _cmd_openapi(args: argparse.Namespace) -> int:
    app = _load_app_or_error(args.app)
    if app is None:
        return 1
    from spanstack_core.openapi import generate_openapi

    document = generate_openapi(app, title=args.title, version=args.api_version)
    text = json.dumps(document, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote OpenAPI document to {args.output} ({len(document['paths'])} paths)")
    else:
        print(text, end="")
    return 0


def _cmd_generate_client(args: argparse.Namespace) -> int:
    app = _load_app_or_error(args.app)
    if app is None:
        return 1
    from spanstack_core.openapi import generate_typescript_client

    text = generate_typescript_client(app, class_name=args.class_name)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote TypeScript client to {args.output}")
    else:
        print(text, end="")
    return 0


def add_frontend_commands(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    create = sub.add_parser("create", help="Create a frontend or fullstack project")
    create_sub = create.add_subparsers(dest="create_command")

    frontend = create_sub.add_parser("frontend", help="Create a frontend app")
    frontend.add_argument("name")
    _add_frontend_options(frontend)
    frontend.set_defaults(func=_cmd_create_frontend)

    fullstack = create_sub.add_parser(
        "fullstack", help="Create backend (auth+CRUD+OpenAPI) + frontend"
    )
    fullstack.add_argument("name")
    fullstack.add_argument("--frontend", default="react", choices=_FRAMEWORKS)
    fullstack.add_argument("--styling", default="none", choices=_STYLING)
    language = fullstack.add_mutually_exclusive_group()
    language.add_argument("--typescript", dest="typescript", action="store_true", default=True)
    language.add_argument("--javascript", dest="typescript", action="store_false")
    fullstack.add_argument("--directory")
    fullstack.add_argument("--sdk-path", default=DEFAULT_SDK_PATH)
    fullstack.set_defaults(func=_cmd_create_fullstack)

    frontend_cmd = sub.add_parser("frontend", help="Inspect/adopt an existing frontend")
    frontend_sub = frontend_cmd.add_subparsers(dest="frontend_command")
    detect = frontend_sub.add_parser("detect", help="Detect framework/styling/package manager")
    detect.add_argument("directory", nargs="?", default=".")
    detect.set_defaults(func=_cmd_frontend_detect)
    adopt = frontend_sub.add_parser("adopt", help="Write [frontend] into spanstack.toml")
    adopt.add_argument("directory", nargs="?", default=".")
    adopt.add_argument("--root", help="Project root holding spanstack.toml (default: parent dir)")
    adopt.set_defaults(func=_cmd_frontend_adopt)
    matrix = frontend_sub.add_parser("matrix", help="Frontend compatibility matrix")
    matrix.set_defaults(func=_cmd_frontend_matrix)

    styling = sub.add_parser("styling", help="Manage frontend styling (tailwind/bootstrap)")
    styling_sub = styling.add_subparsers(dest="styling_command")
    list_cmd = styling_sub.add_parser("list", help="List styling options and status")
    list_cmd.set_defaults(func=_cmd_styling_list)
    for verb, remove in (("add", False), ("remove", True)):
        cmd = styling_sub.add_parser(verb, help=f"{verb.capitalize()} a styling framework")
        cmd.add_argument("name")
        cmd.add_argument("--dir", default=".")
        cmd.add_argument("--dry-run", action="store_true")
        cmd.set_defaults(func=lambda args, _r=remove: _cmd_styling_add_remove(args, remove=_r))
    check = styling_sub.add_parser("check", help="Report styling setup")
    check.add_argument("--dir", default=".")
    check.set_defaults(func=_cmd_styling_check)

    openapi = sub.add_parser("openapi", help="Print/write the OpenAPI 3.1 document")
    openapi.add_argument("--app", default="app.main:app")
    openapi.add_argument("-o", "--output")
    openapi.add_argument("--title")
    openapi.add_argument("--api-version", default="0.1.0")
    openapi.set_defaults(func=_cmd_openapi)

    client = sub.add_parser("generate:client", help="Generate a typed TypeScript client")
    client.add_argument("--app", default="app.main:app")
    client.add_argument("-o", "--output")
    client.add_argument("--class-name", default="SpanstackClient")
    client.set_defaults(func=_cmd_generate_client)


__all__ = ["add_frontend_commands", "create_fullstack", "load_frontend_config"]
