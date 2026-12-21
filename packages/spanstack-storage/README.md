# spanstack-storage

File/object storage for Spanstack: one `Storage` protocol, local-disk,
in-memory, and S3-compatible backends. Stdlib-only — SigV4 signing is
implemented here, no boto3. **Status: local TESTED, S3 TESTED-MOCK**
(recorded-shape XML/headers through an injectable transport; no live S3
call has been made).

- `put/get/delete/exists/head/list/url/temporary_url` on every backend.
  Keys are relative POSIX paths; absolute/`..`/backslash keys are rejected.
- `LocalDiskStorage(root, base_url=, signing_secret=)`: atomic writes,
  symlink-escape defence, HMAC signed temporary URLs with expiry +
  `verify_signed_url()` returning the granted key.
- `S3Storage(bucket, region=, access_key=, secret_key=, endpoint_url=)`:
  SigV4 header signing, presigned URLs (GET/PUT/HEAD/DELETE, ≤7 days),
  ListObjectsV2 XML parsing with pagination, virtual-hosted or path
  style (path style default for custom endpoints: MinIO/R2/Spaces).
  HTTP is injectable: `transport(HttpRequest) -> HttpResponse`.
- Upload validation: `validate_upload(filename, data, ...)` cross-checks
  extension allowlist, declared content type, size caps, and magic bytes
  (PNG/JPEG/GIF/WebP/SVG/PDF/ZIP); `validate_image_upload` /
  `validate_pdf_upload` presets; `sanitize_filename`.

```python
from spanstack_storage import LocalDiskStorage, S3Storage, validate_image_upload

disk = LocalDiskStorage("storage/app", base_url="/files", signing_secret=secret)
info = validate_image_upload(upload.filename, upload.data)
disk.put(f"avatars/{user_id}.{info.extension}", upload.data)
url = disk.temporary_url(f"avatars/{user_id}.png", expires_in=900)

s3 = S3Storage("my-bucket", region="eu-west-1", access_key=..., secret_key=...)
s3.put("reports/q1.pdf", pdf_bytes)
link = s3.temporary_url("reports/q1.pdf", expires_in=3600)
```

## Limits

- No multipart/resumable uploads, no bucket management, no ACL/policy
  APIs, no server-side-encryption options, no streaming get (objects are
  bytes in memory).
- Upload validation is not malware scanning; user SVGs are scriptable —
  serve them as attachments or sanitize.
- Rotating the local signing secret invalidates outstanding signed URLs.
