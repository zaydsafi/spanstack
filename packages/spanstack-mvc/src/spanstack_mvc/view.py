"""The ``.spans`` view engine.

A view is a ``.spans`` file whose first non-empty line is ``@view``::

    @view
    @extends("layouts/app")
    @section("content")
      <h1>{{ title }}</h1>
      @foreach(post in posts)
        <a href="{{ url('posts.show', id=post.id) }}">{{ post.title }}</a>
      @endforeach
    @endsection

Directives are transformed to the spanstack-templates syntax
(``{% block %}``, ``{% include "x" with a=1 %}``,
``{% component "x" type="success" %}slot{% endcomponent %}``) and the
result is compiled by that engine with autoescaping on and only the
registered helpers allowlisted for calls (``url``/``route``/``asset``/
``csrf_token``/``csrf_field``/``method_field``/``old``).  Legacy
``{% %}`` tags and ``{{ }}`` output pass through unchanged;
``{!! expr !!}`` is raw output and ``{{-- ... --}}`` a comment.

Name resolution: ``posts/index``, ``posts.index`` and
``posts/index.spans`` all mean ``<views_dir>/posts/index.spans``.
``@include`` falls back to ``partials/`` then ``components/``;
``@component`` falls back to ``components/`` then ``partials/``.
In-memory ``templates`` take precedence over ``views_dir`` files, and
the views shipped with this package are the last resort, so
``welcome``/``errors/404``/``auth/login`` render with no setup.
Compiled views are cached (bounded LRU, invalidated by file mtime or
dict-source change).  Names that would escape the views directory are
rejected.
"""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import html
import inspect
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from spanstack_http import HTMLResponse
from spanstack_templates import Environment, Markup, Template, TemplateNotFound, TemplateSyntaxError

__all__ = ["VIEW_DIRECTIVE", "ViewEngine", "ViewNotFound", "is_view_source"]

VIEW_DIRECTIVE = "@view"

HELPER_NAMES = ("url", "route", "asset", "csrf_token", "csrf_field", "method_field", "old")

_SHIPPED_VIEWS_DIR = Path(__file__).parent / "views"
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_DIRECTIVE_RE = re.compile(
    r"@(?P<name>extends|section|endsection|yield|include|component|endcomponent|"
    r"if|elseif|else|endif|foreach|endforeach|for|endfor|csrf|method|auth|endauth|"
    r"guest|endguest)\b"
)
_ARGS_DIRECTIVES = frozenset(
    {
        "extends",
        "section",
        "yield",
        "include",
        "component",
        "if",
        "elseif",
        "foreach",
        "for",
        "method",
    }
)
_COMMENT_RE = re.compile(r"\{\{--.*?--\}\}", re.DOTALL)
_RAW_RE = re.compile(r"\{!!(.*?)!!\}", re.DOTALL)
_AT_PLACEHOLDER = "\x00spanstack-mvc-at\x00"


class ViewNotFound(TemplateNotFound):
    """Raised when a view name cannot be resolved (or escapes its root)."""


def is_view_source(source: str) -> bool:
    """True when ``source`` is a ``.spans`` view (first non-empty line
    starts with the ``@view`` directive)."""
    if not isinstance(source, str):
        return False
    for line in source.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        return stripped == VIEW_DIRECTIVE or stripped.startswith(
            (VIEW_DIRECTIVE + " ", VIEW_DIRECTIVE + "\t")
        )
    return False


def _strip_view_directive(source: str) -> str:
    lines = source.splitlines(keepends=True)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped == VIEW_DIRECTIVE or stripped.startswith(
            (VIEW_DIRECTIVE + " ", VIEW_DIRECTIVE + "\t")
        ):
            # "@view" alone (or with trailing words) drops the line;
            # content after the directive on the same line is kept.
            rest = stripped[len(VIEW_DIRECTIVE) :].strip()
            if rest and rest[0] in "<{(":
                indent = line[: len(line) - len(line.lstrip())]
                lines[index] = f"{indent}{rest}\n"
            else:
                lines[index] = ""
        break
    return "".join(lines)


class _CsrfToken(str):
    """The CSRF token as a string that is also callable.

    ``{{ csrf_token }}`` renders the token and ``{{ csrf_token() }}``
    calls it, so both spellings work in views.
    """

    __slots__ = ()

    def __call__(self) -> str:
        return str(self)


class _ViewEnvironment(Environment):
    """Templates environment whose ``get_template`` resolves view names
    through the owning :class:`ViewEngine` (extends/include/component
    targets therefore get the same resolution, transform and cache)."""

    def __init__(self, engine: ViewEngine, *, autoescape: bool) -> None:
        kwargs: dict[str, Any] = {"autoescape": autoescape, "cache": False}
        if "callable_names" in inspect.signature(Environment.__init__).parameters:
            kwargs["callable_names"] = set(HELPER_NAMES)
        super().__init__(**kwargs)
        self._engine = engine

    def get_template(self, name: str) -> Template:
        return self._engine._get_compiled(name)


class ViewEngine:
    """Render ``.spans`` views from a directory and/or in-memory dict."""

    def __init__(
        self,
        views_dir: str | Path | None = None,
        templates: Mapping[str, str] | None = None,
        router: Any = None,
        static_url: str = "/static",
        autoescape: bool = True,
        cache: bool = True,
        *,
        cache_size: int = 128,
    ) -> None:
        self.views_dir = Path(views_dir) if views_dir is not None else None
        self.templates: dict[str, str] = dict(templates or {})
        self.router = router
        self.app: Any = None
        self.static_url = static_url
        self.autoescape = autoescape
        self.cache = cache
        self.cache_size = max(1, cache_size)
        self.shared: dict[str, Any] = {}
        self._composers: list[tuple[str, Callable[..., Any]]] = []
        self._compiled: OrderedDict[str, tuple[tuple[Any, ...], Template]] = OrderedDict()
        self._cache_hits = 0
        self._cache_misses = 0
        self._environment = _ViewEnvironment(self, autoescape=autoescape)

    # -- shared data / composers ---------------------------------------------
    def share(self, key: str, value: Any) -> ViewEngine:
        """Share ``value`` with every view as ``key``.  Chainable."""
        self.shared[key] = value
        return self

    def composer(self, name: str, fn: Callable[..., Any] | None = None) -> Callable[..., Any]:
        """Register a view composer: ``fn(context, request) -> dict``.

        ``name`` is a view name (``posts/index``), a glob
        (``posts/*``) or ``"*"`` for every view.  Composer data fills
        in under explicitly passed context.  Usable as a decorator.
        """
        if fn is None:

            def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
                self._composers.append((name, func))
                return func

            return decorator
        self._composers.append((name, fn))
        return fn

    # -- name resolution --------------------------------------------------------
    @staticmethod
    def _normalize(name: str) -> str:
        """``posts.index``/``posts/index.spans`` -> ``posts/index``."""
        if not isinstance(name, str) or not name.strip():
            raise ViewNotFound(str(name))
        text = name.strip().replace("\\", "/")
        if text.endswith(".spans"):
            text = text[: -len(".spans")]
        text = text.strip("/")
        if "/" not in text and "." in text:
            text = text.replace(".", "/")
        segments = text.split("/")
        if any(_SEGMENT_RE.match(segment) is None for segment in segments):
            # Covers "..", absolute paths, empty segments and anything
            # that could escape the views root.
            raise ViewNotFound(name)
        return "/".join(segments)

    def _candidates(self, normalized: str, kind: str | None) -> list[str]:
        candidates = [f"{normalized}.spans"]
        if kind == "component":
            fallbacks = (f"components/{normalized}.spans", f"partials/{normalized}.spans")
        else:  # include and plain render both prefer partials/
            fallbacks = (f"partials/{normalized}.spans", f"components/{normalized}.spans")
        for fallback in fallbacks:
            if fallback not in candidates:
                candidates.append(fallback)
        return candidates

    def _dict_index(self) -> dict[str, str]:
        index: dict[str, str] = {}
        for key in self.templates:
            try:
                index.setdefault(f"{self._normalize(key)}.spans", key)
            except ViewNotFound:
                continue
        return index

    def _resolve(self, name: str, kind: str | None = None) -> tuple[str, str, str, tuple[Any, ...]]:
        """Resolve to (canonical name, source, origin, fingerprint)."""
        normalized = self._normalize(name)
        dict_index = self._dict_index()
        roots: list[tuple[str, Path | None]] = [
            ("views_dir", self.views_dir),
            ("shipped", _SHIPPED_VIEWS_DIR),
        ]
        for candidate in self._candidates(normalized, kind):
            key = dict_index.get(candidate)
            if key is not None:
                source = self.templates[key]
                fingerprint: tuple[Any, ...] = (
                    "dict",
                    candidate,
                    hashlib.sha256(source.encode()).hexdigest(),
                )
                return candidate, source, "dict", fingerprint
            for origin, root in roots:
                if root is None:
                    continue
                base = root.resolve()
                path = (base / candidate).resolve()
                if not path.is_relative_to(base) or not path.is_file():
                    continue
                stat = path.stat()
                fingerprint = (origin, str(path), stat.st_mtime_ns, stat.st_size)
                return candidate, path.read_text(encoding="utf-8"), origin, fingerprint
        raise ViewNotFound(name)

    def exists(self, name: str) -> bool:
        """True when ``name`` resolves to a view (any origin)."""
        try:
            self._resolve(name)
        except ViewNotFound:
            return False
        return True

    # -- compilation -------------------------------------------------------------
    def _get_compiled(self, name: str, kind: str | None = None) -> Template:
        canonical, source, _origin, fingerprint = self._resolve(name, kind)
        if self.cache:
            entry = self._compiled.get(canonical)
            if entry is not None and entry[0] == fingerprint:
                self._compiled.move_to_end(canonical)
                self._cache_hits += 1
                return entry[1]
        self._cache_misses += 1
        template = Template(
            self._transform(source, canonical),
            name=canonical,
            environment=self._environment,
        )
        if self.cache:
            self._compiled[canonical] = (fingerprint, template)
            self._compiled.move_to_end(canonical)
            while len(self._compiled) > self.cache_size:
                self._compiled.popitem(last=False)
        return template

    def clear_cache(self) -> None:
        self._compiled.clear()
        self._cache_hits = 0
        self._cache_misses = 0

    def cache_info(self) -> dict[str, Any]:
        return {
            "enabled": self.cache,
            "size": len(self._compiled),
            "max_size": self.cache_size,
            "hits": self._cache_hits,
            "misses": self._cache_misses,
            "templates": list(self._compiled),
        }

    # -- directive transform --------------------------------------------------------
    def transform_source(self, source: str, name: str | None = None) -> str:
        """Transform view source to spanstack-templates source."""
        return self._transform(source, name or "<view>")

    def _transform(self, source: str, template_name: str) -> str:
        text = _strip_view_directive(source)
        text = _COMMENT_RE.sub("", text)
        text = _RAW_RE.sub(lambda match: "{{ (" + match.group(1).strip() + ")|safe }}", text)
        text = text.replace("@@", _AT_PLACEHOLDER)
        out: list[str] = []
        pos = 0
        while True:
            match = _DIRECTIVE_RE.search(text, pos)
            if match is None:
                out.append(text[pos:])
                break
            directive = match.group("name")
            line = text.count("\n", 0, match.start()) + 1
            rest = text[match.end() :]
            args: str | None = None
            consumed = match.end()
            stripped = rest.lstrip(" \t")
            if stripped.startswith("("):
                open_index = match.end() + (len(rest) - len(stripped))
                args, consumed = self._read_parenthesized(text, open_index, template_name, line)
            if args is None and directive in _ARGS_DIRECTIVES:
                # "@if" in prose or an email address is not a directive;
                # at the start of a line it is one, and a syntax error.
                line_start = text.rfind("\n", 0, match.start()) + 1
                if text[line_start : match.start()].strip():
                    out.append(text[pos : match.end()])
                    pos = match.end()
                    continue
            out.append(text[pos : match.start()])
            out.append(self._directive(directive, args, template_name, line))
            pos = consumed
        return "".join(out).replace(_AT_PLACEHOLDER, "@")

    @staticmethod
    def _read_parenthesized(
        text: str, open_index: int, template_name: str, line: int
    ) -> tuple[str, int]:
        depth = 0
        quote: str | None = None
        index = open_index
        while index < len(text):
            char = text[index]
            if quote is not None:
                if char == "\\":
                    index += 1
                elif char == quote:
                    quote = None
            elif char in ("'", '"'):
                quote = char
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    return text[open_index + 1 : index], index + 1
            index += 1
        raise TemplateSyntaxError("unclosed '(' in view directive", line, template_name)

    @staticmethod
    def _split_args(args: str) -> list[str]:
        """Split directive arguments on top-level commas."""
        parts: list[str] = []
        depth = 0
        quote: str | None = None
        start = 0
        index = 0
        while index < len(args):
            char = args[index]
            if quote is not None:
                if char == "\\":
                    index += 1
                elif char == quote:
                    quote = None
            elif char in ("'", '"'):
                quote = char
            elif char in "([{":
                depth += 1
            elif char in ")]}":
                depth -= 1
            elif char == "," and depth == 0:
                parts.append(args[start:index].strip())
                start = index + 1
            index += 1
        tail = args[start:].strip()
        if tail:
            parts.append(tail)
        return parts

    def _literal_name(self, expression: str, kind: str | None) -> str | None:
        """Canonical name for a quoted literal, else None (dynamic name)."""
        try:
            value = ast.literal_eval(expression.strip())
        except (ValueError, SyntaxError):
            return None
        if not isinstance(value, str):
            return None
        canonical, _source, _origin, _fingerprint = self._resolve(value, kind)
        return canonical

    def _directive(self, directive: str, args: str | None, template_name: str, line: int) -> str:
        def require_args() -> str:
            if args is None or not args.strip():
                raise TemplateSyntaxError(
                    f"@{directive} requires ( ... ) arguments", line, template_name
                )
            return args.strip()

        if directive == "extends":
            expression = require_args()
            canonical = self._literal_name(expression, None)
            target = f'"{canonical}"' if canonical else expression
            return f"{{% extends {target} %}}"
        if directive in ("include", "component"):
            parts = self._split_args(require_args())
            if not parts:
                raise TemplateSyntaxError(f"@{directive} requires a view name", line, template_name)
            canonical = self._literal_name(parts[0], directive)
            target = f'"{canonical}"' if canonical else parts[0]
            extras = ", ".join(parts[1:])
            if directive == "include":
                return f"{{% include {target}" + (f" with {extras}" if extras else "") + " %}"
            return f"{{% component {target}" + (f" {extras}" if extras else "") + " %}"
        if directive == "endcomponent":
            return "{% endcomponent %}"
        if directive == "section":
            parts = self._split_args(require_args())
            section = self._section_name(parts[0], template_name, line)
            if len(parts) > 1:  # inline @section("title", expr)
                return f"{{% block {section} %}}{{{{ {parts[1]} }}}}{{% endblock %}}"
            return f"{{% block {section} %}}"
        if directive == "endsection":
            return "{% endblock %}"
        if directive == "yield":
            parts = self._split_args(require_args())
            section = self._section_name(parts[0], template_name, line)
            default = f"{{{{ {parts[1]} }}}}" if len(parts) > 1 else ""
            return f"{{% block {section} %}}{default}{{% endblock %}}"
        if directive == "if":
            return f"{{% if {require_args()} %}}"
        if directive == "elseif":
            return f"{{% elif {require_args()} %}}"
        if directive == "else":
            return "{% else %}"
        if directive == "endif":
            return "{% endif %}"
        if directive in ("foreach", "for"):
            return f"{{% for {require_args()} %}}"
        if directive in ("endforeach", "endfor"):
            return "{% endfor %}"
        if directive == "csrf":
            return "{{ csrf_field() }}"
        if directive == "method":
            return "{{ method_field(" + require_args() + ") }}"
        if directive == "auth":
            return "{% if user %}"
        if directive == "endauth":
            return "{% endif %}"
        if directive == "guest":
            return "{% if not user %}"
        if directive == "endguest":
            return "{% endif %}"
        raise TemplateSyntaxError(f"unknown view directive @{directive}", line, template_name)

    @staticmethod
    def _section_name(expression: str, template_name: str, line: int) -> str:
        try:
            value = ast.literal_eval(expression.strip())
        except (ValueError, SyntaxError):
            value = None
        if not isinstance(value, str) or re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", value) is None:
            raise TemplateSyntaxError(
                "section/yield name must be a quoted identifier", line, template_name
            )
        return value

    # -- helpers ---------------------------------------------------------------------
    def _url(self, _route_name: str, **params: Any) -> str:
        # ``_route_name`` so a route parameter may itself be called
        # ``name``: url('hello', name='ada').
        converted = {
            key: value.get_route_key() if callable(getattr(value, "get_route_key", None)) else value
            for key, value in params.items()
        }
        router = self.router
        if router is not None and hasattr(router, "url_for"):
            try:
                return str(router.url_for(_route_name, **converted))
            except KeyError:
                pass
        return "/" + str(_route_name).lstrip("/")

    def _asset(self, path: str) -> str:
        text = str(path)
        if text.startswith(("http://", "https://", "//", "data:")):
            return text
        return f"{self.static_url.rstrip('/')}/{text.lstrip('/')}"

    @staticmethod
    def _request_value(request: Any, *keys: str) -> Any:
        if request is None:
            return None
        state = getattr(request, "state", None)
        if isinstance(state, Mapping):
            for key in keys:
                if state.get(key) is not None:
                    return state[key]
        scope = getattr(request, "scope", None)
        if isinstance(scope, Mapping):
            for key in keys:
                if scope.get(key) is not None:
                    return scope[key]
        session = getattr(request, "session", None)
        if isinstance(session, Mapping):
            for key in keys:
                if session.get(key) is not None:
                    return session[key]
        for key in keys:
            value = getattr(request, key, None)
            if value is not None and not callable(value):
                return value
        return None

    def _helpers(self, request: Any, context: Mapping[str, Any]) -> dict[str, Any]:
        token = (
            self._request_value(request, "csrf_token", "_csrf", "csrf")
            or context.get("csrf_token")
            or ""
        )
        old_input = (
            context.get("old_input")
            or self._request_value(request, "old_input", "_old_input", "old")
            or {}
        )

        def csrf_field() -> Markup:
            return Markup(
                f'<input type="hidden" name="_csrf" value="{html.escape(str(token), quote=True)}">'
            )

        def method_field(method: str) -> Markup:
            return Markup(
                '<input type="hidden" name="_method" '
                f'value="{html.escape(str(method).upper(), quote=True)}">'
            )

        def old(key: str, default: Any = "") -> Any:
            if isinstance(old_input, Mapping) and key in old_input:
                return old_input[key]
            return default

        return {
            "url": self._url,
            "route": self._url,
            "asset": self._asset,
            "csrf_token": _CsrfToken(str(token)),
            "csrf_field": csrf_field,
            "method_field": method_field,
            "old": old,
        }

    # -- rendering ---------------------------------------------------------------------
    def _build_context(
        self,
        name: str,
        context: Mapping[str, Any] | None,
        request: Any,
        kwargs: Mapping[str, Any],
    ) -> dict[str, Any]:
        explicit = {**dict(context or {}), **dict(kwargs)}
        base: dict[str, Any] = dict(self.shared)
        if request is not None:
            base.setdefault("request", request)
            user = self._request_value(request, "user")
            if user is not None:
                base.setdefault("user", user)
            errors = self._request_value(request, "errors")
            if errors is not None:
                base.setdefault("errors", errors)
        base.setdefault("errors", {})
        # Composers see shared + explicit data; their output fills in
        # under the explicit context.
        try:
            normalized = self._normalize(name)
        except ViewNotFound:
            normalized = name
        for pattern, fn in self._composers:
            if pattern == "*":
                pattern_normalized = "*"
            else:
                # "posts.*" and "posts/*" both glob over normalized names.
                candidate = pattern.removesuffix(".spans")
                if "/" not in candidate:
                    candidate = candidate.replace(".", "/")
                pattern_normalized = candidate.strip("/")
            if pattern_normalized != "*" and not fnmatch.fnmatch(normalized, pattern_normalized):
                continue
            try:
                arity = len(
                    [
                        parameter
                        for parameter in inspect.signature(fn).parameters.values()
                        if parameter.kind
                        in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
                    ]
                )
            except (TypeError, ValueError):
                arity = 2
            result = fn({**base, **explicit}, request) if arity >= 2 else fn({**base, **explicit})
            if result:
                base.update(dict(result))
        merged = {**base, **explicit}
        merged.update(self._helpers(request, merged))
        if request is not None:
            merged.setdefault("request", request)
        return merged

    def render(
        self,
        name: str,
        context: Mapping[str, Any] | None = None,
        request: Any = None,
        **kwargs: Any,
    ) -> str:
        """Render view ``name`` to a string."""
        template = self._get_compiled(name)
        return template.render(self._build_context(name, context, request, kwargs))

    def render_string(
        self,
        source: str,
        context: Mapping[str, Any] | None = None,
        request: Any = None,
        *,
        name: str = "<string>",
        **kwargs: Any,
    ) -> str:
        """Render view source directly (extends/include still resolve)."""
        template = Template(self._transform(source, name), name=name, environment=self._environment)
        return template.render(self._build_context(name, context, request, kwargs))

    def render_response(
        self,
        name: str,
        context: Mapping[str, Any] | None = None,
        request: Any = None,
        *,
        status: int = 200,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> HTMLResponse:
        return HTMLResponse(
            self.render(name, context, request=request, **kwargs),
            status_code=status_code if status_code is not None else status,
            headers=headers,
        )

    # Laravel-flavoured alias.
    view_response = render_response
