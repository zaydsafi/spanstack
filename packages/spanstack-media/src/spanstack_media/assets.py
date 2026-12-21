"""Asset model, variant descriptors/plans and alt-text checks.

Variant support is metadata only: :func:`variant_plan` computes the
descriptors a worker *would* produce (target size, storage key). No image
decoding, resizing or transcoding happens in this package.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from .errors import InvalidAssetError

_MIME_RE = re.compile(r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+$")
_CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")
_REDUNDANT_PREFIXES = ("image of", "picture of", "photo of", "photograph of", "graphic of")

#: Default alt-text length guidance (characters) used by the checks.
DEFAULT_ALT_MAX_LENGTH = 125


def sha256_hex(data: bytes) -> str:
    """Return the SHA-256 hex digest of ``data``."""
    return hashlib.sha256(bytes(data)).hexdigest()


def _check_dimension(name: str, value: int | None) -> None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
        raise InvalidAssetError(f"{name} must be a positive integer or None")


@dataclass(frozen=True)
class VariantSpec:
    """A requested variant size, e.g. ``VariantSpec("thumbnail", 150, 150)``."""

    name: str
    max_width: int
    max_height: int
    format: str | None = None  # e.g. "webp"; None keeps the source extension

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidAssetError("variant name must be a non-empty string")
        _check_dimension("max_width", self.max_width)
        _check_dimension("max_height", self.max_height)
        if self.max_width is None or self.max_height is None:
            raise InvalidAssetError("variant max_width/max_height are required")


#: Conventional responsive-image variant sizes.
DEFAULT_VARIANTS: tuple[VariantSpec, ...] = (
    VariantSpec("thumbnail", 150, 150),
    VariantSpec("medium", 800, 800),
    VariantSpec("large", 1600, 1600),
)


@dataclass(frozen=True)
class VariantDescriptor:
    """A planned (not rendered) variant of an asset."""

    name: str
    key: str  # suggested storage key for the rendered variant
    width: int | None
    height: int | None
    format: str | None
    status: str = "planned"


@dataclass(frozen=True)
class AltTextIssue:
    """One accessibility finding about an asset's alt text."""

    code: str
    message: str
    severity: str = "warning"  # "error" | "warning"


@dataclass
class Asset:
    """A registered media asset (metadata; bytes live in a storage backend)."""

    id: str
    filename: str
    mime_type: str
    size: int
    checksum: str
    width: int | None = None
    height: int | None = None
    folder: str = ""
    tags: frozenset[str] = frozenset()
    alt_text: str = ""
    decorative: bool = False
    storage_key: str | None = None
    variants: tuple[VariantDescriptor, ...] = ()
    metadata: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise InvalidAssetError("asset id must be a non-empty string")
        if (
            not isinstance(self.filename, str)
            or not self.filename.strip()
            or "/" in self.filename
            or "\\" in self.filename
        ):
            raise InvalidAssetError("filename must be a plain file name, not a path")
        if not isinstance(self.mime_type, str) or not _MIME_RE.match(self.mime_type):
            raise InvalidAssetError(f"invalid mime_type {self.mime_type!r} (expected type/subtype)")
        self.mime_type = self.mime_type.lower()
        if isinstance(self.size, bool) or not isinstance(self.size, int) or self.size < 0:
            raise InvalidAssetError("size must be a non-negative integer (bytes)")
        if not isinstance(self.checksum, str) or not _CHECKSUM_RE.match(self.checksum.lower()):
            raise InvalidAssetError("checksum must be a 64-character SHA-256 hex digest")
        self.checksum = self.checksum.lower()
        _check_dimension("width", self.width)
        _check_dimension("height", self.height)
        if (self.width is None) != (self.height is None):
            raise InvalidAssetError("width and height must be given together")
        self.folder = normalize_folder(self.folder)
        self.tags = frozenset(normalize_tag(t) for t in self.tags)
        if not isinstance(self.alt_text, str):
            raise InvalidAssetError("alt_text must be a string")

    @property
    def is_image(self) -> bool:
        return self.mime_type.startswith("image/")

    @property
    def extension(self) -> str:
        return self.filename.rsplit(".", 1)[-1].lower() if "." in self.filename else ""

    @property
    def stem(self) -> str:
        return self.filename.rsplit(".", 1)[0] if "." in self.filename else self.filename


def normalize_folder(folder: str) -> str:
    """Normalize a folder path: ``/a//b/`` -> ``a/b``; ``""`` is the root."""
    if not isinstance(folder, str):
        raise InvalidAssetError("folder must be a string")
    parts = [p for p in folder.strip().split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise InvalidAssetError("folder must not contain '..'")
    return "/".join(parts)


def normalize_tag(tag: str) -> str:
    if not isinstance(tag, str) or not tag.strip():
        raise InvalidAssetError("tag must be a non-empty string")
    return tag.strip().lower()


def variant_plan(
    asset: Asset, specs: tuple[VariantSpec, ...] = DEFAULT_VARIANTS
) -> tuple[VariantDescriptor, ...]:
    """Compute variant descriptors for an image asset (no rendering).

    Sizes preserve aspect ratio and never upscale beyond the source.
    Without known source dimensions the planned width/height are ``None``.
    """
    if not asset.is_image:
        raise InvalidAssetError(
            f"variants only apply to images, not {asset.mime_type!r} ({asset.filename})"
        )
    plan = []
    for spec in specs:
        width = height = None
        if asset.width and asset.height:
            scale = min(spec.max_width / asset.width, spec.max_height / asset.height, 1.0)
            width = max(1, round(asset.width * scale))
            height = max(1, round(asset.height * scale))
        ext = spec.format or asset.extension or "bin"
        folder = f"{asset.folder}/" if asset.folder else ""
        plan.append(
            VariantDescriptor(
                name=spec.name,
                key=f"{folder}{asset.stem}-{spec.name}.{ext}",
                width=width,
                height=height,
                format=spec.format,
            )
        )
    return tuple(plan)


def check_alt_text(
    asset: Asset, *, max_length: int = DEFAULT_ALT_MAX_LENGTH
) -> tuple[AltTextIssue, ...]:
    """Accessibility checks for one asset's alt text.

    Decorative images should have empty alt text; informative images need
    alt text that is not just the filename, not overly long, and does not
    start with redundant phrasing like "image of".
    """
    issues: list[AltTextIssue] = []
    alt = asset.alt_text.strip()
    if asset.decorative:
        if alt:
            issues.append(
                AltTextIssue(
                    "decorative_with_alt",
                    "decorative asset should have empty alt text so assistive technology skips it",
                )
            )
        return tuple(issues)
    if not asset.is_image:
        return ()
    if not alt:
        issues.append(AltTextIssue("missing_alt", "image has no alt text", severity="error"))
        return tuple(issues)
    normalized = re.sub(r"[-_\s]+", " ", alt.lower()).strip()
    stem = re.sub(r"[-_\s]+", " ", asset.stem.lower()).strip()
    if normalized in (stem, asset.filename.lower()):
        issues.append(
            AltTextIssue("filename_as_alt", "alt text is just the filename; describe the image")
        )
    if len(alt) > max_length:
        issues.append(
            AltTextIssue(
                "alt_too_long",
                f"alt text is {len(alt)} characters; keep it under {max_length} "
                "or move detail to a caption/long description",
            )
        )
    if normalized.startswith(_REDUNDANT_PREFIXES):
        issues.append(
            AltTextIssue(
                "redundant_prefix",
                "alt text starts with redundant phrasing (screen readers already "
                "announce it as an image)",
            )
        )
    return tuple(issues)
