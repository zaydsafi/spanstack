# Backup (`spanstack-backup`)

Status: **TESTED** (0.17.0-alpha). Package README is the source; mirrored here.

SQLite + file-tree backup snapshots for Spanstack. Stdlib-only, no network.

```python
from spanstack_backup import create_backup, verify_backup, restore_backup, prune_backups

info = create_backup(["app.db", "uploads/"], "backups/", password="…")
verify_backup(info.path, password="…")  # archive + entry SHA-256s
restore_backup(info.path, "restore/", password="…")
prune_backups("backups/", keep_n=7, keep_days=30)  # retention rotation
```

```bash
SPANSTACK_BACKUP_PASSWORD=… python -m spanstack_backup backup app.db uploads/ --dest backups/
python -m spanstack_backup list backups/
python -m spanstack_backup verify backups/backup-….tar.gz.enc
python -m spanstack_backup restore backups/backup-….tar.gz.enc --dest restore/
python -m spanstack_backup prune backups/ --keep-n 7 --keep-days 30
```

- `.db`/`.sqlite`/`.sqlite3` sources (or `--sqlite` / `sqlite_sources=`) are
  snapshotted with the sqlite3 backup API — consistent even while the DB is
  being written; other files/dirs are archived as-is into `tar.gz`.
- Each backup gets a sidecar `<archive>.manifest.json`: archive SHA-256 plus
  per-entry SHA-256/size/kind. Verify checks all of them (extra/missing
  entries fail); restore verifies first and refuses corrupt backups, link
  members, path traversal, and overwriting existing files (opt-in overwrite).
- Retention: a backup survives only if within the newest `keep_n` **and**
  younger than `keep_days` (either rule may be omitted).
- **Encryption at rest** (`password=`): scrypt KDF + HMAC-SHA256-CTR keystream
  + encrypt-then-MAC, fresh salt/nonce per backup, MAC verified before any
  plaintext is released. This is a documented stdlib composition, **not** a
  standardized AEAD and not externally audited — see `crypto.py`. Prefer a
  vetted crypto library where available. Wrong password ≡ corruption (MAC
  failure) by design. Password via env var beats `--password` (argv leaks).
