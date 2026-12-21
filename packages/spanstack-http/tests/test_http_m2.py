import gzip

import pytest
from spanstack_http import (
    FileResponse,
    HTTPException,
    JSONResponse,
    Request,
    Response,
    StreamingResponse,
    TestClient,
    TextResponse,
    XMLResponse,
    etag_for,
    parse_accept,
    parse_multipart,
)


def make_request(path="/", query=b"", headers=None, body=b"", **kwargs):
    scope = {
        "type": "http",
        "method": "GET",
        "scheme": "https",
        "path": path,
        "query_string": query,
        "headers": headers or [(b"host", b"example.com")],
        "server": ("example.com", 443),
    }
    return Request(scope, body=body, **kwargs)


def echo_app(handler):
    async def app(scope, receive, send):
        request = Request(scope, receive)
        try:
            response = await handler(request)
        except HTTPException as exc:
            response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        await response(scope, receive, send)

    return app


def test_query_multi_url_host_secure():
    request = make_request(path="/items", query=b"tag=a&tag=b&x=1")
    assert request.query_params == {"tag": "b", "x": "1"}
    assert request.query_params_multi == {"tag": ["a", "b"], "x": ["1"]}
    assert request.host == "example.com"
    assert request.is_secure is True
    assert request.url == "https://example.com/items?tag=a&tag=b&x=1"
    assert request.session == {}
    assert request.id is None


async def test_form_urlencoded_and_multi():
    body = b"name=Ada+Lovelace&tag=a&tag=b&empty="
    request = make_request(
        headers=[(b"content-type", b"application/x-www-form-urlencoded")], body=body
    )
    assert await request.form() == {"name": "Ada Lovelace", "tag": "b", "empty": ""}
    assert (await request.form_multi())["tag"] == ["a", "b"]
    assert await request.files() == {}


async def test_invalid_json_is_400():
    request = make_request(body=b"{not json")
    with pytest.raises(HTTPException) as excinfo:
        await request.json()
    assert excinfo.value.status_code == 400


async def test_body_size_limit_413():
    request = make_request(body=b"x" * 100, max_body_size=10)
    with pytest.raises(HTTPException) as excinfo:
        await request.body()
    assert excinfo.value.status_code == 413


def test_multipart_upload_via_test_client(tmp_path):
    async def handler(request):
        form = await request.form()
        files = await request.files()
        upload = files["avatar"]
        saved = upload.save(tmp_path / "saved.bin")
        return JSONResponse(
            {
                "form": form,
                "filename": upload.filename,
                "content_type": upload.content_type,
                "size": upload.size,
                "content": upload.content.decode(),
                "saved": saved.read_bytes().decode(),
            }
        )

    client = TestClient(echo_app(handler))
    response = client.post(
        "/upload",
        data={"title": "hello", "tag": ["a", "b"]},
        files={"avatar": ("pic.txt", b"file-bytes", "text/plain")},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["form"] == {"title": "hello", "tag": "b"}
    assert payload["filename"] == "pic.txt"
    assert payload["content_type"] == "text/plain"
    assert payload["size"] == len(b"file-bytes")
    assert payload["content"] == "file-bytes"
    assert payload["saved"] == "file-bytes"


def test_multipart_form_data_mapping_and_limits():
    body = (
        b"--BOUND\r\n"
        b'Content-Disposition: form-data; name="note"\r\n\r\n'
        b"hi there\r\n"
        b"--BOUND\r\n"
        b'Content-Disposition: form-data; name="doc"; filename="a b.txt"\r\n'
        b"Content-Type: text/plain\r\n\r\n"
        b"0123456789\r\n"
        b"--BOUND--\r\n"
    )
    data = parse_multipart(body, "multipart/form-data; boundary=BOUND")
    assert data["note"] == "hi there"
    assert data["doc"].filename == "a b.txt"
    assert data.fields == {"note": "hi there"}
    assert len(data) == 2
    with pytest.raises(HTTPException) as excinfo:
        parse_multipart(body, "multipart/form-data; boundary=BOUND", max_file_size=5)
    assert excinfo.value.status_code == 413
    with pytest.raises(HTTPException) as excinfo:
        parse_multipart(body, "multipart/form-data; boundary=BOUND", max_size=10)
    assert excinfo.value.status_code == 413
    with pytest.raises(HTTPException) as excinfo:
        parse_multipart(body, "multipart/form-data")
    assert excinfo.value.status_code == 400


def test_upload_size_limit_via_client_413():
    async def handler(request):
        await request.files(max_file_size=4)
        return JSONResponse({"ok": True})

    client = TestClient(echo_app(handler))
    response = client.post("/upload", files={"f": ("big.bin", b"123456789")})
    assert response.status_code == 413


def test_test_client_form_data_and_options():
    async def handler(request):
        return JSONResponse({"method": request.method, "form": await request.form()})

    client = TestClient(echo_app(handler))
    posted = client.post("/submit", data={"a": "1", "b": "two words"})
    assert posted.json() == {"method": "POST", "form": {"a": "1", "b": "two words"}}
    assert client.options("/submit").json()["method"] == "OPTIONS"


def test_accepts_negotiation():
    request = make_request(headers=[(b"accept", b"text/html, application/json;q=0.9, */*;q=0.1")])
    assert request.accepts("application/json", "text/html") == "text/html"
    assert request.accepts("image/png", "application/json") == "application/json"
    assert request.accepts("image/png") == "image/png"  # via */*
    wild = make_request(headers=[(b"accept", b"text/*;q=0.5, text/html;q=0")])
    assert wild.accepts("text/html", "text/plain") == "text/plain"
    none = make_request(headers=[(b"accept", b"application/json")])
    assert none.accepts("text/html") is None
    assert parse_accept(None) == [("*/*", 1.0)]
    assert parse_accept("text/html;q=0.5") == [("text/html", 0.5)]


def test_streaming_response_sync_and_async():
    async def app(scope, receive, send):
        if scope["path"] == "/async":

            async def gen():
                yield "a"
                yield b"b"
                yield "c"

            response = StreamingResponse(gen(), media_type="text/plain")
        else:
            response = StreamingResponse(iter([b"x", "y"]), media_type="text/plain")
        await response(scope, receive, send)

    client = TestClient(app)
    streamed = client.get("/async")
    assert streamed.text == "abc"
    assert streamed.headers.get("content-length") is None
    assert client.get("/sync").text == "xy"


def test_file_response_download_and_range(tmp_path):
    target = tmp_path / "report.txt"
    target.write_bytes(b"0123456789")

    async def app(scope, receive, send):
        request = Request(scope, receive)
        await FileResponse(target, request=request)(scope, receive, send)

    client = TestClient(app)
    full = client.get("/download")
    assert full.status_code == 200
    assert full.content == b"0123456789"
    assert full.headers.get("content-length") == "10"
    assert full.headers.get("content-type") == "text/plain"
    assert 'attachment; filename="report.txt"' in full.headers.get("content-disposition")
    assert full.headers.get("etag")
    assert full.headers.get("last-modified")

    partial = client.get("/download", headers={"range": "bytes=2-5"})
    assert partial.status_code == 206
    assert partial.content == b"2345"
    assert partial.headers.get("content-range") == "bytes 2-5/10"
    assert partial.headers.get("content-length") == "4"

    suffix = client.get("/download", headers={"range": "bytes=-3"})
    assert suffix.status_code == 206
    assert suffix.content == b"789"

    invalid = client.get("/download", headers={"range": "bytes=50-60"})
    assert invalid.status_code == 416
    assert invalid.headers.get("content-range") == "bytes */10"

    with pytest.raises(HTTPException) as excinfo:
        FileResponse(tmp_path / "missing.txt")
    assert excinfo.value.status_code == 404


def test_xml_response_escaping():
    response = XMLResponse(
        {"user": {"@id": '1"2', "name": "<Ada & Co>", "tags": ["a", "b"], "admin": True}},
        root="root",
    )
    text = response.body.decode()
    assert "&lt;Ada &amp; Co&gt;" in text
    assert 'id="1&quot;2"' in text
    assert "<tags>a</tags><tags>b</tags>" in text
    assert "<admin>true</admin>" in text
    assert response.headers["content-type"].startswith("application/xml")
    assert XMLResponse("<x/>").body == b"<x/>"


def test_etag_and_conditional_304():
    response = TextResponse("hello")
    etag = response.set_etag()
    assert etag == etag_for(b"hello")
    assert etag.startswith('"') and etag.endswith('"')
    assert response.is_not_modified({"if-none-match": etag})
    assert response.is_not_modified({"if-none-match": f"W/{etag}"})
    assert response.is_not_modified({"if-none-match": "*"})
    assert not response.is_not_modified({"if-none-match": '"other"'})
    not_modified = response.apply_conditional({"if-none-match": etag})
    assert not_modified.status_code == 304
    assert not_modified.body == b""
    assert not_modified.headers["etag"] == etag
    fresh = TextResponse("hello")
    assert fresh.apply_conditional({"if-none-match": '"nope"'}) is fresh
    assert fresh.etag == etag_for(b"hello")


def test_conditional_via_client():
    async def app(scope, receive, send):
        request = Request(scope, receive)
        await TextResponse("cached").apply_conditional(request)(scope, receive, send)

    client = TestClient(app)
    first = client.get("/")
    assert first.status_code == 200
    etag = first.headers.get("etag")
    second = client.get("/", headers={"if-none-match": etag})
    assert second.status_code == 304
    assert second.content == b""


def test_response_cookies_helper_and_persistence():
    async def app(scope, receive, send):
        request = Request(scope, receive)
        response = JSONResponse({"seen": request.cookies.get("flavour")})
        if request.path == "/set":
            response.set_cookie("flavour", "mint")
        await response(scope, receive, send)

    client = TestClient(app)
    assert client.get("/set").cookies == {"flavour": "mint"}
    assert client.get("/").json() == {"seen": "mint"}  # persisted by client
    client.clear_cookies()
    assert client.get("/").json() == {"seen": None}


def test_gzip_round_trip_helper():
    # Sanity for middleware tests: stdlib gzip of the payload used there.
    payload = b"hello world " * 100
    assert gzip.decompress(gzip.compress(payload)) == payload
    assert Response("ok").status_code == 200
