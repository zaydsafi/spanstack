"""Backup snapshots: SQLite (backup API) + file trees -> tar.gz + manifest.

Layout in the backup directory::

    backup-20261221T190000Z-a1b2c3.tar.gz[.enc]
    backup-20261221T190000Z-a1b2c3.tar.gz[.enc].manifest.json

The manifest records the archive SHA-256 (of the stored, possibly encrypted
bytes) plus per-entry SHA-256/size of the plaintext files. Verification
checks the archive hash, decrypts if needed (MAC-checked), then checks every
entry against the manifest — extra or missing entries fail. Restore verifies
first and refuses corrupt backups, path-traversal members, links, and
overwriting existing files unless ``overwrite=True``.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import shutil
import sqlite3
import tarfile
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .crypto import decrypt_file, encrypt_file, is_encrypted_file

_SQLITE_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
_MANIFEST_SUFFIX = ".manifest.json"
_FORMAT = 1


class BackupError(Exception):
    pass


class CorruptBackupError(BackupError):
    pass


@dataclass
class BackupEntry:
    arcname: str
    sha256: str
    size: int
    kind: str  # "file" | "sqlite"

    def to_dict(self) -> dict[str, Any]:
        return {
            "arcname": self.arcname,
            "sha256": self.sha256,
            "size": self.size,
            "kind": self.kind,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BackupEntry:
        return cls(str(raw["arcname"]), str(raw["sha256"]), int(raw["size"]), str(raw["kind"]))


@dataclass
class BackupInfo:
    name: str
    path: Path
    manifest_path: Path
    created_at: datetime
    size: int
    sha256: str
    encrypted: bool
    entries: list[BackupEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": str(self.path),
            "created_at": self.created_at.isoformat(),
            "size": self.size,
            "sha256": self.sha256,
            "encrypted": self.encrypted,
            "entries": [e.to_dict() for e in self.entries],
        }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_path(archive: Path) -> Path:
    return Path(str(archive) + _MANIFEST_SUFFIX)


def _unique_arcname(arcname: str, used: set[str]) -> str:
    if arcname not in used:
        used.add(arcname)
        return arcname
    stem, dot, suffix = arcname.rpartition(".")
    counter = 2
    while True:
        candidate = f"{stem}-{counter}.{suffix}" if dot else f"{arcname}-{counter}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        counter += 1


def _collect(
    sources: list[Path], sqlite_sources: list[Path], staging: Path
) -> list[tuple[Path, str, str]]:
    """Return (file_on_disk, arcname, kind); SQLite DBs snapshotted to staging."""
    items: list[tuple[Path, str, str]] = []
    used: set[str] = set()

    def add_sqlite(db: Path) -> None:
        snapshot = staging / f"sqlite-{len(items)}-{db.name}"
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(str(snapshot))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        items.append((snapshot, _unique_arcname(db.name, used), "sqlite"))

    for db in sqlite_sources:
        if not db.is_file():
            raise BackupError(f"sqlite source not found: {db}")
        add_sqlite(db)
    for source in sources:
        if not source.exists():
            raise BackupError(f"source not found: {source}")
        if source.is_file():
            if source.suffix.lower() in _SQLITE_SUFFIXES:
                add_sqlite(source)
            else:
                items.append((source, _unique_arcname(source.name, used), "file"))
        elif source.is_dir():
            for path in sorted(p for p in source.rglob("*") if p.is_file()):
                arcname = f"{source.name}/{path.relative_to(source).as_posix()}"
                items.append((path, _unique_arcname(arcname, used), "file"))
        else:
            raise BackupError(f"unsupported source: {source}")
    if not items:
        raise BackupError("nothing to back up (no files found in sources)")
    return items


def create_backup(
    sources: list[str | Path],
    dest_dir: str | Path,
    *,
    sqlite_sources: list[str | Path] | None = None,
    password: str | None = None,
    name: str | None = None,
    now: datetime | None = None,
) -> BackupInfo:
    """Snapshot ``sources`` (files/dirs; .db/.sqlite auto-detected as SQLite).

    ``sqlite_sources`` forces the sqlite3 backup API for paths regardless of
    suffix. With ``password`` the archive is encrypted at rest (see crypto.py).
    """
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    created = now or datetime.now(UTC)
    stamp = created.strftime("%Y%m%dT%H%M%SZ")
    base = name or f"backup-{stamp}-{secrets.token_hex(3)}"
    archive_name = base + ".tar.gz" + (".enc" if password else "")
    archive = dest / archive_name
    if archive.exists():
        raise BackupError(f"backup already exists: {archive}")
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        items = _collect(
            [Path(s) for s in sources], [Path(s) for s in sqlite_sources or []], staging
        )
        plain = staging / "archive.tar.gz"
        entries: list[BackupEntry] = []
        with tarfile.open(plain, "w:gz") as tar:
            for path, arcname, kind in items:
                tar.add(path, arcname=arcname)
                entries.append(BackupEntry(arcname, _sha256_file(path), path.stat().st_size, kind))
        if password:
            encrypt_file(plain, archive, password)
        else:
            shutil.copyfile(plain, archive)
    info = BackupInfo(
        name=base,
        path=archive,
        manifest_path=_manifest_path(archive),
        created_at=created,
        size=archive.stat().st_size,
        sha256=_sha256_file(archive),
        encrypted=bool(password),
        entries=entries,
    )
    manifest = {"format": _FORMAT, **info.to_dict()}
    info.manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return info


def _read_manifest(archive: Path) -> BackupInfo:
    manifest_path = _manifest_path(archive)
    if not archive.is_file():
        raise BackupError(f"backup not found: {archive}")
    if not manifest_path.is_file():
        raise CorruptBackupError(f"manifest missing: {manifest_path}")
    try:
        raw = json.loads(manifest_path.read_text())
        return BackupInfo(
            name=str(raw["name"]),
            path=archive,
            manifest_path=manifest_path,
            created_at=datetime.fromisoformat(str(raw["created_at"])),
            size=int(raw["size"]),
            sha256=str(raw["sha256"]),
            encrypted=bool(raw["encrypted"]),
            entries=[BackupEntry.from_dict(e) for e in raw["entries"]],
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise CorruptBackupError(f"unreadable manifest {manifest_path}: {exc}") from exc


def list_backups(dest_dir: str | Path) -> list[BackupInfo]:
    """All backups with manifests in ``dest_dir``, newest first."""
    dest = Path(dest_dir)
    if not dest.is_dir():
        return []
    infos = []
    for manifest in dest.glob("*" + _MANIFEST_SUFFIX):
        archive = Path(str(manifest)[: -len(_MANIFEST_SUFFIX)])
        if archive.is_file():
            infos.append(_read_manifest(archive))
    return sorted(infos, key=lambda i: i.created_at, reverse=True)


def _plain_archive(archive: Path, password: str | None, staging: Path) -> Path:
    if is_encrypted_file(archive):
        if not password:
            raise BackupError("backup is encrypted; password required")
        plain = staging / "archive.tar.gz"
        decrypt_file(archive, plain, password)  # DecryptionError on wrong password
        return plain
    if password:
        raise BackupError("password given but backup is not encrypted")
    return archive


def verify_backup(path: str | Path, *, password: str | None = None) -> BackupInfo:
    """Verify archive hash + every entry checksum. Raises on any mismatch."""
    archive = Path(path)
    info = _read_manifest(archive)
    if _sha256_file(archive) != info.sha256:
        raise CorruptBackupError(f"archive checksum mismatch: {archive}")
    with tempfile.TemporaryDirectory() as tmp:
        plain = _plain_archive(archive, password, Path(tmp))
        try:
            with tarfile.open(plain, "r:gz") as tar:
                members = {m.name: m for m in tar.getmembers() if m.isfile()}
                expected = {e.arcname: e for e in info.entries}
                if set(members) != set(expected):
                    raise CorruptBackupError(
                        f"entry set mismatch: archive={sorted(members)} manifest={sorted(expected)}"
                    )
                for arcname, entry in expected.items():
                    member = members[arcname]
                    if member.size != entry.size:
                        raise CorruptBackupError(f"size mismatch: {arcname}")
                    extracted = tar.extractfile(member)
                    if extracted is None:
                        raise CorruptBackupError(f"unreadable entry: {arcname}")
                    digest = hashlib.sha256()
                    while chunk := extracted.read(1024 * 1024):
                        digest.update(chunk)
                    if digest.hexdigest() != entry.sha256:
                        raise CorruptBackupError(f"checksum mismatch: {arcname}")
        except tarfile.TarError as exc:
            raise CorruptBackupError(f"unreadable archive {archive}: {exc}") from exc
    return info


def restore_backup(
    path: str | Path,
    dest_dir: str | Path,
    *,
    password: str | None = None,
    overwrite: bool = False,
) -> list[Path]:
    """Verify, then extract into ``dest_dir``. Refuses corrupt/unsafe backups."""
    archive = Path(path)
    verify_backup(archive, password=password)
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    restored: list[Path] = []
    with tempfile.TemporaryDirectory() as tmp:
        plain = _plain_archive(archive, password, Path(tmp))
        with tarfile.open(plain, "r:gz") as tar:
            for member in tar.getmembers():
                if member.issym() or member.islnk():
                    raise CorruptBackupError(f"link member refused: {member.name}")
                target = (dest / member.name).resolve()
                if not target.is_relative_to(dest.resolve()):
                    raise CorruptBackupError(f"path traversal refused: {member.name}")
                if not member.isfile():
                    continue
                if target.exists() and not overwrite:
                    raise BackupError(f"refusing to overwrite: {target}")
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = tar.extractfile(member)
                if extracted is None:
                    raise CorruptBackupError(f"unreadable entry: {member.name}")
                with open(target, "wb") as out:
                    shutil.copyfileobj(extracted, out)
                restored.append(target)
    return restored


def prune_backups(
    dest_dir: str | Path,
    *,
    keep_n: int | None = None,
    keep_days: float | None = None,
    now: datetime | None = None,
) -> list[str]:
    """Retention rotation; returns pruned backup names.

    A backup is kept only if it is among the newest ``keep_n`` (when given)
    AND younger than ``keep_days`` (when given). At least one rule required.
    """
    if keep_n is None and keep_days is None:
        raise ValueError("give keep_n and/or keep_days")
    if keep_n is not None and keep_n < 0:
        raise ValueError("keep_n must be >= 0")
    moment = now or datetime.now(UTC)
    cutoff = moment - timedelta(days=keep_days) if keep_days is not None else None
    pruned: list[str] = []
    for index, info in enumerate(list_backups(dest_dir)):
        keep = True
        if keep_n is not None and index >= keep_n:
            keep = False
        if cutoff is not None and info.created_at < cutoff:
            keep = False
        if not keep:
            info.path.unlink(missing_ok=True)
            info.manifest_path.unlink(missing_ok=True)
            pruned.append(info.name)
    return pruned
