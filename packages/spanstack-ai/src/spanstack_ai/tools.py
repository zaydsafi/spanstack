"""Tool registry, safe built-in tools and MCP-compatible export.

Sensitive tools require a human-approval hook; with no hook they are denied
by default. Permission tags on a tool must all be present in the caller's
ToolContext permissions.
"""

from __future__ import annotations

import ast
import inspect
import ipaddress
import json
import math
import operator
import re
import socket
import sqlite3
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from spanstack_ai.types import PermissionDenied, ToolDefinition, ToolError


@dataclass
class ToolContext:
    user_id: str | None = None
    permissions: frozenset[str] = frozenset()
    approval_hook: Callable[[str, dict[str, Any], ToolContext], bool] | None = None


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    permission_tags: frozenset[str] = frozenset()
    sensitive: bool = False

    @property
    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name, description=self.description, parameters=self.parameters
        )


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"tool {tool.name!r} already registered")
        self._tools[tool.name] = tool
        return tool

    def tool(
        self,
        name: str,
        description: str = "",
        parameters: dict[str, Any] | None = None,
        *,
        permission_tags: Sequence[str] = (),
        sensitive: bool = False,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.register(
                Tool(
                    name=name,
                    description=description or (fn.__doc__ or "").strip(),
                    parameters=parameters or {"type": "object", "properties": {}},
                    handler=fn,
                    permission_tags=frozenset(permission_tags),
                    sensitive=sensitive,
                )
            )
            return fn

        return decorator

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            raise ToolError(f"unknown tool {name!r}") from None

    def list_tools(self) -> list[Tool]:
        return list(self._tools.values())

    def definitions(self) -> list[ToolDefinition]:
        return [tool.definition for tool in self._tools.values()]

    def _authorize(self, tool: Tool, args: dict[str, Any], context: ToolContext | None) -> None:
        ctx = context or ToolContext()
        missing = tool.permission_tags - ctx.permissions
        if missing:
            raise PermissionDenied(f"tool {tool.name!r} requires permissions {sorted(missing)}")
        if tool.sensitive:
            if ctx.approval_hook is None:
                raise PermissionDenied(
                    f"sensitive tool {tool.name!r} denied: no approval hook configured"
                )
            if not ctx.approval_hook(tool.name, args, ctx):
                raise PermissionDenied(f"sensitive tool {tool.name!r} denied by approval hook")

    def call(
        self, name: str, args: Mapping[str, Any] | None = None, context: ToolContext | None = None
    ) -> Any:
        tool = self.get(name)
        arguments = dict(args or {})
        self._authorize(tool, arguments, context)
        try:
            result = tool.handler(**arguments)
        except (PermissionDenied, ToolError):
            raise
        except TypeError as exc:
            raise ToolError(f"invalid arguments for tool {name!r}: {exc}") from exc
        except Exception as exc:
            raise ToolError(f"tool {name!r} failed: {exc}") from exc
        if inspect.isawaitable(result):
            result.close()  # type: ignore[attr-defined]
            raise ToolError(f"tool {name!r} is async; use acall()")
        return result

    async def acall(
        self, name: str, args: Mapping[str, Any] | None = None, context: ToolContext | None = None
    ) -> Any:
        tool = self.get(name)
        arguments = dict(args or {})
        self._authorize(tool, arguments, context)
        try:
            result = tool.handler(**arguments)
            if inspect.isawaitable(result):
                result = await result
        except (PermissionDenied, ToolError):
            raise
        except TypeError as exc:
            raise ToolError(f"invalid arguments for tool {name!r}: {exc}") from exc
        except Exception as exc:
            raise ToolError(f"tool {name!r} failed: {exc}") from exc
        return result

    # ------------------------------------------------------------------ #
    # MCP-compatible export (JSON shapes; no MCP SDK dependency)
    # ------------------------------------------------------------------ #
    def mcp_list_tools(self) -> dict[str, Any]:
        return {
            "tools": [
                {"name": t.name, "description": t.description, "inputSchema": t.parameters}
                for t in self._tools.values()
            ]
        }

    def mcp_call_tool(
        self, name: str, args: Mapping[str, Any] | None = None, context: ToolContext | None = None
    ) -> dict[str, Any]:
        try:
            result = self.call(name, args, context)
        except Exception as exc:
            return {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
        text = result if isinstance(result, str) else json.dumps(result, default=str)
        return {"content": [{"type": "text", "text": text}], "isError": False}

    def handle_jsonrpc(
        self, request: Mapping[str, Any], context: ToolContext | None = None
    ) -> dict[str, Any]:
        request_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}
        if method == "tools/list":
            result: Any = self.mcp_list_tools()
        elif method == "tools/call":
            result = self.mcp_call_tool(
                params.get("name", ""), params.get("arguments") or {}, context
            )
        elif method == "ping":
            result = {}
        else:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"method not found: {method}"},
            }
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    list = list_tools


# --------------------------------------------------------------------------- #
# Built-in safe tools
# --------------------------------------------------------------------------- #
_MATH_FUNCS: dict[str, Callable[..., float]] = {
    "sqrt": math.sqrt,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "floor": math.floor,
    "ceil": math.ceil,
}
_MATH_CONSTS = {"pi": math.pi, "e": math.e}
_BINOPS: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def safe_calculate(expression: str) -> float:
    """AST arithmetic evaluation: numbers, + - * / // % **, parentheses,
    pi/e and allowlisted math functions only. No names, attributes or calls
    to anything else."""
    tree = ast.parse(expression, mode="eval")

    def evaluate(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in _MATH_CONSTS:
            return _MATH_CONSTS[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise ToolError("exponent too large")
            return float(_BINOPS[type(node.op)](left, right))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _MATH_FUNCS
            and not node.keywords
        ):
            return float(_MATH_FUNCS[node.func.id](*[evaluate(arg) for arg in node.args]))
        raise ToolError(f"disallowed expression element: {type(node).__name__}")

    return evaluate(tree)


def calculator_tool() -> Tool:
    return Tool(
        name="calculator",
        description="Evaluate an arithmetic expression safely (e.g. '2*(3+4)').",
        parameters={
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
        },
        handler=lambda expression: {"result": safe_calculate(expression)},
    )


def datetime_tool(clock: Callable[[], datetime] | None = None) -> Tool:
    def now() -> dict[str, str]:
        moment = clock() if clock else datetime.now(UTC)
        return {
            "iso": moment.isoformat(),
            "date": moment.date().isoformat(),
            "time": moment.time().isoformat(),
        }

    return Tool(
        name="datetime_now",
        description="Current date and time (UTC).",
        parameters={"type": "object", "properties": {}},
        handler=now,
    )


def text_stats_tool() -> Tool:
    def stats(text: str) -> dict[str, Any]:
        words = text.split()
        sentences = [s for s in re.split(r"[.!?]+", text) if s.strip()]
        return {
            "characters": len(text),
            "words": len(words),
            "sentences": len(sentences),
            "avg_word_length": (sum(len(w) for w in words) / len(words)) if words else 0.0,
        }

    return Tool(
        name="text_stats",
        description="Word/character/sentence counts.",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        handler=stats,
    )


_FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|"
    r"vacuum|reindex|truncate|grant)\b",
    re.IGNORECASE,
)


def validate_select(sql: str, allowed_tables: Sequence[str]) -> None:
    """SELECT-only validation against an allowlist of tables."""
    stripped = sql.strip().rstrip(";").strip()
    if ";" in stripped:
        raise ToolError("only a single SELECT statement is allowed")
    if "--" in stripped or "/*" in stripped:
        raise ToolError("SQL comments are not allowed")
    if not re.match(r"(?is)^select\b", stripped):
        raise ToolError("only SELECT queries are allowed")
    if _FORBIDDEN_SQL.search(stripped):
        raise ToolError("query contains a forbidden keyword")
    allowed = {t.lower() for t in allowed_tables}
    referenced = re.findall(r"(?is)\b(?:from|join)\s+\"?([A-Za-z_][A-Za-z0-9_]*)\"?", stripped)
    if not referenced:
        raise ToolError("query must reference an allowlisted table")
    for table in referenced:
        if table.lower() not in allowed:
            raise ToolError(f"table {table!r} is not allowlisted")


def sqlite_query_tool(db_path: str, allowed_tables: Sequence[str], *, max_rows: int = 100) -> Tool:
    """Read-only, parameterized SELECT tool over an allowlist of tables.
    Works with a plain sqlite file; spanstack-database files are sqlite too."""

    def query(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any]:
        validate_select(sql, allowed_tables)
        uri = f"file:{urllib.parse.quote(db_path)}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute(sql, list(params or []))
            rows = [dict(row) for row in cursor.fetchmany(max_rows)]
        finally:
            conn.close()
        return {"rows": rows, "count": len(rows)}

    return Tool(
        name="db_query",
        description=(
            f"Run a read-only SELECT over allowlisted tables "
            f"{list(allowed_tables)}; use ? placeholders with params."
        ),
        parameters={
            "type": "object",
            "properties": {"sql": {"type": "string"}, "params": {"type": "array"}},
            "required": ["sql"],
        },
        handler=query,
        permission_tags=frozenset({"db:read"}),
    )


def _default_resolver(host: str) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, None)]


def _host_allowed(host: str, allowed_hosts: Sequence[str]) -> bool:
    host = host.lower()
    for pattern in allowed_hosts:
        pattern = pattern.lower()
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]) and host != pattern[2:]:
                return True
        elif host == pattern:
            return True
    return False


def validate_url(
    url: str, allowed_hosts: Sequence[str], *, resolver: Callable[[str], list[str]] | None = None
) -> str:
    """SSRF guard: http(s) only, host allowlist, and every resolved IP must be
    a public address (no private/loopback/link-local/reserved/multicast)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ToolError(f"URL scheme {parsed.scheme!r} not allowed")
    host = parsed.hostname
    if not host:
        raise ToolError("URL has no host")
    if not _host_allowed(host, allowed_hosts):
        raise ToolError(f"host {host!r} is not allowlisted")
    resolve = resolver or _default_resolver
    try:
        addresses = resolve(host)
    except Exception as exc:
        raise ToolError(f"DNS resolution failed for {host!r}: {exc}") from exc
    if not addresses:
        raise ToolError(f"DNS resolution returned no addresses for {host!r}")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ToolError(f"host {host!r} resolves to non-public address {address}; blocked")
    return url


def http_get_tool(
    allowed_hosts: Sequence[str],
    *,
    fetcher: Callable[[str], tuple[int, str]] | None = None,
    resolver: Callable[[str], list[str]] | None = None,
    max_chars: int = 20000,
    timeout: float = 15.0,
) -> Tool:
    """HTTP GET with SSRF protections. ``fetcher``/``resolver`` are injectable
    for tests; the default fetcher uses urllib and is never called in tests."""

    def fetch(url: str) -> tuple[int, str]:
        if fetcher is not None:
            return fetcher(url)
        request = urllib.request.Request(url, headers={"User-Agent": "spanstack-ai"})
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, response.read().decode("utf-8", "replace")

    def get(url: str) -> dict[str, Any]:
        validate_url(url, allowed_hosts, resolver=resolver)
        status, body = fetch(url)
        return {"status": status, "body": body[:max_chars], "truncated": len(body) > max_chars}

    return Tool(
        name="http_get",
        description=f"HTTP GET an allowlisted URL (hosts: {list(allowed_hosts)}).",
        parameters={
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        handler=get,
        permission_tags=frozenset({"http:get"}),
    )


def default_tool_registry() -> ToolRegistry:
    """Registry preloaded with the safe, permission-free built-ins."""
    registry = ToolRegistry()
    registry.register(calculator_tool())
    registry.register(datetime_tool())
    registry.register(text_stats_tool())
    return registry
