# spanstack-backup: round-trip, corruption, encryption, rotation, CLI.
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from spanstack_backup import (
    BackupError,
    CorruptBackupError,
    DecryptionError,
    create_backup,
    decrypt_bytes,
    encrypt_bytes,
    list_backups,
    prune_backups,
    restore_backup,
    verify_backup,
)
from spanstack_backup.cli import main


@pytest.fixture
def tree(tmp_path):
    src = tmp_path / "uploads"
    (src / "sub").mkdir(parents=True)
    (src / "a.txt").write_text("alpha")
    (src / "sub" / "b.bin").write_bytes(b"\x00\x01\x02" * 100)
    note = tmp_path / "note.md"
    note.write_text("# hi")
    return src, note


def make_db(path, rows=3):
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t VALUES (?, ?)", [(i, f"v{i}") for i in range(rows)])
    conn.commit()
    conn.close()
    return path


def test_file_tree_roundtrip(tmp_path, tree):
    src, note = tree
    info = create_backup([src, note], tmp_path / "backups")
    assert info.path.is_file() and info.manifest_path.is_file()
    assert {e.arcname for e in info.entries} == {
        "uploads/a.txt",
        "uploads/sub/b.bin",
        "note.md",
    }
    verify_backup(info.path)
    restored = restore_backup(info.path, tmp_path / "out")
    assert (tmp_path / "out" / "uploads" / "a.txt").read_text() == "alpha"
    assert (tmp_path / "out" / "uploads" / "sub" / "b.bin").read_bytes() == b"\x00\x01\x02" * 100
    assert len(restored) == 3


def test_manifest_contents(tmp_path, tree):
    src, _ = tree
    info = create_backup([src], tmp_path / "backups", name="snap1")
    manifest = json.loads(info.manifest_path.read_text())
    assert manifest["name"] == "snap1" and manifest["encrypted"] is False
    assert len(manifest["sha256"]) == 64
    assert all(len(e["sha256"]) == 64 for e in manifest["entries"])


def test_sqlite_backup_api_roundtrip(tmp_path):
    db = make_db(tmp_path / "app.db")
    info = create_backup([db], tmp_path / "backups")
    assert info.entries[0].kind == "sqlite"
    restore_backup(info.path, tmp_path / "out")
    conn = sqlite3.connect(str(tmp_path / "out" / "app.db"))
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3
    conn.close()


def test_sqlite_explicit_source_any_suffix(tmp_path):
    db = make_db(tmp_path / "data.store")
    info = create_backup([], tmp_path / "backups", sqlite_sources=[db])
    assert info.entries[0].kind == "sqlite" and info.entries[0].arcname == "data.store"


def test_sqlite_snapshot_consistent_while_open(tmp_path):
    db = tmp_path / "live.db"
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('x')")
    conn.commit()
    info = create_backup([db], tmp_path / "backups")  # writer still open
    restore_backup(info.path, tmp_path / "out")
    check = sqlite3.connect(str(tmp_path / "out" / "live.db"))
    assert check.execute("SELECT v FROM t").fetchone()[0] == "x"
    check.close()
    conn.close()


def test_corrupt_archive_detected_and_restore_refused(tmp_path, tree):
    src, _ = tree
    info = create_backup([src], tmp_path / "backups")
    data = bytearray(info.path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    info.path.write_bytes(bytes(data))
    with pytest.raises(CorruptBackupError):
        verify_backup(info.path)
    with pytest.raises(CorruptBackupError):
        restore_backup(info.path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_tampered_manifest_entry_detected(tmp_path, tree):
    src, _ = tree
    info = create_backup([src], tmp_path / "backups")
    manifest = json.loads(info.manifest_path.read_text())
    manifest["entries"][0]["sha256"] = "0" * 64
    info.manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(CorruptBackupError, match="checksum mismatch"):
        verify_backup(info.path)


def test_missing_manifest_and_missing_backup(tmp_path, tree):
    src, _ = tree
    info = create_backup([src], tmp_path / "backups")
    info.manifest_path.unlink()
    with pytest.raises(CorruptBackupError):
        verify_backup(info.path)
    with pytest.raises(BackupError):
        verify_backup(tmp_path / "nope.tar.gz")


def test_encrypted_roundtrip(tmp_path, tree):
    src, note = tree
    info = create_backup([src, note], tmp_path / "backups", password="s3cret")
    assert info.encrypted and info.path.name.endswith(".tar.gz.enc")
    assert b"alpha" not in info.path.read_bytes()
    verify_backup(info.path, password="s3cret")
    restore_backup(info.path, tmp_path / "out", password="s3cret")
    assert (tmp_path / "out" / "uploads" / "a.txt").read_text() == "alpha"


def test_encryption_wrong_password_fails(tmp_path, tree):
    src, _ = tree
    info = create_backup([src], tmp_path / "backups", password="right")
    with pytest.raises(DecryptionError):
        verify_backup(info.path, password="wrong")
    with pytest.raises(DecryptionError):
        restore_backup(info.path, tmp_path / "out", password="wrong")
    with pytest.raises(BackupError, match="password required"):
        verify_backup(info.path)


def test_password_on_plain_backup_rejected(tmp_path, tree):
    src, _ = tree
    info = create_backup([src], tmp_path / "backups")
    with pytest.raises(BackupError, match="not encrypted"):
        verify_backup(info.path, password="x")


def test_crypto_bytes_roundtrip_and_tamper():
    blob = encrypt_bytes(b"hello backup" * 100, "pw")
    assert decrypt_bytes(blob, "pw") == b"hello backup" * 100
    with pytest.raises(DecryptionError):
        decrypt_bytes(blob, "nope")
    tampered = blob[:-40] + bytes([blob[-40] ^ 1]) + blob[-39:]
    with pytest.raises(DecryptionError):
        decrypt_bytes(tampered, "pw")
    with pytest.raises(DecryptionError):
        decrypt_bytes(b"plain text", "pw")
    # Fresh salt/nonce: same plaintext encrypts differently.
    assert encrypt_bytes(b"x", "pw") != encrypt_bytes(b"x", "pw")


def test_restore_refuses_overwrite(tmp_path, tree):
    src, _ = tree
    info = create_backup([src], tmp_path / "backups")
    restore_backup(info.path, tmp_path / "out")
    with pytest.raises(BackupError, match="overwrite"):
        restore_backup(info.path, tmp_path / "out")
    restored = restore_backup(info.path, tmp_path / "out", overwrite=True)
    assert len(restored) == 2


def test_list_backups_newest_first(tmp_path, tree):
    src, _ = tree
    base = datetime(2026, 12, 21, tzinfo=UTC)
    create_backup([src], tmp_path / "b", name="old", now=base)
    create_backup([src], tmp_path / "b", name="new", now=base + timedelta(days=1))
    assert [i.name for i in list_backups(tmp_path / "b")] == ["new", "old"]
    assert list_backups(tmp_path / "missing") == []


def seed_backups(tmp_path, tree, count=5):
    src, _ = tree
    base = datetime(2026, 12, 1, tzinfo=UTC)
    for i in range(count):
        create_backup([src], tmp_path / "b", name=f"b{i}", now=base + timedelta(days=i))
    return base


def test_prune_keep_n(tmp_path, tree):
    seed_backups(tmp_path, tree)
    pruned = prune_backups(tmp_path / "b", keep_n=2)
    assert sorted(pruned) == ["b0", "b1", "b2"]
    assert [i.name for i in list_backups(tmp_path / "b")] == ["b4", "b3"]


def test_prune_keep_days(tmp_path, tree):
    base = seed_backups(tmp_path, tree)
    pruned = prune_backups(tmp_path / "b", keep_days=2, now=base + timedelta(days=4, hours=1))
    assert sorted(pruned) == ["b0", "b1", "b2"]
    assert [i.name for i in list_backups(tmp_path / "b")] == ["b4", "b3"]


def test_prune_both_rules_and_validation(tmp_path, tree):
    base = seed_backups(tmp_path, tree)
    pruned = prune_backups(tmp_path / "b", keep_n=4, keep_days=1, now=base + timedelta(days=4))
    assert sorted(pruned) == ["b0", "b1", "b2"]  # days rule is stricter here
    with pytest.raises(ValueError):
        prune_backups(tmp_path / "b")
    with pytest.raises(ValueError):
        prune_backups(tmp_path / "b", keep_n=-1)


def test_missing_source_and_empty(tmp_path):
    with pytest.raises(BackupError, match="not found"):
        create_backup([tmp_path / "ghost"], tmp_path / "b")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(BackupError, match="nothing to back up"):
        create_backup([empty], tmp_path / "b")


def test_duplicate_basenames_disambiguated(tmp_path):
    for name in ("one", "two"):
        d = tmp_path / name
        d.mkdir()
        (d / "same.txt").write_text(name)
    info = create_backup(
        [tmp_path / "one" / "same.txt", tmp_path / "two" / "same.txt"], tmp_path / "b"
    )
    assert {e.arcname for e in info.entries} == {"same.txt", "same-2.txt"}
    restore_backup(info.path, tmp_path / "out")
    contents = {(tmp_path / "out" / e.arcname).read_text() for e in info.entries}
    assert contents == {"one", "two"}


def test_path_traversal_member_refused(tmp_path):
    import tarfile

    evil_dir = tmp_path / "evil"
    evil_dir.mkdir()
    payload = tmp_path / "payload.txt"
    payload.write_text("x")
    archive = evil_dir / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(payload, arcname="../escape.txt")
    import hashlib

    manifest = {
        "format": 1,
        "name": "evil",
        "path": str(archive),
        "created_at": datetime.now(UTC).isoformat(),
        "size": archive.stat().st_size,
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "encrypted": False,
        "entries": [
            {
                "arcname": "../escape.txt",
                "sha256": hashlib.sha256(b"x").hexdigest(),
                "size": 1,
                "kind": "file",
            }
        ],
    }
    (tmp_path / "evil" / "evil.tar.gz.manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(CorruptBackupError, match="traversal"):
        restore_backup(archive, tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists()


def test_cli_roundtrip(tmp_path, tree, capsys, monkeypatch):
    src, _ = tree
    dest = tmp_path / "backups"
    monkeypatch.setenv("SPANSTACK_BACKUP_PASSWORD", "pw123")
    assert main(["backup", str(src), "--dest", str(dest), "--name", "cli1"]) == 0
    archive = dest / "cli1.tar.gz.enc"
    assert archive.is_file()
    assert main(["list", str(dest)]) == 0
    assert "cli1" in capsys.readouterr().out
    assert main(["verify", str(archive)]) == 0
    assert main(["restore", str(archive), "--dest", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "uploads" / "a.txt").read_text() == "alpha"
    assert main(["prune", str(dest), "--keep-n", "0"]) == 0
    assert list_backups(dest) == []


def test_cli_wrong_password_exit_code(tmp_path, tree, monkeypatch):
    src, _ = tree
    dest = tmp_path / "backups"
    info = create_backup([src], dest, password="right")
    monkeypatch.setenv("SPANSTACK_BACKUP_PASSWORD", "wrong")
    assert main(["verify", str(info.path)]) == 1


def test_large_file_streaming_crypto(tmp_path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"0123456789abcdef" * 20000)  # 320 KB, multi-chunk
    info = create_backup([big], tmp_path / "b", password="pw")
    restore_backup(info.path, tmp_path / "out", password="pw")
    assert (tmp_path / "out" / "big.bin").read_bytes() == big.read_bytes()
