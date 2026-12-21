# Studio / LSP commands for `spanstack studio` and `spanstack lsp` (Milestone 7).
# The parent CLI wires add_studio_commands() into main.build_parser().
from __future__ import annotations

import argparse
import contextlib
import sys
import webbrowser
from pathlib import Path

from spanstack_cli.devserver import run_dev_server


def _cmd_studio(args: argparse.Namespace) -> int:
    from spanstack_studio import create_studio_app

    workspace = Path(args.workspace).expanduser()
    if not workspace.is_dir():
        print(f"error: workspace is not a directory: {args.workspace}", file=sys.stderr)
        return 1
    app = create_studio_app(workspace, token=args.token)
    token = app.state["studio_token"]
    url = f"http://{args.host}:{args.port}/?token={token}"
    print(f"Spanstack Studio running at {url}")
    print(f"Workspace: {workspace.resolve()}")
    print("Build Anything. Connect Everything.  (Ctrl+C to stop)")
    if not args.no_open:
        # Headless/phone: the printed URL still works if no browser opens.
        with contextlib.suppress(Exception):
            webbrowser.open(url)
    try:
        run_dev_server(app, host=args.host, port=args.port)
    finally:
        app.state["studio"].close()
    return 0


def _cmd_lsp(_args: argparse.Namespace) -> int:
    from spanstack_lsp import run_stdio

    return run_stdio()


def add_studio_commands(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    studio = subparsers.add_parser("studio", help="Start Spanstack Studio (web IDE)")
    studio.add_argument("--port", type=int, default=8765, help="Port (default 8765)")
    studio.add_argument("--host", default="127.0.0.1", help="Host (default 127.0.0.1)")
    studio.add_argument(
        "--workspace", default=".", help="Workspace directory (default current directory)"
    )
    studio.add_argument("--no-open", action="store_true", help="Do not open a browser window")
    studio.add_argument(
        "--token",
        nargs="?",
        const=None,
        default=None,
        metavar="TOKEN",
        help="Access token (default: generate one and print it in the URL)",
    )
    studio.set_defaults(func=_cmd_studio)

    lsp = subparsers.add_parser("lsp", help="Run the Spanstack language server (stdio)")
    lsp.set_defaults(func=_cmd_lsp)


__all__ = ["add_studio_commands"]
