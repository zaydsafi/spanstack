"""Gradual type representation for the Spanstack language.

Types are intentionally small: a named type with optional type arguments and
an ``optional`` flag (``T?`` / ``Optional[T]``).  There is no general union
type in Milestone 4 -- a position that could hold several unrelated types
degrades to ``Any`` (documented "union-ish via Any"), which is assignable in
both directions so gradual programs keep checking where annotations exist
and stay silent where they do not.

Assignability rules (``is_assignable(src, dst)`` -- may a ``src`` value be
used where ``dst`` is expected?):

* ``Any`` is assignable to and from everything.
* ``Int`` widens to ``Float`` (not the reverse).
* ``Null`` is assignable only to ``Null``, ``Any`` and optional types.
* A non-optional ``T`` is assignable to ``T?``; ``T?`` is *not* assignable
  to ``T`` (that is the Optional-misuse error the checker reports).
* ``List``/``Dict`` are covariant-ish: ``List[Int]`` is assignable to
  ``List[Float]`` because element assignability is checked recursively.
  This is unsound for mutation (appending a Float to a List[Int] viewed as
  List[Float]) but matches gradual-typing practice; documented limitation.
* Named (class/interface/enum/imported) types are assignable only to
  themselves, ``Any`` and their optional form here; the semantic checker
  layers class-hierarchy assignability on top via its own registry.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Type:
    """A Spanstack type: ``name[args]`` plus an optional (nullable) flag."""

    name: str
    args: tuple[Type, ...] = ()
    optional: bool = False

    def display(self) -> str:
        """Human-readable form, e.g. ``List[Int]?``."""
        text = self.name
        if self.args:
            text += "[" + ", ".join(arg.display() for arg in self.args) + "]"
        if self.optional:
            text += "?"
        return text

    __str__ = display

    def as_optional(self) -> Type:
        if self.optional or self.name in ("Any", "Null"):
            return self
        return Type(self.name, self.args, True)

    def as_required(self) -> Type:
        """The same type with the optional flag cleared."""
        return Type(self.name, self.args, False)


ANY = Type("Any")
INT = Type("Int")
FLOAT = Type("Float")
STRING = Type("String")
BOOL = Type("Bool")
NULL = Type("Null")
VOID = Type("Void")

BUILTIN_TYPE_NAMES = frozenset(
    {"Int", "Float", "String", "Bool", "Null", "Any", "Void", "List", "Dict", "Optional"}
)


def list_of(elem: Type) -> Type:
    return Type("List", (elem,))


def dict_of(key: Type, value: Type) -> Type:
    return Type("Dict", (key, value))


def from_type_expr(expr: object | None) -> Type:
    """Convert an AST ``TypeExpr`` (or ``None``) to a :class:`Type`.

    ``Optional[T]`` collapses to ``T?``; a missing annotation is ``Any``.
    Defensive against partially-shaped nodes: anything unexpected is ``Any``.
    """
    if expr is None:
        return ANY
    name = getattr(expr, "name", None)
    if not isinstance(name, str) or not name:
        return ANY
    args = tuple(from_type_expr(arg) for arg in (getattr(expr, "args", None) or ()))
    optional = bool(getattr(expr, "optional", False))
    if name == "Optional":
        inner = args[0] if args else ANY
        return inner.as_optional()
    return Type(name, args, optional)


def is_assignable(src: Type, dst: Type) -> bool:
    """True if a value of type ``src`` may be used where ``dst`` is expected."""
    if src.name == "Any" or dst.name == "Any":
        return True
    if src == dst:
        return True
    if dst.optional:
        if src.name == "Null":
            return True
        return is_assignable(src.as_required(), dst.as_required())
    if src.optional:
        return False
    if src.name == "Null":
        return dst.name == "Null"
    if src.name == "Int" and dst.name == "Float":
        return True
    if src.name != dst.name:
        return False
    if len(src.args) != len(dst.args):
        # e.g. bare List vs List[Int]: gradual, accept.
        return True
    return all(is_assignable(s, d) for s, d in zip(src.args, dst.args, strict=True))


def unify(a: Type, b: Type) -> Type:
    """Least upper bound-ish merge for ternary/match/list literals.

    Equal types stay; Int/Float widen to Float; T with Null becomes T?;
    anything else degrades to Any (no general unions in Milestone 4).
    """
    if a == b:
        return a
    if a.name == "Any" or b.name == "Any":
        return ANY
    if a.name == "Null":
        return b.as_optional()
    if b.name == "Null":
        return a.as_optional()
    if {a.name, b.name} == {"Int", "Float"} and not a.optional and not b.optional:
        return FLOAT
    if a.as_required() == b.as_required():
        return a.as_optional()
    if a.name == b.name and len(a.args) == len(b.args) and a.args:
        merged = tuple(unify(x, y) for x, y in zip(a.args, b.args, strict=True))
        return Type(a.name, merged, a.optional or b.optional)
    return ANY


__all__ = [
    "ANY",
    "BOOL",
    "BUILTIN_TYPE_NAMES",
    "FLOAT",
    "INT",
    "NULL",
    "STRING",
    "VOID",
    "Type",
    "dict_of",
    "from_type_expr",
    "is_assignable",
    "list_of",
    "unify",
]
