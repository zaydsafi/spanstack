"""Errors raised by spanstack-media."""

from __future__ import annotations


class MediaError(Exception):
    """Base class for all media errors."""


class InvalidAssetError(MediaError, ValueError):
    """An asset or registration request failed validation."""


class UnknownAssetError(MediaError, KeyError):
    """An asset id is not present in the registry."""


class DuplicateChecksumError(MediaError, ValueError):
    """An asset with the same checksum already exists (dedupe disabled)."""


class AssetInUseError(MediaError):
    """Deletion was refused because the asset is still attached to owners."""


class UnknownUsageError(MediaError, KeyError):
    """A usage attachment does not exist."""


class StorageError(MediaError):
    """A storage backend operation failed or a key is missing."""
