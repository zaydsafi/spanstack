# Spanstack Storage core: Storage protocol, local disk, memory, S3.
#
# Design notes:
# - Stdlib-only. S3 SigV4 signing is implemented here; HTTP goes through an
#   injectable ``transport`` callable ``transport(HttpRequest) ->
#   HttpResponse`` so tests use recorded-shape mock responses and never
#   touch the network. ``UrllibTransport`` is the default for real use.
# - Keys are POSIX-style relative paths ("avatars/42.png"). Absolute keys,
#   ``..`` segments, backslashes and NUL are rejected everywhere; the local
#   backend additionally resolves symlinks and refuses anything escaping
#   its root.
# - Signed local URLs are HMAC-SHA256 over method+key+expiry. The signing
#   secret is app configuration; rotating it invalidates outstanding URLs.
from __future__ import annotations

import hashlib
import hmac
import mimetypes
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Protocol, runtime_checkable


class StorageError(Exception):
    """Base class for storage failures."""


class InvalidKeyError(StorageError, ValueError):
    """Key is empty, absolute, or tries to escape the storage root."""


class ObjectNotFoundError(StorageError, FileNotFoundError):
    """No object exists at the requested key."""


class SignatureError(StorageError):
    """Signed URL signature is invalid."""


class ExpiredSignatureError(SignatureError):
    """Signed URL has expired."""


@dataclass(frozen=True)
class StoredFile:
    key: str
    size: int
    content_type: str | None = None
    etag: str | None = None
    last_modified: float | None = None  # epoch seconds

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "size": self.size,
            "content_type": self.content_type,
            "etag": self.etag,
            "last_modified": self.last_modified,
        }


# Alias matching S3 vocabulary.
ObjectInfo = StoredFile

DataLike = bytes | str | BinaryIO


def normalize_key(key: str) -> str:
    """Validate and normalize a storage key; raise InvalidKeyError."""
    if not key or not key.strip():
        raise InvalidKeyError("storage key must not be empty")
    if "\x00" in key or "\\" in key:
        raise InvalidKeyError(f"invalid storage key: {key!r}")
    if key.startswith("/") or (len(key) > 1 and key[1] == ":"):
        raise InvalidKeyError(f"storage key must be relative: {key!r}")
    parts = [part for part in key.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise InvalidKeyError(f"storage key escapes its root: {key!r}")
    return "/".join(parts)


def _read_data(data: DataLike) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, str):
        return data.encode("utf-8")
    read = getattr(data, "read", None)
    if callable(read):
        content = read()
        return content.encode("utf-8") if isinstance(content, str) else bytes(content)
    raise StorageError(f"unsupported data type for put(): {type(data).__name__}")


def guess_content_type(key: str, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    guessed, _encoding = mimetypes.guess_type(key)
    return guessed or "application/octet-stream"


@runtime_checkable
class Storage(Protocol):
    def put(self, key: str, data: DataLike, *, content_type: str | None = None) -> StoredFile: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> bool: ...

    def exists(self, key: str) -> bool: ...

    def head(self, key: str) -> StoredFile | None: ...

    def list(self, prefix: str = "") -> list[StoredFile]: ...

    def url(self, key: str) -> str: ...

    def temporary_url(self, key: str, expires_in: float = 3600) -> str: ...


# ---------------------------------------------------------------------------
# Local disk
# ---------------------------------------------------------------------------


class LocalDiskStorage:
    """Files under ``root``, served by the app at ``base_url``.

    ``url()`` is a plain path join — only expose it for public files.
    ``temporary_url()`` needs ``signing_secret``; verify incoming requests
    with ``verify_signed_url`` before streaming the file.
    """

    def __init__(
        self,
        root: str | Path,
        *,
        base_url: str = "/files",
        signing_secret: str | bytes | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.root = Path(root)
        self.base_url = base_url.rstrip("/")
        self.signing_secret = (
            signing_secret.encode("utf-8") if isinstance(signing_secret, str) else signing_secret
        )
        self.clock = clock

    def _path_for(self, key: str) -> Path:
        normalized = normalize_key(key)
        root = self.root.resolve()
        candidate = (root / normalized).resolve()
        if candidate != root and root not in candidate.parents:
            raise InvalidKeyError(f"storage key escapes its root: {key!r}")
        return candidate

    def put(self, key: str, data: DataLike, *, content_type: str | None = None) -> StoredFile:
        normalized = normalize_key(key)
        content = _read_data(data)
        path = self._path_for(normalized)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic write: temp file in the same directory, then rename.
        tmp = path.parent / f".{path.name}.tmp-{secrets.token_hex(6)}"
        try:
            tmp.write_bytes(content)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
        return StoredFile(
            key=normalized,
            size=len(content),
            content_type=guess_content_type(normalized, content_type),
            etag=hashlib.sha256(content).hexdigest(),
            last_modified=path.stat().st_mtime,
        )

    def get(self, key: str) -> bytes:
        path = self._path_for(key)
        if not path.is_file():
            raise ObjectNotFoundError(f"no object at key {key!r}")
        return path.read_bytes()

    def delete(self, key: str) -> bool:
        path = self._path_for(key)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def exists(self, key: str) -> bool:
        return self._path_for(key).is_file()

    def head(self, key: str) -> StoredFile | None:
        normalized = normalize_key(key)
        path = self._path_for(normalized)
        if not path.is_file():
            return None
        stat = path.stat()
        return StoredFile(
            key=normalized,
            size=stat.st_size,
            content_type=guess_content_type(normalized),
            last_modified=stat.st_mtime,
        )

    def list(self, prefix: str = "") -> list[StoredFile]:
        root = self.root.resolve()
        if not root.is_dir():
            return []
        results: list[StoredFile] = []
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            resolved = path.resolve()
            if root not in resolved.parents:
                continue  # symlink escaping the root: never list/serve it
            key = path.relative_to(root).as_posix()
            if prefix and not key.startswith(prefix):
                continue
            stat = path.stat()
            results.append(
                StoredFile(
                    key=key,
                    size=stat.st_size,
                    content_type=guess_content_type(key),
                    last_modified=stat.st_mtime,
                )
            )
        return results

    def url(self, key: str, *, expires_in: float | None = None) -> str:
        normalized = normalize_key(key)
        if expires_in is not None:
            return self.temporary_url(normalized, expires_in)
        return f"{self.base_url}/{urllib.parse.quote(normalized)}"

    def temporary_url(self, key: str, expires_in: float = 3600, *, method: str = "GET") -> str:
        normalized = normalize_key(key)
        if not self.signing_secret:
            raise StorageError("LocalDiskStorage.temporary_url needs signing_secret configured")
        if expires_in <= 0:
            raise StorageError("expires_in must be positive")
        expires = int(self.clock() + expires_in)
        signature = self._sign(method.upper(), normalized, expires)
        query = urllib.parse.urlencode({"expires": expires, "signature": signature})
        return f"{self.base_url}/{urllib.parse.quote(normalized)}?{query}"

    # Laravel-flavoured alias.
    signed_url = temporary_url

    def _sign(self, method: str, key: str, expires: int) -> str:
        assert self.signing_secret is not None
        payload = f"{method}\n{key}\n{expires}".encode()
        return hmac.new(self.signing_secret, payload, hashlib.sha256).hexdigest()

    def verify_signed_url(self, url: str, *, method: str = "GET") -> str:
        """Validate a temporary URL; return the key it grants access to."""
        if not self.signing_secret:
            raise StorageError("LocalDiskStorage.verify_signed_url needs signing_secret")
        parsed = urllib.parse.urlparse(url)
        params = dict(urllib.parse.parse_qsl(parsed.query))
        path = urllib.parse.unquote(parsed.path)
        prefix = f"{self.base_url}/"
        if not path.startswith(prefix):
            raise SignatureError("signed URL path is outside this storage base_url")
        key = normalize_key(path[len(prefix) :])
        try:
            expires = int(params.get("expires", ""))
        except ValueError:
            raise SignatureError("signed URL has no valid expires parameter") from None
        signature = params.get("signature", "")
        expected = self._sign(method.upper(), key, expires)
        if not signature or not hmac.compare_digest(expected, signature):
            raise SignatureError("signed URL signature mismatch")
        if expires <= self.clock():
            raise ExpiredSignatureError("signed URL has expired")
        return key


# ---------------------------------------------------------------------------
# In-memory (tests / dev)
# ---------------------------------------------------------------------------


class MemoryStorage:
    def __init__(self, *, base_url: str = "memory://files") -> None:
        self.base_url = base_url.rstrip("/")
        self._objects: dict[str, tuple[bytes, str, float]] = {}
        self._lock = threading.Lock()

    def put(self, key: str, data: DataLike, *, content_type: str | None = None) -> StoredFile:
        normalized = normalize_key(key)
        content = _read_data(data)
        resolved_type = guess_content_type(normalized, content_type)
        with self._lock:
            self._objects[normalized] = (content, resolved_type, time.time())
        return StoredFile(
            key=normalized,
            size=len(content),
            content_type=resolved_type,
            etag=hashlib.sha256(content).hexdigest(),
        )

    def get(self, key: str) -> bytes:
        normalized = normalize_key(key)
        with self._lock:
            entry = self._objects.get(normalized)
        if entry is None:
            raise ObjectNotFoundError(f"no object at key {key!r}")
        return entry[0]

    def delete(self, key: str) -> bool:
        with self._lock:
            return self._objects.pop(normalize_key(key), None) is not None

    def exists(self, key: str) -> bool:
        with self._lock:
            return normalize_key(key) in self._objects

    def head(self, key: str) -> StoredFile | None:
        normalized = normalize_key(key)
        with self._lock:
            entry = self._objects.get(normalized)
        if entry is None:
            return None
        content, content_type, modified = entry
        return StoredFile(
            key=normalized, size=len(content), content_type=content_type, last_modified=modified
        )

    def list(self, prefix: str = "") -> list[StoredFile]:
        with self._lock:
            keys = sorted(k for k in self._objects if k.startswith(prefix))
            return [
                StoredFile(
                    key=k,
                    size=len(self._objects[k][0]),
                    content_type=self._objects[k][1],
                    last_modified=self._objects[k][2],
                )
                for k in keys
            ]

    def url(self, key: str) -> str:
        return f"{self.base_url}/{urllib.parse.quote(normalize_key(key))}"

    def temporary_url(self, key: str, expires_in: float = 3600) -> str:
        # No signing in memory storage; the URL is not a capability.
        return self.url(key)


# ---------------------------------------------------------------------------
# S3-compatible storage (SigV4)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def header(self, name: str) -> str | None:
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return None


Transport = Callable[[HttpRequest], HttpResponse]


class UrllibTransport:
    """Default transport built on urllib. Not used in tests."""

    def __init__(self, timeout: float = 30.0, user_agent: str = "spanstack-storage") -> None:
        self.timeout = timeout
        self.user_agent = user_agent

    def __call__(self, request: HttpRequest) -> HttpResponse:
        headers = {"User-Agent": self.user_agent, **request.headers}
        raw = urllib.request.Request(
            request.url,
            data=request.body if request.method in {"PUT", "POST"} else None,
            headers=headers,
            method=request.method,
        )
        try:
            with urllib.request.urlopen(raw, timeout=self.timeout) as response:
                return HttpResponse(
                    status=response.status,
                    headers=dict(response.headers.items()),
                    body=response.read(),
                )
        except urllib.error.HTTPError as exc:
            return HttpResponse(
                status=exc.code,
                headers=dict(exc.headers.items()) if exc.headers else {},
                body=exc.read(),
            )
        except (urllib.error.URLError, OSError) as exc:
            raise StorageError(f"S3 HTTP request failed: {exc}") from exc


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    key = _hmac(f"AWS4{secret_key}".encode(), date_stamp)
    key = _hmac(key, region)
    key = _hmac(key, service)
    return _hmac(key, "aws4_request")


def _canonical_uri(path: str) -> str:
    # S3 does not normalize the path; quote each segment, keep slashes.
    return "/".join(urllib.parse.quote(segment, safe="-_.~") for segment in path.split("/"))


def _canonical_query(params: Mapping[str, str]) -> str:
    pairs = sorted(
        (urllib.parse.quote(k, safe="-_.~"), urllib.parse.quote(v, safe="-_.~"))
        for k, v in params.items()
    )
    return "&".join(f"{k}={v}" for k, v in pairs)


class S3Storage:
    """S3 and S3-compatible (MinIO, R2, Spaces...) object storage.

    Virtual-hosted style by default for AWS; path style when a custom
    ``endpoint_url`` is given (override with ``use_path_style``).
    Credentials are explicit constructor args — load them from your app's
    secret store, never hard-code real ones.
    """

    def __init__(
        self,
        bucket: str,
        *,
        region: str = "us-east-1",
        access_key: str,
        secret_key: str,
        session_token: str | None = None,
        endpoint_url: str | None = None,
        use_path_style: bool | None = None,
        transport: Transport | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not bucket:
            raise ValueError("S3Storage.bucket is required")
        if not access_key or not secret_key:
            raise ValueError("S3Storage access_key and secret_key are required")
        self.bucket = bucket
        self.region = region
        self.access_key = access_key
        self.secret_key = secret_key
        self.session_token = session_token
        self.endpoint_url = endpoint_url.rstrip("/") if endpoint_url else None
        self.use_path_style = bool(endpoint_url) if use_path_style is None else use_path_style
        self.transport: Transport = transport or UrllibTransport()
        self.clock = clock or (lambda: datetime.now(UTC))

    # -- URL / signing -------------------------------------------------------
    def _host_and_path(self, key: str | None) -> tuple[str, str, str]:
        """Return (scheme, host, path) for a key (or bucket root)."""
        if self.endpoint_url:
            parsed = urllib.parse.urlparse(self.endpoint_url)
            scheme, host = parsed.scheme or "https", parsed.netloc
            base_path = parsed.path.rstrip("/")
        else:
            scheme, host, base_path = "https", f"s3.{self.region}.amazonaws.com", ""
        if self.use_path_style:
            path = f"{base_path}/{self.bucket}"
        else:
            host = f"{self.bucket}.{host}"
            path = base_path
        if key:
            path = f"{path}/{key}"
        return scheme, host, path or "/"

    def url(self, key: str) -> str:
        """Public (unsigned) URL — only useful for public-read objects."""
        normalized = normalize_key(key)
        scheme, host, path = self._host_and_path(normalized)
        return f"{scheme}://{host}{_canonical_uri(path)}"

    def _signed_headers(
        self,
        method: str,
        host: str,
        path: str,
        query: Mapping[str, str],
        payload: bytes,
        extra_headers: Mapping[str, str],
    ) -> dict[str, str]:
        now = self.clock()
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(payload).hexdigest()
        headers: dict[str, str] = {
            "host": host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if self.session_token:
            headers["x-amz-security-token"] = self.session_token
        for name, value in extra_headers.items():
            headers[name.lower()] = value
        signed_names = sorted(headers)
        canonical_headers = "".join(f"{name}:{headers[name].strip()}\n" for name in signed_names)
        canonical_request = "\n".join(
            [
                method,
                _canonical_uri(path),
                _canonical_query(query),
                canonical_headers,
                ";".join(signed_names),
                payload_hash,
            ]
        )
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        signature = hmac.new(
            _signing_key(self.secret_key, date_stamp, self.region),
            string_to_sign.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        headers["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.access_key}/{scope}, "
            f"SignedHeaders={';'.join(signed_names)}, Signature={signature}"
        )
        return headers

    def _request(
        self,
        method: str,
        key: str | None = None,
        *,
        query: Mapping[str, str] | None = None,
        body: bytes = b"",
        extra_headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        scheme, host, path = self._host_and_path(key)
        query = dict(query or {})
        headers = self._signed_headers(method, host, path, query, body, extra_headers or {})
        url = f"{scheme}://{host}{_canonical_uri(path)}"
        if query:
            url = f"{url}?{_canonical_query(query)}"
        # Host is implicit for urllib; keep the rest for the transport.
        wire_headers = {k: v for k, v in headers.items() if k != "host"}
        return self.transport(HttpRequest(method=method, url=url, headers=wire_headers, body=body))

    def presigned_url(self, key: str, expires_in: float = 3600, *, method: str = "GET") -> str:
        normalized = normalize_key(key)
        if not 1 <= expires_in <= 7 * 24 * 3600:
            raise StorageError("presigned URL expiry must be between 1s and 7 days")
        method = method.upper()
        if method not in {"GET", "PUT", "HEAD", "DELETE"}:
            raise StorageError(f"unsupported presigned method: {method}")
        scheme, host, path = self._host_and_path(normalized)
        now = self.clock()
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        query: dict[str, str] = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key}/{scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(int(expires_in)),
            "X-Amz-SignedHeaders": "host",
        }
        if self.session_token:
            query["X-Amz-Security-Token"] = self.session_token
        canonical_request = "\n".join(
            [
                method,
                _canonical_uri(path),
                _canonical_query(query),
                f"host:{host}\n",
                "host",
                "UNSIGNED-PAYLOAD",
            ]
        )
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        signature = hmac.new(
            _signing_key(self.secret_key, date_stamp, self.region),
            string_to_sign.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        query["X-Amz-Signature"] = signature
        return f"{scheme}://{host}{_canonical_uri(path)}?{_canonical_query(query)}"

    def temporary_url(self, key: str, expires_in: float = 3600) -> str:
        return self.presigned_url(key, expires_in, method="GET")

    signed_url = temporary_url

    # -- operations ------------------------------------------------------------
    def put(self, key: str, data: DataLike, *, content_type: str | None = None) -> StoredFile:
        normalized = normalize_key(key)
        content = _read_data(data)
        resolved_type = guess_content_type(normalized, content_type)
        response = self._request(
            "PUT",
            normalized,
            body=content,
            extra_headers={"Content-Type": resolved_type, "Content-Length": str(len(content))},
        )
        self._raise_for_error(response, normalized)
        etag = (response.header("ETag") or "").strip('"') or None
        return StoredFile(key=normalized, size=len(content), content_type=resolved_type, etag=etag)

    def get(self, key: str) -> bytes:
        normalized = normalize_key(key)
        response = self._request("GET", normalized)
        if response.status == 404:
            raise ObjectNotFoundError(f"no object at key {key!r}")
        self._raise_for_error(response, normalized)
        return response.body

    def delete(self, key: str) -> bool:
        normalized = normalize_key(key)
        response = self._request("DELETE", normalized)
        if response.status == 404:
            return False
        self._raise_for_error(response, normalized)
        return response.status in (200, 204)

    def head(self, key: str) -> StoredFile | None:
        normalized = normalize_key(key)
        response = self._request("HEAD", normalized)
        if response.status == 404:
            return None
        self._raise_for_error(response, normalized)
        length = response.header("Content-Length")
        return StoredFile(
            key=normalized,
            size=int(length) if length and length.isdigit() else 0,
            content_type=response.header("Content-Type"),
            etag=(response.header("ETag") or "").strip('"') or None,
            last_modified=_parse_http_date(response.header("Last-Modified")),
        )

    def exists(self, key: str) -> bool:
        return self.head(key) is not None

    def list(self, prefix: str = "", *, max_keys: int = 1000) -> list[StoredFile]:
        results: list[StoredFile] = []
        continuation: str | None = None
        while True:
            query: dict[str, str] = {"list-type": "2", "max-keys": str(max_keys)}
            if prefix:
                query["prefix"] = prefix
            if continuation:
                query["continuation-token"] = continuation
            response = self._request("GET", None, query=query)
            self._raise_for_error(response, prefix or self.bucket)
            page, continuation = _parse_list_response(response.body)
            results.extend(page)
            if not continuation:
                return results

    def _raise_for_error(self, response: HttpResponse, key: str) -> None:
        if response.status < 400:
            return
        code, message = _parse_error_response(response.body)
        raise StorageError(
            f"S3 request failed for {key!r}: HTTP {response.status} "
            f"{code or ''} {message or ''}".strip()
        )


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_list_response(body: bytes) -> tuple[list[StoredFile], str | None]:
    """Parse the ListObjectsV2 XML subset (namespace-agnostic)."""
    if not body:
        return [], None
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise StorageError(f"unparsable S3 list response: {exc}") from exc
    results: list[StoredFile] = []
    continuation: str | None = None
    truncated = False
    for child in root:
        name = _local_name(child.tag)
        if name == "Contents":
            fields = {_local_name(node.tag): (node.text or "") for node in child}
            results.append(
                StoredFile(
                    key=fields.get("Key", ""),
                    size=int(fields["Size"]) if fields.get("Size", "").isdigit() else 0,
                    etag=(fields.get("ETag") or "").strip('"') or None,
                    last_modified=_parse_iso8601(fields.get("LastModified")),
                )
            )
        elif name == "IsTruncated":
            truncated = (child.text or "").strip().lower() == "true"
        elif name == "NextContinuationToken":
            continuation = child.text
    return results, continuation if truncated else None


def _parse_error_response(body: bytes) -> tuple[str | None, str | None]:
    if not body:
        return None, None
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None, body[:200].decode("utf-8", errors="replace")
    fields = {_local_name(node.tag): node.text for node in root}
    return fields.get("Code"), fields.get("Message")


def _parse_iso8601(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _parse_http_date(value: str | None) -> float | None:
    if not value:
        return None
    from email.utils import parsedate_to_datetime

    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()
