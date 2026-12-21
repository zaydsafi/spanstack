# Visual Development commands for `spanstack visual ...` (Milestone 8).
# The parent CLI wires add_visual_commands() into main.build_parser().
# Projects live in <workspace>/.spanstack/visual/ (see spanstack-visual).
from __future__ import annotations

import argparse
import functools
import http.server
import sys
from pathlib import Path


def _service(args: argparse.Namespace):  # type: ignore[no-untyped-def]
    from spanstack_visual import VisualService

    return VisualService(Path(getattr(args, "workspace", ".")).expanduser())


def _fail(exc: Exception) -> int:
    print(f"error: {exc}", file=sys.stderr)
    return 1


def _cmd_new(args: argparse.Namespace) -> int:
    from spanstack_visual import VisualError

    try:
        document = _service(args).create_project(args.name, template=args.template)
    except VisualError as exc:
        return _fail(exc)
    print(
        f"Created visual project '{document['name']}' (id: {document['id']}, "
        f"template: {args.template})"
    )
    print(f"  stored in .spanstack/visual/projects/{document['id']}.json")
    print(f"  generate: spanstack visual generate {document['id']} --target html --out site")
    print(f"  serve:    spanstack visual serve {document['id']}")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    projects = _service(args).list_projects()
    if not projects:
        print("No visual projects yet. Create one: spanstack visual new <name>")
        return 0
    for project in projects:
        pages = ", ".join(page["route"] for page in project["pages"])
        print(f"{project['id']:<24} {project['name']}  [{pages}]")
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    from spanstack_visual import VisualError

    try:
        report = _service(args).generate_project(
            args.project,
            target=args.target,
            styling=args.styling,
            output_dir=args.out,
            force=args.force,
            component_per_file=args.component_per_file,
        )
    except VisualError as exc:
        return _fail(exc)
    print(f"Generated {args.target} ({args.styling}) into {report['outputDir']}")
    for path in report["written"]:
        print(f"  wrote {path}")
    for path in report["unchanged"]:
        print(f"  unchanged {path}")
    for path in report["conflicts"]:
        print(f"  CONFLICT {path} (manual edits preserved; use --force to overwrite)")
    for entry in report["unsupported"]:
        print(f"  unsupported: {entry}")
    for entry in report["warnings"]:
        print(f"  warning: {entry}")
    return 1 if report["conflicts"] else 0


def _cmd_export(args: argparse.Namespace) -> int:
    from spanstack_visual import VisualError

    try:
        content = _service(args).export_zip(args.project)
    except VisualError as exc:
        return _fail(exc)
    destination = Path(args.out or f"{args.project}.spanstack-visual.zip")
    destination.write_bytes(content)
    print(f"Exported {args.project} to {destination} ({len(content)} bytes)")
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    from spanstack_visual import VisualError, import_json

    source = Path(args.file)
    if not source.is_file():
        return _fail(FileNotFoundError(f"no such file: {args.file}"))
    service = _service(args)
    try:
        if source.suffix.lower() == ".zip":
            document = service.import_zip(source.read_bytes())
        else:
            document = service.import_project(import_json(source.read_text(encoding="utf-8")))
    except VisualError as exc:
        return _fail(exc)
    print(f"Imported visual project '{document['name']}' (id: {document['id']})")
    return 0


def serve_directory(directory: Path, host: str, port: int) -> http.server.ThreadingHTTPServer:
    """Build (but do not start) a static server for a generated site."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    return http.server.ThreadingHTTPServer((host, port), handler)


def _cmd_serve(args: argparse.Namespace) -> int:
    from spanstack_visual import VisualError

    service = _service(args)
    try:
        report = service.generate_project(args.project, target="html", force=args.force)
    except VisualError as exc:
        return _fail(exc)
    directory = service.root / report["outputDir"]
    server = serve_directory(directory, args.host, args.port)
    print(
        f"Serving visual project '{args.project}' at "
        f"http://{args.host}:{args.port}/  (Ctrl+C to stop)"
    )
    print("Build Anything. Connect Everything.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping visual site server.")
    finally:
        server.server_close()
    return 0


def add_visual_commands(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    visual = subparsers.add_parser(
        "visual", help="Visual Development: projects, code generation, serving"
    )
    visual.add_argument(
        "--workspace", default=".", help="Workspace directory (default current directory)"
    )
    sub = visual.add_subparsers(dest="visual_command")

    new = sub.add_parser("new", help="Create a visual project")
    new.add_argument("name", help="Project name")
    new.add_argument("--template", choices=["blank", "landing"], default="blank")
    new.set_defaults(func=_cmd_new)

    list_cmd = sub.add_parser("list", help="List visual projects")
    list_cmd.set_defaults(func=_cmd_list)

    generate = sub.add_parser("generate", help="Generate code from a visual project")
    generate.add_argument("project", help="Project id")
    generate.add_argument(
        "--target",
        default="html",
        choices=["html", "react", "next", "vue", "nuxt", "angular", "svelte"],
    )
    generate.add_argument("--styling", default="css", choices=["css", "tailwind", "bootstrap"])
    generate.add_argument("--out", help="Output directory (workspace-relative)")
    generate.add_argument(
        "--force", action="store_true", help="Overwrite manually edited generated files"
    )
    generate.add_argument(
        "--component-per-file",
        action="store_true",
        help="One file per custom component (react/vue)",
    )
    generate.set_defaults(func=_cmd_generate)

    export = sub.add_parser("export", help="Export a project as a zip")
    export.add_argument("project", help="Project id")
    export.add_argument("--out", help="Zip path (default <project>.spanstack-visual.zip)")
    export.set_defaults(func=_cmd_export)

    import_cmd = sub.add_parser("import", help="Import a project JSON or zip")
    import_cmd.add_argument("file", help="project.json or exported zip")
    import_cmd.set_defaults(func=_cmd_import)

    serve = sub.add_parser("serve", help="Generate and serve the HTML site")
    serve.add_argument("project", help="Project id")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    serve.add_argument(
        "--force", action="store_true", help="Overwrite manually edited generated files"
    )
    serve.set_defaults(func=_cmd_serve)

    def _visual_help(_args: argparse.Namespace) -> int:
        visual.print_help()
        return 0

    visual.set_defaults(func=_visual_help)


__all__ = ["add_visual_commands", "serve_directory"]
