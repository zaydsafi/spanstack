# The `spanstack` command: --version, new, dev, routes, doctor, test,
# plus Milestone 3 database, Milestone 4 language, Milestone 5 frontend,
# Milestone 6 AI, Milestone 7 Studio/LSP, Milestone 8 visual and
# Milestone 9 data, Milestone 10 queue/worker, Milestone 11 enterprise
# and Milestone 12 production commands.
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from spanstack_cli import __version__

# Milestone 10 startup optimization: subcommand modules (and the heavy
# packages some of them import, e.g. spanstack_frontend via dev/frontend)
# are imported lazily inside build_parser()/_cmd_* instead of at module
# import time, so `import spanstack_cli.main` and `spanstack --version` stay
# light.  Measured before/after in docs/runtime.md.
#
# CLI contract (polish pass): every command and subcommand answers
# --help with a description and per-argument help; exit codes are
# 0 success (including --help/--version and bare group help),
# 1 runtime error, 2 usage error (argparse, missing confirmation
# flags such as --yes/--force), 130 interrupted (Ctrl-C). No command
# prompts interactively except the explicit `repl`; destructive
# actions require a flag (--yes/--force/--overwrite), never a prompt,
# so every command is safe to run non-interactively in CI/scripts.
EXIT_EPILOG = (
    "Exit codes: 0 success, 1 runtime error, 2 usage error, "
    "130 interrupted. Set SPANSTACK_DEBUG=1 for a traceback on errors."
)

# Help text for arguments whose defining module did not supply any.
# _polish_parser fills gaps from this table so `--help` is never blank;
# modules may still pass explicit help=, which always wins.
_ARG_HELP = {
    "action": "Action to perform",
    "api_version": "API version string for the generated document",
    "app": "App spec module:attribute",
    "archive": "Backup archive path",
    "author": "Plugin author name",
    "category": "Filter by category",
    "changelog": "Changelog file to read",
    "class_name": "Generated client class name",
    "concurrency": "Number of concurrent workers",
    "current": "Current image reference",
    "description": "Plugin description",
    "dest": "Destination directory",
    "dir": "Project directory",
    "directory": "Directory",
    "docs": "Documentation source directory",
    "dry_run": "Show what would happen, write nothing",
    "enable": "Enable after install",
    "file": "Input file",
    "format": "Output format",
    "framework": "Frontend framework",
    "from_version": "Version upgrading from",
    "host": "Host/interface to bind",
    "image": "Container image reference",
    "javascript": "Generate JavaScript instead of TypeScript",
    "limit": "Maximum rows to print",
    "name": "Name",
    "new": "New image reference",
    "out": "Output path",
    "output": "Output file (default: stdout)",
    "overwrite": "Overwrite existing files",
    "packages": "Packages directory",
    "path": "Path",
    "port": "Port to listen on",
    "production": "Apply production checks",
    "project": "Project directory",
    "reason": "Reason (recorded with the action)",
    "replicas": "Replica count",
    "root": "Repository/project root",
    "sdk_path": "Path to the Spanstack frontend SDK",
    "sheet": "Sheet name (default: first sheet)",
    "state_file": "Supervisor state file",
    "styling": "Styling framework",
    "target": "Target",
    "template": "Template id",
    "title": "Document title",
    "to_version": "Version upgrading to",
    "typescript": "Generate TypeScript",
    "version": "Version",
    "workers": "Number of worker processes",
}


def _default_arg_help(action: argparse.Action) -> str:
    text = _ARG_HELP.get(action.dest, action.dest.replace("_", " ").capitalize())
    if action.choices:
        text += f" (one of: {', '.join(str(c) for c in action.choices)})"
    default = action.default
    if action.option_strings and default not in (None, False, "", argparse.SUPPRESS):
        text += f" (default: {default})"
    return text


def _polish_parser(parser: argparse.ArgumentParser, listing_help: str | None = None) -> None:
    """Guarantee the CLI contract for the whole parser tree.

    Fills missing descriptions (from the parent listing help), missing
    per-argument help, and the exit-code epilog; group commands with
    no handler of their own print their own help instead of falling
    through to the root help.
    """
    if not parser.description and listing_help:
        parser.description = listing_help
    if not parser.epilog:
        parser.epilog = EXIT_EPILOG
    for action in parser._actions:  # noqa: SLF001 - argparse has no public tree API
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            if not action.help:
                action.help = "Subcommand to run (see `<command> --help`)"
            listing = {choice.dest: choice.help for choice in action._choices_actions}  # noqa: SLF001
            for name, subparser in action.choices.items():
                _polish_parser(subparser, listing.get(name))
            if "func" not in parser._defaults:  # noqa: SLF001
                parser.set_defaults(func=_group_help(parser))
        elif action.help is None:
            action.help = _default_arg_help(action)


def _group_help(parser: argparse.ArgumentParser):  # type: ignore[no-untyped-def]
    def _show_help(_args: argparse.Namespace) -> int:
        parser.print_help()
        return 0

    return _show_help


def _cmd_new(args: argparse.Namespace) -> int:
    # Ready-made templates are OPTIONAL: only with --template.  The
    # default `spanstack new <name>` is an MVC project; --api keeps
    # the previous API-style structure.
    if getattr(args, "template", None):
        from spanstack_cli.app_templates import create_from_template

        try:
            root, spec, _written = create_from_template(
                args.name,
                args.template,
                Path(args.directory) if args.directory else None,
            )
        except (ValueError, FileExistsError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Created {spec.title} app '{args.name}' from template '{spec.id}' in {root}")
        print("Next steps:")
        print(f"  cd {args.name}")
        print("  SPANSTACK_SEED_DEMO=1 python3 run.py   # demo data + accounts (see README)")
        print("  # or without demo data:  python3 run.py")
        print("Then open http://127.0.0.1:8000/")
        return 0

    from spanstack_cli.generator import create_project

    try:
        root = create_project(
            args.name,
            Path(args.directory) if args.directory else None,
            api=getattr(args, "api", False),
        )
    except (ValueError, FileExistsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    kind = "API" if getattr(args, "api", False) else "MVC"
    print(f"Created Spanstack {kind} project '{args.name}' in {root}")
    print("Next steps:")
    print(f"  cd {args.name}")
    print("  spanstack dev --app app.main:app")
    print("Tip: `spanstack templates` lists optional ready-made full-stack apps.")
    return 0


def _cmd_templates(_args: argparse.Namespace) -> int:
    from spanstack_cli.app_templates import list_templates

    print("Optional ready-made Spanstack templates (opt-in; default `spanstack new`")
    print("is an MVC project, --api for the API style). Each is a complete")
    print("frontend + backend built with")
    print("Spanstack, runnable standalone with `python3 run.py`:")
    print()
    for spec in list_templates():
        print(f"  {spec.id:<10} {spec.title}")
        print(f"  {'':<10} {spec.description}")
        for feature in spec.features:
            print(f"  {'':<10}   - {feature}")
        print()
    print("Usage:  spanstack new my-app --template <id>")
    return 0


def _cmd_dev(args: argparse.Namespace) -> int:
    """Unified dev: backend + configured frontend (spanstack.toml).

    Old behaviour (`spanstack dev --app app.main:app` with no [frontend]
    config) is unchanged: backend only.
    """
    from spanstack_frontend import find_project_root, load_frontend_config, mount_frontend

    from spanstack_cli.dev import DevOrchestrator, frontend_dev_plan, install_frontend_deps
    from spanstack_cli.devserver import run_dev_server, serve
    from spanstack_cli.loader import load_app

    root = find_project_root()
    config = None if args.backend_only else load_frontend_config(root)
    frontend_dir = Path(args.frontend_dir) if args.frontend_dir else None
    if frontend_dir is not None and config is None and not args.backend_only:
        from spanstack_frontend import FrontendConfig, detect_frontend

        detection = detect_frontend(frontend_dir)
        if detection.adapter is not None:
            config = FrontendConfig(
                framework=detection.adapter.name,
                directory=str(frontend_dir),
                styling=detection.styling[0] if detection.styling else "none",
                package_manager=detection.package_manager,
            )
    backend_url = f"http://{args.host}:{args.port}"
    plan = None
    if config is not None:
        plan = frontend_dev_plan(root, config, backend_url=backend_url, frontend_dir=frontend_dir)
        if (
            plan["action"] == "missing-deps"
            and args.install
            and install_frontend_deps(plan["directory"], config.package_manager) == 0
        ):
            plan = frontend_dev_plan(
                root, config, backend_url=backend_url, frontend_dir=frontend_dir
            )
    if args.frontend_only:
        if plan is None:
            print(
                "error: no [frontend] config in spanstack.toml and no --frontend-dir given",
                file=sys.stderr,
            )
            return 1
        if plan["action"] == "subprocess":
            orchestrator = DevOrchestrator()
            orchestrator.add("frontend", plan["argv"], cwd=plan["directory"], env=plan["env"])
            print(plan["message"])
            orchestrator.start_all()
            return orchestrator.wait()
        print(f"error: {plan['message']}", file=sys.stderr)
        return 1

    try:
        app = load_app(args.app)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: cannot load app {args.app!r}: {exc}", file=sys.stderr)
        return 1

    orchestrator = DevOrchestrator()
    if plan is not None:
        if plan["action"] == "subprocess":
            orchestrator.add("frontend", plan["argv"], cwd=plan["directory"], env=plan["env"])
            print(plan["message"])
        elif plan["action"] == "static":
            mount_frontend(app, plan["directory"])
            print(plan["message"])
        else:
            print(f"warning: {plan['message']}")
            print("Continuing with the backend only.")
    if not orchestrator.children:
        run_dev_server(app, host=args.host, port=args.port)
        return 0
    server = serve(app, host=args.host, port=args.port)
    print(f"Spanstack dev server running at {backend_url}  (Ctrl+C to stop)")
    print("Build Anything. Connect Everything.")
    orchestrator.start_all()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Spanstack dev server.")
    finally:
        orchestrator.stop_all()
        server.server_close()
    return 0


def _cmd_routes(args: argparse.Namespace) -> int:
    from spanstack_cli.loader import load_app

    try:
        app = load_app(args.app)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: cannot load app {args.app!r}: {exc}", file=sys.stderr)
        return 1
    routes = app.list_routes() if hasattr(app, "list_routes") else []
    if not routes:
        print("No routes registered.")
        return 0
    width = max(len(r["path"]) for r in routes)
    print(f"{'METHODS':<18} {'PATH':<{width}}  NAME")
    for route in routes:
        print(f"{','.join(route['methods']):<18} {route['path']:<{width}}  {route['name'] or ''}")
    return 0


def _tool_version(command: str) -> str | None:
    path = shutil.which(command)
    if path is None:
        return None
    try:
        result = subprocess.run(
            [path, "--version"], capture_output=True, text=True, timeout=10, check=False
        )
        first_line = (result.stdout or result.stderr).strip().splitlines()
        return first_line[0] if first_line else path
    except (OSError, subprocess.TimeoutExpired):
        return path


_DOCTOR_PACKAGES = (
    "spanstack_core",
    "spanstack_http",
    "spanstack_routing",
    "spanstack_runtime",
    "spanstack_cli",
    "spanstack_mvc",
    "spanstack_validation",
    "spanstack_templates",
    "spanstack_database",
    "spanstack_orm",
    "spanstack_language",
    "spanstack_auth",
    "spanstack_frontend",
    "spanstack_ai",
    "spanstack_studio",
    "spanstack_lsp",
    "spanstack_visual",
    "spanstack_data",
    "spanstack_queues",
    "spanstack_cache",
    "spanstack_enterprise",
    "spanstack_plugins",
    "spanstack_registry",
    "spanstack_graphql",
    "spanstack_search",
    "spanstack_i18n",
    "spanstack_oauth",
    "spanstack_mail",
    "spanstack_storage",
    "spanstack_image",
    "spanstack_api",
    "spanstack_testing",
    "spanstack_realtime",
    "spanstack_notifications",
    "spanstack_payments",
    "spanstack_passkeys",
    "spanstack_qr",
    "spanstack_money",
    "spanstack_workflow",
    "spanstack_importexport",
    "spanstack_pwa",
    "spanstack_ui",
    "spanstack_analytics",
    "spanstack_experiments",
    "spanstack_errors",
    "spanstack_backup",
    "spanstack_uploads",
    "spanstack_geo",
    "spanstack_calendar",
    "spanstack_seo",
    "spanstack_forms",
    "spanstack_admin",
    "spanstack_commerce",
    "spanstack_booking",
    "spanstack_lms",
    "spanstack_helpdesk",
    "spanstack_social",
    "spanstack_chat",
    "spanstack_revisions",
    "spanstack_etl",
    "spanstack_ml",
    "spanstack_spans_tools",
    "spanstack_crm",
    "spanstack_forum",
    "spanstack_wiki",
    "spanstack_surveys",
    "spanstack_kanban",
    "spanstack_reviews",
    "spanstack_media",
    "spanstack_rules",
    "spanstack_webhooks",
    "spanstack_privacy",
    "spanstack_invoicing",
    "spanstack_inventory",
    "spanstack_hr",
    "spanstack_pos",
    "spanstack_listings",
    "spanstack_careers",
    "spanstack_events",
    "spanstack_donations",
    "spanstack_memberships",
    "spanstack_loyalty",
)


def _doctor_report() -> dict:
    """Environment diagnostics shared by text and --json doctor output.

    Reports presence/versions only -- never secret values (the AI key
    is reported as a status string by key_status, not the key).
    """
    tools = {tool: _tool_version(tool) for tool in ("uv", "cargo", "rustc", "node", "npm", "git")}
    packages: dict[str, str | None] = {}
    for package in _DOCTOR_PACKAGES:
        try:
            module = __import__(package)
            packages[package] = str(getattr(module, "__version__", "installed"))
        except ImportError:
            packages[package] = None
    try:
        from spanstack_runtime import capabilities

        caps = capabilities()
        native = bool(caps["native"])
        native_version = caps.get("native_version") if native else None
    except ImportError:
        native, native_version = False, None
    try:
        from spanstack_cli.ai import configured_provider, key_status

        provider = configured_provider()
        ai_provider: str | None = provider
        ai_key = key_status(provider)
    except ImportError:
        ai_provider, ai_key = None, "spanstack_ai not installed"
    required = {
        "spanstack_core",
        "spanstack_http",
        "spanstack_routing",
        "spanstack_mvc",
        "spanstack_cli",
        "spanstack_templates",
        "spanstack_validation",
        "spanstack_orm",
        "spanstack_database",
        "spanstack_frontend",
    }
    missing_required = sorted(k for k in required if packages.get(k) is None)
    missing_optional = sorted(k for k, v in packages.items() if v is None and k not in required)
    ok = sys.version_info >= (3, 11) and not missing_required
    return {
        "spanstack": __version__,
        "python": platform.python_version(),
        "python_executable": sys.executable,
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cwd": str(Path.cwd()),
        "virtualenv": sys.prefix != getattr(sys, "base_prefix", sys.prefix),
        "tools": tools,
        "packages": packages,
        "package_count": len(packages),
        "native_rust": native,
        "native_version": native_version,
        "ai_provider": ai_provider,
        "ai_api_key": ai_key,
        "missing_required": missing_required,
        "missing_optional": missing_optional,
        "ok": ok,
    }


def _cmd_doctor(args: argparse.Namespace) -> int:
    report = _doctor_report()
    strict = getattr(args, "strict", False)
    ok = report["ok"] and not (strict and report["missing_optional"])
    if getattr(args, "json", False):
        print(json.dumps({**report, "strict": strict, "ok": ok}, indent=2))
        return 0 if ok else 1
    print("Spanstack doctor — environment check")
    print(f"  spanstack        {report['spanstack']}")
    print(f"  python        {report['python']} ({report['python_executable']})")
    print(f"  platform      {report['platform']} ({report['machine']})")
    print(f"  cwd           {report['cwd']}")
    print(f"  virtualenv    {'yes' if report['virtualenv'] else 'no'}")
    for tool, version in report["tools"].items():
        print(f"  {tool:<16}{version or 'not found (optional for running apps)'}")
    for package, version in report["packages"].items():
        label = (
            version
            if version is not None
            else (
                "MISSING (required)"
                if package in report["missing_required"]
                else "not installed (optional, spanstack[full])"
            )
        )
        print(f"  {package:<18}{label}")
    native = (
        f"yes ({report['native_version']})"
        if report["native_rust"]
        else "no — Python fallback active"
    )
    print(f"  native (Rust) {native}")
    print(f"  packages      {report['package_count']}")
    if report["ai_provider"] is None:
        print("  ai provider   spanstack_ai not installed")
    else:
        print(f"  ai provider   {report['ai_provider']} (SPANSTACK_AI_PROVIDER; default local)")
        print(f"  ai api key    {report['ai_api_key']}")
        if report["ai_provider"] == "local":
            print("                local = deterministic offline stand-in, not a real model")
    print("  result        " + ("OK" if ok else "problems found (see above)"))
    if report["missing_optional"] and not strict:
        print(
            f"  optional      {len(report['missing_optional'])} ecosystem packages not "
            "installed; `pip install 'spanstack[full]'` adds them "
            "(`spanstack doctor --strict` requires all)"
        )
    if not ok:
        print(
            "hint: install/repair the required packages above (e.g. `uv sync` "
            "in the repo, or reinstall spanstack), then re-run `spanstack doctor`",
            file=sys.stderr,
        )
    return 0 if ok else 1


def _cmd_test(args: argparse.Namespace) -> int:
    command = [sys.executable, "-m", "pytest", *args.pytest_args]
    print(f"Running: {' '.join(command)}")
    return subprocess.run(command, check=False).returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spanstack",
        description="Spanstack Framework CLI — Build Anything. Connect Everything.",
    )
    parser.add_argument("--version", action="version", version=f"spanstack {__version__}")
    sub = parser.add_subparsers(dest="command")

    new = sub.add_parser(
        "new", help="Create a new Spanstack project (MVC by default; --api for API style)"
    )
    new.add_argument("name", help="Project name (also the folder name)")
    new.add_argument("--directory", help="Parent directory (default: current directory)")
    new.add_argument(
        "--api",
        action="store_true",
        help="API-style project instead of the default MVC structure "
        "(app/models, app/views, app/controllers, routes/web.py)",
    )
    new.add_argument(
        "--template",
        metavar="ID",
        help="OPTIONAL ready-made full-stack template "
        "(saas/store/booking/lms/helpdesk/social; see `spanstack templates`)",
    )
    new.set_defaults(func=_cmd_new)

    templates = sub.add_parser(
        "templates", help="List optional ready-made full-stack app templates"
    )
    templates.set_defaults(func=_cmd_templates)

    dev = sub.add_parser("dev", help="Start the development server")
    dev.add_argument("--app", default="app.main:app", help="App spec module:attribute")
    dev.add_argument("--host", default="127.0.0.1")
    dev.add_argument("--port", type=int, default=8000)
    dev.add_argument("--backend-only", action="store_true", help="Skip the frontend")
    dev.add_argument("--frontend-only", action="store_true", help="Run only the frontend")
    dev.add_argument(
        "--install", action="store_true", help="Install frontend dependencies if missing"
    )
    dev.add_argument("--frontend-dir", help="Frontend directory (overrides spanstack.toml)")
    dev.set_defaults(func=_cmd_dev)

    routes = sub.add_parser("routes", help="List registered routes")
    routes.add_argument("--app", default="app.main:app", help="App spec module:attribute")
    routes.set_defaults(func=_cmd_routes)

    doctor = sub.add_parser("doctor", help="Check the environment and dependencies")
    doctor.add_argument(
        "--json", action="store_true", help="Emit diagnostics as JSON (for scripts/CI)"
    )
    doctor.add_argument(
        "--strict",
        action="store_true",
        help="Fail if any optional ecosystem package is missing (full install check)",
    )
    doctor.set_defaults(func=_cmd_doctor)

    test = sub.add_parser("test", help="Run the project test suite with pytest")
    test.add_argument("pytest_args", nargs=argparse.REMAINDER, help="Arguments passed to pytest")
    test.set_defaults(func=_cmd_test)

    # Lazy subcommand imports (see module header): only paid when a
    # parser is actually built, not on `import spanstack_cli.main`.
    from spanstack_cli.ai import add_ai_commands
    from spanstack_cli.bench import add_bench_commands
    from spanstack_cli.data import add_data_commands
    from spanstack_cli.database import add_database_commands
    from spanstack_cli.enterprise import add_enterprise_commands
    from spanstack_cli.frontend import add_frontend_commands
    from spanstack_cli.generators import add_generator_commands
    from spanstack_cli.language import add_language_commands
    from spanstack_cli.production import add_production_commands
    from spanstack_cli.queues import add_queue_commands, add_worker_commands
    from spanstack_cli.studio import add_studio_commands
    from spanstack_cli.visual import add_visual_commands

    # make:migration is registered by the generators (same timestamped
    # naming and --migrations alias, plus --path/--dry-run/--force).
    add_database_commands(sub, include_make_migration=False)
    add_generator_commands(sub)
    add_language_commands(sub)
    add_frontend_commands(sub)
    add_ai_commands(sub)
    add_studio_commands(sub)
    add_visual_commands(sub)
    add_data_commands(sub)
    add_queue_commands(sub)
    add_worker_commands(sub)
    add_bench_commands(sub)
    add_enterprise_commands(sub)
    add_production_commands(sub)

    _polish_parser(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    if list(sys.argv[1:] if argv is None else argv) == ["--version"]:
        print(f"spanstack {__version__}")
        raise SystemExit(0)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    except BrokenPipeError:
        # Downstream closed the pipe (e.g. `spanstack routes | head`).
        with open(os.devnull, "w", encoding="utf-8") as devnull:
            os.dup2(devnull.fileno(), sys.stdout.fileno())
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI boundary: no raw tracebacks
        if os.environ.get("SPANSTACK_DEBUG"):
            raise
        print(f"error: {exc}", file=sys.stderr)
        command = getattr(args, "command", None) or "<command>"
        print(
            f"hint: run `spanstack {command} --help` for usage, "
            "`spanstack doctor` for environment problems, or re-run with "
            "SPANSTACK_DEBUG=1 for a traceback",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
