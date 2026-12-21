# Response types: plain, JSON, text, HTML, redirect, streaming, file, XML.
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
from collections.abc import AsyncIterable, Iterable
from email.utils import formatdate
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from spanstack_http.errors import HTTPException
from spanstack_http.middleware import Scope, Send

STATUS_TEXT = {
    200: "OK",
    201: "Created",
    204: "No Content",
    206: "Partial Content",
    301: "Moved Permanently",
    302: "Found",
    304: "Not Modified",
    307: "Temporary Redirect",
    308: "Permanent Redirect",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    413: "Payload Too Large",
    416: "Range Not Satisfiable",
    422: "Unprocessable Entity",
    429: "Too Many Requests",
    500: "Internal Server Error",
    503: "Service Unavailable",
}


def etag_for(body: bytes | str) -> str:
    """Quoted strong ETag (sha256) for a response body."""
    raw = body.encode("utf-8") if isinstance(body, str) else body
    return f'"{hashlib.sha256(raw).hexdigest()}"'


def _header_value(source: Any, name: str) -> str | None:
    """Read a header from a Request, Headers, dict, or raw scope."""
    if source is None:
        return None
    if isinstance(source, str):
        return source
    headers = getattr(source, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        return headers.get(name)
    if isinstance(source, dict):
        if "headers" in source and isinstance(source["headers"], list):
            for key, value in source["headers"]:
                if key.decode("latin-1").lower() == name:
                    return value.decode("latin-1")
            return None
        for key, value in source.items():
            if str(key).lower() == name:
                return str(value)
    return None


class Response:
    """An HTTP response that can send itself over ASGI."""

    media_type: str | None = None

    def __init__(
        self,
        content: bytes | str = b"",
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        media_type: str | None = None,
    ) -> None:
        self.body: bytes = content.encode("utf-8") if isinstance(content, str) else content
        self.status_code = status_code
        self.headers: dict[str, str] = dict(headers or {})
        resolved = media_type or self.media_type
        if resolved and not any(k.lower() == "content-type" for k in self.headers):
            self.headers["content-type"] = resolved
        self._cookies: SimpleCookie = SimpleCookie()

    def set_cookie(
        self,
        key: str,
        value: str,
        max_age: int | None = None,
        path: str = "/",
        httponly: bool = True,
        secure: bool = False,
        samesite: str = "lax",
    ) -> None:
        self._cookies[key] = value
        morsel = self._cookies[key]
        morsel["path"] = path
        if max_age is not None:
            morsel["max-age"] = str(max_age)
        if httponly:
            morsel["httponly"] = True
        if secure:
            morsel["secure"] = True
        if samesite:
            morsel["samesite"] = samesite

    def delete_cookie(self, key: str, path: str = "/") -> None:
        self.set_cookie(key, "", max_age=0, path=path)

    def set_etag(self, value: str | None = None) -> str:
        """Set the ETag header; generated from the body when not given."""
        etag = value if value is not None else etag_for(self.body)
        if not etag.startswith(('"', "W/")):
            etag = f'"{etag}"'
        self.headers["etag"] = etag
        return etag

    @property
    def etag(self) -> str | None:
        for key, value in self.headers.items():
            if key.lower() == "etag":
                return value
        return None

    def is_not_modified(self, request: Any) -> bool:
        """True when ``If-None-Match`` matches this response's ETag.

        Accepts a Request, a headers mapping, a scope dict, or the raw
        ``If-None-Match`` value. Handles ``*`` and weak ``W/`` validators.
        """
        header = _header_value(request, "if-none-match")
        if not header:
            return False
        current = (self.etag or etag_for(self.body)).removeprefix("W/")
        for candidate in header.split(","):
            candidate = candidate.strip()
            if candidate == "*":
                return True
            if candidate.removeprefix("W/") == current:
                return True
        return False

    def apply_conditional(self, request: Any) -> Response:
        """Return a 304 response if the client's copy is current, else self.

        Ensures an ETag is set on the returned response either way.
        """
        etag = self.etag or self.set_etag()
        if self.is_not_modified(request):
            headers = {"etag": etag}
            for name in ("cache-control", "vary", "expires", "last-modified"):
                for key, value in self.headers.items():
                    if key.lower() == name:
                        headers[name] = value
            return Response(b"", status_code=304, headers=headers)
        return self

    def raw_headers(self) -> list[tuple[bytes, bytes]]:
        headers = [
            (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in self.headers.items()
        ]
        if not any(k == b"content-length" for k, _ in headers):
            headers.append((b"content-length", str(len(self.body)).encode("latin-1")))
        for morsel in self._cookies.values():
            headers.append((b"set-cookie", morsel.OutputString().encode("latin-1")))
        return headers

    async def __call__(self, scope: Scope, receive: Any, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers(),
            }
        )
        body = b"" if scope.get("method", "").upper() == "HEAD" else self.body
        await send({"type": "http.response.body", "body": body})


class TextResponse(Response):
    media_type = "text/plain; charset=utf-8"


class HTMLResponse(Response):
    media_type = "text/html; charset=utf-8"


_native_dumps_json: Any = None
_native_dumps_checked = False


def _dumps_json_body(data: Any) -> str:
    """Serialize a JSON response body, native fast path when available.

    Milestone 10: uses the Rust ``spanstack_native.dumps_json`` encoder
    when the optional native extension is installed (and
    ``SPANSTACK_DISABLE_NATIVE`` is not set), with ``sort_keys=False`` so
    the bytes are identical to the stdlib compact form below --
    including key order.  Anything the native encoder does not support
    (custom objects needing ``default=str``, int keys, big ints) raises
    there and transparently falls back to stdlib, so semantics never
    change, only speed.  spanstack-http stays dependency-free: the native
    module is probed optionally, never required.
    """
    global _native_dumps_json, _native_dumps_checked
    if not _native_dumps_checked:
        _native_dumps_checked = True
        if os.environ.get("SPANSTACK_DISABLE_NATIVE") != "1":
            try:
                import spanstack_native

                _native_dumps_json = spanstack_native.dumps_json
            except (ImportError, AttributeError):
                _native_dumps_json = None
    if _native_dumps_json is not None:
        try:
            return str(_native_dumps_json(data, False, False))
        except (TypeError, ValueError, OverflowError):
            pass
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


class JSONResponse(Response):
    media_type = "application/json"

    def __init__(
        self,
        data: Any,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        body = _dumps_json_body(data)
        super().__init__(body, status_code=status_code, headers=headers)


class RedirectResponse(Response):
    def __init__(self, url: str, status_code: int = 307) -> None:
        super().__init__(b"", status_code=status_code, headers={"location": url})


class StreamingResponse(Response):
    """Stream an async (or sync) iterable of ``bytes``/``str`` chunks.

    No ``Content-Length`` is sent; each chunk is forwarded with
    ``more_body`` until the iterator is exhausted.
    """

    def __init__(
        self,
        content: AsyncIterable[bytes | str] | Iterable[bytes | str],
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        media_type: str | None = "application/octet-stream",
        status: int | None = None,
    ) -> None:
        super().__init__(
            b"",
            status_code=status if status is not None else status_code,
            headers=headers,
            media_type=media_type,
        )
        if isinstance(content, (bytes, str)):
            content = [content]
        self._content = content

    def raw_headers(self) -> list[tuple[bytes, bytes]]:
        headers = [
            (k.lower().encode("latin-1"), v.encode("latin-1"))
            for k, v in self.headers.items()
            if k.lower() != "content-length"
        ]
        for morsel in self._cookies.values():
            headers.append((b"set-cookie", morsel.OutputString().encode("latin-1")))
        return headers

    async def __call__(self, scope: Scope, receive: Any, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers(),
            }
        )
        if scope.get("method", "").upper() == "HEAD":
            await send({"type": "http.response.body", "body": b""})
            return
        if hasattr(self._content, "__aiter__"):
            async for chunk in self._content:  # type: ignore[union-attr]
                await send(
                    {
                        "type": "http.response.body",
                        "body": chunk.encode("utf-8") if isinstance(chunk, str) else chunk,
                        "more_body": True,
                    }
                )
        else:
            for chunk in self._content:  # type: ignore[union-attr]
                await send(
                    {
                        "type": "http.response.body",
                        "body": chunk.encode("utf-8") if isinstance(chunk, str) else chunk,
                        "more_body": True,
                    }
                )
        await send({"type": "http.response.body", "body": b"", "more_body": False})


_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


class FileResponse(Response):
    """Serve a file from disk, optionally as a download.

    Sets Content-Type (guessed), Content-Length, Last-Modified, ETag
    and Accept-Ranges. Pass ``request=`` (or ``range_header=``) to honour
    a single ``Range: bytes=start-end`` request with 206, or 416 when
    the range is invalid/unsatisfiable.
    """

    def __init__(
        self,
        path: str | Path,
        filename: str | None = None,
        media_type: str | None = None,
        download: bool = True,
        headers: dict[str, str] | None = None,
        status_code: int = 200,
        request: Any = None,
        range_header: str | None = None,
    ) -> None:
        self.path = Path(path)
        if not self.path.is_file():
            raise HTTPException(404, f"File not found: {self.path.name}")
        stat = self.path.stat()
        self._size = stat.st_size
        guessed = media_type or mimetypes.guess_type(self.path.name)[0]
        merged: dict[str, str] = dict(headers or {})
        merged.setdefault("content-type", guessed or "application/octet-stream")
        disposition_name = filename or self.path.name
        disposition = "attachment" if download else "inline"
        merged.setdefault("content-disposition", f'{disposition}; filename="{disposition_name}"')
        merged.setdefault("last-modified", formatdate(stat.st_mtime, usegmt=True))
        merged.setdefault("etag", f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"')
        merged.setdefault("accept-ranges", "bytes")
        super().__init__(b"", status_code=status_code, headers=merged)
        self._range: tuple[int, int] | None = None  # inclusive start/end
        raw_range = range_header or _header_value(request, "range")
        if raw_range:
            self._apply_range(raw_range.strip())

    def _apply_range(self, raw_range: str) -> None:
        match = _RANGE_RE.match(raw_range)
        start: int | None = None
        end: int | None = None
        valid = match is not None and bool(match.group(1) or match.group(2))
        if valid and match is not None:
            if match.group(1) == "":
                suffix = int(match.group(2))
                if suffix <= 0:
                    valid = False
                else:
                    start = max(0, self._size - suffix)
                    end = self._size - 1
            else:
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else self._size - 1
                end = min(end, self._size - 1)
                if start > end or start >= self._size:
                    valid = False
        if not valid or start is None or end is None or self._size == 0:
            self.status_code = 416
            self.body = b"Range Not Satisfiable"
            self.headers["content-range"] = f"bytes */{self._size}"
            self.headers["content-type"] = "text/plain; charset=utf-8"
            self.headers.pop("content-disposition", None)
            self._range = None
            return
        self.status_code = 206
        self._range = (start, end)
        self.headers["content-range"] = f"bytes {start}-{end}/{self._size}"

    @property
    def _content_length(self) -> int:
        if self.status_code == 416:
            return len(self.body)
        if self._range is not None:
            return self._range[1] - self._range[0] + 1
        return self._size

    def raw_headers(self) -> list[tuple[bytes, bytes]]:
        headers = [
            (k.lower().encode("latin-1"), v.encode("latin-1"))
            for k, v in self.headers.items()
            if k.lower() != "content-length"
        ]
        headers.append((b"content-length", str(self._content_length).encode("latin-1")))
        for morsel in self._cookies.values():
            headers.append((b"set-cookie", morsel.OutputString().encode("latin-1")))
        return headers

    async def __call__(self, scope: Scope, receive: Any, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers(),
            }
        )
        if scope.get("method", "").upper() == "HEAD":
            await send({"type": "http.response.body", "body": b""})
            return
        if self.status_code == 416:
            await send({"type": "http.response.body", "body": self.body})
            return
        start, end = self._range if self._range is not None else (0, self._size - 1)
        remaining = end - start + 1
        with self.path.open("rb") as handle:
            handle.seek(start)
            while remaining > 0:
                chunk = handle.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                await send(
                    {
                        "type": "http.response.body",
                        "body": chunk,
                        "more_body": remaining > 0,
                    }
                )
        if remaining > 0 or self._size == 0:
            await send({"type": "http.response.body", "body": b"", "more_body": False})


def _xml_element(name: str, value: Any) -> str:
    if isinstance(value, list):
        return "".join(_xml_element(name, item) for item in value)
    attrs = ""
    text = ""
    children = ""
    if isinstance(value, dict):
        for key, item in value.items():
            if key.startswith("@"):
                escaped = escape(str(item), {'"': "&quot;"})
                attrs += f' {key[1:]}="{escaped}"'
            elif key == "#text":
                text = escape(str(item))
            else:
                children += _xml_element(str(key), item)
    elif value is None:
        text = ""
    elif isinstance(value, bool):
        text = "true" if value else "false"
    else:
        text = escape(str(value))
    inner = text + children
    if not inner:
        return f"<{name}{attrs}/>"
    return f"<{name}{attrs}>{inner}</{name}>"


def dict_to_xml(data: dict[str, Any], root: str = "response") -> str:
    """Serialise a dict to XML. ``@key`` = attribute, ``#text`` = text."""
    return '<?xml version="1.0" encoding="UTF-8"?>' + _xml_element(root, data)


class XMLResponse(Response):
    """XML response from a dict (serialised, escaped) or a raw string."""

    media_type = "application/xml; charset=utf-8"

    def __init__(
        self,
        data: dict[str, Any] | str | bytes,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        root: str = "response",
    ) -> None:
        if isinstance(data, dict):
            content: bytes | str = dict_to_xml(data, root=root)
        else:
            content = data
        super().__init__(content, status_code=status_code, headers=headers)


def error_response(
    status_code: int, detail: str = "", headers: dict[str, str] | None = None
) -> JSONResponse:
    """Standard Spanstack JSON error body: {"success": false, "error": {...}}."""
    return JSONResponse(
        {
            "success": False,
            "error": {
                "status": status_code,
                "message": detail or STATUS_TEXT.get(status_code, "Error"),
            },
        },
        status_code=status_code,
        headers=headers,
    )
