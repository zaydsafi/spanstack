# OpenAPI 3.1 generation + TypeScript client generation (Milestone 5).
#
# Routes opt into richer documentation with metadata kwargs accepted by
# every routing decorator:
#
#     @app.post("/posts", schema=PostSchema, summary="Create a post",
#               tags=["posts"], security=True,
#               responses={201: PostSchema})
#     async def create_post(request): ...
#
# ``schema``/``responses`` values may be spanstack-validation Schema
# objects (their to_json_schema() is used) or plain JSON-schema dicts.
# Path parameters are typed from their route converters. A
# ``bearerAuth`` security scheme is always declared; routes with
# ``security=True`` (or a list) reference it.
from __future__ import annotations

import html
import json
import re
from typing import Any

_PARAM_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)(?::([a-z]+))?(\?)?\}")
_CONVERTER_SCHEMAS: dict[str, dict[str, Any]] = {
    "str": {"type": "string"},
    "slug": {"type": "string"},
    "path": {"type": "string"},
    "int": {"type": "integer"},
    "float": {"type": "number"},
    "uuid": {"type": "string", "format": "uuid"},
}
_STATUS_TEXT = {
    200: "OK",
    201: "Created",
    204: "No Content",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    409: "Conflict",
    422: "Unprocessable Entity",
    429: "Too Many Requests",
    500: "Internal Server Error",
}
_ERROR_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "success": {"type": "boolean", "enum": [False]},
        "error": {
            "type": "object",
            "properties": {
                "status": {"type": "integer"},
                "message": {"type": "string"},
            },
            "required": ["status", "message"],
        },
        "errors": {
            "type": "object",
            "additionalProperties": {"type": "array", "items": {"type": "string"}},
        },
    },
    "required": ["success", "error"],
}


def _json_schema(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    to_json_schema = getattr(value, "to_json_schema", None)
    if callable(to_json_schema):
        return dict(to_json_schema())
    return {}


def _openapi_path(path: str) -> str:
    return _PARAM_RE.sub(lambda m: "{" + m.group(1) + "}", path)


def _operation_id(route: Any, method: str) -> str:
    name = getattr(route, "name", None) or getattr(route.handler, "__name__", "operation")
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", str(name)).strip("_")
    return cleaned or f"{method.lower()}_operation"


def generate_openapi(
    app: Any,
    *,
    title: str | None = None,
    version: str = "0.1.0",
    description: str | None = None,
) -> dict[str, Any]:
    """Build an OpenAPI 3.1 document dict from an Application's routes."""
    router = getattr(app, "router", app)
    paths: dict[str, dict[str, Any]] = {}
    for route in getattr(router, "routes", []):
        path = _openapi_path(route.path)
        operations = paths.setdefault(path, {})
        param_types = route.param_types if hasattr(route, "param_types") else {}
        optional = route.optional_params if hasattr(route, "optional_params") else set()
        parameters = [
            {
                "name": name,
                "in": "path",
                "required": name not in optional,
                "schema": dict(
                    _CONVERTER_SCHEMAS.get(param_types.get(name, "str"), {"type": "string"})
                ),
            }
            for name in route.param_names
        ]
        for method in route.methods:
            if method == "HEAD":
                continue
            operation: dict[str, Any] = {
                "operationId": _operation_id(route, method),
                "responses": {},
            }
            if route.summary:
                operation["summary"] = route.summary
            elif getattr(route.handler, "__doc__", None):
                operation["summary"] = str(route.handler.__doc__).strip().splitlines()[0]
            if route.description:
                operation["description"] = route.description
            if route.tags:
                operation["tags"] = list(route.tags)
            if parameters:
                operation["parameters"] = parameters
            if route.schema is not None and method in ("POST", "PUT", "PATCH"):
                operation["requestBody"] = {
                    "required": True,
                    "content": {
                        "application/json": {"schema": _json_schema(route.schema)},
                    },
                }
            if route.security:
                if isinstance(route.security, list):
                    operation["security"] = route.security
                else:
                    operation["security"] = [{"bearerAuth": []}]
            responses: dict[str, Any] = {}
            declared = route.responses or {}
            if declared:
                for status, schema in sorted(declared.items()):
                    entry: dict[str, Any] = {
                        "description": _STATUS_TEXT.get(int(status), "Response")
                    }
                    json_schema = _json_schema(schema)
                    if json_schema:
                        entry["content"] = {"application/json": {"schema": json_schema}}
                    responses[str(status)] = entry
            else:
                default_status = "201" if method == "POST" else "200"
                responses[default_status] = {"description": _STATUS_TEXT[int(default_status)]}
            if route.schema is not None and "422" not in responses:
                responses["422"] = {
                    "description": "Validation failed",
                    "content": {"application/json": {"schema": _ERROR_SCHEMA}},
                }
            if route.security and "401" not in responses:
                responses["401"] = {
                    "description": "Unauthorized",
                    "content": {"application/json": {"schema": _ERROR_SCHEMA}},
                }
            operation["responses"] = responses
            operations[method.lower()] = operation
    document: dict[str, Any] = {
        "openapi": "3.1.0",
        "info": {
            "title": title or getattr(app, "name", "Spanstack API"),
            "version": version,
        },
        "paths": paths,
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                    "description": "Access token or nx_ API token from /api/auth.",
                }
            },
            "schemas": {"Error": _ERROR_SCHEMA},
        },
    }
    if description:
        document["info"]["description"] = description
    return document


def docs_html(title: str, openapi_path: str = "/openapi.json") -> str:
    """Small self-contained branded API docs page (no external assets)."""
    safe_title = html.escape(title)
    safe_path = html.escape(openapi_path, quote=True)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title} — Spanstack API docs</title>
<style>
body{{background:#101426;color:#F8FAFC;font-family:Inter,system-ui,sans-serif;
margin:2rem auto;max-width:880px;padding:0 1rem}}
h1{{font-family:'Space Grotesk',sans-serif;
background:linear-gradient(90deg,#6366F1,#8B5CF6,#06B6D4);
-webkit-background-clip:text;background-clip:text;color:transparent}}
.method{{font-family:'JetBrains Mono',monospace;color:#06B6D4;text-transform:uppercase}}
.path{{font-family:'JetBrains Mono',monospace}}
.route{{border:1px solid #2b3358;border-radius:8px;padding:.75rem 1rem;
margin:.5rem 0;background:#141a33}}
.summary{{color:#94A3B8}} a{{color:#8B5CF6}}
pre{{overflow:auto;background:#0b0f1f;padding:1rem;border-radius:8px}}
</style></head><body>
<h1>{safe_title}</h1>
<p>OpenAPI document: <a href="{safe_path}">{safe_path}</a></p>
<div id="routes">Loading…</div>
<script>
fetch({json.dumps(openapi_path)}).then(r => r.json()).then(spec => {{
  const el = document.getElementById('routes');
  el.innerHTML = '';
  for (const [path, ops] of Object.entries(spec.paths || {{}})) {{
    for (const [method, op] of Object.entries(ops)) {{
      const div = document.createElement('div'); div.className = 'route';
      div.innerHTML = '<span class="method"></span> <span class="path"></span>' +
        (op.summary ? ' <span class="summary"></span>' : '');
      div.children[0].textContent = method;
      div.children[1].textContent = path;
      if (op.summary) div.children[2].textContent = '— ' + op.summary;
      el.appendChild(div);
    }}
  }}
  if (!el.children.length) el.textContent = 'No routes documented.';
}}).catch(err => {{
  document.getElementById('routes').textContent = 'Failed to load spec: ' + err;
}});
</script></body></html>"""


# -- TypeScript client generation -------------------------------------------


def _pascal(name: str) -> str:
    parts = re.split(r"[^a-zA-Z0-9]+", name)
    return "".join(part[:1].upper() + part[1:] for part in parts if part) or "Operation"


def _camel(name: str) -> str:
    pascal = _pascal(name)
    return pascal[:1].lower() + pascal[1:]


def _ts_type(schema: dict[str, Any]) -> str:
    if not schema:
        return "unknown"
    if "enum" in schema:
        return " | ".join(json.dumps(value) for value in schema["enum"])
    raw_type = schema.get("type")
    if isinstance(raw_type, list):
        return " | ".join(_ts_type({**schema, "type": item}) for item in raw_type)
    if raw_type == "string":
        return "string"
    if raw_type in ("integer", "number"):
        return "number"
    if raw_type == "boolean":
        return "boolean"
    if raw_type == "null":
        return "null"
    if raw_type == "array":
        return f"Array<{_ts_type(schema.get('items') or {})}>"
    if raw_type == "object" or "properties" in schema:
        properties = schema.get("properties") or {}
        if not properties:
            additional = schema.get("additionalProperties")
            if isinstance(additional, dict):
                return f"Record<string, {_ts_type(additional)}>"
            return "Record<string, unknown>"
        required = set(schema.get("required") or [])
        fields = []
        for prop, prop_schema in properties.items():
            optional = "" if prop in required else "?"
            key = prop if re.match(r"^[A-Za-z_$][A-Za-z0-9_$]*$", prop) else json.dumps(prop)
            fields.append(f"{key}{optional}: {_ts_type(prop_schema or {})}")
        return "{ " + "; ".join(fields) + " }"
    return "unknown"


def generate_typescript_client(app_or_spec: Any, *, class_name: str = "SpanstackClient") -> str:
    """Generate a typed fetch-based TypeScript client from routes/spec.

    One method per operation (named from the route name/operationId),
    request-body interfaces from validation schemas, path parameters
    as typed arguments. Runtime is a small fetch wrapper with bearer
    token support; errors throw ``SpanstackApiError`` carrying the
    envelope's status/message/errors.
    """
    spec = app_or_spec if isinstance(app_or_spec, dict) else generate_openapi(app_or_spec)
    interfaces: list[str] = []
    methods: list[str] = []
    seen_methods: dict[str, int] = {}
    for path, operations in (spec.get("paths") or {}).items():
        for method, operation in operations.items():
            operation_id = operation.get("operationId") or f"{method}_{path}"
            method_name = _camel(operation_id)
            if method_name in seen_methods:
                seen_methods[method_name] += 1
                method_name = f"{method_name}{seen_methods[method_name]}"
            else:
                seen_methods[method_name] = 1
            params = [p for p in operation.get("parameters", []) if p.get("in") == "path"]
            args: list[str] = []
            for param in params:
                ts = _ts_type(param.get("schema") or {})
                optional = "" if param.get("required", True) else "?"
                args.append(f"{_camel(param['name'])}{optional}: {ts}")
            body_schema = (
                operation.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema")
            )
            body_arg = ""
            if body_schema:
                interface_name = f"{_pascal(operation_id)}Request"
                interfaces.append(
                    f"export interface {interface_name} {_ts_type(body_schema)}\n"
                    if body_schema.get("type") == "object"
                    else f"export type {interface_name} = {_ts_type(body_schema)};\n"
                )
                args.append(f"body: {interface_name}")
                body_arg = ", body"
            # Response type from the first 2xx declared schema, if any.
            return_type = "unknown"
            for status in sorted(operation.get("responses", {})):
                if status.startswith("2"):
                    schema = (
                        operation["responses"][status]
                        .get("content", {})
                        .get("application/json", {})
                        .get("schema")
                    )
                    if schema:
                        return_type = _ts_type(schema)
                    break
            url = path
            for param in params:
                url = url.replace(
                    "{" + param["name"] + "}",
                    "${encodeURIComponent(String(" + _camel(param["name"]) + "))}",
                )
            signature = ", ".join(args)
            methods.append(
                f"  async {method_name}({signature}): Promise<{return_type}> {{\n"
                f"    return this.request<{return_type}>({json.dumps(method.upper())}, "
                f"`{url}`{body_arg});\n  }}"
            )
    header = (
        "// Generated by `spanstack generate:client` — do not edit by hand.\n"
        "// Build Anything. Connect Everything.\n\n"
        "export class SpanstackApiError extends Error {\n"
        "  status: number;\n"
        "  errors?: Record<string, string[]>;\n"
        "  constructor(status: number, message: string, errors?: Record<string, string[]>) {\n"
        "    super(message);\n"
        "    this.name = 'SpanstackApiError';\n"
        "    this.status = status;\n"
        "    this.errors = errors;\n"
        "  }\n}\n\n"
        "export interface SpanstackClientOptions {\n"
        "  baseUrl?: string;\n"
        "  token?: string | (() => string | null | undefined);\n"
        "  fetch?: typeof fetch;\n}\n\n"
    )
    runtime = (
        f"export class {class_name} {{\n"
        "  private baseUrl: string;\n"
        "  private token?: string | (() => string | null | undefined);\n"
        "  private fetchImpl: typeof fetch;\n\n"
        "  constructor(options: SpanstackClientOptions = {}) {\n"
        "    this.baseUrl = (options.baseUrl ?? '').replace(/\\/$/, '');\n"
        "    this.token = options.token;\n"
        "    this.fetchImpl = options.fetch ?? fetch;\n"
        "  }\n\n"
        "  setToken(token: string | null): void {\n"
        "    this.token = token ?? undefined;\n"
        "  }\n\n"
        "  async request<T>(method: string, path: string, body?: unknown): Promise<T> {\n"
        "    const token = typeof this.token === 'function' ? this.token() : this.token;\n"
        "    const response = await this.fetchImpl(`${this.baseUrl}${path}`, {\n"
        "      method,\n"
        "      headers: {\n"
        "        'content-type': 'application/json',\n"
        "        ...(token ? { authorization: `Bearer ${token}` } : {}),\n"
        "      },\n"
        "      body: body === undefined ? undefined : JSON.stringify(body),\n"
        "    });\n"
        "    const data = await response.json().catch(() => null);\n"
        "    if (!response.ok) {\n"
        "      throw new SpanstackApiError(\n"
        "        data?.error?.status ?? response.status,\n"
        "        data?.error?.message ?? response.statusText,\n"
        "        data?.errors,\n"
        "      );\n"
        "    }\n"
        "    return (data?.data ?? data) as T;\n"
        "  }\n"
    )
    body = "\n".join(methods)
    return (
        header
        + "".join(interfaces)
        + ("\n" if interfaces else "")
        + runtime
        + (body + "\n" if body else "")
        + "}\n"
    )
