# Milestone 10: dev-server HTTP/1.1 keep-alive + chunked bodies over a
# real socket, and concurrent handling.
from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from spanstack_cli.devserver import serve
from spanstack_core import Application


@pytest.fixture()
def dev_server() -> Iterator[int]:
    app = Application("keepalive-test")

    @app.get("/")
    async def home() -> dict[str, str]:
        return {"hello": "world"}

    @app.post("/echo")
    async def echo(request: Any) -> dict[str, Any]:
        body = await request.body()
        return {"length": len(body)}

    server = serve(app, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()


def _read_response(handle: Any) -> tuple[bytes, dict[str, str], bytes]:
    status = handle.readline()
    headers: dict[str, str] = {}
    while True:
        line = handle.readline()
        if line in (b"\r\n", b""):
            break
        key, value = line.decode("latin-1").split(":", 1)
        headers[key.lower()] = value.strip()
    body = handle.read(int(headers["content-length"]))
    return status, headers, body


def test_keep_alive_two_requests_one_connection(dev_server: int) -> None:
    sock = socket.create_connection(("127.0.0.1", dev_server), timeout=5)
    handle = sock.makefile("rb")
    sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
    status, _headers, body = _read_response(handle)
    assert b"200" in status and body == b'{"hello":"world"}'
    # Second request on the SAME connection (keep-alive).
    sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
    status, _headers, body = _read_response(handle)
    assert b"200" in status and body == b'{"hello":"world"}'
    assert handle.read() == b""  # server honoured Connection: close
    sock.close()


def test_chunked_request_body_then_keep_alive(dev_server: int) -> None:
    sock = socket.create_connection(("127.0.0.1", dev_server), timeout=5)
    handle = sock.makefile("rb")
    sock.sendall(
        b"POST /echo HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n"
        b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n"
    )
    status, _headers, body = _read_response(handle)
    assert b"200" in status and body == b'{"length":11}'
    # Connection still usable: chunked body was fully consumed.
    sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
    status, _headers, body = _read_response(handle)
    assert b"200" in status
    sock.close()


def test_concurrent_connections(dev_server: int) -> None:
    results: list[bytes] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            sock = socket.create_connection(("127.0.0.1", dev_server), timeout=5)
            handle = sock.makefile("rb")
            sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            _status, _headers, body = _read_response(handle)
            results.append(body)
            sock.close()
        except BaseException as exc:  # noqa: BLE001 - collected for assert
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not errors
    assert results == [b'{"hello":"world"}'] * 20
