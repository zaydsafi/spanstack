# Spanstack language server: JSON-RPC 2.0 over stdio with Content-Length
# framing (the LSP base protocol).  Editor logic is reused from
# spanstack_studio.editor (dependency direction: lsp -> studio, never the
# reverse).  Studio positions are 1-based; LSP positions are 0-based,
# converted at this boundary.
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from spanstack_studio import editor as editor_service
from spanstack_studio.workspace import Workspace

__version__ = "0.24.0-alpha"

# LSP CompletionItemKind / SymbolKind values for studio kinds.
_COMPLETION_KINDS = {
    "keyword": 14,
    "function": 3,
    "method": 2,
    "class": 7,
    "struct": 22,
    "trait": 8,
    "interface": 8,
    "enum": 13,
    "variant": 20,
    "module": 9,
    "variable": 6,
    "field": 5,
}
_SYMBOL_KINDS = {
    "function": 12,
    "method": 6,
    "class": 5,
    "struct": 23,
    "trait": 11,
    "interface": 11,
    "enum": 10,
    "variant": 22,
    "variable": 13,
    "field": 8,
}
_SEVERITIES = {"error": 1, "warning": 2, "info": 3, "hint": 4}


def uri_to_path(uri: str) -> Path:
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return Path(url2pathname(unquote(parsed.path)))
    return Path(unquote(parsed.path or uri))


def path_to_uri(path: Path) -> str:
    return path.resolve().as_uri()


class LspServer:
    """One stdio LSP session.  ``run()`` returns the process exit code:
    0 when ``exit`` follows ``shutdown``, 1 otherwise."""

    def __init__(
        self,
        reader: BinaryIO | None = None,
        writer: BinaryIO | None = None,
    ) -> None:
        self.reader: BinaryIO = reader if reader is not None else sys.stdin.buffer
        self.writer: BinaryIO = writer if writer is not None else sys.stdout.buffer
        self.documents: dict[str, dict[str, Any]] = {}
        self.workspace: Workspace | None = None
        self.root: Path | None = None
        self.initialized = False
        self.shutdown_requested = False

    # -- framing -----------------------------------------------------------------
    def _read_message(self) -> dict[str, Any] | None:
        content_length: int | None = None
        while True:
            line = self.reader.readline()
            if not line:
                return None
            line = line.strip()
            if not line:
                break
            name, _, value = line.partition(b":")
            if name.strip().lower() == b"content-length":
                try:
                    content_length = int(value.strip())
                except ValueError:
                    content_length = None
        if content_length is None:
            return None
        body = b""
        while len(body) < content_length:
            chunk = self.reader.read(content_length - len(body))
            if not chunk:
                return None
            body += chunk
        try:
            message = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return message if isinstance(message, dict) else {}

    def _send(self, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.writer.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
        self.writer.flush()

    def _reply(self, request_id: Any, result: Any) -> None:
        self._send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _reply_error(self, request_id: Any, code: int, message: str) -> None:
        self._send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": code, "message": message},
            }
        )

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    # -- main loop -----------------------------------------------------------------
    def run(self) -> int:
        while True:
            message = self._read_message()
            if message is None:
                return 0 if self.shutdown_requested else 1
            method = str(message.get("method", ""))
            request_id = message.get("id")
            params = message.get("params") or {}
            if method == "exit":
                return 0 if self.shutdown_requested else 1
            if not self.initialized and method != "initialize":
                if request_id is not None:
                    self._reply_error(request_id, -32002, "server not initialized")
                continue
            handler = self._HANDLERS.get(method)
            if handler is None:
                if request_id is not None:
                    self._reply_error(request_id, -32601, f"method not found: {method}")
                continue
            try:
                result = handler(self, params)
            except Exception as exc:  # noqa: BLE001 - JSON-RPC boundary
                if request_id is not None:
                    self._reply_error(request_id, -32603, f"{type(exc).__name__}: {exc}")
                continue
            if request_id is not None:
                self._reply(request_id, result)

    # -- lifecycle -------------------------------------------------------------------
    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        root_uri = params.get("rootUri")
        folders = params.get("workspaceFolders") or []
        if not root_uri and folders:
            root_uri = folders[0].get("uri")
        root_path = params.get("rootPath")
        if root_uri:
            self.root = uri_to_path(str(root_uri))
        elif root_path:
            self.root = Path(str(root_path))
        if self.root is not None and self.root.is_dir():
            try:
                self.workspace = Workspace(self.root)
            except Exception:  # noqa: BLE001 - diagnostics still work without a workspace
                self.workspace = None
        self.initialized = True
        return {
            "capabilities": {
                "textDocumentSync": {
                    "openClose": True,
                    "change": 1,  # Full
                    "save": {"includeText": True},
                },
                "completionProvider": {"triggerCharacters": ["."]},
                "hoverProvider": True,
                "definitionProvider": True,
                "documentSymbolProvider": True,
                "documentFormattingProvider": True,
            },
            "serverInfo": {"name": "spanstack-lsp", "version": __version__},
        }

    def _initialized(self, _params: dict[str, Any]) -> None:
        return None

    def _shutdown(self, _params: dict[str, Any]) -> None:
        self.shutdown_requested = True
        return None

    # -- documents ---------------------------------------------------------------------
    def _document(self, params: dict[str, Any]) -> tuple[str, str, str]:
        """(uri, path-for-editor, text) for a textDocument params object."""
        uri = str((params.get("textDocument") or {}).get("uri", ""))
        document = self.documents.get(uri)
        if document is not None:
            return uri, str(document["path"]), str(document["text"])
        path = uri_to_path(uri)
        text = ""
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
        return uri, self._editor_path(path), text

    def _editor_path(self, path: Path) -> str:
        if self.workspace is not None:
            try:
                return self.workspace.relative(path.resolve())
            except ValueError:
                pass
        return str(path)

    def _publish_diagnostics(self, uri: str) -> None:
        document = self.documents.get(uri)
        if document is None:
            return
        diagnostics = []
        for diag in editor_service.diagnostics_for(str(document["path"]), str(document["text"])):
            line = max(0, diag["line"] - 1)
            column = max(0, diag["column"] - 1)
            entry: dict[str, Any] = {
                "range": {
                    "start": {"line": line, "character": column},
                    "end": {"line": line, "character": column + 1},
                },
                "severity": _SEVERITIES.get(diag["severity"], 1),
                "source": diag["source"],
                "message": diag["message"],
            }
            if diag.get("code"):
                entry["code"] = diag["code"]
            diagnostics.append(entry)
        self._notify(
            "textDocument/publishDiagnostics",
            {"uri": uri, "diagnostics": diagnostics},
        )

    def _did_open(self, params: dict[str, Any]) -> None:
        document = params.get("textDocument") or {}
        uri = str(document.get("uri", ""))
        self.documents[uri] = {
            "path": self._editor_path(uri_to_path(uri)),
            "text": str(document.get("text", "")),
            "language_id": document.get("languageId"),
            "version": document.get("version"),
        }
        self._publish_diagnostics(uri)
        return None

    def _did_change(self, params: dict[str, Any]) -> None:
        uri = str((params.get("textDocument") or {}).get("uri", ""))
        changes = params.get("contentChanges") or []
        if uri in self.documents and changes:
            # Full sync: the last change carries the whole document.
            self.documents[uri]["text"] = str(changes[-1].get("text", ""))
            self.documents[uri]["version"] = (params.get("textDocument") or {}).get("version")
        self._publish_diagnostics(uri)
        return None

    def _did_save(self, params: dict[str, Any]) -> None:
        uri = str((params.get("textDocument") or {}).get("uri", ""))
        if uri in self.documents and params.get("text") is not None:
            self.documents[uri]["text"] = str(params["text"])
        self._publish_diagnostics(uri)
        return None

    def _did_close(self, params: dict[str, Any]) -> None:
        uri = str((params.get("textDocument") or {}).get("uri", ""))
        self.documents.pop(uri, None)
        self._notify("textDocument/publishDiagnostics", {"uri": uri, "diagnostics": []})
        return None

    # -- language features ---------------------------------------------------------------
    @staticmethod
    def _position(params: dict[str, Any]) -> tuple[int, int]:
        position = params.get("position") or {}
        return int(position.get("line", 0)) + 1, int(position.get("character", 0)) + 1

    def _completion(self, params: dict[str, Any]) -> dict[str, Any]:
        _uri, path, text = self._document(params)
        line, column = self._position(params)
        items = editor_service.completions_for(path, text, line, column, workspace=self.workspace)
        return {
            "isIncomplete": False,
            "items": [
                {
                    "label": item["label"],
                    "kind": _COMPLETION_KINDS.get(item["kind"], 6),
                    **({"detail": item["detail"]} if item.get("detail") else {}),
                }
                for item in items
            ],
        }

    def _hover(self, params: dict[str, Any]) -> dict[str, Any] | None:
        _uri, path, text = self._document(params)
        line, column = self._position(params)
        contents = editor_service.hover_for(path, text, line, column, workspace=self.workspace)
        if contents is None:
            return None
        return {"contents": {"kind": "markdown", "value": contents}}

    def _definition(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        _uri, path, text = self._document(params)
        line, column = self._position(params)
        locations = editor_service.definition_for(
            path, text, line, column, workspace=self.workspace
        )
        result = []
        for location in locations:
            target = Path(location["path"])
            if not target.is_absolute() and self.root is not None:
                target = self.root / target
            result.append(
                {
                    "uri": path_to_uri(target),
                    "range": {
                        "start": {
                            "line": max(0, location["line"] - 1),
                            "character": max(0, location["column"] - 1),
                        },
                        "end": {
                            "line": max(0, location["line"] - 1),
                            "character": max(0, location["column"]),
                        },
                    },
                }
            )
        return result

    def _document_symbol(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        uri, path, text = self._document(params)
        symbols = []
        for symbol in editor_service.symbols_for(path, text):
            entry: dict[str, Any] = {
                "name": symbol["name"],
                "kind": _SYMBOL_KINDS.get(symbol["kind"], 13),
                "location": {
                    "uri": uri,
                    "range": {
                        "start": {
                            "line": max(0, symbol["line"] - 1),
                            "character": max(0, symbol["column"] - 1),
                        },
                        "end": {
                            "line": max(0, symbol["line"] - 1),
                            "character": max(0, symbol["column"] - 1) + len(symbol["name"]),
                        },
                    },
                },
            }
            if symbol.get("container"):
                entry["containerName"] = symbol["container"]
            symbols.append(entry)
        return symbols

    def _formatting(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        _uri, path, text = self._document(params)
        formatted, changed = editor_service.format_content(path, text)
        if not changed:
            return []
        lines = text.splitlines()
        end_line = max(0, len(lines) - 1) if lines else 0
        end_character = len(lines[-1]) if lines else 0
        if text.endswith("\n"):
            end_line = len(lines)
            end_character = 0
        return [
            {
                "range": {
                    "start": {"line": 0, "character": 0},
                    "end": {"line": end_line, "character": end_character},
                },
                "newText": formatted,
            }
        ]

    _HANDLERS = {
        "initialize": _initialize,
        "initialized": _initialized,
        "shutdown": _shutdown,
        "textDocument/didOpen": _did_open,
        "textDocument/didChange": _did_change,
        "textDocument/didSave": _did_save,
        "textDocument/didClose": _did_close,
        "textDocument/completion": _completion,
        "textDocument/hover": _hover,
        "textDocument/definition": _definition,
        "textDocument/documentSymbol": _document_symbol,
        "textDocument/formatting": _formatting,
    }


def run_stdio() -> int:
    """Run the LSP server on stdin/stdout; returns the exit code."""
    return LspServer().run()


def main() -> int:
    return run_stdio()
