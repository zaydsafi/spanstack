"""Spanstack language: gradual type checking, interpreter, Python codegen.

Milestone 4.  See :mod:`spanstack_language.loader` for the main entry points
(``check_source``, ``run_source``, ``run_file``, ``load_module``,
``compile_source``) and :mod:`spanstack_language.interpreter` /
:mod:`spanstack_language.semantic` / :mod:`spanstack_language.codegen` for the
documented semantics decisions.
"""

from .diagnostics import Diagnostic, SpanstackSyntaxError
from .interpreter import SpanstackRuntimeError
from .loader import (
    check_source,
    compile_source,
    is_view_source,
    load_module,
    parse_source,
    run_file,
    run_source,
    run_source_async,
)
from .optimizer import optimize_enabled, optimize_program
from .parser import parse

__version__ = "0.23.0-alpha"

__all__ = [
    "Diagnostic",
    "SpanstackRuntimeError",
    "SpanstackSyntaxError",
    "__version__",
    "check_source",
    "compile_source",
    "is_view_source",
    "load_module",
    "optimize_enabled",
    "optimize_program",
    "parse",
    "parse_source",
    "run_file",
    "run_source",
    "run_source_async",
]
