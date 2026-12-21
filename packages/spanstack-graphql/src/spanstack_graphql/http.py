"""HTTP mounting for a GraphQL schema, duck-typed against the app.

    mount_graphql(app, schema)                 # POST/GET /graphql
    mount_graphql(app, schema, path="/api/graphql", playground=True)

``app`` only needs ``get(path)`` / ``post(path)`` decorator factories
(Spanstack's Application/Router satisfy this). Requests are duck-typed
too: ``await request.json()``, ``request.query_params`` (mapping) and
``request.headers.get("accept")``. When ``spanstack_http`` is importable
its JSON/HTML responses are used; otherwise small local response objects
with ``body``/``status_code``/``headers`` are returned, so this package
stays dependency-free.

POST body: ``{"query": ..., "variables": {...}, "operationName": ...}``
(``variables`` may also be a JSON string). GET accepts ``?query=``,
``?variables=`` (JSON) and ``?operationName=``; a GET with
``Accept: text/html`` and no query — or ``GET {path}/playground`` —
serves a self-contained playground page (no external assets).
"""

from __future__ import annotations

import html
import inspect
import json
from typing import Any

from spanstack_graphql.execution import Schema

__all__ = ["GraphQLHTTPResponse", "mount_graphql", "playground_html"]


class GraphQLHTTPResponse:
    """Fallback response used when spanstack_http is not installed."""

    def __init__(
        self, body: str, *, status_code: int = 200, content_type: str = "application/json"
    ) -> None:
        self.body = body.encode("utf-8")
        self.status_code = status_code
        self.headers = {"content-type": content_type}


def _json_response(payload: dict[str, Any], status_code: int = 200) -> Any:
    try:
        from spanstack_http import JSONResponse
    except ImportError:
        return GraphQLHTTPResponse(json.dumps(payload), status_code=status_code)
    return JSONResponse(payload, status_code=status_code)


def _html_response(page: str) -> Any:
    try:
        from spanstack_http import HTMLResponse
    except ImportError:
        return GraphQLHTTPResponse(page, content_type="text/html; charset=utf-8")
    return HTMLResponse(page)


def playground_html(path: str = "/graphql", *, title: str = "Spanstack GraphQL") -> str:
    """A minimal offline playground: query editor + variables + result."""
    endpoint = json.dumps(path)
    safe_title = html.escape(title)
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{safe_title}</title>
<style>
body{{font-family:system-ui,sans-serif;margin:0;display:flex;flex-direction:column;height:100vh}}
header{{padding:.6rem 1rem;background:#101426;color:#fff;display:flex;gap:1rem;align-items:center}}
main{{flex:1;display:grid;grid-template-columns:1fr 1fr;gap:1px;background:#ccc;min-height:0}}
textarea,pre{{border:0;padding:1rem;font-family:ui-monospace,monospace;font-size:14px;overflow:auto}}
textarea{{resize:none;outline:none}} pre{{background:#f7f7fa;margin:0;white-space:pre-wrap}}
button{{background:#6366f1;color:#fff;border:0;border-radius:6px;padding:.4rem 1rem;cursor:pointer}}
</style></head>
<body>
<header><strong>{safe_title}</strong><span>{html.escape(path)}</span>
<button id="run" type="button">Run (Ctrl+Enter)</button></header>
<main>
<textarea id="query" aria-label="GraphQL query">{{ __schema {{ queryType {{ name }} }} }}</textarea>
<pre id="result" aria-label="Result">Press Run.</pre>
</main>
<textarea id="variables" aria-label="Variables (JSON)" rows="3"
  style="border-top:1px solid #ccc">{{}}</textarea>
<script>
const endpoint = {endpoint};
async function run() {{
  const result = document.getElementById('result');
  let variables = {{}};
  try {{ variables = JSON.parse(document.getElementById('variables').value || '{{}}'); }}
  catch (e) {{ result.textContent = 'Variables are not valid JSON: ' + e; return; }}
  result.textContent = 'Running...';
  try {{
    const response = await fetch(endpoint, {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{query: document.getElementById('query').value, variables}})
    }});
    result.textContent = JSON.stringify(await response.json(), null, 2);
  }} catch (e) {{ result.textContent = String(e); }}
}}
document.getElementById('run').addEventListener('click', run);
document.addEventListener('keydown', (e) => {{
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') run();
}});
</script>
</body></html>"""


def mount_graphql(
    app: Any,
    schema: Schema,
    path: str = "/graphql",
    *,
    playground: bool = True,
    context: Any = None,
    context_factory: Any = None,
) -> Schema:
    """Register GraphQL handlers on ``app`` and return ``schema``.

    ``context`` is passed to resolvers as ``info.context``;
    ``context_factory(request)`` (sync or async) overrides it per request.
    Without either, the context is ``{"request": request}``.
    """
    path = "/" + path.strip("/")

    async def make_context(request: Any) -> Any:
        if context_factory is not None:
            value = context_factory(request)
            if inspect.isawaitable(value):
                value = await value
            return value
        if context is not None:
            return context
        return {"request": request}

    async def run_query(request: Any, payload: dict[str, Any]) -> Any:
        query = payload.get("query")
        if not isinstance(query, str) or not query.strip():
            return _json_response({"errors": [{"message": "Must provide a query string."}]}, 400)
        variables = payload.get("variables")
        if isinstance(variables, str):
            try:
                variables = json.loads(variables) if variables.strip() else {}
            except ValueError:
                return _json_response(
                    {"errors": [{"message": "Variables are not valid JSON."}]}, 400
                )
        if variables is not None and not isinstance(variables, dict):
            return _json_response({"errors": [{"message": "Variables must be an object."}]}, 400)
        operation_name = payload.get("operationName") or payload.get("operation_name")
        result = await schema.execute(
            query,
            variables=variables,
            operation_name=operation_name,
            context=await make_context(request),
        )
        # Request/validation errors -> 400; execution (incl. partial) -> 200.
        return _json_response(result.to_dict(), 200 if result.executed else 400)

    async def graphql_post(request: Any) -> Any:
        try:
            payload = await request.json()
        except Exception:
            return _json_response({"errors": [{"message": "Request body is not valid JSON."}]}, 400)
        if not isinstance(payload, dict):
            return _json_response(
                {"errors": [{"message": "Request body must be a JSON object."}]}, 400
            )
        return await run_query(request, payload)

    async def graphql_get(request: Any) -> Any:
        params = getattr(request, "query_params", None) or {}
        query = params.get("query") if hasattr(params, "get") else None
        if not query:
            accept = ""
            headers = getattr(request, "headers", None)
            if headers is not None and hasattr(headers, "get"):
                accept = headers.get("accept") or headers.get("Accept") or ""
            if playground and "text/html" in accept:
                return _html_response(playground_html(path))
            return _json_response({"errors": [{"message": "Must provide a query string."}]}, 400)
        return await run_query(
            request,
            {
                "query": query,
                "variables": params.get("variables"),
                "operationName": params.get("operationName"),
            },
        )

    async def graphql_playground(request: Any) -> Any:
        return _html_response(playground_html(path))

    app.post(path)(graphql_post)
    app.get(path)(graphql_get)
    if playground:
        app.get(f"{path}/playground")(graphql_playground)
    return schema
