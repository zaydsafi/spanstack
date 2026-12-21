"""Errors for spanstack-uploads."""


class UploadError(Exception):
    """Base error for this package."""


class InvalidUploadError(UploadError, ValueError):
    """Malformed filename, size, chunk index/size, checksum or metadata."""


class UploadNotFoundError(UploadError, FileNotFoundError):
    """No (live) upload session with that id."""


class UploadExpiredError(UploadError):
    """The session passed its expiry; run ``cleanup_expired()`` to reap it."""


class ChecksumMismatchError(UploadError):
    """A chunk or the assembled file does not match its declared SHA-256."""


class ChunkConflictError(UploadError):
    """A different chunk was already stored at this index.

    Re-sending the *same* bytes is idempotent and fine; sending different
    bytes for an index that is already stored is a client bug and is
    rejected rather than silently overwriting verified data.
    """


class IncompleteUploadError(UploadError):
    """``complete()`` was called before every chunk arrived."""

    def __init__(self, upload_id: str, missing: tuple[int, ...]) -> None:
        self.upload_id = upload_id
        self.missing = missing
        super().__init__(
            f"upload {upload_id} is missing {len(missing)} chunk(s): "
            f"{list(missing[:20])}{'...' if len(missing) > 20 else ''}"
        )
