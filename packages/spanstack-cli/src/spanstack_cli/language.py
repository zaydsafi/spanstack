# Language commands for `spanstack run/check/compile/repl` (Milestone 4).
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return None


def _cmd_run(args: argparse.Namespace) -> int:
    from spanstack_language import SpanstackRuntimeError, SpanstackSyntaxError, run_file

    if not Path(args.file).exists():
        print(f"error: no such file: {args.file}", file=sys.stderr)
        return 1
    try:
        run_file(args.file, args=args.args)
    except SpanstackSyntaxError as exc:
        source = _read(args.file) or ""
        for diag in exc.diagnostics:
            print(diag.render(source), file=sys.stderr)
        return 1
    except SpanstackRuntimeError as exc:
        print(f"runtime error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"runtime error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    from spanstack_language import check_source

    source = _read(args.file)
    if source is None:
        return 1
    diagnostics = check_source(source, filename=args.file)
    if args.json:
        print(json.dumps([d.to_dict() for d in diagnostics], indent=2))
    else:
        for diag in diagnostics:
            print(diag.render(source))
        errors = sum(1 for d in diagnostics if d.severity == "error")
        warnings = sum(1 for d in diagnostics if d.severity == "warning")
        if diagnostics:
            print(f"{args.file}: {errors} error(s), {warnings} warning(s)")
        else:
            print(f"{args.file}: OK, no problems found")
    return 1 if any(d.severity == "error" for d in diagnostics) else 0


def _cmd_compile(args: argparse.Namespace) -> int:
    from spanstack_language import SpanstackSyntaxError, compile_source

    source = _read(args.file)
    if source is None:
        return 1
    try:
        python_source = compile_source(source, filename=args.file)
    except SpanstackSyntaxError as exc:
        for diag in exc.diagnostics:
            print(diag.render(source), file=sys.stderr)
        return 1
    if args.output:
        Path(args.output).write_text(python_source, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(python_source)
    return 0


def _balanced(text: str) -> bool:
    depth = 0
    in_string: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if in_string:
            if ch == "\\":
                i += 1
            elif ch == in_string:
                in_string = None
        elif ch in "\"'":
            in_string = ch
        elif ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        i += 1
    return depth <= 0 and in_string is None


def _cmd_repl(_args: argparse.Namespace) -> int:
    """Interactive REPL: persistent globals, multiline blocks, echo."""
    from spanstack_language import __version__
    from spanstack_language.ast_nodes import ExprStmt
    from spanstack_language.diagnostics import SpanstackSyntaxError
    from spanstack_language.interpreter import Interpreter, SpanstackRuntimeError, display
    from spanstack_language.parser import parse

    print(f"Spanstack {__version__} REPL — Build Anything. Connect Everything.")
    print("Type Spanstack code; Ctrl-D / Ctrl-C or `exit` to quit.")
    interpreter = Interpreter(filename="<repl>")
    buffer = ""
    while True:
        try:
            line = input("spanstack> " if not buffer else "    ...> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not buffer and line.strip() in {"exit", "quit"}:
            return 0
        buffer = f"{buffer}\n{line}" if buffer else line
        if not _balanced(buffer):
            continue
        source, buffer = buffer, ""
        if not source.strip():
            continue
        try:
            program = parse(source, filename="<repl>")
        except SpanstackSyntaxError as exc:
            for diag in exc.diagnostics:
                print(diag.render(source), file=sys.stderr)
            continue
        try:
            if (
                len(program.body) == 1
                and isinstance(program.body[0], ExprStmt)
                and not program.imports
            ):
                value = asyncio.run(interpreter.eval(program.body[0].expr, interpreter.globals))
                if value is not None:
                    print(display(value))
            else:
                asyncio.run(interpreter.run_program(program))
        except SpanstackRuntimeError as exc:
            print(f"runtime error: {exc}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - REPL boundary
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)


def add_language_commands(sub: argparse._SubParsersAction) -> None:
    run = sub.add_parser("run", help="Run a .spans file (calls main() if defined)")
    run.add_argument("file", help="Path to a .spans source file")
    run.add_argument("args", nargs="*", help="Arguments exposed to the program as `args`")
    run.set_defaults(func=_cmd_run)

    check = sub.add_parser("check", help="Check a .spans file (syntax, semantics, types)")
    check.add_argument("file", help="Path to a .spans source file")
    check.add_argument("--json", action="store_true", help="Emit diagnostics as JSON")
    check.set_defaults(func=_cmd_check)

    compile_cmd = sub.add_parser("compile", help="Compile a .spans file to Python source")
    compile_cmd.add_argument("file", help="Path to a .spans source file")
    compile_cmd.add_argument("-o", "--output", help="Output .py path (default: stdout)")
    compile_cmd.set_defaults(func=_cmd_compile)

    repl = sub.add_parser("repl", help="Start the interactive Spanstack REPL")
    repl.set_defaults(func=_cmd_repl)
