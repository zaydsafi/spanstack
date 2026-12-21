"""AST optimizer for the Spanstack language (Milestone 10).

Two semantics-preserving passes, applied after parsing and before the
interpreter / Python codegen consume the tree:

* **Constant folding** -- ``Binary``/``Unary``/``Ternary``/short-circuit
  expressions whose operands are all literals are evaluated at compile
  time, mirroring the interpreter's operator semantics exactly
  (``&&``/``||`` yield ``Bool``, ``+`` rejects String+non-String, ``is``
  compares primitives by type+value, ``..`` is not folded because a
  ``range`` is not a literal).  Anything that would raise at runtime
  (division by zero, ``"a" - 1``, ...) is deliberately **not** folded:
  the original node is kept so the error still happens at runtime, in
  the same place, catchable the same way.  Folding is also bounded
  (result string length / integer size / exponent) so a hostile or
  accidental ``"x" * 10**9`` cannot blow up compile time or memory.
* **Dead-branch elimination** -- ``if``/``while``/ternary with a literal
  condition keep only the taken branch; ``false && expr`` /
  ``true || expr`` drop ``expr`` unevaluated (short-circuit semantics);
  statements after ``return``/``break``/``continue``/``throw`` in the
  same block are removed.  A branch is only eliminated when its
  condition is a compile-time literal, i.e. provably side-effect free.

Short-circuit forms that still evaluate one side keep Bool semantics:
``true && expr`` becomes ``expr ? true : false`` (``expr`` evaluated
exactly once), ``false || expr`` likewise, ``null ?? expr`` becomes
``expr`` and ``<non-null literal> ?? expr`` becomes the literal.

The pass mutates the tree in place and returns it.  It is on by default;
disable per call with ``optimize=False`` on the loader entry points or
globally with the ``SPANSTACK_NO_OPTIMIZE=1`` environment variable.  The
debugger path skips optimization so breakpoints/stepping see the source
as written, and ``check_source`` never optimizes (diagnostics describe
the original program).
"""

from __future__ import annotations

import os
from dataclasses import fields, is_dataclass
from typing import Any, TypeGuard

from . import ast_nodes as A

__all__ = ["optimize_enabled", "optimize_program"]

# Bounds so folding cannot allocate unbounded memory at compile time.
_MAX_FOLDED_STRING = 100_000
_MAX_FOLDED_INT_BITS = 8192
_MAX_EXPONENT = 4096

_SCALAR_KINDS = ("int", "float", "string", "bool", "null")


def optimize_enabled(optimize: bool | None = None) -> bool:
    """Resolve the optimizer toggle: explicit arg > env > default on."""
    if optimize is not None:
        return optimize
    return os.environ.get("SPANSTACK_NO_OPTIMIZE") != "1"


def optimize_program(program: A.Program) -> A.Program:
    """Optimize a parsed program in place and return it."""
    program.body = _optimize_statements(program.body)
    return program


# -- helpers -----------------------------------------------------------------


def _is_literal(node: Any) -> TypeGuard[A.Literal]:
    return isinstance(node, A.Literal) and node.kind in _SCALAR_KINDS


def _literal(value: Any, span: Any = None) -> A.Literal | None:
    """Build a Literal for a folded value, or None if not representable."""
    if value is None:
        return A.Literal(None, "null", span=span)
    if isinstance(value, bool):
        return A.Literal(value, "bool", span=span)
    if isinstance(value, int):
        if value.bit_length() > _MAX_FOLDED_INT_BITS:
            return None
        return A.Literal(value, "int", span=span)
    if isinstance(value, float):
        return A.Literal(value, "float", span=span)
    if isinstance(value, str):
        if len(value) > _MAX_FOLDED_STRING:
            return None
        return A.Literal(value, "string", span=span)
    return None


def _truthy(value: Any) -> bool:
    return bool(value)


def _fold_binary(op: str, left: Any, right: Any) -> tuple[bool, Any]:
    """Evaluate a literal binary op with interpreter semantics.

    Returns ``(True, value)`` when foldable; ``(False, None)`` when the
    expression must stay (it would raise, is unbounded, or has no
    literal representation).
    """
    try:
        if op == "+":
            if isinstance(left, str) or isinstance(right, str):
                if isinstance(left, str) and isinstance(right, str):
                    if len(left) + len(right) > _MAX_FOLDED_STRING:
                        return False, None
                    return True, left + right
                return False, None  # runtime type error: keep node
            return True, left + right
        if op == "-":
            return True, left - right
        if op == "*":
            if (
                isinstance(left, str)
                and isinstance(right, int)
                and not isinstance(right, bool)
                and right > 0
                and len(left) * right > _MAX_FOLDED_STRING
            ):
                return False, None
            if (
                isinstance(right, str)
                and isinstance(left, int)
                and not isinstance(left, bool)
                and left > 0
                and len(right) * left > _MAX_FOLDED_STRING
            ):
                return False, None
            return True, left * right
        if op == "/":
            if right == 0:
                return False, None  # div-by-zero stays a runtime error
            return True, left / right
        if op == "//":
            if right == 0:
                return False, None
            return True, left // right
        if op == "%":
            if right == 0:
                return False, None
            return True, left % right
        if op == "**":
            if isinstance(right, int) and abs(right) > _MAX_EXPONENT:
                return False, None
            result = left**right
            if isinstance(result, complex):
                return False, None
            return True, result
        if op == "==":
            return True, left == right
        if op == "!=":
            return True, left != right
        if op == "<":
            return True, left < right
        if op == "<=":
            return True, left <= right
        if op == ">":
            return True, left > right
        if op == ">=":
            return True, left >= right
        if op == "in":
            return True, left in right
        if op == "is":
            return True, type(left) is type(right) and left == right
    except Exception:  # noqa: BLE001 - any failure means "do not fold"
        return False, None
    return False, None  # ".." and anything unknown: not folded


# -- tree rewriting ------------------------------------------------------------


def _optimize_statements(statements: list[Any]) -> list[Any]:
    out: list[Any] = []
    for stmt in statements:
        optimized = _optimize_node(stmt)
        out.append(optimized)
        if isinstance(optimized, (A.Return, A.Break, A.Continue, A.Throw)):
            break  # rest of the block is unreachable
    return out


def _optimize_children(node: Any) -> None:
    """Recursively optimize every child node field of ``node`` in place."""
    for f in fields(node):
        if f.name == "span":
            continue
        value = getattr(node, f.name)
        setattr(node, f.name, _optimize_value(value))


def _optimize_value(value: Any) -> Any:
    if isinstance(value, A.Block):
        value.statements = _optimize_statements(value.statements)
        return value
    if isinstance(value, A.Node):
        return _optimize_node(value)
    if isinstance(value, list):
        return [_optimize_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_optimize_value(item) for item in value)
    return value


def _optimize_node(node: Any) -> Any:
    if not is_dataclass(node):
        return node
    # Dead-branch elimination first (condition must be a literal after
    # folding its own children, so optimize the condition subtree).
    if isinstance(node, A.If):
        node.cond = _optimize_node(node.cond)
        if _is_literal(node.cond):
            if _truthy(node.cond.value):
                branch: Any = node.then_branch
            else:
                branch = node.else_branch
            if branch is None:
                return A.Block([], span=node.span)
            return _optimize_node(branch)
        node.then_branch = _optimize_value(node.then_branch)
        if node.else_branch is not None:
            node.else_branch = _optimize_node(node.else_branch)
        return node
    if isinstance(node, A.While):
        node.cond = _optimize_node(node.cond)
        if _is_literal(node.cond) and not _truthy(node.cond.value):
            return A.Block([], span=node.span)
        node.body = _optimize_value(node.body)
        return node
    if isinstance(node, A.Block):
        node.statements = _optimize_statements(node.statements)
        return node

    _optimize_children(node)

    if isinstance(node, A.Binary):
        return _fold_binary_node(node)
    if isinstance(node, A.Unary) and _is_literal(node.operand):
        value = node.operand.value
        try:
            if node.op in ("!", "not"):
                folded = _literal(not _truthy(value), node.span)
            elif node.op == "-":
                folded = _literal(-value, node.span)
            elif node.op == "+":
                folded = _literal(+value, node.span)
            else:
                folded = None
        except Exception:  # noqa: BLE001 - keep the node on any failure
            folded = None
        return folded if folded is not None else node
    if isinstance(node, A.Ternary) and _is_literal(node.cond):
        return node.then_expr if _truthy(node.cond.value) else node.else_expr
    if isinstance(node, A.InterpolatedString):
        return _fold_interpolated(node)
    return node


def _fold_binary_node(node: A.Binary) -> Any:
    op = node.op
    left, right = node.left, node.right
    if op in ("&&", "and"):
        if _is_literal(left):
            if not _truthy(left.value):
                return A.Literal(False, "bool", span=node.span)
            # true && expr  ==  expr ? true : false (expr evaluated once)
            if _is_literal(right):
                return A.Literal(_truthy(right.value), "bool", span=node.span)
            return A.Ternary(
                right,
                A.Literal(True, "bool", span=node.span),
                A.Literal(False, "bool", span=node.span),
                span=node.span,
            )
        return node
    if op in ("||", "or"):
        if _is_literal(left):
            if _truthy(left.value):
                return A.Literal(True, "bool", span=node.span)
            if _is_literal(right):
                return A.Literal(_truthy(right.value), "bool", span=node.span)
            return A.Ternary(
                right,
                A.Literal(True, "bool", span=node.span),
                A.Literal(False, "bool", span=node.span),
                span=node.span,
            )
        return node
    if op == "??":
        if _is_literal(left):
            return right if left.value is None else left
        return node
    if _is_literal(left) and _is_literal(right):
        ok, value = _fold_binary(op, left.value, right.value)
        if ok:
            folded = _literal(value, node.span)
            if folded is not None:
                return folded
    return node


def _fold_interpolated(node: A.InterpolatedString) -> Any:
    """Merge literal parts of an interpolated string when all are known."""
    from .interpreter import display

    chunks: list[str] = []
    for part in node.parts or []:
        if isinstance(part, str):
            chunks.append(part)
        elif _is_literal(part):
            chunks.append(display(part.value))
        else:
            return node
    text = "".join(chunks)
    folded = _literal(text, node.span)
    return folded if folded is not None else node
