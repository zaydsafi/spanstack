# LSP protocol tests: drive `python -m spanstack_lsp` over pipes.
import json
import subprocess
import sys


def frame(payload):
    body = json.dumps(payload).encode()
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def parse_frames(data):
    messages = []
    while data:
        header, _, rest = data.partition(b"\r\n\r\n")
        length = int(header.split(b":")[1].strip())
        messages.append(json.loads(rest[:length]))
        data = rest[length:]
    return messages


def run_server(messages):
    process = subprocess.run(
        [sys.executable, "-m", "spanstack_lsp"],
        input=b"".join(frame(message) for message in messages),
        capture_output=True,
        timeout=20,
    )
    return process.returncode, parse_frames(process.stdout)


def test_lsp_initialize_diagnostics_completion_shutdown_exit(tmp_path):
    uri = (tmp_path / "a.spans").as_uri()
    code, messages = run_server(
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"rootUri": tmp_path.as_uri(), "capabilities": {}},
            },
            {"jsonrpc": "2.0", "method": "initialized", "params": {}},
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {
                        "uri": uri,
                        "languageId": "spanstack",
                        "version": 1,
                        "text": 'let x: Int = "nope"\nprint(undefined_name)\n# pri',
                    }
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/completion",
                "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 2, "character": 3},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "textDocument/documentSymbol",
                "params": {"textDocument": {"uri": uri}},
            },
            {"jsonrpc": "2.0", "id": 4, "method": "unknown/method", "params": {}},
            {"jsonrpc": "2.0", "id": 5, "method": "shutdown", "params": {}},
            {"jsonrpc": "2.0", "method": "exit"},
        ]
    )
    assert code == 0
    by_id = {message["id"]: message for message in messages if "id" in message}
    capabilities = by_id[1]["result"]["capabilities"]
    assert capabilities["textDocumentSync"]["change"] == 1
    assert capabilities["hoverProvider"] is True
    assert capabilities["documentFormattingProvider"] is True

    diagnostics = [
        message
        for message in messages
        if message.get("method") == "textDocument/publishDiagnostics"
    ]
    assert len(diagnostics) == 1
    published = diagnostics[0]["params"]["diagnostics"]
    assert [d["code"] for d in published] == ["SS4001", "SS3001"]
    assert published[0]["range"]["start"] == {"line": 0, "character": 0}
    assert published[0]["severity"] == 1

    labels = {item["label"] for item in by_id[2]["result"]["items"]}
    assert "print" in labels
    assert by_id[3]["result"][0]["name"] == "x"
    assert by_id[4]["error"]["code"] == -32601
    assert by_id[5]["result"] is None


def test_lsp_exit_without_shutdown_is_code_1(tmp_path):
    code, _messages = run_server(
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"rootUri": tmp_path.as_uri()},
            },
            {"jsonrpc": "2.0", "method": "exit"},
        ]
    )
    assert code == 1


def test_lsp_did_change_hover_definition_formatting(tmp_path):
    (tmp_path / "lib.spans").write_text("function helper() {\n    return 1\n}\n", encoding="utf-8")
    uri = (tmp_path / "main.spans").as_uri()
    code, messages = run_server(
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"rootUri": tmp_path.as_uri()},
            },
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {
                        "uri": uri,
                        "languageId": "spanstack",
                        "version": 1,
                        "text": "let v = helper()   \n",
                    }
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "textDocument/definition",
                "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 0, "character": 10},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "textDocument/hover",
                "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 0, "character": 10},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "textDocument/formatting",
                "params": {"textDocument": {"uri": uri}, "options": {"tabSize": 4}},
            },
            {
                "jsonrpc": "2.0",
                "method": "textDocument/didChange",
                "params": {
                    "textDocument": {"uri": uri, "version": 2},
                    "contentChanges": [{"text": "print(unknown_name)\n"}],
                },
            },
            {"jsonrpc": "2.0", "id": 5, "method": "shutdown"},
            {"jsonrpc": "2.0", "method": "exit"},
        ]
    )
    assert code == 0
    by_id = {message["id"]: message for message in messages if "id" in message}
    assert by_id[2]["result"][0]["uri"].endswith("lib.spans")
    assert "helper" in by_id[3]["result"]["contents"]["value"]
    assert by_id[4]["result"][0]["newText"] == "let v = helper()\n"
    diagnostics = [
        message["params"]["diagnostics"]
        for message in messages
        if message.get("method") == "textDocument/publishDiagnostics"
    ]
    assert diagnostics[-1][0]["code"] == "SS3001"
