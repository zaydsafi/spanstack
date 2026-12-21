# spanstack-uploads: resumable chunked protocol, checksums, expiry, storage.
import hashlib
import os
from pathlib import Path

import pytest

from spanstack_uploads import (
    ChecksumMismatchError,
    ChunkConflictError,
    IncompleteUploadError,
    InvalidUploadError,
    UploadExpiredError,
    UploadManager,
    UploadNotFoundError,
    safe_filename,
)

DATA = bytes(range(256)) * 40  # 10240 bytes
CHUNK = 3000  # -> 4 chunks (3000, 3000, 3000, 1240)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def chunks_of(data: bytes, size: int = CHUNK) -> list[bytes]:
    return [data[i : i + size] for i in range(0, len(data), size)]


@pytest.fixture()
def manager(tmp_path):
    return UploadManager(tmp_path / "uploads")


def start(manager, data=DATA, **kwargs):
    kwargs.setdefault("chunk_size", CHUNK)
    kwargs.setdefault("sha256", sha(data))
    return manager.init("file.bin", len(data), **kwargs)


def test_init_reports_chunks_and_safe_name(manager):
    session = manager.init("../../etc/file.bin", len(DATA), chunk_size=CHUNK)
    assert session.filename == "file.bin"
    assert session.total_chunks == 4 and session.size == len(DATA)
    assert len(session.upload_id) == 32
    assert session.to_dict()["total_chunks"] == 4


def test_full_upload_out_of_order(manager, tmp_path):
    session = start(manager)
    parts = chunks_of(DATA)
    for index in (2, 0, 3, 1):
        receipt = manager.put_chunk(
            session.upload_id, index, parts[index], sha256=sha(parts[index])
        )
        assert not receipt.duplicate
    status = manager.status(session.upload_id)
    assert status.is_complete and status.progress_percent == 100.0
    done = manager.complete(session.upload_id)
    assert done.size == len(DATA) and done.sha256 == sha(DATA)
    assert Path(done.path).read_bytes() == DATA
    assert done.path.startswith(str(tmp_path))


def test_resume_after_interrupt_new_manager(tmp_path):
    first = UploadManager(tmp_path / "uploads")
    session = start(first)
    parts = chunks_of(DATA)
    first.put_chunk(session.upload_id, 0, parts[0], sha256=sha(parts[0]))
    first.put_chunk(session.upload_id, 2, parts[2])
    # "Process restarts": a fresh manager over the same root resumes.
    second = UploadManager(tmp_path / "uploads")
    status = second.status(session.upload_id)
    assert status.received == (0, 2) and status.missing == (1, 3)
    assert status.received_bytes == 6000
    assert status.progress_percent == pytest.approx(100 * 6000 / len(DATA))
    for index in status.missing:
        second.put_chunk(session.upload_id, index, parts[index], sha256=sha(parts[index]))
    done = second.complete(session.upload_id)
    assert Path(done.path).read_bytes() == DATA


def test_corrupt_chunk_rejected_and_not_stored(manager):
    session = start(manager)
    parts = chunks_of(DATA)
    corrupt = bytes([parts[0][0] ^ 0xFF]) + parts[0][1:]
    with pytest.raises(ChecksumMismatchError):
        manager.put_chunk(session.upload_id, 0, corrupt, sha256=sha(parts[0]))
    assert manager.status(session.upload_id).received == ()
    # The good chunk is still accepted afterwards.
    manager.put_chunk(session.upload_id, 0, parts[0], sha256=sha(parts[0]))
    assert manager.status(session.upload_id).received == (0,)


def test_duplicate_chunk_idempotent(manager):
    session = start(manager)
    part = chunks_of(DATA)[1]
    first = manager.put_chunk(session.upload_id, 1, part, sha256=sha(part))
    again = manager.put_chunk(session.upload_id, 1, part, sha256=sha(part))
    assert not first.duplicate and again.duplicate
    assert again.received_count == 1
    assert manager.status(session.upload_id).received == (1,)


def test_conflicting_chunk_rejected(manager):
    session = start(manager)
    manager.put_chunk(session.upload_id, 0, chunks_of(DATA)[0])
    other = b"x" * CHUNK
    with pytest.raises(ChunkConflictError):
        manager.put_chunk(session.upload_id, 0, other, sha256=sha(other))


def test_wrong_chunk_length_and_index(manager):
    session = start(manager)
    with pytest.raises(InvalidUploadError):
        manager.put_chunk(session.upload_id, 0, b"short")
    with pytest.raises(InvalidUploadError):
        manager.put_chunk(session.upload_id, 3, b"x" * CHUNK)  # last is 1240
    with pytest.raises(InvalidUploadError):
        manager.put_chunk(session.upload_id, 4, b"x")
    with pytest.raises(InvalidUploadError):
        manager.put_chunk(session.upload_id, -1, b"x" * CHUNK)
    with pytest.raises(InvalidUploadError):
        manager.put_chunk(session.upload_id, 0, "not-bytes")  # type: ignore[arg-type]


def test_complete_before_all_chunks(manager):
    session = start(manager)
    manager.put_chunk(session.upload_id, 0, chunks_of(DATA)[0])
    with pytest.raises(IncompleteUploadError) as excinfo:
        manager.complete(session.upload_id)
    assert excinfo.value.missing == (1, 2, 3)


def test_total_checksum_mismatch_keeps_session(manager):
    session = manager.init("file.bin", len(DATA), chunk_size=CHUNK, sha256=sha(b"different"))
    for index, part in enumerate(chunks_of(DATA)):
        manager.put_chunk(session.upload_id, index, part)
    with pytest.raises(ChecksumMismatchError):
        manager.complete(session.upload_id)
    assert manager.status(session.upload_id).is_complete  # still inspectable
    assert manager.abort(session.upload_id)


def test_complete_consumes_session(manager):
    session = start(manager, data=b"abc", chunk_size=2)
    manager.put_chunk(session.upload_id, 0, b"ab")
    manager.put_chunk(session.upload_id, 1, b"c")
    manager.complete(session.upload_id)
    with pytest.raises(UploadNotFoundError):
        manager.status(session.upload_id)
    with pytest.raises(UploadNotFoundError):
        manager.complete(session.upload_id)


def test_zero_byte_file(manager):
    session = manager.init("empty.txt", 0, sha256=sha(b""))
    assert session.total_chunks == 0
    assert manager.status(session.upload_id).progress_percent == 100.0
    done = manager.complete(session.upload_id)
    assert done.size == 0 and Path(done.path).read_bytes() == b""


def test_abort(manager):
    session = start(manager)
    manager.put_chunk(session.upload_id, 0, chunks_of(DATA)[0])
    assert manager.abort(session.upload_id)
    assert not manager.abort(session.upload_id)
    with pytest.raises(UploadNotFoundError):
        manager.status(session.upload_id)


def test_unknown_and_traversal_upload_ids(manager):
    for bad in ("0" * 32, "../etc/passwd", "", "xyz"):
        with pytest.raises(UploadNotFoundError):
            manager.status(bad)
        assert not manager.abort(bad)


def test_expiry_and_cleanup(tmp_path):
    now = [1_000_000.0]
    manager = UploadManager(tmp_path / "u", session_ttl=60, clock=lambda: now[0])
    stale = start(manager)
    manager.put_chunk(stale.upload_id, 0, chunks_of(DATA)[0])
    now[0] += 61
    with pytest.raises(UploadExpiredError):
        manager.status(stale.upload_id)
    with pytest.raises(UploadExpiredError):
        manager.put_chunk(stale.upload_id, 1, chunks_of(DATA)[1])
    fresh = start(manager)
    assert manager.cleanup_expired() == 1
    assert manager.status(fresh.upload_id).received == ()
    assert manager.cleanup_expired() == 0


def test_size_and_chunk_validation(tmp_path):
    manager = UploadManager(tmp_path / "u", max_size=100, max_chunk_size=10)
    with pytest.raises(InvalidUploadError):
        manager.init("a.bin", 101)
    with pytest.raises(InvalidUploadError):
        manager.init("a.bin", -1)
    with pytest.raises(InvalidUploadError):
        manager.init("a.bin", 50, chunk_size=11)
    with pytest.raises(InvalidUploadError):
        manager.init("a.bin", 50, chunk_size=0)
    with pytest.raises(InvalidUploadError):
        manager.init("a.bin", 50, sha256="not-hex")
    with pytest.raises(InvalidUploadError):
        manager.init("a.bin", 50, metadata={"x": object()})


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("photo.jpg", "photo.jpg"),
        ("../../etc/passwd", "passwd"),
        ("a/b/c.txt", "c.txt"),
        ("a\\b\\c.txt", "c.txt"),
        ("..\\..\\evil.exe", "evil.exe"),
        ("گزارش.pdf", "گزارش.pdf"),
        ("my file (1).png", "my file (1).png"),
    ],
)
def test_safe_filename_ok(raw, expected):
    assert safe_filename(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", ".", "..", "../", ".hidden", "a\x00b", "trailing.", "CON.txt", "x" * 256, "bad\nname"],
)
def test_safe_filename_rejected(raw):
    with pytest.raises(InvalidUploadError):
        safe_filename(raw)


def test_destination_uniquified_and_explicit(manager, tmp_path):
    for _ in range(2):
        session = start(manager, data=b"hi", chunk_size=2)
        manager.put_chunk(session.upload_id, 0, b"hi")
        done = manager.complete(session.upload_id)
    assert done.path.endswith("file-1.bin")
    session = start(manager, data=b"yo", chunk_size=2)
    manager.put_chunk(session.upload_id, 0, b"yo")
    target = tmp_path / "chosen" / "name.dat"
    done = manager.complete(session.upload_id, destination=target)
    assert done.path == str(target) and target.read_bytes() == b"yo"


class FakeStore:
    """Minimal spanstack-storage-shaped put() double."""

    def __init__(self):
        self.objects = {}

    def put(self, key, data, *, content_type=None):
        content = data.read() if hasattr(data, "read") else data
        self.objects[key] = (content, content_type)
        return {"key": key, "size": len(content)}


def test_complete_to_object_store(tmp_path):
    store = FakeStore()
    manager = UploadManager(tmp_path / "u", storage=store, storage_prefix="media")
    session = manager.init(
        "clip.mp4", len(DATA), chunk_size=CHUNK, sha256=sha(DATA), content_type="video/mp4"
    )
    for index, part in enumerate(chunks_of(DATA)):
        manager.put_chunk(session.upload_id, index, part)
    done = manager.complete(session.upload_id)
    assert done.key == "media/clip.mp4" and done.path is None
    assert store.objects["media/clip.mp4"] == (DATA, "video/mp4")
    assert done.stored == {"key": "media/clip.mp4", "size": len(DATA)}


def test_complete_to_object_store_custom_key(tmp_path):
    store = FakeStore()
    manager = UploadManager(tmp_path / "u", storage=store)
    session = start(manager, data=b"zz", chunk_size=2)
    manager.put_chunk(session.upload_id, 0, b"zz")
    done = manager.complete(session.upload_id, key="avatars/42.bin")
    assert done.key == "avatars/42.bin" and "avatars/42.bin" in store.objects


def test_metadata_and_list_sessions(manager):
    one = manager.init("a.bin", 10, chunk_size=5, metadata={"user": 7})
    manager.init("b.bin", 10, chunk_size=5)
    manager.put_chunk(one.upload_id, 0, b"12345")
    sessions = manager.list_sessions()
    assert [s.filename for s in sessions] == ["a.bin", "b.bin"]
    assert sessions[0].received == (0,)
    assert one.metadata == {"user": 7}
    assert one.to_dict()["metadata"] == {"user": 7}


def test_missing_chunk_file_counts_as_missing(manager, tmp_path):
    session = start(manager)
    manager.put_chunk(session.upload_id, 0, chunks_of(DATA)[0])
    chunk_file = next((tmp_path / "uploads" / "sessions").rglob("*.part"))
    os.unlink(chunk_file)
    assert manager.status(session.upload_id).missing == (0, 1, 2, 3)


def test_js_client_present_and_esm():
    js = Path(__file__).resolve().parent.parent / "js" / "upload-client.js"
    text = js.read_text(encoding="utf-8")
    assert "export class ResumableUploader" in text
    assert "export async function uploadFile" in text
    assert "missing" in text  # resume path
