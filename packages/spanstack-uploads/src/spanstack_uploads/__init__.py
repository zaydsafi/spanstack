"""Spanstack Uploads: resumable chunked uploads with verified assembly."""

from .errors import (
    ChecksumMismatchError,
    ChunkConflictError,
    IncompleteUploadError,
    InvalidUploadError,
    UploadError,
    UploadExpiredError,
    UploadNotFoundError,
)
from .manager import (
    DEFAULT_CHUNK_SIZE,
    DEFAULT_MAX_CHUNK_SIZE,
    DEFAULT_MAX_SIZE,
    DEFAULT_SESSION_TTL,
    MAX_TOTAL_CHUNKS,
    ChunkReceipt,
    CompletedUpload,
    ObjectStore,
    UploadManager,
    UploadSession,
    UploadStatus,
    safe_filename,
)

__version__ = "0.22.0-alpha"

__all__ = [
    "DEFAULT_CHUNK_SIZE",
    "DEFAULT_MAX_CHUNK_SIZE",
    "DEFAULT_MAX_SIZE",
    "DEFAULT_SESSION_TTL",
    "MAX_TOTAL_CHUNKS",
    "ChecksumMismatchError",
    "ChunkConflictError",
    "ChunkReceipt",
    "CompletedUpload",
    "IncompleteUploadError",
    "InvalidUploadError",
    "ObjectStore",
    "UploadError",
    "UploadExpiredError",
    "UploadManager",
    "UploadNotFoundError",
    "UploadSession",
    "UploadStatus",
    "__version__",
    "safe_filename",
]
