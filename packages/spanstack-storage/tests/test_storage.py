# Storage tests: local disk for real (tmp_path), S3 via recorded-shape
# mock transport. No network, fake credentials only.
import hashlib
import hmac
import io
import urllib.parse
from datetime import UTC, datetime

import pytest
from spanstack_storage import (
    ExpiredSignatureError,
    HttpResponse,
    InvalidKeyError,
    LocalDiskStorage,
    MemoryStorage,
    ObjectNotFoundError,
    S3Storage,
    SignatureError,
    StorageError,
    UploadValidationError,
    detect_content_type,
    normalize_key,
    sanitize_filename,
    validate_image_upload,
    validate_pdf_upload,
    validate_upload,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PDF_BYTES = b"%PDF-1.7\n" + b"fake body"


# ---------------------------------------------------------------------------
# Keys / local disk
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key", ["", "  ", "/etc/passwd", "../secret", "a/../../b", "a\\b.txt", "C:/windows", "a\x00b"]
)
def test_normalize_key_rejects_escapes(key):
    with pytest.raises(InvalidKeyError):
        normalize_key(key)


def test_normalize_key_cleans_dots_and_slashes():
    assert normalize_key("avatars//./42.png") == "avatars/42.png"


def test_local_round_trip_list_head_delete(tmp_path):
    disk = LocalDiskStorage(tmp_path / "files", base_url="/files")
    stored = disk.put("avatars/42.png", PNG_BYTES)
    assert stored.size == len(PNG_BYTES)
    assert stored.content_type == "image/png"
    assert stored.etag == hashlib.sha256(PNG_BYTES).hexdigest()
    disk.put("avatars/43.png", io.BytesIO(PNG_BYTES))
    disk.put("docs/readme.txt", "hello")

    assert disk.get("avatars/42.png") == PNG_BYTES
    assert disk.exists("docs/readme.txt")
    assert not disk.exists("docs/missing.txt")
    assert disk.head("docs/readme.txt").size == 5
    assert disk.head("docs/missing.txt") is None
    assert [f.key for f in disk.list("avatars/")] == ["avatars/42.png", "avatars/43.png"]
    assert [f.key for f in disk.list()] == [
        "avatars/42.png",
        "avatars/43.png",
        "docs/readme.txt",
    ]
    assert disk.url("avatars/42.png") == "/files/avatars/42.png"
    assert disk.delete("avatars/42.png") is True
    assert disk.delete("avatars/42.png") is False
    with pytest.raises(ObjectNotFoundError):
        disk.get("avatars/42.png")


def test_local_traversal_and_symlink_escape_blocked(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    root = tmp_path / "files"
    root.mkdir()
    (root / "link.txt").symlink_to(outside)
    disk = LocalDiskStorage(root)
    with pytest.raises(InvalidKeyError):
        disk.get("../outside.txt")
    with pytest.raises(InvalidKeyError):
        disk.put("../evil.txt", b"x")
    with pytest.raises(InvalidKeyError):
        disk.get("link.txt")  # symlink resolving outside the root
    assert disk.list() == []  # escaping symlink never listed
    assert outside.read_text() == "secret"


def test_local_signed_temporary_url_round_trip_and_tamper(tmp_path):
    now = [1_700_000_000.0]
    disk = LocalDiskStorage(
        tmp_path,
        base_url="/files",
        signing_secret="fake-signing-secret",
        clock=lambda: now[0],
    )
    disk.put("private/report.pdf", PDF_BYTES)
    url = disk.temporary_url("private/report.pdf", expires_in=600)
    assert url.startswith("/files/private/report.pdf?expires=1700000600&signature=")
    assert disk.verify_signed_url(url) == "private/report.pdf"
    assert disk.url("private/report.pdf", expires_in=600) == url

    tampered = url.replace("report.pdf", "other.pdf")
    with pytest.raises(SignatureError):
        disk.verify_signed_url(tampered)
    with pytest.raises(SignatureError):
        disk.verify_signed_url(url, method="PUT")  # method is signed too
    now[0] += 601
    with pytest.raises(ExpiredSignatureError):
        disk.verify_signed_url(url)


def test_local_signed_url_requires_secret(tmp_path):
    disk = LocalDiskStorage(tmp_path)
    with pytest.raises(StorageError):
        disk.temporary_url("a.txt")


def test_memory_storage_round_trip():
    store = MemoryStorage()
    store.put("a/b.txt", "hello")
    assert store.get("a/b.txt") == b"hello"
    assert store.exists("a/b.txt")
    assert [f.key for f in store.list("a/")] == ["a/b.txt"]
    assert store.url("a/b.txt") == "memory://files/a/b.txt"
    assert store.delete("a/b.txt") is True
    with pytest.raises(ObjectNotFoundError):
        store.get("a/b.txt")


# ---------------------------------------------------------------------------
# S3 (mock transport)
# ---------------------------------------------------------------------------

LIST_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
  <Name>my-bucket</Name><Prefix>avatars/</Prefix>
  <KeyCount>2</KeyCount><MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated>
  <Contents><Key>avatars/42.png</Key><LastModified>2026-12-21T10:00:00.000Z</LastModified>
    <ETag>&quot;abc123&quot;</ETag><Size>1234</Size><StorageClass>STANDARD</StorageClass></Contents>
  <Contents><Key>avatars/43.png</Key><LastModified>2026-12-21T11:00:00.000Z</LastModified>
    <ETag>&quot;def456&quot;</ETag><Size>99</Size><StorageClass>STANDARD</StorageClass></Contents>
</ListBucketResult>"""

ERROR_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<Error><Code>NoSuchKey</Code><Message>The specified key does not exist.</Message></Error>"""


class FakeS3Transport:
    def __init__(self, routes):
        self.routes = routes  # list of (method, url_substring, HttpResponse)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        for method, needle, response in self.routes:
            if request.method == method and needle in request.url:
                return response
        raise AssertionError(f"unexpected S3 request: {request.method} {request.url}")


def make_s3(transport, **kwargs):
    kwargs.setdefault("region", "eu-west-1")
    kwargs.setdefault("access_key", "FAKEACCESSKEY")
    kwargs.setdefault("secret_key", "fake-secret-key")
    kwargs.setdefault("clock", lambda: datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC))
    return S3Storage("my-bucket", transport=transport, **kwargs)


def test_s3_put_get_head_delete_with_sigv4_headers():
    transport = FakeS3Transport(
        [
            ("PUT", "/avatars/42.png", HttpResponse(200, {"ETag": '"abc123"'}, b"")),
            ("GET", "/avatars/42.png", HttpResponse(200, {"Content-Type": "image/png"}, PNG_BYTES)),
            (
                "HEAD",
                "/avatars/42.png",
                HttpResponse(
                    200,
                    {
                        "Content-Length": str(len(PNG_BYTES)),
                        "Content-Type": "image/png",
                        "ETag": '"abc123"',
                        "Last-Modified": "Mon, 21 Dec 2026 12:00:00 GMT",
                    },
                    b"",
                ),
            ),
            ("DELETE", "/avatars/42.png", HttpResponse(204, {}, b"")),
        ]
    )
    s3 = make_s3(transport)
    stored = s3.put("avatars/42.png", PNG_BYTES)
    assert stored.etag == "abc123"
    put_request = transport.requests[0]
    assert put_request.url == "https://my-bucket.s3.eu-west-1.amazonaws.com/avatars/42.png"
    assert put_request.body == PNG_BYTES
    auth = put_request.headers["Authorization"]
    assert auth.startswith(
        "AWS4-HMAC-SHA256 Credential=FAKEACCESSKEY/20261221/eu-west-1/s3/aws4_request, "
        "SignedHeaders=content-length;content-type;host;x-amz-content-sha256;x-amz-date, "
        "Signature="
    )
    assert put_request.headers["x-amz-content-sha256"] == hashlib.sha256(PNG_BYTES).hexdigest()
    assert put_request.headers["x-amz-date"] == "20261221T120000Z"

    assert s3.get("avatars/42.png") == PNG_BYTES
    head = s3.head("avatars/42.png")
    assert head.size == len(PNG_BYTES) and head.etag == "abc123"
    assert head.last_modified is not None
    assert s3.exists("avatars/42.png") is True
    assert s3.delete("avatars/42.png") is True


def test_s3_sigv4_signature_recomputes():
    # Recompute the signature independently from the canonical request.
    transport = FakeS3Transport([("GET", "/a.txt", HttpResponse(200, {}, b"hi"))])
    s3 = make_s3(transport)
    s3.get("a.txt")
    request = transport.requests[0]
    payload_hash = hashlib.sha256(b"").hexdigest()
    canonical = "\n".join(
        [
            "GET",
            "/a.txt",
            "",
            f"host:my-bucket.s3.eu-west-1.amazonaws.com\n"
            f"x-amz-content-sha256:{payload_hash}\n"
            "x-amz-date:20261221T120000Z\n",
            "host;x-amz-content-sha256;x-amz-date",
            payload_hash,
        ]
    )
    scope = "20261221/eu-west-1/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            "20261221T120000Z",
            scope,
            hashlib.sha256(canonical.encode()).hexdigest(),
        ]
    )

    def sign(key, msg):
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()

    key = sign(b"AWS4fake-secret-key", "20261221")
    key = sign(key, "eu-west-1")
    key = sign(key, "s3")
    key = sign(key, "aws4_request")
    expected = hmac.new(key, string_to_sign.encode(), hashlib.sha256).hexdigest()
    assert request.headers["Authorization"].endswith(f"Signature={expected}")


def test_s3_list_parses_xml_and_paginates():
    page1 = LIST_XML.replace(
        b"<IsTruncated>false</IsTruncated>",
        b"<IsTruncated>true</IsTruncated><NextContinuationToken>token-2</NextContinuationToken>",
    )
    transport = FakeS3Transport(
        [
            ("GET", "continuation-token=token-2", HttpResponse(200, {}, LIST_XML)),
            ("GET", "list-type=2", HttpResponse(200, {}, page1)),
        ]
    )
    s3 = make_s3(transport)
    files = s3.list("avatars/")
    assert [f.key for f in files] == [
        "avatars/42.png",
        "avatars/43.png",
        "avatars/42.png",
        "avatars/43.png",
    ]
    assert files[0].size == 1234 and files[0].etag == "abc123"
    assert files[0].last_modified is not None
    assert "prefix=avatars%2F" in transport.requests[0].url


def test_s3_not_found_and_error_xml():
    transport = FakeS3Transport(
        [
            ("GET", "/missing.txt", HttpResponse(404, {}, ERROR_XML)),
            ("HEAD", "/missing.txt", HttpResponse(404, {}, b"")),
            (
                "PUT",
                "/boom.txt",
                HttpResponse(500, {}, ERROR_XML.replace(b"NoSuchKey", b"InternalError")),
            ),
        ]
    )
    s3 = make_s3(transport)
    with pytest.raises(ObjectNotFoundError):
        s3.get("missing.txt")
    assert s3.head("missing.txt") is None
    assert s3.exists("missing.txt") is False
    with pytest.raises(StorageError) as excinfo:
        s3.put("boom.txt", b"x")
    assert "InternalError" in str(excinfo.value)


def test_s3_presigned_url_shape_and_expiry_bounds():
    s3 = make_s3(FakeS3Transport([]))
    url = s3.temporary_url("private/report.pdf", expires_in=900)
    parsed = urllib.parse.urlparse(url)
    params = dict(urllib.parse.parse_qsl(parsed.query))
    assert parsed.netloc == "my-bucket.s3.eu-west-1.amazonaws.com"
    assert parsed.path == "/private/report.pdf"
    assert params["X-Amz-Algorithm"] == "AWS4-HMAC-SHA256"
    assert params["X-Amz-Credential"] == "FAKEACCESSKEY/20261221/eu-west-1/s3/aws4_request"
    assert params["X-Amz-Expires"] == "900"
    assert params["X-Amz-SignedHeaders"] == "host"
    assert len(params["X-Amz-Signature"]) == 64
    # Deterministic for a fixed clock; PUT presign differs from GET.
    assert s3.presigned_url("private/report.pdf", 900, method="PUT") != url
    with pytest.raises(StorageError):
        s3.temporary_url("a.txt", expires_in=8 * 24 * 3600)
    assert s3.url("a b.txt") == "https://my-bucket.s3.eu-west-1.amazonaws.com/a%20b.txt"


def test_s3_path_style_custom_endpoint():
    transport = FakeS3Transport([("GET", "/my-bucket/a.txt", HttpResponse(200, {}, b"hi"))])
    s3 = make_s3(transport, endpoint_url="https://minio.example.com:9000")
    assert s3.get("a.txt") == b"hi"
    assert transport.requests[0].url == "https://minio.example.com:9000/my-bucket/a.txt"
    assert s3.url("a.txt") == "https://minio.example.com:9000/my-bucket/a.txt"


# ---------------------------------------------------------------------------
# Upload validation
# ---------------------------------------------------------------------------


def test_detect_content_type_magic_bytes():
    assert detect_content_type(PNG_BYTES) == "image/png"
    assert detect_content_type(JPEG_BYTES) == "image/jpeg"
    assert detect_content_type(b"GIF89a" + b"\x00" * 10) == "image/gif"
    assert detect_content_type(b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 8) == "image/webp"
    assert detect_content_type(PDF_BYTES) == "application/pdf"
    assert detect_content_type(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>') == "image/svg+xml"
    assert detect_content_type(b"MZ\x90\x00 executable") is None


def test_validate_image_upload_ok_and_sanitizes_name():
    info = validate_image_upload("../../My Photo.PNG", PNG_BYTES, declared_content_type="image/png")
    assert info.filename == "My-Photo.PNG"
    assert info.extension == "png"
    assert info.content_type == "image/png"
    assert info.size == len(PNG_BYTES)
    assert sanitize_filename("a/b\\c d?.txt") == "c-d.txt"


def test_validate_upload_rejects_renamed_executable():
    with pytest.raises(UploadValidationError) as excinfo:
        validate_image_upload(
            "photo.png", b"MZ\x90\x00" + b"\x00" * 64, declared_content_type="image/png"
        )
    assert excinfo.value.reason == "magic_mismatch"


def test_validate_upload_extension_size_and_type_rules():
    with pytest.raises(UploadValidationError) as excinfo:
        validate_upload("notes.exe", b"hello", allowed_extensions=("txt",))
    assert excinfo.value.reason == "extension_not_allowed"

    with pytest.raises(UploadValidationError) as excinfo:
        validate_upload("big.txt", b"x" * 100, max_size=10)
    assert excinfo.value.reason == "too_large"

    with pytest.raises(UploadValidationError) as excinfo:
        validate_upload("empty.txt", b"")
    assert excinfo.value.reason == "too_small"

    with pytest.raises(UploadValidationError) as excinfo:
        validate_image_upload("photo.jpg", JPEG_BYTES, declared_content_type="image/png")
    assert excinfo.value.reason == "content_type_mismatch"

    with pytest.raises(UploadValidationError) as excinfo:
        validate_upload("doc.pdf", PDF_BYTES, allowed_content_types=("image/png",))
    assert excinfo.value.reason == "content_type_not_allowed"


def test_validate_pdf_upload():
    info = validate_pdf_upload("report.pdf", PDF_BYTES)
    assert info.content_type == "application/pdf"
    with pytest.raises(UploadValidationError):
        validate_pdf_upload("report.pdf", PNG_BYTES)
