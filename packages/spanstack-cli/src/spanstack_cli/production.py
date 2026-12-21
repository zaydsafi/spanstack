# Production Ecosystem CLI (Milestone 12): package / plugin /
# make:plugin / registry / deploy / docs / upgrade / release / backup.
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, default=str) if not isinstance(value, str) else value)


def _fail(exc: Exception) -> int:
    print(f"error: {exc}", file=sys.stderr)
    return 1


def _registry(args: argparse.Namespace) -> str:
    return args.registry or os.environ.get("SPANSTACK_REGISTRY", ".spanstack/registry")


def _cmd_package(args: argparse.Namespace) -> int:
    from spanstack_registry import (
        package_install,
        package_list,
        package_publish,
        package_remove,
        package_search,
        package_update,
    )

    try:
        if args.action == "publish":
            _print(
                package_publish(
                    _registry(args),
                    args.source,
                    api_key=os.environ.get("SPANSTACK_REGISTRY_API_KEY"),
                    signing_key=os.environ.get("SPANSTACK_REGISTRY_SIGNING_KEY"),
                )
            )
        elif args.action == "search":
            _print(package_search(_registry(args), args.query or "", category=args.category))
        elif args.action == "install":
            _print(
                package_install(
                    _registry(args),
                    args.name,
                    project_dir=args.project,
                    version_range=args.range,
                    enable=args.enable,
                    signing_key=os.environ.get("SPANSTACK_REGISTRY_SIGNING_KEY"),
                )
            )
        elif args.action == "list":
            _print(package_list(args.project))
        elif args.action == "update":
            _print(package_update(_registry(args), project_dir=args.project, name=args.name))
        elif args.action == "remove":
            _print(package_remove(args.name, project_dir=args.project))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def _cmd_plugin(args: argparse.Namespace) -> int:
    from spanstack_plugins import (
        PluginManager,
        make_plugin,
        plugin_disable,
        plugin_enable,
        plugin_list,
    )

    try:
        if args.action == "make":
            path = make_plugin(
                args.path, args.name, author=args.author or "", description=args.description or ""
            )
            print(f"Created plugin '{args.name}' in {path}")
        elif args.action == "list":
            _print(plugin_list(args.project))
        elif args.action == "enable":
            _print(plugin_enable(args.project, args.name))
        elif args.action == "disable":
            _print(plugin_disable(args.project, args.name))
        elif args.action == "install":
            manager = PluginManager(args.project)
            _print(manager.install(args.source, enable=args.enable))
        elif args.action == "uninstall":
            _print(PluginManager(args.project).uninstall(args.name))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def _cmd_registry(args: argparse.Namespace) -> int:
    from spanstack_registry import RegistryStore, serve_registry

    try:
        if args.action == "serve":
            keys = [k for k in os.environ.get("SPANSTACK_REGISTRY_API_KEYS", "").split(",") if k]
            server = serve_registry(
                args.path,
                host=args.host,
                port=args.port,
                api_keys=set(keys) or None,
                signing_key=os.environ.get("SPANSTACK_REGISTRY_SIGNING_KEY"),
            )
            print(f"Spanstack registry at http://{args.host}:{args.port}/registry (Ctrl+C to stop)")
            print("Local/private registry — a hosted public registry is PLANNED.")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nStopping registry.")
            finally:
                server.server_close()
            return 0
        store = RegistryStore(args.path)
        if args.action == "key":
            print(store.create_api_key(args.name))
            print("(shown once — store it in SPANSTACK_REGISTRY_API_KEY)", file=sys.stderr)
        elif args.action == "yank":
            _print(store.yank(args.name, args.version, reason=args.reason or ""))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def _cmd_deploy(args: argparse.Namespace) -> int:
    from spanstack_cli import deploy

    try:
        if args.action == "generate":
            result = deploy.generate_all(
                args.out, app_name=args.app, image=args.image, replicas=args.replicas
            )
            _print(result)
            print("Templates are STRUCTURAL until applied to a real target;")
            print("docker build is NOT-RUN here (no Docker in this environment).")
        elif args.action == "check":
            result = deploy.check_deployment(args.path)
            _print(result)
            return 0 if result["ok"] else 1
        elif args.action == "plan":
            _print(deploy.deployment_plan(args.path, target=args.target))
        elif args.action == "rollout":
            _print(
                deploy.rollout_plan(
                    args.strategy,
                    app_name=args.app,
                    current_image=args.current,
                    new_image=args.new,
                )
            )
        elif args.action == "env-check":
            issues = deploy.validate_env(dict(os.environ), production=args.production)
            _print(
                {
                    "ok": not issues,
                    "issues": issues,
                    "secrets_checklist": deploy.secrets_checklist(),
                }
            )
            return 0 if not issues else 1
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def _cmd_backup(args: argparse.Namespace) -> int:
    from spanstack_cli import deploy

    try:
        if args.action == "create":
            _print(deploy.create_backup(args.sources, args.out))
        else:
            _print(deploy.restore_backup(args.archive, args.dest, overwrite=args.overwrite))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def _cmd_docs(args: argparse.Namespace) -> int:
    from spanstack_cli import docsgen

    try:
        result = docsgen.build_docs(
            args.docs, args.out, version=args.version, packages_dir=args.packages
        )
        _print(result)
        broken = docsgen.check_links(args.out)
        problems = docsgen.check_code_examples(args.docs)
        print(f"broken links: {len(broken)}; code-example syntax problems: {len(problems)}")
        for item in broken:
            print(f"  link: {item}")
        return 1 if (broken or problems) and args.strict else 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def _cmd_upgrade(args: argparse.Namespace) -> int:
    from spanstack_cli import compat

    try:
        _print(compat.upgrade_check(args.from_version, args.to_version, args.changelog))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def _cmd_release(args: argparse.Namespace) -> int:
    from spanstack_cli import release

    try:
        if args.action == "bump":
            result = release.bump_version(args.root, args.version, dry_run=not args.apply)
            _print({k: v for k, v in result.items() if k != "diff"})
            if not args.apply:
                print("(dry-run; pass --apply to write. Lockfiles/tests/CHANGELOG are")
                print(" intentionally untouched — regenerate/update them after.)")
        elif args.action == "notes":
            section = ""
            changelog = Path(args.root) / "CHANGELOG.md"
            if changelog.exists():
                from spanstack_cli.compat import parse_changelog

                for entry in parse_changelog(changelog.read_text(encoding="utf-8")):
                    if args.version in entry["version"]:
                        section = entry["body"]
                        break
            print(release.release_notes(args.version, changelog_section=section))
        elif args.action == "artifacts":
            result = release.build_artifacts(args.root, args.out)
            sbom = release.generate_sbom(args.root)
            Path(args.out, "sbom.spdx.json").write_text(
                json.dumps(sbom, indent=2), encoding="utf-8"
            )
            release.write_sha256sums(args.out)
            _print({**result, "sha256sums": str(Path(args.out) / "SHA256SUMS")})
            return 1 if result["failures"] else 0
        elif args.action == "validate":
            result = release.validate_release(args.root)
            _print(result)
            return 0 if result["ok"] else 1
        elif args.action == "support":
            _print(release.version_support_matrix())
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def _cmd_audit_repo(args: argparse.Namespace) -> int:
    from spanstack_cli import audit

    try:
        result = audit.audit_repo(args.root)
        summary = {
            "secrets_unreviewed": result.get("secrets_unreviewed", []),
            "unsafe_unreviewed": result.get("unsafe_unreviewed", []),
            "summary": result.get("summary", {}),
            "dependencies": len(result.get("dependencies", [])),
        }
        _print(summary)
        return 1 if summary["secrets_unreviewed"] else 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        return _fail(exc)


def add_production_commands(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    package = sub.add_parser(
        "package", help="Registry packages: publish/search/install/list/update/remove"
    )
    package.add_argument(
        "action", choices=["publish", "search", "install", "list", "update", "remove"]
    )
    package.add_argument("name", nargs="?", help="Package name (install/remove/update)")
    package.add_argument("--source", help="Plugin/package directory to publish")
    package.add_argument("--query", default="", help="Search query")
    package.add_argument("--category")
    package.add_argument("--range", dest="range", help="Version range, e.g. '>=1.0.0,<2.0.0'")
    package.add_argument("--enable", action="store_true", help="Enable plugin after install")
    package.add_argument("--registry", help="Registry URL or local directory (SPANSTACK_REGISTRY)")
    package.add_argument("--project", default=".", help="Project directory")
    package.set_defaults(func=_cmd_package)

    plugin = sub.add_parser("plugin", help="Plugins: list/enable/disable/install/uninstall")
    plugin.add_argument("action", choices=["list", "enable", "disable", "install", "uninstall"])
    plugin.add_argument("name", nargs="?")
    plugin.add_argument("--source", help="Plugin directory/zip to install")
    plugin.add_argument("--enable", action="store_true")
    plugin.add_argument("--project", default=".")
    plugin.set_defaults(func=_cmd_plugin)

    make = sub.add_parser("make:plugin", help="Generate a new plugin skeleton")
    make.add_argument("name")
    make.add_argument("--path", default="plugins", help="Parent directory")
    make.add_argument("--author", default="")
    make.add_argument("--description", default="")
    make.set_defaults(func=_cmd_plugin, action="make", project=".", source=None, enable=False)

    registry = sub.add_parser("registry", help="Local/private package registry: serve/key/yank")
    registry.add_argument("action", choices=["serve", "key", "yank"])
    registry.add_argument("name", nargs="?")
    registry.add_argument("--version")
    registry.add_argument("--reason", default="")
    registry.add_argument("--path", default=".spanstack/registry")
    registry.add_argument("--host", default="127.0.0.1")
    registry.add_argument("--port", type=int, default=8765)
    registry.set_defaults(func=_cmd_registry)

    deploy_cmd = sub.add_parser("deploy", help="Deployment: generate/check/plan/rollout/env-check")
    deploy_cmd.add_argument("action", choices=["generate", "check", "plan", "rollout", "env-check"])
    deploy_cmd.add_argument("path", nargs="?", default="deploy")
    deploy_cmd.add_argument("--out", default="deploy")
    deploy_cmd.add_argument("--app", default="app")
    deploy_cmd.add_argument("--image", default="spanstack-app:0.15.0-alpha")
    deploy_cmd.add_argument("--current", default="spanstack-app:0.11.0-alpha")
    deploy_cmd.add_argument("--new", default="spanstack-app:0.15.0-alpha")
    deploy_cmd.add_argument("--replicas", type=int, default=3)
    deploy_cmd.add_argument("--target", default="kubernetes")
    deploy_cmd.add_argument("--strategy", choices=["blue-green", "canary"], default="blue-green")
    deploy_cmd.add_argument("--production", action="store_true")
    deploy_cmd.set_defaults(func=_cmd_deploy)

    backup = sub.add_parser("backup", help="Backup/restore SQLite + files (checksummed)")
    backup.add_argument("action", choices=["create", "restore"])
    backup.add_argument("sources", nargs="*", help="Files/dirs to back up (create)")
    backup.add_argument("--out", default="spanstack-backup.tar.gz")
    backup.add_argument("--archive", default="spanstack-backup.tar.gz")
    backup.add_argument("--dest", default=".")
    backup.add_argument("--overwrite", action="store_true")
    backup.set_defaults(func=_cmd_backup)

    docs = sub.add_parser("docs", help="Documentation site: build")
    docs.add_argument("action", choices=["build"])
    docs.add_argument("--docs", default="docs")
    docs.add_argument("--out", default="docs-site")
    docs.add_argument("--packages", default="packages")
    from spanstack_cli import __version__

    docs.add_argument("--version", default=__version__)
    docs.add_argument("--strict", action="store_true", help="Fail on broken links/examples")
    docs.set_defaults(func=_cmd_docs)

    upgrade = sub.add_parser("upgrade", help="Upgrade checker: check <from> <to>")
    upgrade.add_argument("action", choices=["check"])
    upgrade.add_argument("from_version")
    upgrade.add_argument("to_version")
    upgrade.add_argument("--changelog", default="CHANGELOG.md")
    upgrade.set_defaults(func=_cmd_upgrade)

    release_cmd = sub.add_parser("release", help="Release: bump/notes/artifacts/validate/support")
    release_cmd.add_argument(
        "action", choices=["bump", "notes", "artifacts", "validate", "support"]
    )
    release_cmd.add_argument("version", nargs="?", default="")
    release_cmd.add_argument("--root", default=".")
    release_cmd.add_argument("--out", default="dist")
    release_cmd.add_argument("--apply", action="store_true", help="Apply bump (default dry-run)")
    release_cmd.set_defaults(func=_cmd_release)

    audit_cmd = sub.add_parser(
        "audit-repo", help="Final audit: secrets/unsafe-patterns/dependencies"
    )
    audit_cmd.add_argument("--root", default=".")
    audit_cmd.set_defaults(func=_cmd_audit_repo)
