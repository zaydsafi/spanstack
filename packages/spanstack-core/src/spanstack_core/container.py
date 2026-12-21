# Service container / dependency-injection registry (brief §5.1).
#
# Lifetimes: instance (pre-built), singleton (built once), transient
# (built on every resolve), scoped (built once per request scope).
# Classes are built with constructor injection from type hints; an
# interface/abstract key can be bound to an implementation class.
# Circular dependencies raise CircularDependencyError with the chain.
from __future__ import annotations

import inspect
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar, get_type_hints

from spanstack_core.errors import CircularDependencyError, SpanstackError

T = TypeVar("T")

_LIFETIMES = ("singleton", "transient", "scoped")


class Container:
    """Registers and resolves services::

    container.register("db", Database())               # instance
    container.singleton(Cache, lambda c: Cache())     # once
    container.bind(Mailer, SmtpMailer)                # interface -> impl
    container.scoped(RequestContext, RequestContext)  # per request
    service = container.resolve(MyService)            # constructor DI
    """

    def __init__(self) -> None:
        self._instances: dict[Any, Any] = {}
        self._bindings: dict[Any, tuple[Any, str]] = {}  # key -> (factory/cls, lifetime)
        self._scope_instances: ContextVar[dict[Any, Any] | None] = ContextVar(
            "spanstack_container_scope", default=None
        )
        self._resolving: ContextVar[tuple[Any, ...]] = ContextVar(
            "spanstack_container_resolving", default=()
        )

    # -- registration --------------------------------------------------------
    def register(self, key: Any, instance: Any) -> None:
        """Register a pre-built instance."""
        self._instances[key] = instance

    def instance(self, key: Any, instance: Any) -> None:
        self.register(key, instance)

    def bind(self, key: Any, implementation: Any, lifetime: str = "transient") -> None:
        """Bind a key (often an interface class) to an implementation class
        or a factory callable ``(container) -> service`` / ``() -> service``."""
        if lifetime not in _LIFETIMES:
            raise ValueError(f"Unknown lifetime {lifetime!r}; expected one of {_LIFETIMES}")
        self._bindings[key] = (implementation, lifetime)
        self._instances.pop(key, None)

    def factory(self, key: Any, factory: Callable[[Container], Any]) -> None:
        """Transient factory (Phase 1 API, kept)."""
        self.bind(key, factory, lifetime="transient")

    def singleton(self, key: Any, factory: Any = None) -> None:
        """Register a singleton. With no factory, ``key`` itself is built."""
        self.bind(key, factory if factory is not None else key, lifetime="singleton")

    def transient(self, key: Any, factory: Any = None) -> None:
        self.bind(key, factory if factory is not None else key, lifetime="transient")

    def scoped(self, key: Any, factory: Any = None) -> None:
        """Register a per-request-scoped service."""
        self.bind(key, factory if factory is not None else key, lifetime="scoped")

    def has(self, key: Any) -> bool:
        return key in self._instances or key in self._bindings

    # -- scopes ---------------------------------------------------------------
    @contextmanager
    def scope(self) -> Iterator[Container]:
        """Open a request scope: scoped services are cached inside it and
        discarded when it closes. Application.handle opens one per request."""
        token = self._scope_instances.set({})
        try:
            yield self
        finally:
            self._scope_instances.reset(token)

    @property
    def in_scope(self) -> bool:
        return self._scope_instances.get() is not None

    # -- resolution -------------------------------------------------------------
    def resolve(self, key: Any) -> Any:
        if key in self._instances:
            return self._instances[key]
        chain = self._resolving.get()
        if key in chain:
            raise CircularDependencyError([_key_name(k) for k in (*chain, key)])
        token = self._resolving.set((*chain, key))
        try:
            if key in self._bindings:
                implementation, lifetime = self._bindings[key]
                if lifetime == "singleton":
                    instance = self._build(implementation)
                    self._instances[key] = instance
                    return instance
                if lifetime == "scoped":
                    scoped = self._scope_instances.get()
                    if scoped is None:
                        raise SpanstackError(
                            f"Scoped service {_key_name(key)} resolved outside a request "
                            "scope; wrap the call in `with container.scope():`"
                        )
                    if key not in scoped:
                        scoped[key] = self._build(implementation)
                    return scoped[key]
                return self._build(implementation)
            if isinstance(key, type):
                return self._build(key)
            raise SpanstackError(f"No service registered for {key!r}")
        finally:
            self._resolving.reset(token)

    def get(self, key: Any, default: Any = None) -> Any:
        if self.has(key) or isinstance(key, type):
            try:
                return self.resolve(key)
            except SpanstackError:
                return default
        return default

    def build(self, cls: type[T]) -> T:
        """Build a class with constructor injection (not cached)."""
        return self.resolve(cls)  # type: ignore[no-any-return]

    # -- construction ------------------------------------------------------------
    def _build(self, implementation: Any) -> Any:
        if isinstance(implementation, type):
            return self._construct(implementation)
        if callable(implementation):
            params = [
                p
                for p in inspect.signature(implementation).parameters.values()
                if p.kind
                in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                and p.default is inspect.Parameter.empty
            ]
            if params:
                return implementation(self)
            return implementation()
        return implementation

    def _lookup_by_name(self, name: str) -> type | None:
        for key in (*self._bindings, *self._instances):
            if isinstance(key, type) and key.__name__ == name:
                return key
        return None

    def _construct(self, cls: type) -> Any:
        try:
            hints = get_type_hints(cls.__init__)  # type: ignore[misc]
        except Exception:  # noqa: BLE001 - unresolved hints fall back to raw annotations
            hints = {}
        kwargs: dict[str, Any] = {}
        for name, param in inspect.signature(cls.__init__).parameters.items():  # type: ignore[misc]
            if name == "self" or param.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                continue
            annotation = hints.get(name, param.annotation)
            if isinstance(annotation, str):
                annotation = self._lookup_by_name(annotation) or annotation
            if isinstance(annotation, type) and annotation not in (
                str,
                int,
                float,
                bool,
                bytes,
                list,
                dict,
            ):
                kwargs[name] = self.resolve(annotation)
            elif param.default is not inspect.Parameter.empty:
                continue  # let the default apply
            elif annotation in (str, int, float, bool):
                raise SpanstackError(
                    f"Cannot inject parameter {name!r} of {cls.__name__}: "
                    f"primitive type {annotation.__name__} with no default and no binding"
                )
            else:
                raise SpanstackError(
                    f"Cannot inject parameter {name!r} of {cls.__name__}: "
                    "no type annotation or default"
                )
        return cls(**kwargs)


def _key_name(key: Any) -> str:
    return getattr(key, "__name__", repr(key))
