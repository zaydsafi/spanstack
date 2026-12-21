"""Resumable chunked uploads: disk-backed sessions, verified assembly.

Protocol
--------
1. ``init(filename, size, chunk_size=..., sha256=...)`` -> session with an
   opaque ``upload_id`` and ``total_chunks``.
2. ``put_chunk(upload_id, index, data, sha256=...)`` for each chunk, in any
   order. Idempotent for identical bytes; a declared chunk checksum is
   verified before anything is stored.
3. ``status(upload_id)`` -> received/missing indexes and progress. This is
   what a reconnecting client calls to resume: send only ``missing``.
4. ``complete(upload_id)`` assembles the chunks in order (streaming, never
   holding the whole file in memory), verifies total size and the declared
   total SHA-256 if one was given, then either moves the file into the
   destination directory or hands it to an object store (see
   :class:`ObjectStore` — ``spanstack_storage.Storage`` satisfies it
   structurally; there is no hard dependency).
5. ``abort(upload_id)`` discards a session; ``cleanup_expired()`` reaps
   sessions past their TTL. Call it from a cron/scheduler.

Sessions live on disk (``<root>/sessions/<id>/meta.json`` plus one file per
chunk), so an upload survives a process restart: construct a new
:class:`UploadManager` over the same ``root`` and keep going.

Limits / honesty notes
----------------------
- One manager instance serializes its own mutations with a lock. Two
  processes writing the *same* session concurrently are not coordinated;
  route a session to one process or add external locking.
- Filenames are reduced to a safe basename (see :func:`safe_filename`).
- ``complete()`` is not idempotent: the session is consumed, a second call
  raises :class:`UploadNotFoundError`.
- Expiry is enforced on access (``UploadExpiredError``) and reaped by
  ``cleanup_expired()``; nothing runs in the background by itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Protocol, runtime_checkable

from .errors import (
    ChecksumMismatchError,
    ChunkConflictError,
    IncompleteUploadError,
    InvalidUploadError,
    UploadExpiredError,
    UploadNotFoundError,
)

DEFAULT_CHUNK_SIZE = 1024 * 1024  # 1 MiB
DEFAULT_MAX_SIZE = 2 * 1024**3  # 2 GiB
DEFAULT_MAX_CHUNK_SIZE = 16 * 1024 * 1024  # 16 MiB
DEFAULT_SESSION_TTL = 24 * 3600.0  # seconds
MAX_TOTAL_CHUNKS = 100_000

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_WINDOWS_RESERVED = (
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


@runtime_checkable
class ObjectStore(Protocol):
    """The slice of ``spanstack_storage.Storage`` this package needs.

    Any object with a compatible ``put`` works (local disk, memory, S3...).
    ``data`` is passed as an open binary file positioned at 0; note some
    backends read it fully into memory internally.
    """

    def put(self, key: str, data: bytes | BinaryIO, *, content_type: str | None = None) -> Any: ...


def safe_filename(filename: str) -> str:
    """Reduce ``filename`` to a path-traversal-safe basename or raise.

    Directory components (``/`` and ``\\``) are stripped, so
    ``../../etc/passwd`` becomes ``passwd`` and ``a/b\\c.txt`` becomes
    ``c.txt``. Names that are empty, ``.``/``..``, hidden (leading dot),
    contain NUL/control characters, end in a dot/space (Windows), use a
    Windows reserved device name, or exceed 255 UTF-8 bytes are rejected.
    Unicode names are otherwise preserved.
    """
    if not isinstance(filename, str) or "\x00" in filename:
        raise InvalidUploadError(f"invalid filename: {filename!r}")
    base = filename.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].strip()
    if not base or base in {".", ".."}:
        raise InvalidUploadError(f"invalid filename: {filename!r}")
    if base.startswith("."):
        raise InvalidUploadError(f"hidden filenames are not allowed: {filename!r}")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in base):
        raise InvalidUploadError(f"control characters in filename: {filename!r}")
    if base.endswith((".", " ")):
        raise InvalidUploadError(f"filename must not end in a dot or space: {filename!r}")
    if base.split(".", 1)[0].lower() in _WINDOWS_RESERVED:
        raise InvalidUploadError(f"reserved filename: {filename!r}")
    if len(base.encode("utf-8")) > 255:
        raise InvalidUploadError("filename exceeds 255 bytes")
    return base


def _normalize_sha256(value: str | None, what: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SHA256_RE.match(value.strip()):
        raise InvalidUploadError(f"{what} sha256 must be 64 hex characters")
    return value.strip().lower()


@dataclass(frozen=True)
class UploadSession:
    """Returned by ``init()``; everything a client needs to start sending."""

    upload_id: str
    filename: str
    size: int
    chunk_size: int
    total_chunks: int
    sha256: str | None
    content_type: str | None
    created_at: float
    expires_at: float
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "upload_id": self.upload_id,
            "filename": self.filename,
            "size": self.size,
            "chunk_size": self.chunk_size,
            "total_chunks": self.total_chunks,
            "sha256": self.sha256,
            "content_type": self.content_type,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class ChunkReceipt:
    upload_id: str
    index: int
    size: int
    sha256: str
    duplicate: bool  # True when this exact chunk was already stored
    received_count: int
    total_chunks: int
    progress_percent: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "upload_id": self.upload_id,
            "index": self.index,
            "size": self.size,
            "sha256": self.sha256,
            "duplicate": self.duplicate,
            "received_count": self.received_count,
            "total_chunks": self.total_chunks,
            "progress_percent": self.progress_percent,
        }


@dataclass(frozen=True)
class UploadStatus:
    upload_id: str
    filename: str
    size: int
    chunk_size: int
    total_chunks: int
    received: tuple[int, ...]
    missing: tuple[int, ...]
    received_bytes: int
    progress_percent: float
    expires_at: float

    @property
    def is_complete(self) -> bool:
        """All chunks present (``complete()`` not necessarily called yet)."""
        return not self.missing

    def to_dict(self) -> dict[str, Any]:
        return {
            "upload_id": self.upload_id,
            "filename": self.filename,
            "size": self.size,
            "chunk_size": self.chunk_size,
            "total_chunks": self.total_chunks,
            "received": list(self.received),
            "missing": list(self.missing),
            "received_bytes": self.received_bytes,
            "progress_percent": self.progress_percent,
            "is_complete": self.is_complete,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class CompletedUpload:
    upload_id: str
    filename: str
    size: int
    sha256: str  # always the computed digest of the assembled file
    path: str | None  # destination path, when stored on local disk
    key: str | None  # object-store key, when stored via ObjectStore
    stored: Any = None  # whatever the object store's put() returned

    def to_dict(self) -> dict[str, Any]:
        return {
            "upload_id": self.upload_id,
            "filename": self.filename,
            "size": self.size,
            "sha256": self.sha256,
            "path": self.path,
            "key": self.key,
        }


class UploadManager:
    """Disk-backed resumable upload sessions under ``root``.

    ``destination_dir`` defaults to ``<root>/completed``. If ``storage``
    (an :class:`ObjectStore`) is given, ``complete()`` stores there under
    ``<storage_prefix>/<filename>`` instead of the destination directory.
    """

    def __init__(
        self,
        root: str | Path,
        *,
        destination_dir: str | Path | None = None,
        storage: ObjectStore | None = None,
        storage_prefix: str = "uploads",
        max_size: int = DEFAULT_MAX_SIZE,
        max_chunk_size: int = DEFAULT_MAX_CHUNK_SIZE,
        default_chunk_size: int | None = None,
        session_ttl: float = DEFAULT_SESSION_TTL,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if default_chunk_size is None:
            default_chunk_size = min(DEFAULT_CHUNK_SIZE, max_chunk_size)
        if max_size < 0 or max_chunk_size < 1 or default_chunk_size < 1:
            raise InvalidUploadError("max_size/max_chunk_size/default_chunk_size out of range")
        if default_chunk_size > max_chunk_size:
            raise InvalidUploadError("default_chunk_size exceeds max_chunk_size")
        if session_ttl <= 0:
            raise InvalidUploadError("session_ttl must be positive")
        self.root = Path(root)
        self.sessions_dir = self.root / "sessions"
        self.destination_dir = (
            Path(destination_dir) if destination_dir is not None else self.root / "completed"
        )
        self.storage = storage
        self.storage_prefix = storage_prefix.strip("/")
        self.max_size = max_size
        self.max_chunk_size = max_chunk_size
        self.default_chunk_size = default_chunk_size
        self.session_ttl = session_ttl
        self.clock = clock
        self._lock = threading.Lock()
        self.sessions_dir.mkdir(parents=True, exist_ok=True)

    # -- session lifecycle -------------------------------------------------

    def init(
        self,
        filename: str,
        size: int,
        *,
        chunk_size: int | None = None,
        sha256: str | None = None,
        content_type: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> UploadSession:
        """Start a session. ``size`` is the total file size in bytes (>= 0)."""
        safe_name = safe_filename(filename)
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise InvalidUploadError(f"size must be a non-negative int, got {size!r}")
        if size > self.max_size:
            raise InvalidUploadError(f"size {size} exceeds max_size {self.max_size}")
        chunk = self.default_chunk_size if chunk_size is None else chunk_size
        if isinstance(chunk, bool) or not isinstance(chunk, int) or chunk < 1:
            raise InvalidUploadError(f"chunk_size must be a positive int, got {chunk!r}")
        if chunk > self.max_chunk_size:
            raise InvalidUploadError(
                f"chunk_size {chunk} exceeds max_chunk_size {self.max_chunk_size}"
            )
        total_chunks = (size + chunk - 1) // chunk if size else 0
        if total_chunks > MAX_TOTAL_CHUNKS:
            raise InvalidUploadError(
                f"{total_chunks} chunks exceeds the {MAX_TOTAL_CHUNKS} chunk limit; "
                "use a larger chunk_size"
            )
        digest = _normalize_sha256(sha256, "total")
        meta_dict: dict[str, Any] = dict(metadata) if metadata else {}
        try:
            json.dumps(meta_dict)
        except (TypeError, ValueError) as exc:
            raise InvalidUploadError(f"metadata must be JSON-serializable: {exc}") from exc
        now = self.clock()
        session = UploadSession(
            upload_id=secrets.token_hex(16),
            filename=safe_name,
            size=size,
            chunk_size=chunk,
            total_chunks=total_chunks,
            sha256=digest,
            content_type=content_type,
            created_at=now,
            expires_at=now + self.session_ttl,
            metadata=meta_dict,
        )
        with self._lock:
            session_dir = self._session_dir(session.upload_id)
            (session_dir / "chunks").mkdir(parents=True, exist_ok=False)
            self._write_meta(session_dir, session, {})
        return session

    # ``create`` reads better at some call sites; same operation.
    create = init

    def put_chunk(
        self,
        upload_id: str,
        index: int,
        data: bytes | bytearray | memoryview,
        *,
        sha256: str | None = None,
    ) -> ChunkReceipt:
        """Store one chunk. Safe to retry with identical bytes.

        Every chunk except the last must be exactly ``chunk_size`` bytes;
        the last holds the remainder. A declared ``sha256`` is verified
        before storing — a corrupt chunk is rejected and nothing is kept.
        """
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise InvalidUploadError(f"chunk data must be bytes-like, got {type(data).__name__}")
        payload = bytes(data)
        declared = _normalize_sha256(sha256, "chunk")
        with self._lock:
            session, digests = self._load(upload_id)
            if isinstance(index, bool) or not isinstance(index, int):
                raise InvalidUploadError(f"chunk index must be an int, got {index!r}")
            if not 0 <= index < session.total_chunks:
                raise InvalidUploadError(
                    f"chunk index {index} out of range 0..{session.total_chunks - 1}"
                )
            expected = self._expected_chunk_size(session, index)
            if len(payload) != expected:
                raise InvalidUploadError(
                    f"chunk {index} must be {expected} bytes, got {len(payload)}"
                )
            digest = hashlib.sha256(payload).hexdigest()
            if declared is not None and declared != digest:
                raise ChecksumMismatchError(
                    f"chunk {index} sha256 mismatch: declared {declared}, got {digest}"
                )
            existing = digests.get(index)
            if existing is not None:
                if existing != digest:
                    raise ChunkConflictError(f"chunk {index} already stored with different content")
                return self._receipt(session, digests, index, len(payload), digest, True)
            chunk_path = self._chunk_path(session.upload_id, index)
            tmp = chunk_path.with_name(f".{chunk_path.name}.tmp-{secrets.token_hex(6)}")
            try:
                tmp.write_bytes(payload)
                os.replace(tmp, chunk_path)
            finally:
                if tmp.exists():
                    tmp.unlink()
            digests[index] = digest
            self._write_meta(self._session_dir(session.upload_id), session, digests)
            return self._receipt(session, digests, index, len(payload), digest, False)

    def status(self, upload_id: str) -> UploadStatus:
        """Received/missing chunk indexes and progress — the resume call."""
        with self._lock:
            session, digests = self._load(upload_id)
            return self._status(session, digests)

    def complete(
        self,
        upload_id: str,
        *,
        destination: str | Path | None = None,
        key: str | None = None,
    ) -> CompletedUpload:
        """Assemble, verify, and move/store the finished file.

        With an object store configured the file goes to ``key`` (default
        ``<storage_prefix>/<filename>``); otherwise to ``destination``
        (default: destination dir + filename, uniquified if taken — an
        explicit ``destination`` is used exactly and may overwrite).
        On checksum failure the session is kept so the client can abort or
        inspect; on success the session is consumed.
        """
        with self._lock:
            session, digests = self._load(upload_id)
            status = self._status(session, digests)
            if status.missing:
                raise IncompleteUploadError(upload_id, status.missing)
            session_dir = self._session_dir(upload_id)
            assembled = session_dir / f".assembled-{secrets.token_hex(6)}"
            hasher = hashlib.sha256()
            written = 0
            try:
                with assembled.open("wb") as out:
                    for index in range(session.total_chunks):
                        chunk_path = self._chunk_path(upload_id, index)
                        if not chunk_path.is_file():
                            raise IncompleteUploadError(upload_id, (index,))
                        with chunk_path.open("rb") as chunk_file:
                            while block := chunk_file.read(1024 * 1024):
                                hasher.update(block)
                                written += len(block)
                                out.write(block)
                digest = hasher.hexdigest()
                if written != session.size:
                    raise ChecksumMismatchError(
                        f"assembled size {written} != declared size {session.size}"
                    )
                if session.sha256 is not None and session.sha256 != digest:
                    raise ChecksumMismatchError(
                        f"total sha256 mismatch: declared {session.sha256}, got {digest}"
                    )
                if self.storage is not None:
                    store_key = key or (
                        f"{self.storage_prefix}/{session.filename}"
                        if self.storage_prefix
                        else session.filename
                    )
                    with assembled.open("rb") as handle:
                        stored = self.storage.put(
                            store_key, handle, content_type=session.content_type
                        )
                    result = CompletedUpload(
                        upload_id, session.filename, written, digest, None, store_key, stored
                    )
                else:
                    if destination is not None:
                        target = Path(destination)
                    else:
                        target = self._unique_destination(session.filename)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        os.replace(assembled, target)
                    except OSError:  # destination on another filesystem
                        shutil.move(str(assembled), str(target))
                    result = CompletedUpload(
                        upload_id, session.filename, written, digest, str(target), None
                    )
            finally:
                if assembled.exists():
                    assembled.unlink()
            shutil.rmtree(session_dir, ignore_errors=True)
            return result

    def abort(self, upload_id: str) -> bool:
        """Discard a session and its chunks. False if it did not exist."""
        with self._lock:
            session_dir = self._session_dir_or_none(upload_id)
            if session_dir is None or not session_dir.is_dir():
                return False
            shutil.rmtree(session_dir, ignore_errors=True)
            return True

    def cleanup_expired(self, *, now: float | None = None) -> int:
        """Remove every session past its expiry; returns how many."""
        moment = self.clock() if now is None else now
        removed = 0
        with self._lock:
            if not self.sessions_dir.is_dir():
                return 0
            for entry in sorted(self.sessions_dir.iterdir()):
                if not entry.is_dir() or not _ID_RE.match(entry.name):
                    continue
                expires_at = self._read_expiry(entry)
                if expires_at is None:
                    # Unreadable meta: reap only if the dir itself is stale.
                    expires_at = entry.stat().st_mtime + self.session_ttl
                if expires_at <= moment:
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
        return removed

    # Alias matching the "expiry cleanup of stale sessions" wording.
    expire_stale = cleanup_expired

    def list_sessions(self) -> list[UploadStatus]:
        """Status of every live (unexpired) session, oldest first."""
        with self._lock:
            out: list[tuple[float, UploadStatus]] = []
            if self.sessions_dir.is_dir():
                for entry in self.sessions_dir.iterdir():
                    if not entry.is_dir() or not _ID_RE.match(entry.name):
                        continue
                    try:
                        session, digests = self._load(entry.name)
                    except (UploadNotFoundError, UploadExpiredError):
                        continue
                    out.append((session.created_at, self._status(session, digests)))
            return [status for _created, status in sorted(out, key=lambda item: item[0])]

    # -- internals ----------------------------------------------------------

    @staticmethod
    def _expected_chunk_size(session: UploadSession, index: int) -> int:
        if index < session.total_chunks - 1:
            return session.chunk_size
        return session.size - session.chunk_size * (session.total_chunks - 1)

    def _receipt(
        self,
        session: UploadSession,
        digests: dict[int, str],
        index: int,
        size: int,
        digest: str,
        duplicate: bool,
    ) -> ChunkReceipt:
        received = len(digests)
        progress = 100.0 * received / session.total_chunks if session.total_chunks else 100.0
        return ChunkReceipt(
            session.upload_id,
            index,
            size,
            digest,
            duplicate,
            received,
            session.total_chunks,
            progress,
        )

    def _status(self, session: UploadSession, digests: dict[int, str]) -> UploadStatus:
        received = tuple(sorted(i for i in digests if 0 <= i < session.total_chunks))
        received_set = set(received)
        missing = tuple(i for i in range(session.total_chunks) if i not in received_set)
        received_bytes = sum(self._expected_chunk_size(session, i) for i in received)
        progress = 100.0 * received_bytes / session.size if session.size else 100.0
        return UploadStatus(
            session.upload_id,
            session.filename,
            session.size,
            session.chunk_size,
            session.total_chunks,
            received,
            missing,
            received_bytes,
            progress,
            session.expires_at,
        )

    def _unique_destination(self, filename: str) -> Path:
        self.destination_dir.mkdir(parents=True, exist_ok=True)
        candidate = self.destination_dir / filename
        if not candidate.exists():
            return candidate
        stem, dot, suffix = filename.rpartition(".")
        counter = 1
        while True:
            name = f"{stem}-{counter}.{suffix}" if dot and stem else f"{filename}-{counter}"
            candidate = self.destination_dir / name
            if not candidate.exists():
                return candidate
            counter += 1

    def _session_dir(self, upload_id: str) -> Path:
        session_dir = self._session_dir_or_none(upload_id)
        if session_dir is None:
            raise UploadNotFoundError(f"unknown upload id: {upload_id!r}")
        return session_dir

    def _session_dir_or_none(self, upload_id: str) -> Path | None:
        if not isinstance(upload_id, str) or not _ID_RE.match(upload_id):
            return None
        return self.sessions_dir / upload_id

    def _chunk_path(self, upload_id: str, index: int) -> Path:
        return self._session_dir(upload_id) / "chunks" / f"{index:08d}.part"

    def _write_meta(
        self, session_dir: Path, session: UploadSession, digests: dict[int, str]
    ) -> None:
        payload = session.to_dict()
        payload["chunk_sha256"] = {str(i): d for i, d in sorted(digests.items())}
        tmp = session_dir / f".meta.tmp-{secrets.token_hex(6)}"
        try:
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, session_dir / "meta.json")
        finally:
            if tmp.exists():
                tmp.unlink()

    def _read_expiry(self, session_dir: Path) -> float | None:
        try:
            raw = json.loads((session_dir / "meta.json").read_text(encoding="utf-8"))
            return float(raw["expires_at"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _load(self, upload_id: str) -> tuple[UploadSession, dict[int, str]]:
        session_dir = self._session_dir(upload_id)
        meta_path = session_dir / "meta.json"
        if not meta_path.is_file():
            raise UploadNotFoundError(f"unknown upload id: {upload_id!r}")
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            session = UploadSession(
                upload_id=str(raw["upload_id"]),
                filename=str(raw["filename"]),
                size=int(raw["size"]),
                chunk_size=int(raw["chunk_size"]),
                total_chunks=int(raw["total_chunks"]),
                sha256=raw.get("sha256"),
                content_type=raw.get("content_type"),
                created_at=float(raw["created_at"]),
                expires_at=float(raw["expires_at"]),
                metadata=dict(raw.get("metadata") or {}),
            )
            digests = {int(i): str(d) for i, d in dict(raw.get("chunk_sha256") or {}).items()}
        except (ValueError, KeyError, TypeError) as exc:
            raise UploadNotFoundError(f"corrupt upload session: {upload_id!r}") from exc
        if session.upload_id != upload_id:
            raise UploadNotFoundError(f"unknown upload id: {upload_id!r}")
        # A chunk recorded in meta but missing on disk does not count.
        digests = {i: d for i, d in digests.items() if self._chunk_path(upload_id, i).is_file()}
        if session.expires_at <= self.clock():
            raise UploadExpiredError(
                f"upload {upload_id} expired at {session.expires_at}; "
                "start a new session (cleanup_expired reaps the old one)"
            )
        return session, digests
