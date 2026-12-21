# In-process test client: drives an ASGI app without a network socket.
from __future__ import annotations

import asyncio
import json
import mimetypes
import uuid
from typing import Any
from urllib.parse import urlencode, urlsplit

from spanstack_http.middleware import ASGIApp, Message
from spanstack_http.request import Headers

# files= values: raw content, or (filename, content[, content_type]).
FileValue = bytes | str | tuple[str, bytes | str] | tuple[str, bytes | str, str]


class TestResponse:
    def __init__(self, status_code: int, headers: list[tuple[bytes, bytes]], body: bytes) -> None:
        self.status_code = status_code
        self.headers = Headers(headers)
        self.content = body

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    @property
    def cookies(self) -> dict[str, str]:
        """Cookies set by this response (name -> value)."""
        jar: dict[str, str] = {}
        for header in self.headers.get_all("set-cookie"):
            pair = header.split(";", 1)[0].strip()
            name, eq, value = pair.partition("=")
            if eq:
                jar[name.strip()] = value.strip().strip('"')
        return jar

    def json(self) -> Any:
        return json.loads(self.content)


def _encode_multipart(
    data: dict[str, Any] | None, files: dict[str, FileValue]
) -> tuple[bytes, str]:
    boundary = f"----spanstack{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in (data or {}).items():
        values = value if isinstance(value, (list, tuple)) else [value]
        for item in values:
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                f"\r\n\r\n{item}\r\n".encode()
            )
    for name, value in files.items():
        if isinstance(value, tuple):
            filename = value[0]
            content = value[1]
            content_type = (
                value[2]
                if len(value) > 2
                else mimetypes.guess_type(filename)[0] or "application/octet-stream"
            )
        else:
            filename = name
            content = value
            content_type = "application/octet-stream"
        raw = content.encode("utf-8") if isinstance(content, str) else content
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
            f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode()
            + raw
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class TestClient:
    """Synchronous client for testing Spanstack (or any ASGI) applications.

    Cookies set by responses are stored and resent on later requests
    (like a browser); pass ``cookies=`` per request to override, or call
    :meth:`clear_cookies`.
    """

    __test__ = False  # not a pytest test class

    def __init__(self, app: ASGIApp, base_url: str = "http://testserver") -> None:
        self.app = app
        self.base_url = base_url.rstrip("/")
        self.cookies: dict[str, str] = {}

    def clear_cookies(self) -> None:
        self.cookies.clear()

    def request(
        self,
        method: str,
        path: str,
        *,
        json_data: Any = None,
        content: bytes | str | None = None,
        data: dict[str, Any] | str | bytes | None = None,
        files: dict[str, FileValue] | None = None,
        headers: dict[str, str] | None = None,
        cookies: dict[str, str] | None = None,
    ) -> TestResponse:
        split = urlsplit(path)
        base = urlsplit(self.base_url)
        body = b""
        hdrs: dict[str, str] = dict(headers or {})
        if json_data is not None:
            body = json.dumps(json_data).encode("utf-8")
            hdrs.setdefault("content-type", "application/json")
        elif files is not None:
            form = data if isinstance(data, dict) else None
            body, content_type = _encode_multipart(form, files)
            hdrs.setdefault("content-type", content_type)
        elif data is not None:
            if isinstance(data, dict):
                body = urlencode(data, doseq=True).encode("utf-8")
            elif isinstance(data, str):
                body = data.encode("utf-8")
            else:
                body = data
            hdrs.setdefault("content-type", "application/x-www-form-urlencoded")
        elif content is not None:
            body = content.encode("utf-8") if isinstance(content, str) else content
        merged_cookies = {**self.cookies, **(cookies or {})}
        if merged_cookies and not any(k.lower() == "cookie" for k in hdrs):
            hdrs["cookie"] = "; ".join(f"{k}={v}" for k, v in merged_cookies.items())
        hdrs.setdefault("host", base.netloc or "testserver")
        hdrs.setdefault("content-length", str(len(body)))

        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": base.scheme or "http",
            "path": split.path or "/",
            "raw_path": (split.path or "/").encode("latin-1"),
            "query_string": split.query.encode("latin-1"),
            "headers": [
                (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in hdrs.items()
            ],
            "client": ("testclient", 50000),
            "server": (base.hostname or "testserver", base.port or 80),
        }

        sent_request = False

        async def receive() -> Message:
            nonlocal sent_request
            if not sent_request:
                sent_request = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        status = 500
        response_headers: list[tuple[bytes, bytes]] = []
        chunks: list[bytes] = []

        async def send(message: Message) -> None:
            nonlocal status, response_headers
            if message["type"] == "http.response.start":
                status = message["status"]
                response_headers = list(message.get("headers", []))
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        asyncio.run(self.app(scope, receive, send))
        response = TestResponse(status, response_headers, b"".join(chunks))
        for header in response.headers.get_all("set-cookie"):
            pair, _, attrs = header.partition(";")
            name, eq, value = pair.strip().partition("=")
            if not eq:
                continue
            if value.strip() in ("", '""') or "max-age=0" in attrs.lower().replace(" ", ""):
                self.cookies.pop(name.strip(), None)
            else:
                self.cookies[name.strip()] = value.strip().strip('"')
        return response

    def get(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("DELETE", path, **kwargs)

    def head(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("HEAD", path, **kwargs)

    def options(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("OPTIONS", path, **kwargs)
