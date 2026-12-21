# Chunked uploads (`spanstack-uploads`)

Status: **TESTED** (0.17.0-alpha). Package README is the source; mirrored here.

Resumable chunked uploads for Spanstack. Stdlib-only, disk-backed sessions,
per-chunk and total SHA-256 verification.

```python
import hashlib
from spanstack_uploads import UploadManager

uploads = UploadManager("/var/app/uploads")  # sessions + completed/ under here

data = open("video.mp4", "rb").read()  # (stream chunks in real code)
session = uploads.init(
    "video.mp4",
    len(data),
    chunk_size=1024 * 1024,
    sha256=hashlib.sha256(data).hexdigest(),
)
for i in range(session.total_chunks):
    chunk = data[i * session.chunk_size : (i + 1) * session.chunk_size]
    uploads.put_chunk(session.upload_id, i, chunk, sha256=hashlib.sha256(chunk).hexdigest())

# Client reconnects later / server restarted: ask what is missing.
status = uploads.status(session.upload_id)
print(status.received, status.missing, status.progress_percent)

done = uploads.complete(session.upload_id)  # verified, moved to completed/
print(done.path, done.size, done.sha256)
```

- **Resume**: sessions live on disk (`<root>/sessions/<id>/`), so they
  survive restarts. `status()` reports received/missing chunk indexes;
  send only the missing ones. `put_chunk` is idempotent for identical
  bytes (safe retries), rejects a chunk whose declared SHA-256 does not
  match, and rejects *different* bytes for an already-stored index
  (`ChunkConflictError`).
- **Validation**: max total size / max chunk size / chunk-count caps,
  exact chunk lengths (last chunk holds the remainder), 0-byte files
  supported. Filenames are reduced to a traversal-safe basename
  (`../../etc/passwd` → `passwd`; hidden/reserved/overlong names rejected)
  via `safe_filename`.
- **Complete**: streams assembly (never loads the file into memory),
  verifies size and the declared total SHA-256, then moves to the
  destination directory (uniquified if the name is taken) or to an object
  store. `complete()` consumes the session — a second call raises
  `UploadNotFoundError`. On checksum failure the session is kept.
- **Storage integration**: pass any object with
  `put(key, data, *, content_type=None)` as `storage=` — e.g.
  `spanstack_storage.LocalDiskStorage`/`MemoryStorage`/`S3Storage`
  satisfy the `ObjectStore` protocol structurally. No hard dependency.
  Files land under `<storage_prefix>/<filename>` (default `uploads/...`)
  unless `complete(..., key=...)` overrides.
- **Expiry**: sessions expire after `session_ttl` (default 24 h); access
  after expiry raises `UploadExpiredError`. Nothing runs in the
  background — schedule `cleanup_expired()` (returns how many reaped).
  `abort(upload_id)` discards a session immediately.
- **JS client**: `js/upload-client.js` is a dependency-free ESM fetch
  client (`ResumableUploader` / `uploadFile`) with per-chunk SHA-256
  (via `crypto.subtle` when available), retry with backoff, progress
  callbacks, `AbortSignal` support, and resume by passing a saved
  `uploadId`. The expected HTTP routes are documented at the top of the
  file; wire them to `UploadManager` in your HTTP layer.
- **Limits**: one manager serializes its own mutations with a lock; two
  processes writing the same session concurrently are not coordinated.
