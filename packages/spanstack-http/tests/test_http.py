import pytest
from spanstack_http import (
    Headers,
    HTTPException,
    JSONResponse,
    RedirectResponse,
    Request,
    Response,
    TestClient,
    TextResponse,
)


def make_request(path="/", query=b"", headers=None, body=b""):
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": query,
        "headers": headers or [],
    }
    return Request(scope, body=body)


def test_headers_case_insensitive():
    headers = Headers([(b"Content-Type", b"text/plain"), (b"X-A", b"1"), (b"X-A", b"2")])
    assert headers.get("content-type") == "text/plain"
    assert headers.get_all("x-a") == ["1", "2"]
    assert "x-a" in headers


def test_request_query_and_cookies():
    request = make_request(query=b"a=1&b=two", headers=[(b"cookie", b"session=abc; theme=dark")])
    assert request.query_params == {"a": "1", "b": "two"}
    assert request.cookies == {"session": "abc", "theme": "dark"}


@pytest.mark.asyncio
async def test_request_json_body():
    request = make_request(body=b'{"x": 1}')
    assert await request.json() == {"x": 1}
    assert await request.text() == '{"x": 1}'


def test_json_response():
    response = JSONResponse({"ok": True}, status_code=201)
    assert response.status_code == 201
    assert response.body == b'{"ok":true}'
    assert response.headers["content-type"] == "application/json"
    assert (b"content-length", b"11") in response.raw_headers()


def test_text_and_redirect_and_cookie():
    assert TextResponse("hi").headers["content-type"].startswith("text/plain")
    redirect = RedirectResponse("/login")
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "/login"
    response = Response("ok")
    response.set_cookie("session", "abc", max_age=60)
    cookie_headers = [v for k, v in response.raw_headers() if k == b"set-cookie"]
    assert b"session=abc" in cookie_headers[0]
    assert b"HttpOnly" in cookie_headers[0]


def test_http_exception():
    exc = HTTPException(404, "missing")
    assert exc.status_code == 404
    assert exc.detail == "missing"


def test_test_client_round_trip():
    async def app(scope, receive, send):
        request = Request(scope, receive)
        payload = await request.json() if request.method == "POST" else {}
        response = JSONResponse({"method": request.method, "echo": payload})
        await response(scope, receive, send)

    client = TestClient(app)
    assert client.get("/").json() == {"method": "GET", "echo": {}}
    posted = client.post("/items", json_data={"name": "x"})
    assert posted.status_code == 200
    assert posted.json()["echo"] == {"name": "x"}
