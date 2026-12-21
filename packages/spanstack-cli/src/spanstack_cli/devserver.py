# Development server: a stdlib HTTP/WebSocket server bridging to ASGI.
#
# HTTP responses are streamed incrementally (so SSE works). WebSocket
# upgrades are handled with a minimal RFC 6455 implementation:
# handshake, masked client frames, fragmentation reassembly,
# ping/pong, close codes, text/binary messages. No extensions
# (permessage-deflate is not negotiated). This bridge is for local
# development only; production deployments should use a real ASGI
# server (e.g. Uvicorn) behind a reverse proxy.
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from spanstack_http.middleware import ASGIApp, Message

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_OP_CONTINUATION = 0x0
_OP_TEXT = 0x1
_OP_BINARY = 0x2
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA


def websocket_accept_key(key: str) -> str:
    digest = hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()  # noqa: S324 - RFC6455
    return base64.b64encode(digest).decode("ascii")


def encode_frame(payload: bytes, opcode: int = _OP_TEXT) -> bytes:
    """Encode one unmasked server->client frame."""
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length <= 0xFFFF:
        header.append(126)
        header += struct.pack(">H", length)
    else:
        header.append(127)
        header += struct.pack(">Q", length)
    return bytes(header) + payload


def decode_frame(reader: Any) -> tuple[bool, int, bytes] | None:
    """Read one client frame; returns (fin, opcode, payload) or None on EOF."""
    first = reader.read(2)
    if len(first) < 2:
        return None
    fin = bool(first[0] & 0x80)
    opcode = first[0] & 0x0F
    masked = bool(first[1] & 0x80)
    length = first[1] & 0x7F
    if length == 126:
        raw = reader.read(2)
        if len(raw) < 2:
            return None
        length = struct.unpack(">H", raw)[0]
    elif length == 127:
        raw = reader.read(8)
        if len(raw) < 8:
            return None
        length = struct.unpack(">Q", raw)[0]
    mask = reader.read(4) if masked else b""
    payload = b""
    while len(payload) < length:
        chunk = reader.read(length - len(payload))
        if not chunk:
            return None
        payload += chunk
    if masked and mask:
        payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
    return fin, opcode, payload


def make_handler(app: ASGIApp, *, quiet: bool = False) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            # Milestone 10: headers and body are separate small writes;
            # without TCP_NODELAY, Nagle + delayed ACK adds ~40ms to
            # every keep-alive request on loopback/LAN.
            with contextlib.suppress(OSError):
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            if not quiet:
                print(f"  {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")

        def _is_websocket_upgrade(self) -> bool:
            upgrade = (self.headers.get("upgrade") or "").lower()
            connection = (self.headers.get("connection") or "").lower()
            return upgrade == "websocket" and "upgrade" in connection

        def _read_body(self) -> bytes:
            # Content-Length and chunked transfer-encoding (Milestone 10
            # audit: chunked bodies were previously unread, which would
            # corrupt the next request on a keep-alive connection).
            if "chunked" in (self.headers.get("transfer-encoding") or "").lower():
                chunks: list[bytes] = []
                while True:
                    size_line = self.rfile.readline(65536).strip()
                    try:
                        size = int(size_line.split(b";")[0] or b"0", 16)
                    except ValueError:
                        break
                    if size == 0:
                        # Trailer headers end with a blank line.
                        while True:
                            trailer = self.rfile.readline(65536)
                            if trailer in (b"\r\n", b"\n", b""):
                                break
                        break
                    chunks.append(self.rfile.read(size))
                    self.rfile.readline(65536)  # trailing CRLF after chunk
                return b"".join(chunks)
            length = int(self.headers.get("content-length") or 0)
            return self.rfile.read(length) if length else b""

        def _handle(self) -> None:
            if self._is_websocket_upgrade():
                self._handle_websocket()
                return
            body = self._read_body()
            split = urlsplit(self.path)
            scope: dict[str, Any] = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": self.command,
                "scheme": "http",
                "path": split.path or "/",
                "query_string": split.query.encode("latin-1"),
                "headers": [
                    (k.lower().encode("latin-1"), v.encode("latin-1"))
                    for k, v in self.headers.items()
                ],
                "client": self.client_address,
                "server": self.server.server_address,
            }
            sent = False

            async def receive() -> Message:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            started = False

            async def send(message: Message) -> None:
                nonlocal started
                if message["type"] == "http.response.start":
                    started = True
                    self.send_response(message["status"])
                    has_content_length = False
                    for key, value in message.get("headers", []):
                        if key.lower() == b"content-length":
                            has_content_length = True
                        self.send_header(key.decode("latin-1"), value.decode("latin-1"))
                    if not has_content_length:
                        # Streaming response (e.g. SSE): close-delimited body.
                        self.send_header("connection", "close")
                        self.close_connection = True
                    self.end_headers()
                elif message["type"] == "http.response.body":
                    chunk = message.get("body", b"")
                    if chunk and self.command != "HEAD":
                        self.wfile.write(chunk)
                        self.wfile.flush()

            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                asyncio.run(app(scope, receive, send))
            if not started:
                self.send_response(500)
                self.send_header("content-length", "0")
                self.end_headers()

        def _handle_websocket(self) -> None:
            key = self.headers.get("sec-websocket-key")
            if not key:
                self.send_response(400)
                self.send_header("content-length", "0")
                self.end_headers()
                return
            split = urlsplit(self.path)
            scope: dict[str, Any] = {
                "type": "websocket",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "scheme": "ws",
                "path": split.path or "/",
                "query_string": split.query.encode("latin-1"),
                "headers": [
                    (k.lower().encode("latin-1"), v.encode("latin-1"))
                    for k, v in self.headers.items()
                ],
                "client": self.client_address,
                "server": self.server.server_address,
                "subprotocols": [
                    part.strip()
                    for part in (self.headers.get("sec-websocket-protocol") or "").split(",")
                    if part.strip()
                ],
            }
            loop = asyncio.new_event_loop()
            incoming: asyncio.Queue[Message] = asyncio.Queue()
            write_lock = threading.Lock()
            state = {"accepted": False, "closed": False}

            def write_frame(payload: bytes, opcode: int) -> None:
                with write_lock:
                    try:
                        self.wfile.write(encode_frame(payload, opcode))
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        state["closed"] = True

            async def receive() -> Message:
                return await incoming.get()

            async def send(message: Message) -> None:
                if message["type"] == "websocket.accept":
                    state["accepted"] = True
                    self.send_response(101, "Switching Protocols")
                    self.send_header("upgrade", "websocket")
                    self.send_header("connection", "Upgrade")
                    self.send_header("sec-websocket-accept", websocket_accept_key(key))
                    if message.get("subprotocol"):
                        self.send_header("sec-websocket-protocol", str(message["subprotocol"]))
                    self.end_headers()
                    self.wfile.flush()
                elif message["type"] == "websocket.send":
                    if message.get("text") is not None:
                        write_frame(str(message["text"]).encode("utf-8"), _OP_TEXT)
                    else:
                        write_frame(bytes(message.get("bytes") or b""), _OP_BINARY)
                elif message["type"] == "websocket.close":
                    code = int(message.get("code", 1000))
                    reason = str(message.get("reason", "")).encode("utf-8")[:123]
                    if not state["accepted"]:
                        self.send_response(403 if code == 1008 else 400)
                        self.send_header("content-length", "0")
                        self.end_headers()
                        self.wfile.flush()
                    else:
                        write_frame(struct.pack(">H", code) + reason, _OP_CLOSE)
                    state["closed"] = True

            def enqueue(message: Message) -> None:
                # Suppress: loop may already be closed (handler finished).
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(incoming.put_nowait, message)

            def reader() -> None:
                enqueue({"type": "websocket.connect"})
                fragments: list[bytes] = []
                fragment_opcode = _OP_TEXT
                try:
                    while not state["closed"]:
                        frame = decode_frame(self.rfile)
                        if frame is None:
                            break
                        fin, opcode, payload = frame
                        if opcode == _OP_PING:
                            write_frame(payload, _OP_PONG)
                        elif opcode == _OP_PONG:
                            continue
                        elif opcode == _OP_CLOSE:
                            code = (
                                struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else 1000
                            )
                            write_frame(payload[:2], _OP_CLOSE)
                            enqueue({"type": "websocket.disconnect", "code": code})
                            return
                        elif opcode in (_OP_TEXT, _OP_BINARY, _OP_CONTINUATION):
                            if opcode != _OP_CONTINUATION:
                                fragment_opcode = opcode
                                fragments = [payload]
                            else:
                                fragments.append(payload)
                            if not fin:
                                continue
                            data = b"".join(fragments)
                            fragments = []
                            message: Message = {"type": "websocket.receive"}
                            if fragment_opcode == _OP_TEXT:
                                message["text"] = data.decode("utf-8", errors="replace")
                            else:
                                message["bytes"] = data
                            enqueue(message)
                except (ConnectionResetError, OSError):
                    pass
                enqueue({"type": "websocket.disconnect", "code": 1006})

            thread = threading.Thread(target=reader, daemon=True)
            thread.start()
            try:
                loop.run_until_complete(app(scope, receive, send))
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                state["closed"] = True
                self.close_connection = True
                loop.close()

        do_GET = _handle
        do_POST = _handle
        do_PUT = _handle
        do_PATCH = _handle
        do_DELETE = _handle
        do_HEAD = _handle
        do_OPTIONS = _handle

    return Handler


class _ReusePortHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer with SO_REUSEPORT (multiple workers, one port)."""

    def server_bind(self) -> None:
        if hasattr(socket, "SO_REUSEPORT"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        super().server_bind()


def serve(
    app: ASGIApp,
    host: str = "127.0.0.1",
    port: int = 8000,
    *,
    reuse_port: bool = False,
    quiet: bool = False,
) -> ThreadingHTTPServer:
    """Create (but do not start) the dev server; caller runs serve_forever().

    ``reuse_port=True`` sets SO_REUSEPORT so supervised workers can share
    one port (Linux/BSD; silently a no-op where unsupported, in which case
    use port-per-worker).
    """
    server_cls = _ReusePortHTTPServer if reuse_port else ThreadingHTTPServer
    server = server_cls((host, port), make_handler(app, quiet=quiet))
    server.daemon_threads = True
    return server


def run_dev_server(app: ASGIApp, host: str = "127.0.0.1", port: int = 8000) -> None:
    server = serve(app, host, port)
    print(f"Spanstack dev server running at http://{host}:{port}  (Ctrl+C to stop)")
    print("Build Anything. Connect Everything.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Spanstack dev server.")
    finally:
        server.server_close()
