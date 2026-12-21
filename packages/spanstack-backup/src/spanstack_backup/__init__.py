"""Spanstack Backup: snapshots, checksummed manifests, retention, encryption."""

from .core import (
    BackupEntry,
    BackupError,
    BackupInfo,
    CorruptBackupError,
    create_backup,
    list_backups,
    prune_backups,
    restore_backup,
    verify_backup,
)
from .crypto import DecryptionError, decrypt_bytes, encrypt_bytes, is_encrypted_file

__version__ = "0.17.0-alpha"

__all__ = [
    "BackupEntry",
    "BackupError",
    "BackupInfo",
    "CorruptBackupError",
    "DecryptionError",
    "__version__",
    "create_backup",
    "decrypt_bytes",
    "encrypt_bytes",
    "is_encrypted_file",
    "list_backups",
    "prune_backups",
    "restore_backup",
    "verify_backup",
]
