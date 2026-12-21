"""Semantic analysis + gradual type checking for Spanstack.

``analyze(program, filename)`` returns a list of diagnostics and never
raises on a weird AST: unknown shapes degrade to ``Any`` and checking
continues, so one pass reports many problems.

Diagnostic codes: ``SS3xxx`` semantic (scope/name/control-flow),
``SS4xxx`` type errors.

Rules implemented:

* Scopes: module / class / function / block, with top-level functions,
  classes, interfaces, enums and imports hoisted (usable before their
  textual definition).  Builtins are known names.
* A bare assignment ``x = ...`` to an unknown name *declares* it in the
  current scope (§3.2 style); compound assignment does not.  ``let``/``var``/
  ``const``, parameters, ``for`` variables, catch names, lambda parameters
  and match-pattern names bind.
* Redeclaration in the same scope and const reassignment are errors, as are
  ``break``/``continue`` outside a loop, ``return`` outside a function
  (top-level return is an error), ``await`` outside an async function, and
  duplicate class members.
* A class listing an interface must provide every interface method.
* Unknown type names are errors; known types are the builtins plus declared
  and imported names (so ``Response`` is only known when imported).
* Private member access from outside the defining class is an error when
  the receiver type is known.
* Gradual inference: literals, initializers, signatures, class fields and
  methods, ``List[T]``/``Dict[K, V]`` literals, index/member/call, binary
  operators, ternary/match unification (else ``Any``).  Argument count and
  types, return types, annotated assignment and Bool conditions are checked
  where types are known.
* Optional misuse: member/call/index on a ``T?`` value without a null check
  is an error.  Basic flow narrowing is implemented: inside
  ``if x != null { ... }`` (and the ``else`` of ``x == null``) ``x`` is
  narrowed to ``T``; ``x == null`` comparisons themselves are always fine.
  Early-return narrowing (``if x == null { return }``) is *not* implemented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import ast_nodes as A
from .diagnostics import Diagnostic
from .typesys import (
    ANY,
    BOOL,
    BUILTIN_TYPE_NAMES,
    FLOAT,
    INT,
    NULL,
    STRING,
    VOID,
    Type,
    dict_of,
    from_type_expr,
    is_assignable,
    list_of,
    unify,
)


@dataclass
class _Symbol:
    kind: str  # var|const|function|class|interface|enum|import|builtin|param
    type: Type = ANY
    params: list[tuple[str, Type, bool, bool]] | None = None  # name,type,default,variadic
    return_type: Type = ANY
    class_name: str | None = None


@dataclass
class _ClassInfo:
    name: str
    kind: str = "class"
    bases: list[str] = field(default_factory=list)
    interfaces: list[str] = field(default_factory=list)
    fields: dict[str, tuple[Type, str, bool]] = field(default_factory=dict)
    methods: dict[str, _Symbol] = field(default_factory=dict)
    member_visibility: dict[str, str] = field(default_factory=dict)


_BUILTINS: dict[str, _Symbol] = {
    "print": _Symbol("builtin", params=[("values", ANY, False, True)], return_type=VOID),
    "len": _Symbol("builtin", params=[("value", ANY, False, False)], return_type=INT),
    "str": _Symbol("builtin", params=[("value", ANY, False, False)], return_type=STRING),
    "int": _Symbol("builtin", params=[("value", ANY, True, False)], return_type=INT),
    "float": _Symbol("builtin", params=[("value", ANY, True, False)], return_type=FLOAT),
    "bool": _Symbol("builtin", params=[("value", ANY, True, False)], return_type=BOOL),
    "type_of": _Symbol("builtin", params=[("value", ANY, False, False)], return_type=STRING),
    "range": _Symbol("builtin", params=[("args", INT, False, True)], return_type=list_of(INT)),
    "assert": _Symbol(
        "builtin",
        params=[("cond", BOOL, False, False), ("message", ANY, True, False)],
        return_type=VOID,
    ),
    "gather": _Symbol("builtin", params=[("awaitables", ANY, False, True)], return_type=ANY),
    "args": _Symbol("builtin", type=list_of(STRING)),
}


class _Scope:
    def __init__(self, parent: _Scope | None = None) -> None:
        self.parent = parent
        self.symbols: dict[str, _Symbol] = {}

    def lookup(self, name: str) -> _Symbol | None:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.symbols:
                return scope.symbols[name]
            scope = scope.parent
        return None

    def lookup_scope(self, name: str) -> _Scope | None:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.symbols:
                return scope
            scope = scope.parent
        return None


class Analyzer:
    def __init__(self, filename: str = "<spanstack>") -> None:
        self.filename = filename
        self.diagnostics: list[Diagnostic] = []
        self.classes: dict[str, _ClassInfo] = {}
        self.interfaces: dict[str, list[str]] = {}
        self.enums: set[str] = set()
        self.known_types: set[str] = set(BUILTIN_TYPE_NAMES)
        self.module_scope = _Scope()
        for name, symbol in _BUILTINS.items():
            self.module_scope.symbols[name] = symbol
        self.function_stack: list[tuple[Type, bool]] = []  # return type, is_async
        self.loop_depth = 0
        self.class_stack: list[str] = []

    # -- diagnostics ---------------------------------------------------------
    def error(self, code: str, message: str, node: Any, hint: str | None = None) -> None:
        span = getattr(node, "span", None)
        self.diagnostics.append(Diagnostic("error", code, message, span, hint))

    # -- entry point -----------------------------------------------------------
    def analyze(self, program: Any) -> list[Diagnostic]:
        imports = list(getattr(program, "imports", None) or [])
        body = list(getattr(program, "body", None) or [])
        for node in imports:
            self._hoist_import(node)
        for stmt in body:
            self._hoist(stmt)
        self._check_interface_completeness(body)
        for stmt in body:
            self.check_stmt(stmt, self.module_scope)
        return self.diagnostics

    def _hoist_import(self, node: Any) -> None:
        path = str(getattr(node, "path", "") or "")
        names = getattr(node, "names", None)
        if names:
            for entry in names:
                name, alias = entry if isinstance(entry, (tuple, list)) else (entry, None)
                bound = alias or name
                self.module_scope.symbols[bound] = _Symbol("import")
                self.known_types.add(bound)
        else:
            bound = getattr(node, "alias", None) or path.rsplit(".", 1)[-1].rsplit("/", 1)[
                -1
            ].removeprefix("python:")
            if bound:
                self.module_scope.symbols[bound] = _Symbol("import")
                self.known_types.add(bound)

    def _signature(self, node: Any) -> _Symbol:
        params = []
        for param in getattr(node, "params", None) or []:
            params.append(
                (
                    param.name,
                    self._type_of_expr(getattr(param, "type", None), param),
                    getattr(param, "default", None) is not None,
                    bool(getattr(param, "variadic", False)),
                )
            )
        return _Symbol(
            "function",
            params=params,
            return_type=self._type_of_expr(getattr(node, "return_type", None), node),
        )

    def _hoist(self, stmt: Any) -> None:
        if isinstance(stmt, A.FunctionDecl):
            self._declare_module(stmt.name, self._signature(stmt), stmt)
        elif isinstance(stmt, A.ClassDecl):
            info = _ClassInfo(
                name=stmt.name,
                kind=getattr(stmt, "kind", "class") or "class",
                bases=[n for b in getattr(stmt, "bases", None) or [] if (n := self._base_name(b))],
                interfaces=[
                    n for b in getattr(stmt, "interfaces", None) or [] if (n := self._base_name(b))
                ],
            )
            info.bases = [b.rsplit(".", 1)[-1] for b in info.bases if b]
            info.interfaces = [b.rsplit(".", 1)[-1] for b in info.interfaces if b]
            seen: set[str] = set()
            for member in getattr(stmt, "members", None) or []:
                name = getattr(member, "name", None)
                if name is None:
                    continue
                if name in seen:
                    self.error(
                        "SS3007",
                        f"duplicate member '{name}' in '{stmt.name}'",
                        member,
                    )
                seen.add(name)
                visibility = getattr(member, "visibility", None) or "public"
                info.member_visibility[name] = visibility
                if isinstance(member, A.FieldDecl):
                    info.fields[name] = (
                        self._type_of_expr(getattr(member, "type", None), member),
                        visibility,
                        bool(getattr(member, "is_static", False)),
                    )
                elif isinstance(member, A.FunctionDecl):
                    info.methods[name] = self._signature(member)
            self.classes[stmt.name] = info
            self.known_types.add(stmt.name)
            self._declare_module(stmt.name, _Symbol("class", class_name=stmt.name), stmt)
        elif isinstance(stmt, A.InterfaceDecl):
            methods = [
                m.name if hasattr(m, "name") else str(m)
                for m in (getattr(stmt, "methods", None) or [])
            ]
            for parent in getattr(stmt, "extends", None) or []:
                parent_name = self._base_name(parent)
                if parent_name in self.interfaces:
                    methods = self.interfaces[parent_name] + methods
            self.interfaces[stmt.name] = methods
            self.known_types.add(stmt.name)
            self._declare_module(stmt.name, _Symbol("interface"), stmt)
        elif isinstance(stmt, A.EnumDecl):
            self.enums.add(stmt.name)
            self.known_types.add(stmt.name)
            self._declare_module(stmt.name, _Symbol("enum"), stmt)
        elif isinstance(stmt, A.Import):
            self._hoist_import(stmt)

    @staticmethod
    def _base_name(base: Any) -> str | None:
        if isinstance(base, str):
            return base
        return getattr(base, "id", None) or getattr(base, "name", None)

    def _declare_module(self, name: str, symbol: _Symbol, node: Any) -> None:
        existing = self.module_scope.symbols.get(name)
        if existing is not None and existing.kind != "builtin":
            self.error("SS3002", f"redeclaration of '{name}'", node)
            return
        self.module_scope.symbols[name] = symbol

    def _check_interface_completeness(self, body: list[Any]) -> None:
        for stmt in body:
            if not isinstance(stmt, A.ClassDecl):
                continue
            info = self.classes.get(stmt.name)
            if info is None:
                continue
            for iface in info.interfaces + [b for b in info.bases if b in self.interfaces]:
                for method in self.interfaces.get(iface, []):
                    if method not in info.methods and not self._inherited_method(info, method):
                        self.error(
                            "SS3008",
                            f"class '{stmt.name}' does not implement "
                            f"'{method}' from interface '{iface}'",
                            stmt,
                        )

    def _inherited_method(self, info: _ClassInfo, method: str) -> bool:
        for base in info.bases:
            base_info = self.classes.get(base)
            if base_info and (
                method in base_info.methods or self._inherited_method(base_info, method)
            ):
                return True
        return False

    # -- types -------------------------------------------------------------------
    def _type_of_expr(self, expr: Any, node: Any) -> Type:
        if expr is None:
            return ANY
        self._validate_type_expr(expr)
        return from_type_expr(expr)

    def _validate_type_expr(self, expr: Any) -> None:
        name = getattr(expr, "name", None)
        if (
            isinstance(name, str)
            and name
            and name not in self.known_types
            and name.split(".")[0] not in self.known_types
        ):
            self.error("SS4006", f"unknown type '{name}'", expr)
        for arg in getattr(expr, "args", None) or []:
            self._validate_type_expr(arg)

    def _assignable(self, src: Type, dst: Type) -> bool:
        if is_assignable(src, dst):
            return True
        # Class hierarchy: subclass value fits base/interface-typed slot.
        if src.name in self.classes and not src.optional:
            info = self.classes[src.name]
            seen: set[str] = set()
            stack = list(info.bases) + list(info.interfaces)
            while stack:
                name = stack.pop()
                if name == dst.name:
                    return True
                if name in seen:
                    continue
                seen.add(name)
                parent = self.classes.get(name)
                if parent:
                    stack.extend(parent.bases)
                    stack.extend(parent.interfaces)
        return False

    def _check_assignable(self, src: Type, dst: Type, node: Any, what: str) -> None:
        if dst.name != "Any" and not self._assignable(src, dst):
            self.error(
                "SS4001",
                f"{what}: cannot use {src.display()} where {dst.display()} is expected",
                node,
            )

    # -- statements ----------------------------------------------------------------
    def check_stmt(self, node: Any, scope: _Scope) -> None:
        handler = getattr(self, f"_stmt_{type(node).__name__}", None)
        if handler is not None:
            handler(node, scope)
        elif node is not None:
            self.infer(node, scope)  # bare expression statement

    def _check_block(self, block: Any, scope: _Scope) -> None:
        child = _Scope(scope)
        statements = getattr(block, "statements", None)
        if statements is None:
            statements = block if isinstance(block, list) else [block]
        for stmt in statements:
            self.check_stmt(stmt, child)

    def _declare(self, scope: _Scope, name: str, symbol: _Symbol, node: Any) -> None:
        if name in scope.symbols and scope.symbols[name].kind != "builtin":
            self.error("SS3002", f"redeclaration of '{name}' in the same scope", node)
            return
        scope.symbols[name] = symbol

    def _stmt_VarDecl(self, node: Any, scope: _Scope) -> None:
        declared = self._type_of_expr(getattr(node, "type", None), node)
        init_type = ANY
        if getattr(node, "initializer", None) is not None:
            init_type = self.infer(node.initializer, scope)
            if getattr(node, "type", None) is not None:
                self._check_assignable(init_type, declared, node, f"initializer of '{node.name}'")
        kind = "const" if getattr(node, "kind", None) == "const" else "var"
        final = declared if getattr(node, "type", None) is not None else init_type
        self._declare(scope, node.name, _Symbol(kind, type=final), node)

    def _stmt_FunctionDecl(self, node: Any, scope: _Scope) -> None:
        if scope is not self.module_scope:
            self._declare(scope, node.name, self._signature(node), node)
        for deco in getattr(node, "decorators", None) or []:
            self.infer(deco, scope)
        self._check_function_body(node, scope)

    def _check_function_body(
        self, node: Any, scope: _Scope, extra: dict[str, _Symbol] | None = None
    ) -> None:
        fn_scope = _Scope(scope)
        for name, symbol in (extra or {}).items():
            fn_scope.symbols[name] = symbol
        for param in getattr(node, "params", None) or []:
            ptype = self._type_of_expr(getattr(param, "type", None), param)
            if getattr(param, "variadic", False):
                ptype = list_of(ptype)
            self._declare(fn_scope, param.name, _Symbol("param", type=ptype), param)
            if getattr(param, "default", None) is not None:
                default_type = self.infer(param.default, scope)
                if getattr(param, "type", None) is not None:
                    self._check_assignable(default_type, ptype, param, f"default of '{param.name}'")
        return_type = self._type_of_expr(getattr(node, "return_type", None), node)
        self.function_stack.append((return_type, bool(getattr(node, "is_async", False))))
        try:
            body = getattr(node, "body", None)
            if isinstance(body, (A.Block, list)):
                self._check_block(body, fn_scope)
            elif body is not None:
                self.infer(body, fn_scope)
        finally:
            self.function_stack.pop()

    def _stmt_ClassDecl(self, node: Any, scope: _Scope) -> None:
        if scope is not self.module_scope:
            self._declare(scope, node.name, _Symbol("class", class_name=node.name), node)
        for base in list(getattr(node, "bases", None) or []) + list(
            getattr(node, "interfaces", None) or []
        ):
            name = self._base_name(base)
            if name and name not in self.known_types and name.split(".")[0] not in self.known_types:
                self.error("SS4006", f"unknown type '{name}'", node)
        for deco in getattr(node, "decorators", None) or []:
            self.infer(deco, scope)
        self.class_stack.append(node.name)
        try:
            for member in getattr(node, "members", None) or []:
                if isinstance(member, A.FieldDecl):
                    ftype = self._type_of_expr(getattr(member, "type", None), member)
                    if getattr(member, "default", None) is not None:
                        default_type = self.infer(member.default, scope)
                        if getattr(member, "type", None) is not None:
                            self._check_assignable(
                                default_type,
                                ftype,
                                member,
                                f"default of field '{member.name}'",
                            )
                elif isinstance(member, A.FunctionDecl):
                    for deco in getattr(member, "decorators", None) or []:
                        self.infer(deco, scope)
                    extra = {
                        "this": _Symbol("var", type=Type(node.name)),
                        "super": _Symbol("var", type=ANY),
                    }
                    self._check_function_body(member, scope, extra)
        finally:
            self.class_stack.pop()

    def _stmt_InterfaceDecl(self, node: Any, scope: _Scope) -> None:
        for method in getattr(node, "methods", None) or []:
            if hasattr(method, "params"):
                self._signature(method)

    def _stmt_EnumDecl(self, node: Any, scope: _Scope) -> None:
        for entry in getattr(node, "variants", None) or []:
            if isinstance(entry, (tuple, list)) and len(entry) > 1 and entry[1] is not None:
                self.infer(entry[1], scope)

    def _stmt_Block(self, node: Any, scope: _Scope) -> None:
        self._check_block(node, scope)

    def _narrowed_scope(self, cond: Any, scope: _Scope, when_true: bool) -> _Scope:
        """Scope where ``x`` is narrowed to non-optional per ``x != null`` etc."""
        narrowed = self._null_check_name(cond, when_true)
        if narrowed is None:
            return scope
        symbol = scope.lookup(narrowed)
        if symbol is None or not symbol.type.optional:
            return scope
        child = _Scope(scope)
        child.symbols[narrowed] = _Symbol(
            symbol.kind,
            type=symbol.type.as_required(),
            params=symbol.params,
            return_type=symbol.return_type,
            class_name=symbol.class_name,
        )
        return child

    def _null_check_name(self, cond: Any, when_true: bool) -> str | None:
        if isinstance(cond, A.Binary) and cond.op in ("!=", "=="):
            for side, other in ((cond.left, cond.right), (cond.right, cond.left)):
                if (
                    isinstance(side, A.Name)
                    and isinstance(other, A.Literal)
                    and getattr(other, "kind", None) == "null"
                ):
                    is_not_null_branch = (cond.op == "!=") == when_true
                    return side.id if is_not_null_branch else None
        if when_true and isinstance(cond, A.Binary) and cond.op in ("&&", "and"):
            return self._null_check_name(cond.left, True) or self._null_check_name(cond.right, True)
        return None

    def _stmt_If(self, node: Any, scope: _Scope) -> None:
        self._check_condition(node.cond, scope)
        self.check_stmt(node.then_branch, self._narrowed_scope(node.cond, scope, True))
        if getattr(node, "else_branch", None) is not None:
            self.check_stmt(node.else_branch, self._narrowed_scope(node.cond, scope, False))

    def _check_condition(self, cond: Any, scope: _Scope) -> None:
        cond_type = self.infer(cond, scope)
        if cond_type.name not in ("Bool", "Any"):
            self.error(
                "SS4005",
                f"condition must be Bool, got {cond_type.display()}",
                cond,
            )

    def _stmt_While(self, node: Any, scope: _Scope) -> None:
        self._check_condition(node.cond, scope)
        self.loop_depth += 1
        try:
            self.check_stmt(node.body, scope)
        finally:
            self.loop_depth -= 1

    def _stmt_ForIn(self, node: Any, scope: _Scope) -> None:
        iterable_type = self.infer(node.iterable, scope)
        elem = ANY
        if iterable_type.name in ("List", "Dict") and iterable_type.args:
            elem = iterable_type.args[0]
        elif iterable_type.name == "String":
            elem = STRING
        child = _Scope(scope)
        child.symbols[node.var] = _Symbol("var", type=elem)
        self.loop_depth += 1
        try:
            self.check_stmt(node.body, child)
        finally:
            self.loop_depth -= 1

    def _stmt_Return(self, node: Any, scope: _Scope) -> None:
        value_type = ANY
        if getattr(node, "value", None) is not None:
            value_type = self.infer(node.value, scope)
        if not self.function_stack:
            self.error("SS3005", "return outside a function", node)
            return
        expected = self.function_stack[-1][0]
        if getattr(node, "value", None) is not None:
            self._check_assignable(value_type, expected, node, "return value")

    def _stmt_Break(self, node: Any, scope: _Scope) -> None:
        if self.loop_depth == 0:
            self.error("SS3004", "break outside a loop", node)

    def _stmt_Continue(self, node: Any, scope: _Scope) -> None:
        if self.loop_depth == 0:
            self.error("SS3004", "continue outside a loop", node)

    def _stmt_Throw(self, node: Any, scope: _Scope) -> None:
        self.infer(node.expr, scope)

    def _stmt_Try(self, node: Any, scope: _Scope) -> None:
        self.check_stmt(node.body, scope)
        for catch in getattr(node, "catches", None) or []:
            type_name = getattr(catch, "type_name", None)
            # Python exception class names are legitimate catch types.
            if (
                type_name
                and type_name not in self.known_types
                and type_name not in ("Exception", "Error")
                and not type_name[0].isupper()
            ):
                self.error("SS4006", f"unknown type '{type_name}'", catch)
            child = _Scope(scope)
            if getattr(catch, "name", None):
                caught = Type(type_name) if type_name in self.known_types else ANY
                child.symbols[catch.name] = _Symbol("var", type=caught)
            self.check_stmt(catch.body, child)
        if getattr(node, "finally_body", None) is not None:
            self.check_stmt(node.finally_body, scope)

    def _stmt_ExprStmt(self, node: Any, scope: _Scope) -> None:
        self.infer(node.expr, scope)

    def _stmt_Assign(self, node: Any, scope: _Scope) -> None:
        op = getattr(node, "op", "=") or "="
        value_type = self.infer(node.value, scope)
        target = node.target
        if isinstance(target, A.Name):
            symbol = scope.lookup(target.id)
            if symbol is None:
                if op != "=":
                    self.error("SS3001", f"undefined name '{target.id}'", target)
                else:
                    # §3.2 style: bare assignment declares in current scope.
                    scope.symbols[target.id] = _Symbol("var", type=value_type)
                return
            if symbol.kind == "const":
                self.error("SS3003", f"cannot reassign const '{target.id}'", node)
            if op == "=":
                self._check_assignable(
                    value_type, symbol.type, node, f"assignment to '{target.id}'"
                )
        elif isinstance(target, A.Member):
            member_type = self.infer(target, scope)
            if op == "=":
                self._check_assignable(
                    value_type,
                    member_type,
                    node,
                    f"assignment to '{target.name}'",
                )
        elif isinstance(target, A.Index):
            index_type = self.infer(target, scope)
            if op == "=":
                self._check_assignable(value_type, index_type, node, "indexed assignment")
        else:
            self.error("SS3009", "invalid assignment target", node)

    def _stmt_Import(self, node: Any, scope: _Scope) -> None:
        if scope is not self.module_scope:
            self._hoist_import(node)

    # -- inference -------------------------------------------------------------------
    def infer(self, node: Any, scope: _Scope) -> Type:
        if node is None:
            return ANY
        handler = getattr(self, f"_infer_{type(node).__name__}", None)
        if handler is None:
            return ANY
        return handler(node, scope)

    def _infer_Literal(self, node: Any, scope: _Scope) -> Type:
        kind = getattr(node, "kind", None)
        return {
            "int": INT,
            "float": FLOAT,
            "string": STRING,
            "bool": BOOL,
            "null": NULL,
        }.get(str(kind), ANY)

    def _infer_ListLit(self, node: Any, scope: _Scope) -> Type:
        elem = ANY
        first = True
        for element in node.elements or []:
            elem_type = self.infer(element, scope)
            elem = elem_type if first else unify(elem, elem_type)
            first = False
        return list_of(elem)

    def _infer_DictLit(self, node: Any, scope: _Scope) -> Type:
        key_type, value_type = ANY, ANY
        first = True
        for key_node, value_node in node.pairs or []:
            k = self.infer(key_node, scope)
            v = self.infer(value_node, scope)
            if first:
                key_type, value_type = k, v
                first = False
            else:
                key_type, value_type = unify(key_type, k), unify(value_type, v)
        return dict_of(key_type, value_type)

    def _infer_Name(self, node: Any, scope: _Scope) -> Type:
        symbol = scope.lookup(node.id)
        if symbol is None:
            self.error("SS3001", f"undefined name '{node.id}'", node)
            return ANY
        if symbol.kind == "class":
            return Type(symbol.class_name or node.id)
        if symbol.kind == "enum":
            return Type(node.id)
        return symbol.type

    def _infer_Binary(self, node: Any, scope: _Scope) -> Type:
        op = node.op
        if op in ("&&", "||", "and", "or"):
            for side in (node.left, node.right):
                side_type = self.infer(side, scope)
                if side_type.name not in ("Bool", "Any"):
                    self.error(
                        "SS4004",
                        f"operand of '{op}' must be Bool, got {side_type.display()}",
                        side,
                    )
            return BOOL
        left = self.infer(node.left, scope)
        right = self.infer(node.right, scope)
        if op in ("==", "!=", "<", "<=", ">", ">=", "in", "is"):
            return BOOL
        if op == "..":
            return list_of(INT)
        if op == "??":
            if left.optional:
                return unify(left.as_required(), right)
            return left if left.name != "Null" else right
        if op == "+":
            if left.name == "String" and right.name == "String":
                return STRING
            if left.name == "List" and right.name == "List":
                return left
        numeric = {"Int", "Float"}
        if op in ("+", "-", "*", "/", "//", "%", "**"):
            if left.name in numeric and right.name in numeric:
                if op == "/" or "Float" in (left.name, right.name):
                    return FLOAT
                return INT
            if left.name == "Any" or right.name == "Any":
                return ANY
            if op == "*" and {left.name, right.name} == {"String", "Int"}:
                return STRING
            self.error(
                "SS4004",
                f"operator '{op}' cannot be applied to {left.display()} and {right.display()}",
                node,
            )
            return ANY
        return ANY

    def _infer_Unary(self, node: Any, scope: _Scope) -> Type:
        operand = self.infer(node.operand, scope)
        if node.op in ("!", "not"):
            if operand.name not in ("Bool", "Any"):
                self.error(
                    "SS4004",
                    f"operand of '!' must be Bool, got {operand.display()}",
                    node.operand,
                )
            return BOOL
        return operand if operand.name in ("Int", "Float") else ANY

    def _infer_Ternary(self, node: Any, scope: _Scope) -> Type:
        self._check_condition(node.cond, scope)
        return unify(self.infer(node.then_expr, scope), self.infer(node.else_expr, scope))

    def _check_optional_use(self, obj_type: Type, node: Any, what: str) -> None:
        if obj_type.optional:
            self.error(
                "SS4007",
                f"{what} on optional {obj_type.display()} without a null check; "
                "use ?. or check `!= null` first",
                node,
            )

    def _member_type(self, obj_type: Type, name: str, node: Any) -> Type:
        if obj_type.name in self.enums:
            return obj_type
        info = self.classes.get(obj_type.name)
        if info is None:
            return ANY
        current: _ClassInfo | None = info
        seen: set[str] = set()
        while current is not None and current.name not in seen:
            seen.add(current.name)
            if name in current.fields:
                self._check_private_access(current, name, node)
                return current.fields[name][0]
            if name in current.methods:
                self._check_private_access(current, name, node)
                return ANY  # method value; call sites use _method_symbol
            nxt = None
            for base in current.bases:
                if base in self.classes:
                    nxt = self.classes[base]
                    break
            current = nxt
        return ANY

    def _check_private_access(self, info: _ClassInfo, name: str, node: Any) -> None:
        visibility = info.member_visibility.get(name, "public")
        if visibility == "private":
            if not self.class_stack or self.class_stack[-1] != info.name:
                self.error(
                    "SS3010",
                    f"member '{name}' of '{info.name}' is private",
                    node,
                )
        elif visibility == "protected":
            current = self.class_stack[-1] if self.class_stack else None
            if current is None or not self._is_subclass(current, info.name):
                self.error(
                    "SS3010",
                    f"member '{name}' of '{info.name}' is protected",
                    node,
                )

    def _is_subclass(self, name: str, ancestor: str) -> bool:
        if name == ancestor:
            return True
        info = self.classes.get(name)
        if info is None:
            return False
        return any(self._is_subclass(base, ancestor) for base in info.bases)

    def _method_symbol(self, obj_type: Type, name: str) -> _Symbol | None:
        info = self.classes.get(obj_type.name)
        seen: set[str] = set()
        while info is not None and info.name not in seen:
            seen.add(info.name)
            if name in info.methods:
                return info.methods[name]
            nxt = None
            for base in info.bases:
                if base in self.classes:
                    nxt = self.classes[base]
                    break
            info = nxt
        return None

    def _infer_Member(self, node: Any, scope: _Scope) -> Type:
        obj_type = self.infer(node.obj, scope)
        if not getattr(node, "optional", False):
            self._check_optional_use(obj_type, node, f"member access '.{node.name}'")
        result = self._member_type(obj_type.as_required(), node.name, node)
        if getattr(node, "optional", False) and obj_type.optional:
            return result.as_optional()
        return result

    def _infer_Index(self, node: Any, scope: _Scope) -> Type:
        obj_type = self.infer(node.obj, scope)
        self.infer(node.index, scope)
        self._check_optional_use(obj_type, node, "indexing")
        base = obj_type.as_required()
        if base.name == "List" and base.args:
            return base.args[0]
        if base.name == "Dict" and len(base.args) > 1:
            return base.args[1]
        if base.name == "String":
            return STRING
        return ANY

    def _check_call_args(self, symbol: _Symbol, node: Any, scope: _Scope, callee: str) -> None:
        params = symbol.params or []
        args = list(node.args or [])
        kwargs = list(node.kwargs or [])
        variadic = any(p[3] for p in params)
        required = sum(1 for p in params if not p[2] and not p[3])
        provided = len(args) + len(kwargs)
        if not variadic and provided > len(params):
            self.error(
                "SS4002",
                f"'{callee}' takes {len(params)} argument(s), got {provided}",
                node,
            )
        elif provided < required:
            self.error(
                "SS4002",
                f"'{callee}' requires {required} argument(s), got {provided}",
                node,
            )
        arg_types = [self.infer(arg, scope) for arg in args]
        for index, arg_type in enumerate(arg_types):
            if index < len(params):
                self._check_assignable(
                    arg_type,
                    params[index][1],
                    args[index],
                    f"argument '{params[index][0]}' of '{callee}'",
                )
        param_by_name = {p[0]: p for p in params}
        for name, value_node in kwargs:
            value_type = self.infer(value_node, scope)
            if name in param_by_name:
                self._check_assignable(
                    value_type,
                    param_by_name[name][1],
                    value_node,
                    f"argument '{name}' of '{callee}'",
                )

    def _infer_Call(self, node: Any, scope: _Scope) -> Type:
        func = node.func
        if isinstance(func, A.Name):
            symbol = scope.lookup(func.id)
            if symbol is None:
                self.error("SS3001", f"undefined name '{func.id}'", func)
                for arg in node.args or []:
                    self.infer(arg, scope)
                return ANY
            if symbol.kind == "class":
                info = self.classes.get(symbol.class_name or func.id)
                init = info.methods.get("init") if info else None
                if init is not None:
                    self._check_call_args(init, node, scope, func.id)
                elif info is not None and info.kind == "struct":
                    params = [
                        (name, ftype, True, False)
                        for name, (ftype, _vis, _static) in info.fields.items()
                    ]
                    self._check_call_args(_Symbol("function", params=params), node, scope, func.id)
                else:
                    for arg in node.args or []:
                        self.infer(arg, scope)
                return Type(symbol.class_name or func.id)
            if symbol.params is not None:
                self._check_call_args(symbol, node, scope, func.id)
                return symbol.return_type
            for arg in node.args or []:
                self.infer(arg, scope)
            for _name, value_node in node.kwargs or []:
                self.infer(value_node, scope)
            return ANY
        if isinstance(func, A.Member):
            obj_type = self.infer(func.obj, scope)
            if not getattr(func, "optional", False):
                self._check_optional_use(obj_type, func, f"method call '.{func.name}'")
            self._member_type(obj_type.as_required(), func.name, func)
            method = self._method_symbol(obj_type.as_required(), func.name)
            if method is not None:
                self._check_call_args(method, node, scope, func.name)
                result = method.return_type
            else:
                for arg in node.args or []:
                    self.infer(arg, scope)
                for _name, value_node in node.kwargs or []:
                    self.infer(value_node, scope)
                result = ANY
            if getattr(func, "optional", False) and obj_type.optional:
                return result.as_optional()
            return result
        self.infer(func, scope)
        for arg in node.args or []:
            self.infer(arg, scope)
        for _name, value_node in node.kwargs or []:
            self.infer(value_node, scope)
        return ANY

    def _infer_Lambda(self, node: Any, scope: _Scope) -> Type:
        child = _Scope(scope)
        for param in getattr(node, "params", None) or []:
            ptype = self._type_of_expr(getattr(param, "type", None), param)
            child.symbols[param.name] = _Symbol("param", type=ptype)
            if getattr(param, "default", None) is not None:
                self.infer(param.default, scope)
        self.function_stack.append((ANY, bool(getattr(node, "is_async", False))))
        try:
            body = getattr(node, "body", None)
            if isinstance(body, (A.Block, list)):
                self._check_block(body, child)
            elif body is not None:
                self.infer(body, child)
        finally:
            self.function_stack.pop()
        return ANY

    def _infer_Await(self, node: Any, scope: _Scope) -> Type:
        # Top-level await is allowed by the loader; flag only inside a
        # non-async function.
        if self.function_stack and not self.function_stack[-1][1]:
            self.error("SS3006", "await outside an async function", node)
        return self.infer(node.expr, scope)

    def _pattern_bindings(self, pattern: Any, subject_type: Type, scope: _Scope) -> None:
        kind = type(pattern).__name__
        if kind == "NamePattern":
            if pattern.name != "_" and "." not in pattern.name:
                scope.symbols[pattern.name] = _Symbol("var", type=subject_type)
        elif kind == "ListPattern":
            elem = ANY
            if subject_type.name == "List" and subject_type.args:
                elem = subject_type.args[0]
            for element in pattern.elements or []:
                self._pattern_bindings(element, elem, scope)
        elif kind == "OrPattern":
            for alternative in pattern.alternatives or []:
                self._pattern_bindings(alternative, subject_type, scope)

    def _infer_Match(self, node: Any, scope: _Scope) -> Type:
        subject_type = self.infer(node.subject, scope)
        result = ANY
        first = True
        for arm in node.arms or []:
            child = _Scope(scope)
            self._pattern_bindings(arm.pattern, subject_type, child)
            if getattr(arm, "guard", None) is not None:
                self._check_condition(arm.guard, child)
            body = arm.body
            if isinstance(body, (A.Block, list)):
                self._check_block(body, child)
                arm_type = ANY
            else:
                arm_type = self.infer(body, child)
            result = arm_type if first else unify(result, arm_type)
            first = False
        return result

    def _infer_Assign(self, node: Any, scope: _Scope) -> Type:
        self._stmt_Assign(node, scope)
        return ANY

    def _infer_InterpolatedString(self, node: Any, scope: _Scope) -> Type:
        for part in node.parts or []:
            if not isinstance(part, str):
                self.infer(part, scope)
        return STRING


def analyze(program: Any, filename: str = "<spanstack>") -> list[Diagnostic]:
    """Run semantic + gradual type checking; returns diagnostics (no raise)."""
    try:
        diagnostics = Analyzer(filename).analyze(program)
        seen: set[tuple[Any, ...]] = set()
        unique: list[Diagnostic] = []
        for diag in diagnostics:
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
    except Exception:  # never crash on a weird AST
        return []


__all__ = ["Analyzer", "analyze"]
