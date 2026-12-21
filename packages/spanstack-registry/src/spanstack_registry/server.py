# Registry HTTP API as a standalone ASGI app (stdlib only).
#
# Routes (JSON unless noted)::
#
#     POST /registry/packages                      publish (API key)
#     POST /registry/packages/{name}/{version}/yank  yank (API key)
#     GET  /registry/search?q=&category=
#     GET  /registry/packages/{name}               detail + readme_html
#     GET  /registry/packages/{name}/versions
#     GET  /registry/packages/{name}/{version}     version metadata
#     GET  /registry/packages/{name}/{version}/download   artifact bytes
#     GET  /registry/categories | /featured | /trending | /stats
#     POST /registry/packages/{name}/reviews       add/replace a review
#
# Publish body: ``{"metadata": {...manifest..., "readme": "..."},
# "artifact_base64": "...", "filename": "x.zip"}``.
#
# Auth: when the store has API keys (``store.create_api_key``) or keys are
# passed explicitly, publish/yank require ``X-API-Key: ...`` (or
# ``Authorization: Bearer ...``).  With no keys configured the registry
# is open — local development only.  ``auth_checker(key) -> bool`` is an
# optional hook for enterprise identity integration.
#
# ``create_registry_app`` returns an ASGI callable mountable in any ASGI
# host; ``serve_registry`` runs it on a stdlib HTTP server for local /
# private registries (parent CLI can wire ``spanstack registry serve``).
from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote

from spanstack_registry.store import RegistryError, RegistryStore

__all__ = ["create_registry_app", "serve_registry"]


def create_registry_app(
    store: RegistryStore | Path | str,
    api_keys: set[str] | None = None,
    signing_key: str | bytes | None = None,
    auth_checker: Callable[[str | None], bool] | None = None,
    prefix: str = "/registry",
) -> Callable:
    registry = store if isinstance(store, RegistryStore) else RegistryStore(store)
    prefix = "/" + prefix.strip("/")

    def authorized(headers: dict[str, str]) -> bool:
        key = headers.get("x-api-key")
        if not key:
            auth = headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                key = auth[7:].strip()
        if auth_checker is not None:
            return bool(auth_checker(key))
        if api_keys:
            return key in api_keys
        if registry.has_api_keys():
            return registry.verify_api_key(key)
        return True  # open local registry (no keys configured)

    def route(
        method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes
    ) -> tuple[int, bytes, str, dict[str, str]]:
        def json_response(data: Any, status: int = 200) -> tuple:
            return status, json.dumps(data).encode(), "application/json", {}

        if not path.startswith(prefix):
            raise RegistryError("not found", status=404)
        rest = [unquote(part) for part in path[len(prefix) :].strip("/").split("/") if part]

        if method == "POST" and rest == ["packages"]:
            if not authorized(headers):
                raise RegistryError("unauthorized: valid API key required", status=401)
            payload = _json_body(body)
            metadata = payload.get("metadata") or {}
            encoded = payload.get("artifact_base64") or ""
            try:
                artifact = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise RegistryError(f"invalid artifact_base64: {exc}", status=422) from exc
            record = registry.publish(
                metadata,
                artifact,
                filename=str(payload.get("filename") or "package.zip"),
                signing_key=signing_key,
            )
            return json_response({"package": record}, status=201)

        if method == "POST" and len(rest) == 4 and rest[0] == "packages" and rest[3] == "yank":
            if not authorized(headers):
                raise RegistryError("unauthorized: valid API key required", status=401)
            payload = _json_body(body)
            record = registry.yank(rest[1], rest[2], reason=str(payload.get("reason") or ""))
            return json_response({"package": record})

        if method == "POST" and len(rest) == 3 and rest[0] == "packages" and rest[2] == "reviews":
            payload = _json_body(body)
            review = registry.add_review(
                rest[1],
                user=str(payload.get("user") or "anonymous"),
                rating=int(payload.get("rating") or 0),
                text=str(payload.get("text") or ""),
            )
            return json_response({"review": review}, status=201)

        if method != "GET":
            raise RegistryError("method not allowed", status=405)
        if rest == ["search"]:
            return json_response(
                {"packages": registry.search(query.get("q", ""), query.get("category"))}
            )
        if rest == ["categories"]:
            return json_response({"categories": registry.categories()})
        if rest == ["featured"]:
            return json_response({"packages": registry.featured()})
        if rest == ["trending"]:
            return json_response({"packages": registry.trending()})
        if rest == ["stats"]:
            return json_response(registry.stats())
        if len(rest) == 2 and rest[0] == "packages":
            return json_response({"package": registry.detail(rest[1])})
        if len(rest) == 3 and rest[0] == "packages" and rest[2] == "versions":
            return json_response({"versions": registry.versions(rest[1], include_yanked=True)})
        if len(rest) == 3 and rest[0] == "packages":
            return json_response({"package": registry.get_version(rest[1], rest[2])})
        if len(rest) == 4 and rest[0] == "packages" and rest[3] == "download":
            data, record = registry.download(rest[1], rest[2])
            headers_out = {
                "content-disposition": f'attachment; filename="{record["filename"]}"',
                "x-checksum-sha256": record["checksum"],
            }
            if record.get("signature"):
                headers_out["x-signature"] = record["signature"]
            return 200, data, "application/zip", headers_out
        raise RegistryError("not found", status=404)

    async def app(scope: dict, receive: Callable, send: Callable) -> None:
        if scope.get("type") == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope.get("type") != "http":
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        query = {
            key: values[0]
            for key, values in parse_qs(scope.get("query_string", b"").decode()).items()
        }
        try:
            status, payload, media_type, extra = route(
                scope.get("method", "GET"), scope.get("path", "/"), query, headers, body
            )
        except RegistryError as exc:
            status = exc.status
            payload = json.dumps({"error": exc.message}).encode()
            media_type, extra = "application/json", {}
        except Exception as exc:  # noqa: BLE001 - API boundary
            status = 500
            payload = json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode()
            media_type, extra = "application/json", {}
        response_headers = [(b"content-type", media_type.encode())]
        response_headers += [(k.encode(), v.encode()) for k, v in extra.items()]
        await send({"type": "http.response.start", "status": status, "headers": response_headers})
        await send({"type": "http.response.body", "body": payload})

    app.store = registry  # type: ignore[attr-defined]
    return app


def _json_body(body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise RegistryError(f"invalid JSON body: {exc}", status=400) from exc
    if not isinstance(data, dict):
        raise RegistryError("JSON body must be an object", status=400)
    return data


def serve_registry(
    store: RegistryStore | Path | str,
    host: str = "127.0.0.1",
    port: int = 8765,
    api_keys: set[str] | None = None,
    signing_key: str | bytes | None = None,
) -> ThreadingHTTPServer:
    """Serve the registry over real HTTP (stdlib). Returns the server;
    call ``serve_forever()`` (blocking) or run it in a thread."""
    import asyncio

    app = create_registry_app(store, api_keys=api_keys, signing_key=signing_key)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: Any) -> None:  # quiet
            pass

        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            path, _, query = self.path.partition("?")
            scope = {
                "type": "http",
                "method": self.command,
                "path": path,
                "query_string": query.encode(),
                "headers": [(k.lower().encode(), v.encode()) for k, v in self.headers.items()],
            }
            sent: list[dict] = []

            async def receive() -> dict:
                return {"type": "http.request", "body": body}

            async def send(message: dict) -> None:
                sent.append(message)

            asyncio.run(app(scope, receive, send))
            status = 500
            headers: list[tuple[bytes, bytes]] = []
            payload = b""
            for message in sent:
                if message["type"] == "http.response.start":
                    status = message["status"]
                    headers = message["headers"]
                elif message["type"] == "http.response.body":
                    payload += message.get("body", b"")
            self.send_response(status)
            for key, value in headers:
                self.send_header(key.decode(), value.decode())
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _handle
        do_POST = _handle
        do_PUT = _handle
        do_DELETE = _handle

    return ThreadingHTTPServer((host, port), Handler)
