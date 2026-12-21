"""Spanstack Media: asset registry, variants, usage, alt-text checks."""

from .assets import (
    DEFAULT_ALT_MAX_LENGTH,
    DEFAULT_VARIANTS,
    AltTextIssue,
    Asset,
    VariantDescriptor,
    VariantSpec,
    check_alt_text,
    normalize_folder,
    normalize_tag,
    sha256_hex,
    variant_plan,
)
from .errors import (
    AssetInUseError,
    DuplicateChecksumError,
    InvalidAssetError,
    MediaError,
    StorageError,
    UnknownAssetError,
    UnknownUsageError,
)
from .registry import MediaLibrary, Usage
from .storage import InMemoryStorage, StorageBackend

__version__ = "0.23.0-alpha"

__all__ = [
    "DEFAULT_ALT_MAX_LENGTH",
    "DEFAULT_VARIANTS",
    "AltTextIssue",
    "Asset",
    "AssetInUseError",
    "DuplicateChecksumError",
    "InMemoryStorage",
    "InvalidAssetError",
    "MediaError",
    "MediaLibrary",
    "StorageBackend",
    "StorageError",
    "UnknownAssetError",
    "UnknownUsageError",
    "Usage",
    "VariantDescriptor",
    "VariantSpec",
    "__version__",
    "check_alt_text",
    "normalize_folder",
    "normalize_tag",
    "sha256_hex",
    "variant_plan",
]
