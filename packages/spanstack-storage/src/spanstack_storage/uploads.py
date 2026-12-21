# Upload validation helpers: extension / content-type / size / magic bytes.
#
# Defence in depth for user uploads: never trust the client-supplied
# filename or Content-Type alone. ``validate_upload`` cross-checks the
# extension allowlist, the declared type, the size cap, and the actual
# magic bytes for images/PDF/ZIP. It does not scan for malware and does
# not make an SVG safe to serve inline (SVG is scriptable — serve user
# SVGs with Content-Disposition: attachment or sanitize them).
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from spanstack_storage.core import StorageError


class UploadValidationError(StorageError, ValueError):
    """Upload rejected; ``reason`` is machine-readable."""

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason
        super().__init__(message)


@dataclass(frozen=True)
class UploadInfo:
    filename: str  # sanitized basename
    extension: str  # lowercase, no dot
    size: int
    content_type: str  # detected (magic) or declared/guessed
    detected_content_type: str | None


# extension -> acceptable content types (detected or declared)
EXTENSION_CONTENT_TYPES: dict[str, tuple[str, ...]] = {
    "png": ("image/png",),
    "jpg": ("image/jpeg",),
    "jpeg": ("image/jpeg",),
    "gif": ("image/gif",),
    "webp": ("image/webp",),
    "svg": ("image/svg+xml",),
    "pdf": ("application/pdf",),
    "zip": ("application/zip", "application/x-zip-compressed"),
    "txt": ("text/plain",),
    "csv": ("text/csv", "text/plain"),
    "json": ("application/json", "text/plain"),
    "md": ("text/markdown", "text/plain"),
}

IMAGE_EXTENSIONS = ("png", "jpg", "jpeg", "gif", "webp", "svg")

_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
    (b"PK\x05\x06", "application/zip"),  # empty archive
)


def detect_content_type(data: bytes) -> str | None:
    """Sniff magic bytes for images/PDF/ZIP; None when unrecognized."""
    for magic, content_type in _MAGIC:
        if data.startswith(magic):
            return content_type
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    head = data[:512].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return "image/svg+xml"
    return None


def extension_of(filename: str) -> str:
    suffix = PurePosixPath(filename.replace("\\", "/")).suffix
    return suffix[1:].lower() if suffix else ""


_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_filename(filename: str) -> str:
    """Basename with unsafe characters collapsed; never a path."""
    base = PurePosixPath(filename.replace("\\", "/")).name.strip()
    base = _UNSAFE_CHARS.sub("-", base)
    base = re.sub(r"-+\.", ".", base).strip(".-")
    return base or "upload"


def validate_upload(
    filename: str,
    data: bytes,
    *,
    allowed_extensions: tuple[str, ...] | None = None,
    allowed_content_types: tuple[str, ...] | None = None,
    declared_content_type: str | None = None,
    max_size: int | None = None,
    min_size: int = 1,
    require_magic_match: bool = True,
) -> UploadInfo:
    """Validate an upload; return UploadInfo or raise UploadValidationError.

    With ``require_magic_match`` (default), files whose extension maps to a
    sniffable type (images/PDF/ZIP) must actually carry those magic bytes —
    a renamed executable fails even with a forged Content-Type.
    """
    if not filename:
        raise UploadValidationError("missing_filename", "upload filename is required")
    size = len(data)
    if size < min_size:
        raise UploadValidationError("too_small", f"upload is {size} bytes (minimum {min_size})")
    if max_size is not None and size > max_size:
        raise UploadValidationError("too_large", f"upload is {size} bytes (maximum {max_size})")

    extension = extension_of(filename)
    if not extension:
        raise UploadValidationError("missing_extension", "upload filename has no extension")
    if allowed_extensions is not None:
        allowed = {ext.lower().lstrip(".") for ext in allowed_extensions}
        if extension not in allowed:
            raise UploadValidationError(
                "extension_not_allowed",
                f"extension .{extension} is not allowed (allowed: {sorted(allowed)})",
            )

    detected = detect_content_type(data)
    expected = EXTENSION_CONTENT_TYPES.get(extension, ())
    sniffable = {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "image/svg+xml",
        "application/pdf",
        "application/zip",
    }
    if (
        require_magic_match
        and expected
        and sniffable.intersection(expected)
        and (detected is None or detected not in expected)
    ):
        raise UploadValidationError(
            "magic_mismatch",
            f"file content ({detected or 'unrecognized'}) does not match extension .{extension}",
        )

    declared = None
    if declared_content_type:
        declared = declared_content_type.split(";", 1)[0].strip().lower()
        if expected and declared not in expected and declared != "application/octet-stream":
            raise UploadValidationError(
                "content_type_mismatch",
                f"declared content type {declared} does not match extension .{extension}",
            )

    content_type = detected or declared or (expected[0] if expected else "application/octet-stream")
    if allowed_content_types is not None:
        allowed_types = {value.lower() for value in allowed_content_types}
        if content_type not in allowed_types:
            raise UploadValidationError(
                "content_type_not_allowed",
                f"content type {content_type} is not allowed (allowed: {sorted(allowed_types)})",
            )

    return UploadInfo(
        filename=sanitize_filename(filename),
        extension=extension,
        size=size,
        content_type=content_type,
        detected_content_type=detected,
    )


def validate_image_upload(
    filename: str, data: bytes, *, max_size: int | None = 10 * 1024 * 1024, **kwargs: object
) -> UploadInfo:
    return validate_upload(
        filename,
        data,
        allowed_extensions=IMAGE_EXTENSIONS,
        max_size=max_size,
        **kwargs,  # type: ignore[arg-type]
    )


def validate_pdf_upload(
    filename: str, data: bytes, *, max_size: int | None = 25 * 1024 * 1024, **kwargs: object
) -> UploadInfo:
    return validate_upload(
        filename,
        data,
        allowed_extensions=("pdf",),
        max_size=max_size,
        **kwargs,  # type: ignore[arg-type]
    )
