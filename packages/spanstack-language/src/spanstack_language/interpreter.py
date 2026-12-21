"""Async tree-walking interpreter for the Spanstack language.

Values are Python natives where possible (``int``/``float``/``str``/``bool``/
``None``/``list``/``dict``/``range``); Spanstack functions, classes, instances,
enums and modules are wrapper objects that are also usable from Python
(``load_module`` returns them and they are callable / attribute-accessible).

Semantics notes (Milestone 4 decisions):

* Truthiness is Python-like: ``null``, ``false``, ``0``, ``0.0``, ``""`` and
  empty list/dict are falsy; everything else (incl. instances) is truthy.
* ``a..b`` is an *inclusive* range returning a Python ``range`` (so ``len``
  and iteration work; display shows it list-like).
* ``is`` is identity for objects; for primitives it is value equality with
  matching type (``1 is 1`` true, ``1 is true`` false) since Python interning
  of primitives is not a language guarantee.
* ``?.`` is null-safe member access; ``??`` coalesces ``null`` only.
* Calling an ``async`` function returns a coroutine (await it); calling a
  sync function runs it.  From Python, a sync Spanstack function called while
  an event loop is running executes in a worker thread.
* ``throw`` of any value is catchable; Python exceptions raised through
  interop are wrapped in an error object with ``.message`` and ``.type``
  (the Python exception class name) and are catchable by that type name.
* Private members are enforced at runtime: access from outside the defining
  class's methods (including from Python) raises :class:`SpanstackRuntimeError`.
* Dict member access prefers keys, then Python dict methods (``d.keys``).
  List/str/dict methods pass through to Python (``append``, ``upper`` ...).
* Debugger hook (Milestone 7, default off): ``Interpreter(debug_hook=fn)``
  calls ``fn(node, env, interpreter)`` before every non-Block statement
  executes; the hook may block (pause), raise to abort, or return an
  awaitable.  While a hook is installed, ``interpreter.debug_frames``
  holds one dict per active Spanstack call (``function``/``file``/``line``/
  ``current_line``/``env``), outermost first.  With no hook installed
  there is no behaviour change and ``debug_frames`` stays empty.
"""

from __future__ import annotations

import asyncio
import inspect
import sys
import threading
from collections.abc import Callable
from typing import Any

from . import ast_nodes as A

DEFAULT_RECURSION_LIMIT = 200


class SpanstackRuntimeError(Exception):
    """Runtime failure with a Spanstack-level stack trace (file:line:function)."""

    def __init__(self, message: str, frames: list[str] | None = None) -> None:
        self.frames = frames or []
        text = message
        if self.frames:
            text += "\nSpanstack stack trace (most recent call last):\n" + "\n".join(
                f"  {frame}" for frame in self.frames
            )
        super().__init__(text)
        self.message = message


class _Throw(Exception):
    """Internal control-flow exception carrying a thrown Spanstack value."""

    def __init__(self, value: Any) -> None:
        super().__init__("spanstack throw")
        self.value = value


class _Return(Exception):
    def __init__(self, value: Any) -> None:
        self.value = value


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class ErrorObject:
    """A Python exception wrapped so Spanstack code can catch/inspect it."""

    def __init__(self, exc: BaseException) -> None:
        self.message = str(exc)
        self.type = type(exc).__name__
        self.original = exc

    def __repr__(self) -> str:
        return f"{self.type}: {self.message}"


def display(value: Any) -> str:
    """Spanstack display conversion (``print``/``str``/interpolation)."""
    return _display(value, nested=False)


def _display(value: Any, nested: bool) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        if nested:
            import json

            return json.dumps(value, ensure_ascii=False)
        return value
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (list, tuple, range)):
        return "[" + ", ".join(_display(v, True) for v in value) + "]"
    if isinstance(value, dict):
        items = ", ".join(f"{_display(k, True)}: {_display(v, True)}" for k, v in value.items())
        return "{" + items + "}"
    if isinstance(value, SpanstackEnumVariant):
        return f"{value.enum.name}.{value.name}"
    if isinstance(value, SpanstackInstance):
        fields = ", ".join(f"{k}={_display(v, True)}" for k, v in value._fields.items())
        return f"{value._cls.name}({fields})"
    if isinstance(value, SpanstackClass):
        return f"<class {value.name}>"
    if isinstance(value, SpanstackFunction):
        return f"<function {value.name}>"
    if isinstance(value, SpanstackModule):
        return f"<module {value.name}>"
    if isinstance(value, ErrorObject):
        return repr(value)
    return str(value)


def truthy(value: Any) -> bool:
    return bool(value)


def type_name_of(value: Any) -> str:
    if value is None:
        return "Null"
    if isinstance(value, bool):
        return "Bool"
    if isinstance(value, int):
        return "Int"
    if isinstance(value, float):
        return "Float"
    if isinstance(value, str):
        return "String"
    if isinstance(value, list):
        return "List"
    if isinstance(value, dict):
        return "Dict"
    if isinstance(value, SpanstackInstance):
        return value._cls.name
    if isinstance(value, SpanstackEnumVariant):
        return value.enum.name
    if isinstance(value, ErrorObject):
        return value.type
    return type(value).__name__


class Env:
    """Lexical environment chain."""

    __slots__ = ("vars", "parent", "consts")

    def __init__(self, parent: Env | None = None) -> None:
        self.vars: dict[str, Any] = {}
        self.parent = parent
        self.consts: set[str] = set()

    def define(self, name: str, value: Any, const: bool = False) -> None:
        self.vars[name] = value
        if const:
            self.consts.add(name)
        else:
            self.consts.discard(name)

    def lookup_env(self, name: str) -> Env | None:
        env: Env | None = self
        while env is not None:
            if name in env.vars:
                return env
            env = env.parent
        return None

    def get(self, name: str) -> Any:
        env = self.lookup_env(name)
        if env is None:
            raise KeyError(name)
        return env.vars[name]

    def set(self, name: str, value: Any) -> bool:
        env = self.lookup_env(name)
        if env is None:
            return False
        if name in env.consts:
            raise SpanstackRuntimeError(f"cannot reassign const '{name}'")
        env.vars[name] = value
        return True


class SpanstackFunction:
    """A Spanstack function/lambda/method, callable from Python."""

    def __init__(
        self,
        interpreter: Interpreter,
        name: str,
        params: list[Any],
        body: Any,
        env: Env,
        is_async: bool = False,
        bound_self: Any = None,
        defining_class: SpanstackClass | None = None,
        span: Any = None,
    ) -> None:
        self.interpreter = interpreter
        self.name = name
        self.params = params
        self.body = body
        self.env = env
        self.is_async = is_async
        self.bound_self = bound_self
        self.defining_class = defining_class
        self.span = span

    def bind(self, instance: Any) -> SpanstackFunction:
        return SpanstackFunction(
            self.interpreter,
            self.name,
            self.params,
            self.body,
            self.env,
            self.is_async,
            bound_self=instance,
            defining_class=self.defining_class,
            span=self.span,
        )

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self.is_async:
            return self.interpreter.invoke(self, list(args), dict(kwargs))
        try:
            return _run_sync(self.interpreter.invoke(self, list(args), dict(kwargs)))
        except _Throw as thrown:
            raise SpanstackRuntimeError(f"uncaught throw: {display(thrown.value)}") from None

    def __repr__(self) -> str:
        return f"<function {self.name}>"


def _run_sync(coro: Any) -> Any:
    """Run a coroutine to completion from synchronous Python code."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # A loop is running in this thread: run in a worker thread instead.
    result: dict[str, Any] = {}

    def runner() -> None:
        try:
            result["value"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            result["error"] = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()
    if "error" in result:
        raise result["error"]
    return result.get("value")


class SpanstackEnumVariant:
    def __init__(self, enum: SpanstackEnum, name: str, value: Any) -> None:
        self.enum = enum
        self.name = name
        self.value = value

    def __eq__(self, other: Any) -> bool:
        return (
            isinstance(other, SpanstackEnumVariant)
            and other.enum is self.enum
            and other.name == self.name
        )

    def __hash__(self) -> int:
        return hash((id(self.enum), self.name))

    def __repr__(self) -> str:
        return f"{self.enum.name}.{self.name}"


class SpanstackEnum:
    def __init__(self, name: str, variants: dict[str, SpanstackEnumVariant]) -> None:
        self.name = name
        self.variants = variants

    def __getattr__(self, item: str) -> Any:
        variants = self.__dict__.get("variants", {})
        if item in variants:
            return variants[item]
        raise AttributeError(item)

    def __repr__(self) -> str:
        return f"<enum {self.name}>"


class SpanstackModule:
    """Namespace for an imported Spanstack/stdlib module."""

    def __init__(self, name: str, namespace: dict[str, Any]) -> None:
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "_namespace", namespace)

    def __getattr__(self, item: str) -> Any:
        namespace = object.__getattribute__(self, "_namespace")
        if item in namespace:
            return namespace[item]
        raise AttributeError(item)

    def __setattr__(self, item: str, value: Any) -> None:
        object.__getattribute__(self, "_namespace")[item] = value

    def __repr__(self) -> str:
        return f"<module {self.name}>"


class SpanstackInterface:
    def __init__(self, name: str, methods: list[str]) -> None:
        self.name = name
        self.methods = methods

    def __repr__(self) -> str:
        return f"<interface {self.name}>"


class _Member:
    __slots__ = ("kind", "value", "visibility", "is_static", "defining")

    def __init__(self, kind, value, visibility, is_static, defining):
        self.kind = kind  # 'field' | 'method'
        self.value = value  # field default expr | SpanstackFunction template
        self.visibility = visibility or "public"
        self.is_static = bool(is_static)
        self.defining = defining


class SpanstackClass:
    """A Spanstack class/struct/trait, callable from Python to instantiate."""

    def __init__(
        self,
        interpreter: Interpreter,
        name: str,
        kind: str,
        bases: list[Any],
        env: Env,
        span: Any = None,
    ) -> None:
        self.interpreter = interpreter
        self.name = name
        self.kind = kind  # 'class' | 'struct' | 'trait'
        self.bases = bases  # SpanstackClass / SpanstackInterface / Python class
        self.env = env
        self.span = span
        self.members: dict[str, _Member] = {}
        self.static_values: dict[str, Any] = {}
        # Milestone 10 runtime optimization: cached MRO + member lookup.
        # Class definitions are treated as immutable once created (the
        # language has no monkey-patching); make_class() invalidates via
        # invalidate_member_cache() after populating members, and the
        # version counter lets per-node inline caches detect changes.
        self._mro_cache: tuple[SpanstackClass, ...] | None = None
        self._member_cache: dict[str, _Member] = {}
        self._version = 0

    def invalidate_member_cache(self) -> None:
        self._mro_cache = None
        self._member_cache.clear()
        self._version += 1

    def _mro_tuple(self) -> tuple[SpanstackClass, ...]:
        if self._mro_cache is None:
            seen: list[SpanstackClass] = []

            def visit(cls: SpanstackClass) -> None:
                if any(cls is s for s in seen):
                    return
                seen.append(cls)
                for base in cls.bases:
                    if isinstance(base, SpanstackClass):
                        visit(base)

            visit(self)
            self._mro_cache = tuple(seen)
        return self._mro_cache

    def mro(self) -> list[SpanstackClass]:
        """Self, then bases depth-first (traits included, interfaces skipped)."""
        return list(self._mro_tuple())

    def find_member(self, name: str) -> _Member | None:
        cached = self._member_cache.get(name)
        if cached is not None:
            return cached
        for cls in self._mro_tuple():
            member = cls.members.get(name)
            if member is not None:
                self._member_cache[name] = member
                return member
        return None

    def all_fields(self) -> list[tuple[str, _Member]]:
        fields: dict[str, _Member] = {}
        for cls in reversed(self._mro_tuple()):
            for name, member in cls.members.items():
                if member.kind == "field" and not member.is_static:
                    fields[name] = member
        return list(fields.items())

    def is_subclass_of(self, other: SpanstackClass) -> bool:
        return any(cls is other for cls in self._mro_tuple())

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return _run_sync(self.interpreter.instantiate(self, list(args), dict(kwargs)))
        except _Throw as thrown:
            raise SpanstackRuntimeError(f"uncaught throw: {display(thrown.value)}") from None

    def __getattr__(self, item: str) -> Any:
        # Static member access from Python: ClassName.method / .field
        if item.startswith("_"):
            raise AttributeError(item)
        return self.interpreter.get_member(self, item)

    def __repr__(self) -> str:
        return f"<class {self.name}>"


class SpanstackInstance:
    def __init__(self, cls: SpanstackClass) -> None:
        object.__setattr__(self, "_cls", cls)
        object.__setattr__(self, "_fields", {})

    def __getattr__(self, item: str) -> Any:
        if item.startswith("_"):
            raise AttributeError(item)
        cls = object.__getattribute__(self, "_cls")
        return cls.interpreter.get_member(self, item)

    def __setattr__(self, item: str, value: Any) -> None:
        if item.startswith("_"):
            object.__setattr__(self, item, value)
            return
        cls = object.__getattribute__(self, "_cls")
        cls.interpreter.set_member(self, item, value)

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, SpanstackInstance):
            return NotImplemented
        if self._cls.kind == "struct" and other._cls is self._cls:
            return self._fields == other._fields
        return self is other

    def __hash__(self) -> int:
        return id(self)

    def __repr__(self) -> str:
        return display(self)


class _SuperProxy:
    def __init__(self, interpreter: Interpreter, instance: Any, defining: SpanstackClass):
        self.interpreter = interpreter
        self.instance = instance
        self.defining = defining


class Interpreter:
    """Executes a parsed Spanstack program (see module docstring)."""

    def __init__(
        self,
        filename: str = "<spanstack>",
        args: list[Any] | None = None,
        import_resolver: Callable[..., Any] | None = None,
        recursion_limit: int = DEFAULT_RECURSION_LIMIT,
        print_fn: Callable[..., None] | None = None,
        debug_hook: Callable[..., Any] | None = None,
    ) -> None:
        self.filename = filename
        self.import_resolver = import_resolver
        self.recursion_limit = recursion_limit
        self.print_fn = print_fn
        self.debug_hook = debug_hook
        self.debug_frames: list[dict[str, Any]] = []
        # Each Spanstack call uses several Python frames; make sure the
        # Spanstack recursion limit trips before Python's own limit.
        needed = recursion_limit * 20 + 1000
        if sys.getrecursionlimit() < needed:
            sys.setrecursionlimit(needed)
        self.depth = 0
        self.frames: list[str] = []
        self.current_class: SpanstackClass | None = None
        self.globals = Env()
        self.builtin_names: set[str] = set()
        self._install_builtins(args or [])

    # -- builtins -----------------------------------------------------------
    def _install_builtins(self, args: list[Any]) -> None:
        def _print(*values: Any) -> None:
            text = " ".join(display(v) for v in values)
            if self.print_fn is not None:
                self.print_fn(text)
            else:
                print(text)

        def _assert(cond: Any, message: Any = None) -> None:
            if not truthy(cond):
                raise _Throw(
                    ErrorObject(
                        AssertionError(
                            f"assertion failed{': ' + display(message) if message else ''}"
                        )
                    )
                )

        async def _gather(*awaitables: Any) -> list[Any]:
            return list(await asyncio.gather(*awaitables))

        builtins: dict[str, Any] = {
            "print": _print,
            "len": lambda v: len(v),
            "str": display,
            "int": lambda v=0: int(v) if not isinstance(v, bool) else int(v),
            "float": lambda v=0.0: float(v),
            "bool": _to_bool,
            "type_of": type_name_of,
            "range": lambda *a: range(*[int(x) for x in a]),
            "assert": _assert,
            "gather": _gather,
            "args": list(args),
        }
        for name, value in builtins.items():
            self.globals.define(name, value)
            self.builtin_names.add(name)

    def namespace(self) -> dict[str, Any]:
        """Top-level user names (builtins excluded)."""
        return {k: v for k, v in self.globals.vars.items() if k not in self.builtin_names}

    def error(self, message: str, span: Any = None) -> SpanstackRuntimeError:
        frames = list(self.frames)
        if span is not None:
            frames.append(
                f"{getattr(span, 'file', self.filename)}:{getattr(span, 'line', '?')}:<module>"
            )
        return SpanstackRuntimeError(message, frames)

    # -- program / statements ------------------------------------------------
    async def run_program(self, program: Any) -> dict[str, Any]:
        try:
            for node in getattr(program, "imports", None) or []:
                await self.exec_import(node, self.globals)
            for stmt in getattr(program, "body", None) or []:
                await self.exec_stmt(stmt, self.globals)
        except _Throw as thrown:
            raise SpanstackRuntimeError(
                f"uncaught throw: {display(thrown.value)}", list(self.frames)
            ) from None
        return self.namespace()

    async def exec_block(self, block: Any, env: Env) -> Any:
        """Execute a Block in a child scope; returns last expression value."""
        child = Env(env)
        result = None
        statements = getattr(block, "statements", None)
        if statements is None:
            statements = block if isinstance(block, list) else [block]
        for stmt in statements:
            result = await self.exec_stmt(stmt, child)
        return result

    async def exec_stmt(self, node: Any, env: Env) -> Any:
        if self.debug_hook is not None and type(node).__name__ != "Block":
            if self.debug_frames:
                span = getattr(node, "span", None)
                if span is not None:
                    self.debug_frames[-1]["current_line"] = span.line
                    self.debug_frames[-1]["current_file"] = span.file
                self.debug_frames[-1]["env"] = env
            result = self.debug_hook(node, env, self)
            if inspect.isawaitable(result):
                await result
        handler = _STMT_HANDLERS.get(type(node).__name__)
        if handler is None:
            # Bare expression node used as a statement.
            return await self.eval(node, env)
        return await handler(self, node, env)

    async def exec_import(self, node: Any, env: Env) -> None:
        bindings = await self.resolve_import(node)
        for name, value in bindings.items():
            env.define(name, value)

    async def resolve_import(self, node: Any) -> dict[str, Any]:
        if self.import_resolver is not None:
            result = self.import_resolver(node, self)
            if inspect.isawaitable(result):
                result = await result
            return dict(result)
        return default_resolve_import(node, self)

    # -- functions ------------------------------------------------------------
    async def invoke(self, fn: SpanstackFunction, args: list[Any], kwargs: dict[str, Any]) -> Any:
        if self.depth >= self.recursion_limit:
            raise SpanstackRuntimeError(
                f"recursion limit exceeded ({self.recursion_limit}) in '{fn.name}'",
                list(self.frames),
            )
        call_env = Env(fn.env)
        if fn.bound_self is not None:
            call_env.define("this", fn.bound_self)
            if fn.defining_class is not None:
                call_env.define("super", _SuperProxy(self, fn.bound_self, fn.defining_class))
        await self._bind_params(fn, args, kwargs, call_env)
        self.depth += 1
        span = fn.span
        self.frames.append(
            f"{getattr(span, 'file', self.filename)}:{getattr(span, 'line', '?')}:{fn.name}"
        )
        previous_class = self.current_class
        if fn.defining_class is not None:
            self.current_class = fn.defining_class
        debug_frame: dict[str, Any] | None = None
        if self.debug_hook is not None:
            debug_frame = {
                "function": fn.name,
                "file": getattr(span, "file", self.filename),
                "line": getattr(span, "line", 0),
                "current_file": getattr(span, "file", self.filename),
                "current_line": getattr(span, "line", 0),
                "env": call_env,
            }
            self.debug_frames.append(debug_frame)
        try:
            body = fn.body
            if body is None:
                raise SpanstackRuntimeError(
                    f"abstract method '{fn.name}' has no implementation",
                    list(self.frames),
                )
            if isinstance(body, (A.Block, list)):
                await self.exec_block(body, call_env)
                return None
            return await self.eval(body, call_env)
        except _Return as ret:
            return ret.value
        finally:
            self.depth -= 1
            self.frames.pop()
            if debug_frame is not None and self.debug_frames:
                self.debug_frames.pop()
            self.current_class = previous_class

    async def _bind_params(
        self, fn: SpanstackFunction, args: list[Any], kwargs: dict[str, Any], env: Env
    ) -> None:
        params = list(fn.params or [])
        remaining = dict(kwargs)
        positional = list(args)
        for index, param in enumerate(params):
            name = param.name
            if getattr(param, "variadic", False):
                env.define(name, positional[index:] if index < len(positional) else [])
                positional = positional[:index]
                continue
            if index < len(positional):
                env.define(name, positional[index])
            elif name in remaining:
                env.define(name, remaining.pop(name))
            elif getattr(param, "default", None) is not None:
                env.define(name, await self.eval(param.default, fn.env))
            else:
                raise self.error(f"missing argument '{name}' for '{fn.name}'", fn.span)
        if len(positional) > len(params) and not any(getattr(p, "variadic", False) for p in params):
            raise self.error(
                f"too many arguments for '{fn.name}' (expected {len(params)}, got {len(args)})",
                fn.span,
            )
        for name, value in remaining.items():
            env.define(name, value)

    async def call_value(
        self,
        func: Any,
        args: list[Any],
        kwargs: dict[str, Any],
        span: Any = None,
        await_async: bool = False,
    ) -> Any:
        """Call any callable value.

        With ``await_async=False`` (normal expression call) an async Spanstack
        function or Python coroutine function returns its coroutine, which
        ``await`` then unwraps.  Internal callers pass True to run it now.
        """
        try:
            if isinstance(func, SpanstackFunction):
                coro = self.invoke(func, args, kwargs)
                if func.is_async and not await_async:
                    return coro
                return await coro
            if isinstance(func, SpanstackClass):
                return await self.instantiate(func, args, kwargs, span)
            if isinstance(func, SpanstackInstance):
                method = self.get_member(func, "call")
                return await self.call_value(method, args, kwargs, span, await_async)
            if callable(func):
                result = func(*args, **kwargs)
                if inspect.isawaitable(result) and await_async:
                    return await result
                return result
        except (_Throw, _Return, _Break, _Continue, SpanstackRuntimeError):
            raise
        except Exception as exc:  # Python interop error -> catchable in Spanstack
            raise _Throw(ErrorObject(exc)) from exc
        raise self.error(f"value of type {type_name_of(func)} is not callable", span)

    # -- classes ----------------------------------------------------------------
    async def make_class(self, node: Any, env: Env) -> SpanstackClass:
        bases: list[Any] = []
        for base_name in list(getattr(node, "bases", None) or []) + list(
            getattr(node, "interfaces", None) or []
        ):
            name = (
                base_name
                if isinstance(base_name, str)
                else getattr(base_name, "id", None) or getattr(base_name, "name", None)
            )
            if name is None:
                continue
            try:
                value = env.get(name.split(".")[0])
                for part in name.split(".")[1:]:
                    value = self.get_member(value, part, node.span)
                bases.append(value)
            except KeyError:
                raise self.error(f"unknown base class '{name}'", node.span) from None
        cls = SpanstackClass(
            self,
            node.name,
            getattr(node, "kind", "class") or "class",
            bases,
            env,
            getattr(node, "span", None),
        )
        for member in getattr(node, "members", None) or []:
            if isinstance(member, A.FunctionDecl):
                fn = SpanstackFunction(
                    self,
                    member.name,
                    member.params,
                    member.body,
                    env,
                    is_async=bool(getattr(member, "is_async", False)),
                    defining_class=cls,
                    span=getattr(member, "span", None),
                )
                for deco in reversed(getattr(member, "decorators", None) or []):
                    fn = await self._apply_decorator(deco, fn, env)
                cls.members[member.name] = _Member(
                    "method",
                    fn,
                    getattr(member, "visibility", None),
                    getattr(member, "is_static", False),
                    cls,
                )
            elif isinstance(member, A.FieldDecl):
                cls.members[member.name] = _Member(
                    "field",
                    getattr(member, "default", None),
                    getattr(member, "visibility", None),
                    getattr(member, "is_static", False),
                    cls,
                )
        cls.invalidate_member_cache()
        # Static field values are evaluated once, at class creation.
        for name, member in cls.members.items():
            if member.kind == "field" and member.is_static:
                cls.static_values[name] = (
                    await self.eval(member.value, env) if member.value is not None else None
                )
        result: Any = cls
        for deco in reversed(getattr(node, "decorators", None) or []):
            result = await self._apply_decorator(deco, result, env)
        return result

    async def _apply_decorator(self, deco: Any, target: Any, env: Env) -> Any:
        decorator = await self.eval(deco, env)
        return await self.call_value(
            decorator, [target], {}, getattr(deco, "span", None), await_async=True
        )

    async def instantiate(
        self,
        cls: SpanstackClass,
        args: list[Any],
        kwargs: dict[str, Any],
        span: Any = None,
    ) -> Any:
        if cls.kind == "trait":
            raise self.error(f"trait '{cls.name}' cannot be instantiated", span)
        instance = SpanstackInstance(cls)
        fields = cls.all_fields()
        for name, member in fields:
            instance._fields[name] = (
                await self.eval(member.value, member.defining.env)
                if member.value is not None
                else None
            )
        init = cls.find_member("init")
        if init is not None and init.kind == "method":
            await self.call_value(init.value.bind(instance), args, kwargs, span, await_async=True)
        elif cls.kind == "struct":
            names = [name for name, _ in fields]
            if len(args) > len(names):
                raise self.error(
                    f"struct '{cls.name}' takes {len(names)} fields, got {len(args)}",
                    span,
                )
            for name, value in zip(names, args, strict=False):
                instance._fields[name] = value
            for name, value in kwargs.items():
                if name not in names:
                    raise self.error(f"struct '{cls.name}' has no field '{name}'", span)
                instance._fields[name] = value
        elif args or kwargs:
            raise self.error(f"class '{cls.name}' has no init but got arguments", span)
        return instance

    def _check_private(self, member: _Member, name: str) -> None:
        if member.visibility == "private":
            if self.current_class is not member.defining:
                raise self.error(f"member '{name}' of '{member.defining.name}' is private")
        elif member.visibility == "protected":
            current = self.current_class
            if current is None or not current.is_subclass_of(member.defining):
                raise self.error(f"member '{name}' of '{member.defining.name}' is protected")

    def get_member_node(self, node: Any, obj: Any) -> Any:
        """Member access with a per-node inline cache (Milestone 10).

        For ``SpanstackInstance`` receivers the resolved ``_Member`` is
        cached on the AST node keyed by (class identity, class version),
        skipping the MRO walk on repeat accesses (loops, methods).  The
        private/protected check still runs on every access, field values
        are read live from the instance, and methods are re-bound each
        time, so semantics match :meth:`get_member` exactly.  Dynamic
        fields and non-instance receivers take the uncached path.
        """
        if isinstance(obj, SpanstackInstance):
            cache = node.__dict__.get("_ic")
            cls = obj._cls
            if cache is not None and cache[0] is cls and cache[1] == cls._version:
                member = cache[2]
                self._check_private(member, node.name)
                if member.kind == "method":
                    return member.value if member.is_static else member.value.bind(obj)
                if member.is_static:
                    return member.defining.static_values.get(node.name)
                return obj._fields.get(node.name)
            member = cls.find_member(node.name)
            if member is not None:
                node.__dict__["_ic"] = (cls, cls._version, member)
        return self.get_member(obj, node.name, node.span)

    def get_member(self, obj: Any, name: str, span: Any = None) -> Any:
        if obj is None:
            raise self.error(f"cannot access member '{name}' on null", span)
        if isinstance(obj, _SuperProxy):
            return self._super_member(obj, name, span)
        if isinstance(obj, SpanstackInstance):
            member = obj._cls.find_member(name)
            if member is not None:
                self._check_private(member, name)
                if member.kind == "method":
                    if member.is_static:
                        return member.value
                    return member.value.bind(obj)
                if member.is_static:
                    return member.defining.static_values.get(name)
                return obj._fields.get(name)
            if name in obj._fields:  # dynamically assigned field
                return obj._fields[name]
            raise self.error(f"'{obj._cls.name}' has no member '{name}'", span)
        if isinstance(obj, SpanstackClass):
            member = obj.find_member(name)
            if member is not None:
                self._check_private(member, name)
                if member.kind == "method":
                    if member.is_static:
                        return member.value
                    raise self.error(f"method '{name}' of '{obj.name}' is not static", span)
                if member.is_static:
                    return member.defining.static_values.get(name)
                raise self.error(f"field '{name}' of '{obj.name}' is not static", span)
            raise self.error(f"class '{obj.name}' has no member '{name}'", span)
        if isinstance(obj, SpanstackEnum):
            if name in obj.variants:
                return obj.variants[name]
            raise self.error(f"enum '{obj.name}' has no variant '{name}'", span)
        if isinstance(obj, SpanstackEnumVariant):
            if name == "name":
                return obj.name
            if name == "value":
                return obj.value
            raise self.error(f"enum variant has no member '{name}'", span)
        if isinstance(obj, SpanstackModule):
            if name in obj._namespace:
                return obj._namespace[name]
            raise self.error(f"module '{obj.name}' has no member '{name}'", span)
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
            try:
                return getattr(obj, name)  # keys/get/items/... passthrough
            except AttributeError:
                raise self.error(f"dict has no key or member '{name}'", span) from None
        if isinstance(obj, ErrorObject):
            if name in ("message", "type"):
                return getattr(obj, name)
            raise self.error(f"error object has no member '{name}'", span)
        # Python objects / list / str / module passthrough.
        try:
            return getattr(obj, name)
        except AttributeError:
            raise self.error(
                f"value of type {type_name_of(obj)} has no member '{name}'", span
            ) from None

    def _super_member(self, proxy: _SuperProxy, name: str, span: Any) -> Any:
        instance = proxy.instance
        cls = instance._cls if isinstance(instance, SpanstackInstance) else proxy.defining
        mro = cls.mro()
        start = mro.index(proxy.defining) + 1 if proxy.defining in mro else 1
        for base in mro[start:]:
            member = base.members.get(name)
            if member is None:
                continue
            if member.kind == "method":
                return member.value if member.is_static else member.value.bind(instance)
            if member.is_static:
                return base.static_values.get(name)
            return instance._fields.get(name)
        if name == "init":
            # No parent init: field defaults already applied; no-op callable.
            async def _noop(*_a: Any, **_k: Any) -> None:
                return None

            return _noop
        raise self.error(f"super has no member '{name}'", span)

    def set_member(self, obj: Any, name: str, value: Any, span: Any = None) -> None:
        if isinstance(obj, SpanstackInstance):
            member = obj._cls.find_member(name)
            if member is not None:
                self._check_private(member, name)
                if member.kind == "method":
                    raise self.error(f"cannot assign to method '{name}'", span)
                if member.is_static:
                    member.defining.static_values[name] = value
                    return
            obj._fields[name] = value
            return
        if isinstance(obj, SpanstackClass):
            member = obj.find_member(name)
            if member is not None:
                self._check_private(member, name)
                if member.kind == "field" and member.is_static:
                    member.defining.static_values[name] = value
                    return
            raise self.error(f"cannot assign '{name}' on class '{obj.name}'", span)
        if isinstance(obj, dict):
            obj[name] = value
            return
        if isinstance(obj, SpanstackModule):
            obj._namespace[name] = value
            return
        try:
            setattr(obj, name, value)
        except Exception as exc:
            raise _Throw(ErrorObject(exc)) from exc

    # -- expressions ------------------------------------------------------------
    async def eval(self, node: Any, env: Env) -> Any:
        handler = _EXPR_HANDLERS.get(type(node).__name__)
        if handler is None:
            raise self.error(
                f"unsupported expression {type(node).__name__}",
                getattr(node, "span", None),
            )
        return await handler(self, node, env)


def _to_bool(value: Any = False) -> bool:
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1"):
            return True
        if lowered in ("false", "0", "null", ""):
            return False
    return truthy(value)


def default_resolve_import(node: Any, interpreter: Interpreter) -> dict[str, Any]:
    """Fallback resolver: ``python:x`` and ``spanstack.*`` stdlib only.

    Filesystem imports need the loader's resolver (search paths/circular
    detection); see :mod:`spanstack_language.loader`.
    """
    import importlib

    path = str(getattr(node, "path", "") or "")
    names = getattr(node, "names", None)
    alias = getattr(node, "alias", None)
    is_python = bool(getattr(node, "python", False)) or path.startswith("python:")
    if is_python:
        module = importlib.import_module(path.removeprefix("python:"))
        return _import_bindings(module, path.removeprefix("python:"), names, alias)
    from .stdlib import get_stdlib_module

    stdlib = get_stdlib_module(path)
    if stdlib is not None:
        return _import_bindings(stdlib, path, names, alias)
    raise interpreter.error(
        f"cannot resolve import '{path}' without a loader search path",
        getattr(node, "span", None),
    )


def _import_bindings(module: Any, path: str, names: Any, alias: Any) -> dict[str, Any]:
    if names:
        bindings: dict[str, Any] = {}
        for entry in names:
            name, entry_alias = entry if isinstance(entry, (tuple, list)) else (entry, None)
            try:
                value = module[name] if isinstance(module, dict) else getattr(module, name)
            except (KeyError, AttributeError):
                raise SpanstackRuntimeError(f"module '{path}' has no member '{name}'") from None
            bindings[entry_alias or name] = value
        return bindings
    bound = alias or path.rsplit(".", 1)[-1].rsplit("/", 1)[-1]
    if isinstance(module, dict):
        module = SpanstackModule(path, module)
    return {bound: module}


# -- statement handlers --------------------------------------------------------


async def _stmt_var_decl(interp: Interpreter, node: Any, env: Env) -> None:
    value = None
    if getattr(node, "initializer", None) is not None:
        value = await interp.eval(node.initializer, env)
    env.define(node.name, value, const=(getattr(node, "kind", None) == "const"))


async def _stmt_function(interp: Interpreter, node: Any, env: Env) -> None:
    fn = SpanstackFunction(
        interp,
        node.name,
        node.params,
        node.body,
        env,
        is_async=bool(getattr(node, "is_async", False)),
        span=getattr(node, "span", None),
    )
    for deco in reversed(getattr(node, "decorators", None) or []):
        fn = await interp._apply_decorator(deco, fn, env)
    env.define(node.name, fn)


async def _stmt_class(interp: Interpreter, node: Any, env: Env) -> None:
    env.define(node.name, await interp.make_class(node, env))


async def _stmt_interface(interp: Interpreter, node: Any, env: Env) -> None:
    methods = [
        m.name if hasattr(m, "name") else str(m) for m in (getattr(node, "methods", None) or [])
    ]
    env.define(node.name, SpanstackInterface(node.name, methods))


async def _stmt_enum(interp: Interpreter, node: Any, env: Env) -> None:
    enum = SpanstackEnum(node.name, {})
    next_value = 0
    for entry in getattr(node, "variants", None) or []:
        name, expr = entry if isinstance(entry, (tuple, list)) else (entry, None)
        if expr is not None:
            value = await interp.eval(expr, env)
            if isinstance(value, int) and not isinstance(value, bool):
                next_value = value + 1
        else:
            value = next_value
            next_value += 1
        enum.variants[name] = SpanstackEnumVariant(enum, name, value)
    env.define(node.name, enum)


async def _stmt_block(interp: Interpreter, node: Any, env: Env) -> Any:
    return await interp.exec_block(node, env)


async def _stmt_if(interp: Interpreter, node: Any, env: Env) -> None:
    if truthy(await interp.eval(node.cond, env)):
        await interp.exec_stmt(node.then_branch, env)
    elif getattr(node, "else_branch", None) is not None:
        await interp.exec_stmt(node.else_branch, env)


async def _stmt_while(interp: Interpreter, node: Any, env: Env) -> None:
    while truthy(await interp.eval(node.cond, env)):
        try:
            await interp.exec_stmt(node.body, env)
        except _Break:
            break
        except _Continue:
            continue


async def _stmt_for(interp: Interpreter, node: Any, env: Env) -> None:
    iterable = await interp.eval(node.iterable, env)
    if isinstance(iterable, dict):
        iterable = list(iterable.keys())
    try:
        iterator = iter(iterable)
    except TypeError:
        raise interp.error(
            f"value of type {type_name_of(iterable)} is not iterable", node.span
        ) from None
    for item in iterator:
        child = Env(env)
        child.define(node.var, item)
        try:
            await interp.exec_stmt(node.body, child)
        except _Break:
            break
        except _Continue:
            continue


async def _stmt_return(interp: Interpreter, node: Any, env: Env) -> None:
    value = None
    if getattr(node, "value", None) is not None:
        value = await interp.eval(node.value, env)
    raise _Return(value)


async def _stmt_break(interp: Interpreter, node: Any, env: Env) -> None:
    raise _Break()


async def _stmt_continue(interp: Interpreter, node: Any, env: Env) -> None:
    raise _Continue()


async def _stmt_throw(interp: Interpreter, node: Any, env: Env) -> None:
    raise _Throw(await interp.eval(node.expr, env))


def _catch_matches(interp: Interpreter, value: Any, type_name: str | None) -> bool:
    if not type_name:
        return True
    if isinstance(value, SpanstackInstance):
        return any(cls.name == type_name for cls in value._cls.mro())
    if isinstance(value, SpanstackEnumVariant):
        return value.enum.name == type_name
    if isinstance(value, ErrorObject):
        if value.type == type_name:
            return True
        return any(base.__name__ == type_name for base in type(value.original).__mro__)
    if isinstance(value, BaseException):
        return any(base.__name__ == type_name for base in type(value).__mro__)
    return type_name_of(value) == type_name or type_name == "Any"


async def _stmt_try(interp: Interpreter, node: Any, env: Env) -> None:
    try:
        try:
            await interp.exec_stmt(node.body, env)
        except _Throw as thrown:
            await _dispatch_catch(interp, node, env, thrown.value)
        except SpanstackRuntimeError:
            raise
        except (_Return, _Break, _Continue):
            raise
        except Exception as exc:  # Python error escaping interop
            await _dispatch_catch(interp, node, env, ErrorObject(exc))
    finally:
        if getattr(node, "finally_body", None) is not None:
            await interp.exec_stmt(node.finally_body, env)


async def _dispatch_catch(interp: Interpreter, node: Any, env: Env, value: Any) -> None:
    for catch in getattr(node, "catches", None) or []:
        if _catch_matches(interp, value, getattr(catch, "type_name", None)):
            child = Env(env)
            if getattr(catch, "name", None):
                child.define(catch.name, value)
            await interp.exec_stmt(catch.body, child)
            return
    raise _Throw(value)


async def _stmt_expr(interp: Interpreter, node: Any, env: Env) -> Any:
    return await interp.eval(node.expr, env)


async def _stmt_assign(interp: Interpreter, node: Any, env: Env) -> Any:
    op = getattr(node, "op", "=") or "="
    if op == "=":
        value = await interp.eval(node.value, env)
    else:
        current = await interp.eval(node.target, env)
        rhs = await interp.eval(node.value, env)
        value = _apply_binary(interp, op[:-1], current, rhs, node.span)
    target = node.target
    if isinstance(target, A.Name):
        if not env.set(target.id, value):
            env.define(target.id, value)
    elif isinstance(target, A.Member):
        obj = await interp.eval(target.obj, env)
        interp.set_member(obj, target.name, value, target.span)
    elif isinstance(target, A.Index):
        obj = await interp.eval(target.obj, env)
        index = await interp.eval(target.index, env)
        try:
            obj[index] = value
        except Exception as exc:
            raise _Throw(ErrorObject(exc)) from exc
    else:
        raise interp.error("invalid assignment target", node.span)
    return value


async def _stmt_import(interp: Interpreter, node: Any, env: Env) -> None:
    await interp.exec_import(node, env)


_STMT_HANDLERS: dict[str, Callable[..., Any]] = {
    "VarDecl": _stmt_var_decl,
    "FunctionDecl": _stmt_function,
    "ClassDecl": _stmt_class,
    "InterfaceDecl": _stmt_interface,
    "EnumDecl": _stmt_enum,
    "Block": _stmt_block,
    "If": _stmt_if,
    "While": _stmt_while,
    "ForIn": _stmt_for,
    "Return": _stmt_return,
    "Break": _stmt_break,
    "Continue": _stmt_continue,
    "Throw": _stmt_throw,
    "Try": _stmt_try,
    "ExprStmt": _stmt_expr,
    "Assign": _stmt_assign,
    "Import": _stmt_import,
}


# -- expression handlers ---------------------------------------------------------


async def _expr_literal(interp: Interpreter, node: Any, env: Env) -> Any:
    return node.value


async def _expr_list(interp: Interpreter, node: Any, env: Env) -> Any:
    return [await interp.eval(el, env) for el in node.elements or []]


async def _expr_dict(interp: Interpreter, node: Any, env: Env) -> Any:
    result: dict[Any, Any] = {}
    for key_node, value_node in node.pairs or []:
        key = await interp.eval(key_node, env)
        result[key] = await interp.eval(value_node, env)
    return result


async def _expr_name(interp: Interpreter, node: Any, env: Env) -> Any:
    try:
        return env.get(node.id)
    except KeyError:
        raise interp.error(f"undefined name '{node.id}'", node.span) from None


async def _expr_binary(interp: Interpreter, node: Any, env: Env) -> Any:
    op = node.op
    if op in ("&&", "and"):
        left = await interp.eval(node.left, env)
        if not truthy(left):
            return False
        return truthy(await interp.eval(node.right, env))
    if op in ("||", "or"):
        left = await interp.eval(node.left, env)
        if truthy(left):
            return True
        return truthy(await interp.eval(node.right, env))
    if op == "??":
        left = await interp.eval(node.left, env)
        if left is not None:
            return left
        return await interp.eval(node.right, env)
    left = await interp.eval(node.left, env)
    right = await interp.eval(node.right, env)
    return _apply_binary(interp, op, left, right, node.span)


def _apply_binary(interp: Interpreter, op: str, left: Any, right: Any, span: Any) -> Any:
    try:
        if op == "+":
            if isinstance(left, str) or isinstance(right, str):
                if isinstance(left, str) and isinstance(right, str):
                    return left + right
                raise interp.error("cannot add String and non-String; use interpolation", span)
            return left + right
        if op == "-":
            return left - right
        if op == "*":
            return left * right
        if op == "/":
            return left / right
        if op == "//":
            return left // right
        if op == "%":
            return left % right
        if op == "**":
            return left**right
        if op == "..":
            return range(int(left), int(right) + 1)
        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        if op == ">":
            return left > right
        if op == ">=":
            return left >= right
        if op == "in":
            return left in right
        if op == "is":
            primitives = (int, float, str, bool, type(None))
            if isinstance(left, primitives) and isinstance(right, primitives):
                return type(left) is type(right) and left == right
            return left is right
    except SpanstackRuntimeError:
        raise
    except Exception as exc:
        raise _Throw(ErrorObject(exc)) from exc
    raise interp.error(f"unsupported operator '{op}'", span)


async def _expr_unary(interp: Interpreter, node: Any, env: Env) -> Any:
    value = await interp.eval(node.operand, env)
    op = node.op
    if op in ("!", "not"):
        return not truthy(value)
    if op == "-":
        return -value
    if op == "+":
        return +value
    raise interp.error(f"unsupported unary operator '{op}'", node.span)


async def _expr_ternary(interp: Interpreter, node: Any, env: Env) -> Any:
    if truthy(await interp.eval(node.cond, env)):
        return await interp.eval(node.then_expr, env)
    return await interp.eval(node.else_expr, env)


async def _expr_call(interp: Interpreter, node: Any, env: Env) -> Any:
    func_node = node.func
    # Null-safe call: obj?.method(...) on null yields null.
    if isinstance(func_node, A.Member) and getattr(func_node, "optional", False):
        obj = await interp.eval(func_node.obj, env)
        if obj is None:
            return None
        func = interp.get_member_node(func_node, obj)
    else:
        func = await interp.eval(func_node, env)
    args = [await interp.eval(arg, env) for arg in node.args or []]
    kwargs = {name: await interp.eval(value, env) for name, value in node.kwargs or []}
    return await interp.call_value(func, args, kwargs, node.span)


async def _expr_member(interp: Interpreter, node: Any, env: Env) -> Any:
    obj = await interp.eval(node.obj, env)
    if obj is None and getattr(node, "optional", False):
        return None
    return interp.get_member_node(node, obj)


async def _expr_index(interp: Interpreter, node: Any, env: Env) -> Any:
    obj = await interp.eval(node.obj, env)
    index = await interp.eval(node.index, env)
    try:
        return obj[index]
    except Exception as exc:
        raise _Throw(ErrorObject(exc)) from exc


async def _expr_lambda(interp: Interpreter, node: Any, env: Env) -> Any:
    return SpanstackFunction(
        interp,
        "<lambda>",
        node.params,
        node.body,
        env,
        is_async=bool(getattr(node, "is_async", False)),
        defining_class=interp.current_class,
        span=getattr(node, "span", None),
    )


async def _expr_await(interp: Interpreter, node: Any, env: Env) -> Any:
    value = await interp.eval(node.expr, env)
    if inspect.isawaitable(value):
        try:
            return await value
        except (_Throw, _Return, _Break, _Continue, SpanstackRuntimeError):
            raise
        except Exception as exc:
            raise _Throw(ErrorObject(exc)) from exc
    return value


def match_pattern(pattern: Any, value: Any) -> dict[str, Any] | None:
    """Match a value against a pattern node; bindings dict or None."""
    kind = type(pattern).__name__
    if kind == "LiteralPattern":
        if isinstance(pattern.value, bool) or isinstance(value, bool):
            return {} if pattern.value is value else None
        return {} if pattern.value == value else None
    if kind == "NamePattern":
        if pattern.name == "_":
            return {}
        if "." in pattern.name:
            # Dotted pattern (e.g. Color.Red) matches that enum variant.
            if (
                isinstance(value, SpanstackEnumVariant)
                and f"{value.enum.name}.{value.name}" == pattern.name
            ):
                return {}
            return None
        return {pattern.name: value}
    if kind == "ListPattern":
        if not isinstance(value, (list, tuple, range)):
            return None
        elements = list(pattern.elements or [])
        if len(elements) != len(value):
            return None
        bindings: dict[str, Any] = {}
        for sub, item in zip(elements, value, strict=True):
            matched = match_pattern(sub, item)
            if matched is None:
                return None
            bindings.update(matched)
        return bindings
    if kind == "OrPattern":
        for alternative in pattern.alternatives or []:
            matched = match_pattern(alternative, value)
            if matched is not None:
                return matched
        return None
    return None


async def _expr_match(interp: Interpreter, node: Any, env: Env) -> Any:
    subject = await interp.eval(node.subject, env)
    for arm in node.arms or []:
        bindings = match_pattern(arm.pattern, subject)
        if bindings is None:
            continue
        child = Env(env)
        for name, value in bindings.items():
            child.define(name, value)
        if getattr(arm, "guard", None) is not None:
            try:
                guard_ok = truthy(await interp.eval(arm.guard, child))
            except Exception:  # a failing guard means the arm does not match
                guard_ok = False
            if not guard_ok:
                continue
        body = arm.body
        if isinstance(body, (A.Block, list)):
            return await interp.exec_block(body, child)
        return await interp.eval(body, child)
    return None


async def _expr_interpolated(interp: Interpreter, node: Any, env: Env) -> Any:
    parts: list[str] = []
    for part in node.parts or []:
        if isinstance(part, str):
            parts.append(part)
        else:
            parts.append(display(await interp.eval(part, env)))
    return "".join(parts)


_EXPR_HANDLERS: dict[str, Callable[..., Any]] = {
    "Literal": _expr_literal,
    "ListLit": _expr_list,
    "DictLit": _expr_dict,
    "Name": _expr_name,
    "Binary": _expr_binary,
    "Unary": _expr_unary,
    "Ternary": _expr_ternary,
    "Call": _expr_call,
    "Member": _expr_member,
    "Index": _expr_index,
    "Lambda": _expr_lambda,
    "Await": _expr_await,
    "Match": _expr_match,
    "InterpolatedString": _expr_interpolated,
    "Assign": _stmt_assign,
}

__all__ = [
    "DEFAULT_RECURSION_LIMIT",
    "Env",
    "ErrorObject",
    "Interpreter",
    "SpanstackClass",
    "SpanstackEnum",
    "SpanstackEnumVariant",
    "SpanstackFunction",
    "SpanstackInstance",
    "SpanstackInterface",
    "SpanstackModule",
    "SpanstackRuntimeError",
    "display",
    "match_pattern",
    "truthy",
    "type_name_of",
]
