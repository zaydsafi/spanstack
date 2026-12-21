"""Loading, checking, compiling and running Spanstack source.

Public API:

* ``check_source(source, filename)`` -> diagnostics (syntax errors become
  diagnostics, never raise).
* ``parse_source(source, filename)`` -> AST Program (raises
  ``SpanstackSyntaxError``).
* ``compile_source(source, filename)`` -> generated Python source string.
* ``run_source(source, filename, args, search_paths, main=False)`` -> dict of
  top-level names; ``run_source_async`` is the awaitable form (top-level
  ``await`` in the source is supported by both).
* ``run_file(path, args)`` -> runs a ``.spans`` file as a script: after the
  top level executes, ``main()`` is called if defined (awaited if async).
* ``load_module(path)`` -> ``SimpleNamespace`` of top-level names for use
  from Python; does *not* call ``main()``.

Import resolution order for ``import a.b`` (non-python, non-stdlib):
``a/b.spans`` relative to the importing file's directory, then each of
``search_paths``, then the current working directory.  ``import python:x``
uses importlib; ``spanstack.*`` stdlib modules win over the filesystem.
Circular filesystem imports are an error.  ``args`` is exposed to the
program as the builtin ``args`` list of strings.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import re
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from .diagnostics import Diagnostic, Span, SpanstackSyntaxError
from .interpreter import (
    Interpreter,
    SpanstackModule,
    SpanstackRuntimeError,
    _import_bindings,
    display,
)
from .optimizer import optimize_enabled, optimize_program
from .parser import parse as _parse
from .semantic import analyze
from .stdlib import get_stdlib_module

_VIEW_LINE = re.compile(
    r"^@view(?:\s+(?:[A-Za-z_][\w./-]*|\"[^\"]*\"|'[^']*')"
    r"|\s*\(\s*(?:\"[^\"]*\"|'[^']*')\s*\))?\s*$"
)

VIEW_FILE_MESSAGE = "view file: render with spanstack_mvc.ViewEngine"


def is_view_source(source: str) -> bool:
    """True when ``source`` is a ``.spans`` view (first non-empty line is
    ``@view``, optionally followed by a view name), not a program.

    Views are server-rendered pages owned by ``spanstack_mvc.ViewEngine``;
    the language checker skips them and the parser/runner refuse them with
    a clear message instead of a pile of HTML parse errors.
    """
    for line in source.splitlines():
        stripped = line.strip()
        if stripped:
            return bool(_VIEW_LINE.match(stripped))
    return False


def _raise_if_view(source: str, filename: str) -> None:
    if not is_view_source(source):
        return
    line_number = next(
        index for index, line in enumerate(source.splitlines(), start=1) if line.strip()
    )
    raise SpanstackSyntaxError(
        [
            Diagnostic(
                severity="error",
                code="SS2002",
                message=VIEW_FILE_MESSAGE,
                span=Span(filename, line_number, 1, line_number, 6),
                hint="views are pages, not programs; do not parse/run/load them",
            )
        ],
        source,
    )


def parse_source(source: str, filename: str = "<spanstack>") -> Any:
    _raise_if_view(source, filename)
    return _parse(source, filename)


def check_source(source: str, filename: str = "<spanstack>") -> list[Diagnostic]:
    """Lex/parse/semantic/type diagnostics for source; never raises.

    View sources (``@view`` first line) check clean: they are pages for
    ``spanstack_mvc.ViewEngine``, not programs.
    """
    if is_view_source(source):
        return []
    try:
        program = _parse(source, filename)
    except SpanstackSyntaxError as exc:
        seen: set[tuple[Any, ...]] = set()
        unique: list[Diagnostic] = []
        for diag in exc.diagnostics:
            span = diag.span
            key = (
                diag.severity,
                diag.code,
                diag.message,
                (span.file, span.line, span.col) if span else None,
            )
            if key not in seen:
                seen.add(key)
                unique.append(diag)
        return unique
    return analyze(program, filename)


def compile_source(source: str, filename: str = "<spanstack>", optimize: bool | None = None) -> str:
    """Compile Spanstack source to Python source (syntax errors raise).

    The AST optimizer (constant folding + dead-branch elimination) runs
    unless ``optimize=False`` or ``SPANSTACK_NO_OPTIMIZE=1``.
    """
    from .codegen import generate

    _raise_if_view(source, filename)
    program = _parse(source, filename)
    if optimize_enabled(optimize):
        program = optimize_program(program)
    return generate(program, filename)


class _ImportContext:
    """Shared module cache + circular-import stack for one top-level run."""

    def __init__(
        self,
        args: list[Any] | None,
        search_paths: list[str | Path] | None,
        debug_hook: Callable[..., Any] | None = None,
        print_fn: Callable[..., None] | None = None,
        optimize: bool | None = None,
    ) -> None:
        # The debugger steps the source as written: never optimize there.
        self.optimize = optimize_enabled(optimize) and debug_hook is None
        self.args = list(args or [])
        self.search_paths = [Path(p) for p in search_paths or []]
        self.debug_hook = debug_hook
        self.print_fn = print_fn
        self.cache: dict[Path, dict[str, Any]] = {}
        self.loading: list[Path] = []

    def resolver(self, importing_file: str) -> Any:
        async def resolve(node: Any, interpreter: Interpreter) -> dict[str, Any]:
            return await self.resolve(node, interpreter, importing_file)

        return resolve

    async def resolve(
        self, node: Any, interpreter: Interpreter, importing_file: str
    ) -> dict[str, Any]:
        path = str(getattr(node, "path", "") or "")
        names = getattr(node, "names", None)
        alias = getattr(node, "alias", None)
        is_python = bool(getattr(node, "python", False)) or path.startswith("python:")
        if is_python:
            module_name = path.removeprefix("python:")
            try:
                module = importlib.import_module(module_name)
            except ImportError as exc:
                raise SpanstackRuntimeError(
                    f"cannot import python module '{module_name}': {exc}"
                ) from exc
            return _import_bindings(module, module_name, names, alias)
        stdlib = get_stdlib_module(path)
        if stdlib is not None:
            return _import_bindings(stdlib, path, names, alias)
        module_path = self._find_module(path, importing_file)
        if module_path is None:
            raise SpanstackRuntimeError(
                f"cannot find module '{path}' "
                f"(searched relative to {importing_file}, search paths, cwd)"
            )
        namespace = await self.load_file_namespace(module_path)
        spanstack_module = SpanstackModule(path, namespace)
        return _import_bindings(spanstack_module, path, names, alias)

    def _find_module(self, path: str, importing_file: str) -> Path | None:
        if path.endswith(".spans"):
            relative = Path(path)
        else:
            relative = Path(*path.split(".")).with_suffix(".spans")
        candidates = []
        importing = Path(importing_file)
        if importing_file != "<spanstack>":
            candidates.append(importing.parent / relative)
        candidates.extend(base / relative for base in self.search_paths)
        candidates.append(Path.cwd() / relative)
        # A .py file beside the .spans files is importable via python: only;
        # filesystem Spanstack modules must be .spans.
        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()
        return None

    async def load_file_namespace(self, path: Path) -> dict[str, Any]:
        resolved = path.resolve()
        if resolved in self.cache:
            return self.cache[resolved]
        if resolved in self.loading:
            chain = " -> ".join(str(p) for p in [*self.loading, resolved])
            raise SpanstackRuntimeError(f"circular import detected: {chain}")
        self.loading.append(resolved)
        try:
            source = resolved.read_text(encoding="utf-8")
            _raise_if_view(source, str(resolved))
            program = _parse(source, str(resolved))
            if self.optimize:
                program = optimize_program(program)
            interpreter = Interpreter(
                filename=str(resolved),
                args=self.args,
                import_resolver=self.resolver(str(resolved)),
                print_fn=self.print_fn,
                debug_hook=self.debug_hook,
            )
            namespace = await _run_program(interpreter, program)
        finally:
            self.loading.pop()
        self.cache[resolved] = namespace
        return namespace


async def _run_program(interpreter: Interpreter, program: Any) -> dict[str, Any]:
    from .interpreter import _Throw

    try:
        return await interpreter.run_program(program)
    except _Throw as thrown:
        raise SpanstackRuntimeError(
            f"uncaught throw: {display(thrown.value)}", list(interpreter.frames)
        ) from None


async def _maybe_call_main(namespace: dict[str, Any]) -> None:
    main = namespace.get("main")
    if main is None:
        return
    # SpanstackFunction: async returns a coroutine (awaited here), sync runs.
    result = main()
    if inspect.isawaitable(result):
        await result


async def run_source_async(
    source: str,
    filename: str = "<spanstack>",
    args: list[Any] | None = None,
    search_paths: list[str | Path] | None = None,
    main: bool = False,
    debug_hook: Callable[..., Any] | None = None,
    print_fn: Callable[..., None] | None = None,
    optimize: bool | None = None,
) -> dict[str, Any]:
    """Run source, returning its top-level namespace dict.

    With ``main=True``, a defined ``main()`` is called afterwards (awaited
    if async) -- the script behaviour ``run_file`` uses by default.
    ``debug_hook``/``print_fn`` are forwarded to the interpreter (and to
    interpreters created for imported files); both default off.
    """
    _raise_if_view(source, filename)
    program = _parse(source, filename)
    if optimize_enabled(optimize) and debug_hook is None:
        program = optimize_program(program)
    context = _ImportContext(
        args, search_paths, debug_hook=debug_hook, print_fn=print_fn, optimize=optimize
    )
    interpreter = Interpreter(
        filename=filename,
        args=args,
        import_resolver=context.resolver(filename),
        print_fn=print_fn,
        debug_hook=debug_hook,
    )
    namespace = await _run_program(interpreter, program)
    if main:
        await _maybe_call_main(namespace)
    return namespace


def run_source(
    source: str,
    filename: str = "<spanstack>",
    args: list[Any] | None = None,
    search_paths: list[str | Path] | None = None,
    main: bool = False,
    debug_hook: Callable[..., Any] | None = None,
    print_fn: Callable[..., None] | None = None,
    optimize: bool | None = None,
) -> dict[str, Any]:
    """Synchronous wrapper around :func:`run_source_async`."""
    coro = run_source_async(
        source,
        filename,
        args,
        search_paths,
        main,
        debug_hook=debug_hook,
        print_fn=print_fn,
        optimize=optimize,
    )
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    from .interpreter import _run_sync

    return _run_sync(coro)


async def _run_file_async(
    path: str | Path,
    args: list[Any] | None,
    debug_hook: Callable[..., Any] | None = None,
    print_fn: Callable[..., None] | None = None,
    optimize: bool | None = None,
) -> dict[str, Any]:
    file_path = Path(path)
    context = _ImportContext(
        args, None, debug_hook=debug_hook, print_fn=print_fn, optimize=optimize
    )
    namespace = await context.load_file_namespace(file_path)
    await _maybe_call_main(namespace)
    return namespace


def run_file(
    path: str | Path,
    args: list[Any] | None = None,
    debug_hook: Callable[..., Any] | None = None,
    print_fn: Callable[..., None] | None = None,
    optimize: bool | None = None,
) -> dict[str, Any]:
    """Run a ``.spans`` file as a script (calls ``main()`` if defined)."""
    from .interpreter import _run_sync

    return _run_sync(
        _run_file_async(path, args, debug_hook=debug_hook, print_fn=print_fn, optimize=optimize)
    )


def load_module(path: str | Path, optimize: bool | None = None) -> SimpleNamespace:
    """Load a ``.spans`` file as a module for Python use (no ``main()``)."""
    from .interpreter import _run_sync

    context = _ImportContext(None, None, optimize=optimize)
    namespace = _run_sync(context.load_file_namespace(Path(path)))
    return SimpleNamespace(**namespace)


__all__ = [
    "VIEW_FILE_MESSAGE",
    "check_source",
    "is_view_source",
    "compile_source",
    "load_module",
    "parse_source",
    "run_file",
    "run_source",
    "run_source_async",
]
