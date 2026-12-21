# Request and Headers built on top of an ASGI HTTP scope.
from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from spanstack_http.errors import HTTPException
from spanstack_http.middleware import Receive, Scope

DEFAULT_MAX_BODY_SIZE = 10 * 1024 * 1024  # 10 MiB
DEFAULT_MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MiB


class Headers:
    """Case-insensitive, read-oriented view over raw ASGI headers."""

    def __init__(self, raw: list[tuple[bytes, bytes]] | None = None) -> None:
        self._items: list[tuple[str, str]] = [
            (k.decode("latin-1").lower(), v.decode("latin-1")) for k, v in (raw or [])
        ]

    def get(self, name: str, default: str | None = None) -> str | None:
        name = name.lower()
        for key, value in self._items:
            if key == name:
                return value
        return default

    def get_all(self, name: str) -> list[str]:
        name = name.lower()
        return [value for key, value in self._items if key == name]

    def __contains__(self, name: str) -> bool:
        return self.get(name) is not None

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self._items)

    def items(self) -> list[tuple[str, str]]:
        return list(self._items)

    def to_dict(self) -> dict[str, str]:
        return dict(self._items)


@dataclass
class UploadFile:
    """A single file uploaded via ``multipart/form-data``."""

    filename: str
    content_type: str
    content: bytes
    field_name: str = ""

    @property
    def size(self) -> int:
        return len(self.content)

    def read(self) -> bytes:
        return self.content

    def save(self, path: str | Path) -> Path:
        """Write the uploaded bytes to ``path`` and return the path."""
        target = Path(path)
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.content)
        return target


class FormData(Mapping):  # type: ignore[type-arg]
    """Parsed form fields and uploaded files.

    ``fields``/``files`` are last-value-wins dicts; ``fields_multi`` /
    ``files_multi`` keep every value. As a mapping, ``form_data[name]``
    returns the uploaded file if one exists under that name, otherwise
    the last field value.
    """

    def __init__(
        self,
        fields_multi: dict[str, list[str]] | None = None,
        files_multi: dict[str, list[UploadFile]] | None = None,
    ) -> None:
        self.fields_multi: dict[str, list[str]] = fields_multi or {}
        self.files_multi: dict[str, list[UploadFile]] = files_multi or {}

    @property
    def fields(self) -> dict[str, str]:
        return {key: values[-1] for key, values in self.fields_multi.items() if values}

    @property
    def files(self) -> dict[str, UploadFile]:
        return {key: values[-1] for key, values in self.files_multi.items() if values}

    def get_field(self, name: str, default: str | None = None) -> str | None:
        values = self.fields_multi.get(name)
        return values[-1] if values else default

    def get_file(self, name: str) -> UploadFile | None:
        values = self.files_multi.get(name)
        return values[-1] if values else None

    def __getitem__(self, name: str) -> str | UploadFile:
        upload = self.get_file(name)
        if upload is not None:
            return upload
        values = self.fields_multi.get(name)
        if values:
            return values[-1]
        raise KeyError(name)

    def __iter__(self) -> Iterator[str]:
        seen: dict[str, None] = {}
        for key in list(self.fields_multi) + list(self.files_multi):
            seen.setdefault(key, None)
        return iter(seen)

    def __len__(self) -> int:
        return len(set(self.fields_multi) | set(self.files_multi))


_PARAM_RE = re.compile(r'([A-Za-z0-9_-]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^;]*))')


def _parse_params(value: str) -> dict[str, str]:
    """Parse ``; key=value; key="quoted value"`` parameters."""
    params: dict[str, str] = {}
    for match in _PARAM_RE.finditer(value):
        key = match.group(1).lower()
        raw = match.group(2) if match.group(2) is not None else (match.group(3) or "")
        params[key] = raw.replace('\\"', '"').replace("\\\\", "\\").strip()
    return params


def parse_multipart(
    body: bytes,
    content_type: str,
    max_size: int | None = DEFAULT_MAX_BODY_SIZE,
    max_file_size: int | None = DEFAULT_MAX_FILE_SIZE,
) -> FormData:
    """Parse a ``multipart/form-data`` body into :class:`FormData`.

    Raises :class:`HTTPException` 413 when ``max_size`` (whole body) or
    ``max_file_size`` (any single file) is exceeded, and 400 when the
    boundary is missing or the body is malformed. Pass ``None`` for a
    limit to disable it.
    """
    if max_size is not None and len(body) > max_size:
        raise HTTPException(413, "Request body too large")
    boundary = _parse_params(content_type).get("boundary")
    if not boundary:
        raise HTTPException(400, "Missing multipart boundary")
    delimiter = b"--" + boundary.encode("latin-1")

    fields: dict[str, list[str]] = {}
    files: dict[str, list[UploadFile]] = {}
    parts = body.split(delimiter)
    # parts[0] is the preamble; the closing delimiter leaves a part
    # starting with b"--".
    for part in parts[1:]:
        if part.startswith(b"--"):
            break
        if part.startswith(b"\r\n"):
            part = part[2:]
        elif part.startswith(b"\n"):
            part = part[1:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        elif part.endswith(b"\n"):
            part = part[:-1]
        if not part:
            continue
        header_blob, sep, payload = part.partition(b"\r\n\r\n")
        if not sep:
            header_blob, sep, payload = part.partition(b"\n\n")
        if not sep:
            raise HTTPException(400, "Malformed multipart part")
        part_headers: dict[str, str] = {}
        for line in header_blob.replace(b"\r\n", b"\n").split(b"\n"):
            name, colon, value = line.partition(b":")
            if colon:
                part_headers[name.decode("latin-1").strip().lower()] = value.decode(
                    "latin-1"
                ).strip()
        disposition = part_headers.get("content-disposition", "")
        params = _parse_params(disposition)
        field_name = params.get("name")
        if field_name is None:
            continue
        if "filename" in params:
            if max_file_size is not None and len(payload) > max_file_size:
                raise HTTPException(413, f"Uploaded file '{params['filename']}' too large")
            files.setdefault(field_name, []).append(
                UploadFile(
                    filename=params["filename"],
                    content_type=part_headers.get("content-type", "application/octet-stream"),
                    content=payload,
                    field_name=field_name,
                )
            )
        else:
            fields.setdefault(field_name, []).append(payload.decode("utf-8", errors="replace"))
    return FormData(fields, files)


def parse_accept(header: str | None) -> list[tuple[str, float]]:
    """Parse an ``Accept`` header into ``[(media_range, q), ...]``.

    Entries keep header order; ``q`` defaults to 1.0 and is clamped to
    ``[0, 1]``. A missing/empty header yields ``[("*/*", 1.0)]``.
    """
    if not header or not header.strip():
        return [("*/*", 1.0)]
    accepted: list[tuple[str, float]] = []
    for entry in header.split(","):
        entry = entry.strip()
        if not entry:
            continue
        media, _, params = entry.partition(";")
        media = media.strip().lower()
        if "/" not in media:
            continue
        quality = 1.0
        for param in params.split(";"):
            key, eq, value = param.partition("=")
            if eq and key.strip().lower() == "q":
                try:
                    quality = float(value.strip())
                except ValueError:
                    quality = 1.0
        accepted.append((media, max(0.0, min(1.0, quality))))
    return accepted or [("*/*", 1.0)]


def _match_quality(media_type: str, accepted: list[tuple[str, float]]) -> float:
    """Effective q for ``media_type``: most specific matching range wins."""
    main, _, sub = media_type.lower().partition("/")
    best_specificity = -1
    best_q = 0.0
    for media_range, quality in accepted:
        range_main, _, range_sub = media_range.partition("/")
        if range_main == "*" and range_sub == "*":
            specificity = 0
        elif range_main == main and range_sub == "*":
            specificity = 1
        elif range_main == main and range_sub == sub:
            specificity = 2
        else:
            continue
        if specificity > best_specificity or (specificity == best_specificity and quality > best_q):
            best_specificity = specificity
            best_q = quality
    return best_q if best_specificity >= 0 else 0.0


class Request:
    """An incoming HTTP request.

    Constructed from an ASGI scope; the body is read lazily via
    :meth:`body` (and cached), or pre-supplied by the framework.
    ``max_body_size`` (bytes, ``None`` = unlimited) caps body reads and
    raises :class:`HTTPException` 413 when exceeded.
    """

    def __init__(
        self,
        scope: Scope,
        receive: Receive | None = None,
        body: bytes = b"",
        max_body_size: int | None = DEFAULT_MAX_BODY_SIZE,
    ) -> None:
        self.scope = scope
        self._receive = receive
        self._body = body
        self._body_read = receive is None
        self.max_body_size = max_body_size
        self.method: str = scope.get("method", "GET").upper()
        self.path: str = scope.get("path", "/")
        self.headers = Headers(scope.get("headers", []))
        self.path_params: dict[str, Any] = scope.get("path_params", {}) or {}
        state = scope.get("state")
        self.state: dict[str, Any] = state if isinstance(state, dict) else {}
        scope["state"] = self.state
        session = scope.get("session")
        # Share the dict with SessionMiddleware so handler mutations are
        # visible when the middleware writes the cookie back.
        self.session: dict[str, Any] = session if isinstance(session, dict) else {}
        scope["session"] = self.session
        self._id: str | None = None
        self._form_cache: FormData | None = None

    @property
    def id(self) -> str | None:
        """Request id set by RequestLoggingMiddleware (``scope["request_id"]``)."""
        return self._id if self._id is not None else self.scope.get("request_id")

    @id.setter
    def id(self, value: str | None) -> None:
        self._id = value
        if value is not None:
            self.scope["request_id"] = value

    @property
    def csrf_token(self) -> str | None:
        return self.scope.get("csrf_token")

    @property
    def scheme(self) -> str:
        return str(self.scope.get("scheme", "http"))

    @property
    def is_secure(self) -> bool:
        return self.scheme in ("https", "wss")

    @property
    def host(self) -> str | None:
        host = self.headers.get("host")
        if host:
            return host
        server = self.scope.get("server")
        if server:
            name, port = server[0], server[1] if len(server) > 1 else None
            default = 443 if self.is_secure else 80
            return f"{name}:{port}" if port and port != default else str(name)
        return None

    @property
    def url(self) -> str:
        """Full request URL: ``scheme://host/path?query``."""
        query = f"?{self.query_string}" if self.query_string else ""
        if self.host:
            return f"{self.scheme}://{self.host}{self.path}{query}"
        return f"{self.path}{query}"

    @property
    def content_type(self) -> str:
        """Media type without parameters, lower-cased ("" if absent)."""
        raw = self.headers.get("content-type", "") or ""
        return raw.split(";", 1)[0].strip().lower()

    @property
    def query_string(self) -> str:
        raw = self.scope.get("query_string", b"")
        return raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)

    @property
    def query_params(self) -> dict[str, str]:
        """Query parameters, last value wins for repeated keys."""
        return dict(parse_qsl(self.query_string, keep_blank_values=True))

    @property
    def query_params_multi(self) -> dict[str, list[str]]:
        """Query parameters keeping every value: ``{"tag": ["a", "b"]}``."""
        multi: dict[str, list[str]] = {}
        for key, value in parse_qsl(self.query_string, keep_blank_values=True):
            multi.setdefault(key, []).append(value)
        return multi

    @property
    def cookies(self) -> dict[str, str]:
        jar: SimpleCookie = SimpleCookie()
        header = self.headers.get("cookie")
        if header:
            jar.load(header)
        return {key: morsel.value for key, morsel in jar.items()}

    @property
    def client(self) -> tuple[str, int] | None:
        client = self.scope.get("client")
        return tuple(client) if client else None

    def accepts(self, *media_types: str) -> str | None:
        """Best match among ``media_types`` for the ``Accept`` header.

        Honours q-values and wildcards (``text/*``, ``*/*``); a type
        matched only with ``q=0`` is excluded. Ties keep argument order.
        Returns ``None`` when nothing is acceptable.
        """
        if not media_types:
            return None
        accepted = parse_accept(self.headers.get("accept"))
        best: str | None = None
        best_q = 0.0
        for candidate in media_types:
            quality = _match_quality(candidate, accepted)
            if quality > best_q:
                best_q = quality
                best = candidate
        return best

    async def body(self) -> bytes:
        if not self._body_read and self._receive is not None:
            declared = self.headers.get("content-length")
            if (
                self.max_body_size is not None
                and declared is not None
                and declared.isdigit()
                and int(declared) > self.max_body_size
            ):
                raise HTTPException(413, "Request body too large")
            chunks: list[bytes] = []
            total = 0
            while True:
                message = await self._receive()
                if message["type"] == "http.request":
                    chunk = message.get("body", b"")
                    total += len(chunk)
                    if self.max_body_size is not None and total > self.max_body_size:
                        raise HTTPException(413, "Request body too large")
                    chunks.append(chunk)
                    if not message.get("more_body", False):
                        break
                elif message["type"] == "http.disconnect":
                    break
            self._body = b"".join(chunks)
            self._body_read = True
        elif self.max_body_size is not None and len(self._body) > self.max_body_size:
            raise HTTPException(413, "Request body too large")
        return self._body

    async def text(self) -> str:
        return (await self.body()).decode("utf-8", errors="replace")

    async def json(self) -> Any:
        """Parsed JSON body; invalid JSON raises HTTPException(400)."""
        raw = await self.body()
        try:
            return json.loads(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "Invalid JSON body") from exc

    async def form_data(
        self,
        max_file_size: int | None = DEFAULT_MAX_FILE_SIZE,
        max_size: int | None = None,
    ) -> FormData:
        """Parse the body as form data (urlencoded or multipart).

        ``max_size`` defaults to this request's ``max_body_size``.
        Non-form content types yield an empty :class:`FormData`.
        """
        if self._form_cache is not None:
            if max_file_size is not None:
                for uploads in self._form_cache.files_multi.values():
                    for upload in uploads:
                        if upload.size > max_file_size:
                            raise HTTPException(413, f"Uploaded file '{upload.filename}' too large")
            return self._form_cache
        raw = await self.body()
        limit = self.max_body_size if max_size is None else max_size
        if self.content_type == "multipart/form-data":
            data = parse_multipart(
                raw,
                self.headers.get("content-type", "") or "",
                max_size=limit,
                max_file_size=max_file_size,
            )
        elif self.content_type == "application/x-www-form-urlencoded":
            if limit is not None and len(raw) > limit:
                raise HTTPException(413, "Request body too large")
            fields: dict[str, list[str]] = {}
            text = raw.decode("utf-8", errors="replace")
            for key, value in parse_qsl(text, keep_blank_values=True):
                fields.setdefault(key, []).append(value)
            data = FormData(fields, {})
        else:
            data = FormData()
        self._form_cache = data
        return data

    async def form(self) -> dict[str, str]:
        """Form fields as a dict (last value wins). Multipart fields too."""
        return (await self.form_data()).fields

    async def form_multi(self) -> dict[str, list[str]]:
        """Form fields keeping every value per key."""
        return (await self.form_data()).fields_multi

    async def files(
        self, max_file_size: int | None = DEFAULT_MAX_FILE_SIZE
    ) -> dict[str, UploadFile]:
        """Uploaded files by field name (last wins); 413 if oversized."""
        return (await self.form_data(max_file_size=max_file_size)).files
