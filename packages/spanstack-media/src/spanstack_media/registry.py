"""In-memory asset registry: folders/tags, dedupe, usage, search.

The registry owns metadata only. Bytes are handed to an optional
duck-typed storage backend (see :mod:`spanstack_media.storage`); without
one, registration records metadata and checksums but stores no bytes.
"""

from __future__ import annotations

from dataclasses import dataclass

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
    StorageError,
    UnknownAssetError,
    UnknownUsageError,
)


@dataclass(frozen=True)
class Usage:
    """An attachment of an asset to an owner (e.g. a post, product, page)."""

    asset_id: str
    owner_type: str
    owner_id: str
    role: str = ""  # e.g. "hero", "gallery", "avatar"


class MediaLibrary:
    """Asset registry with folders, tags, usage tracking and search."""

    def __init__(self, storage=None) -> None:
        if storage is not None and not all(
            callable(getattr(storage, m, None)) for m in ("put", "get", "delete")
        ):
            raise StorageError("storage backend must provide put/get/delete methods")
        self.storage = storage
        self._assets: dict[str, Asset] = {}
        self._by_checksum: dict[str, str] = {}
        self._usages: list[Usage] = []
        self._folders: set[str] = {""}
        self._counter = 0

    # -- registration ---------------------------------------------------
    def register(
        self,
        filename: str,
        mime_type: str,
        *,
        data: bytes | None = None,
        size: int | None = None,
        checksum: str | None = None,
        width: int | None = None,
        height: int | None = None,
        folder: str = "",
        tags=(),
        alt_text: str = "",
        decorative: bool = False,
        metadata: dict | None = None,
        dedupe: bool = True,
        plan_variants: bool = False,
        variant_specs: tuple[VariantSpec, ...] = DEFAULT_VARIANTS,
    ) -> Asset:
        """Register an asset from bytes or from provided size+checksum.

        With ``dedupe=True`` (default) re-registering identical bytes
        returns the existing asset instead of creating a copy.
        """
        if data is not None:
            if not isinstance(data, (bytes, bytearray)):
                raise InvalidAssetError("data must be bytes")
            data = bytes(data)
            actual_size, actual_checksum = len(data), sha256_hex(data)
            if size is not None and size != actual_size:
                raise InvalidAssetError(f"size {size} does not match data length {actual_size}")
            if checksum is not None and checksum.lower() != actual_checksum:
                raise InvalidAssetError("checksum does not match the provided data")
            size, checksum = actual_size, actual_checksum
        elif size is None or checksum is None:
            raise InvalidAssetError("provide data, or both size and checksum")
        existing_id = self._by_checksum.get(checksum.lower())
        if existing_id is not None:
            if dedupe:
                return self._assets[existing_id]
            raise DuplicateChecksumError(f"checksum already registered as asset {existing_id!r}")
        self._counter += 1
        asset_id = f"asset-{self._counter}"
        folder = normalize_folder(folder)
        storage_key = None
        if self.storage is not None and data is not None:
            storage_key = f"{folder + '/' if folder else ''}{asset_id}-{filename}"
            self.storage.put(storage_key, data)
        asset = Asset(
            id=asset_id,
            filename=filename,
            mime_type=mime_type,
            size=size,
            checksum=checksum,
            width=width,
            height=height,
            folder=folder,
            tags=frozenset(tags),
            alt_text=alt_text,
            decorative=decorative,
            storage_key=storage_key,
            metadata=dict(metadata or {}),
        )
        if plan_variants and asset.is_image:
            asset.variants = variant_plan(asset, variant_specs)
        self._assets[asset_id] = asset
        self._by_checksum[asset.checksum] = asset_id
        self.create_folder(folder)  # registers folder and its parents
        return asset

    def get(self, asset_id: str) -> Asset:
        try:
            return self._assets[asset_id]
        except KeyError:
            raise UnknownAssetError(f"unknown asset {asset_id!r}") from None

    def get_data(self, asset_id: str) -> bytes:
        asset = self.get(asset_id)
        if self.storage is None or asset.storage_key is None:
            raise StorageError(f"asset {asset_id!r} has no stored bytes")
        return self.storage.get(asset.storage_key)

    def __len__(self) -> int:
        return len(self._assets)

    def __contains__(self, asset_id: object) -> bool:
        return asset_id in self._assets

    def all_assets(self) -> tuple[Asset, ...]:
        return tuple(self._assets.values())

    # -- folders / tags ---------------------------------------------------
    def create_folder(self, folder: str) -> str:
        folder = normalize_folder(folder)
        parts = folder.split("/") if folder else []
        for i in range(1, len(parts) + 1):  # create parents implicitly
            self._folders.add("/".join(parts[:i]))
        return folder

    def folders(self) -> tuple[str, ...]:
        return tuple(sorted(self._folders))

    def move(self, asset_id: str, folder: str) -> Asset:
        asset = self.get(asset_id)
        asset.folder = self.create_folder(folder)
        return asset

    def add_tags(self, asset_id: str, *tags: str) -> Asset:
        asset = self.get(asset_id)
        asset.tags = asset.tags | {normalize_tag(t) for t in tags}
        return asset

    def remove_tags(self, asset_id: str, *tags: str) -> Asset:
        asset = self.get(asset_id)
        asset.tags = asset.tags - {normalize_tag(t) for t in tags}
        return asset

    def all_tags(self) -> tuple[str, ...]:
        return tuple(sorted({t for a in self._assets.values() for t in a.tags}))

    # -- variants / accessibility -----------------------------------------
    def plan_variants(
        self, asset_id: str, specs: tuple[VariantSpec, ...] = DEFAULT_VARIANTS
    ) -> tuple[VariantDescriptor, ...]:
        asset = self.get(asset_id)
        asset.variants = variant_plan(asset, specs)
        return asset.variants

    def set_alt_text(self, asset_id: str, alt_text: str, *, decorative: bool = False) -> Asset:
        asset = self.get(asset_id)
        if not isinstance(alt_text, str):
            raise InvalidAssetError("alt_text must be a string")
        asset.alt_text = alt_text
        asset.decorative = decorative
        return asset

    def audit_accessibility(
        self, *, max_length: int = DEFAULT_ALT_MAX_LENGTH
    ) -> dict[str, tuple[AltTextIssue, ...]]:
        """Map asset id -> alt-text issues, only for assets with findings."""
        return {
            a.id: issues
            for a in self._assets.values()
            if (issues := check_alt_text(a, max_length=max_length))
        }

    # -- usage tracking -----------------------------------------------------
    def attach(self, asset_id: str, owner_type: str, owner_id: str, *, role: str = "") -> Usage:
        self.get(asset_id)
        if not owner_type or not str(owner_id):
            raise InvalidAssetError("owner_type and owner_id are required")
        usage = Usage(asset_id, str(owner_type), str(owner_id), role)
        if usage not in self._usages:
            self._usages.append(usage)
        return usage

    def detach(
        self, asset_id: str, owner_type: str, owner_id: str, *, role: str | None = None
    ) -> int:
        """Remove matching attachments; returns how many were removed."""
        self.get(asset_id)
        kept = [
            u
            for u in self._usages
            if not (
                u.asset_id == asset_id
                and u.owner_type == str(owner_type)
                and u.owner_id == str(owner_id)
                and (role is None or u.role == role)
            )
        ]
        removed = len(self._usages) - len(kept)
        if removed == 0:
            raise UnknownUsageError(
                f"asset {asset_id!r} is not attached to {owner_type}:{owner_id}"
            )
        self._usages = kept
        return removed

    def usages_for(self, asset_id: str) -> tuple[Usage, ...]:
        self.get(asset_id)
        return tuple(u for u in self._usages if u.asset_id == asset_id)

    def assets_for_owner(self, owner_type: str, owner_id: str) -> tuple[Asset, ...]:
        ids = [
            u.asset_id
            for u in self._usages
            if u.owner_type == str(owner_type) and u.owner_id == str(owner_id)
        ]
        return tuple(self._assets[i] for i in dict.fromkeys(ids))

    def unused_assets(self) -> tuple[Asset, ...]:
        used = {u.asset_id for u in self._usages}
        return tuple(a for a in self._assets.values() if a.id not in used)

    def delete(self, asset_id: str, *, force: bool = False) -> Asset:
        """Delete an asset; refuses while in use unless ``force=True``."""
        asset = self.get(asset_id)
        usages = self.usages_for(asset_id)
        if usages and not force:
            owners = ", ".join(f"{u.owner_type}:{u.owner_id}" for u in usages)
            raise AssetInUseError(
                f"asset {asset_id!r} is in use by {owners}; detach first or force=True"
            )
        self._usages = [u for u in self._usages if u.asset_id != asset_id]
        if self.storage is not None and asset.storage_key is not None:
            self.storage.delete(asset.storage_key)
        del self._assets[asset_id]
        self._by_checksum.pop(asset.checksum, None)
        return asset

    # -- search -------------------------------------------------------------
    def search(
        self,
        query: str = "",
        *,
        folder: str | None = None,
        tag: str | None = None,
        mime_prefix: str | None = None,
        min_size: int | None = None,
        max_size: int | None = None,
        unused_only: bool = False,
    ) -> tuple[Asset, ...]:
        """Filter assets; ``query`` matches filename, alt text and tags."""
        q = query.strip().lower()
        folder = normalize_folder(folder) if folder is not None else None
        tag = normalize_tag(tag) if tag is not None else None
        unused_ids = {a.id for a in self.unused_assets()} if unused_only else None
        results = []
        for asset in self._assets.values():
            if (
                q
                and q not in asset.filename.lower()
                and q not in asset.alt_text.lower()
                and not any(q in t for t in asset.tags)
            ):
                continue
            if folder is not None and not (
                asset.folder == folder or asset.folder.startswith(folder + "/")
            ):
                continue
            if tag is not None and tag not in asset.tags:
                continue
            if mime_prefix is not None and not asset.mime_type.startswith(mime_prefix.lower()):
                continue
            if min_size is not None and asset.size < min_size:
                continue
            if max_size is not None and asset.size > max_size:
                continue
            if unused_ids is not None and asset.id not in unused_ids:
                continue
            results.append(asset)
        return tuple(results)
