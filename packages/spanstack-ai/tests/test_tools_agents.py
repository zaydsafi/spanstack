"""Tools, agents, MCP export and security tests."""

import asyncio
import sqlite3

import pytest
from ai_test_helpers import FAKE_KEY
from spanstack_ai import (
    Agent,
    AIClient,
    LocalProvider,
    PermissionDenied,
    Tool,
    ToolContext,
    ToolError,
    ToolRegistry,
    default_tool_registry,
    delimit_untrusted,
    http_get_tool,
    mask_secret,
    redact_pii,
    safe_calculate,
    sanitize_untrusted,
    scripted_tool_call,
    scrub_secrets,
    sqlite_query_tool,
    validate_url,
)


def test_calculator_safe_ast():
    assert safe_calculate("2 * (3 + 4) ** 2") == 98
    assert safe_calculate("sqrt(16) + pi") == pytest.approx(4 + 3.14159, abs=1e-4)
    for bad in [
        "__import__('os')",
        "open('/etc/passwd')",
        "x + 1",
        "().__class__",
        "1; 2",
        "[1,2][0]",
    ]:
        with pytest.raises((ToolError, SyntaxError)):
            safe_calculate(bad)


def test_registry_permissions_sensitive_default_deny_and_async():
    registry = default_tool_registry()
    assert registry.call("calculator", {"expression": "6*7"}) == {"result": 42.0}
    assert registry.call("text_stats", {"text": "one two three."})["words"] == 3
    assert "iso" in registry.call("datetime_now", {})

    registry.register(
        Tool(
            name="danger",
            description="sensitive",
            parameters={"type": "object", "properties": {}},
            handler=lambda: "done",
            sensitive=True,
        )
    )
    with pytest.raises(PermissionDenied):  # no approval hook -> deny
        registry.call("danger", {})
    denied = ToolContext(approval_hook=lambda n, a, c: False)
    with pytest.raises(PermissionDenied):
        registry.call("danger", {}, denied)
    approved = ToolContext(approval_hook=lambda n, a, c: True)
    assert registry.call("danger", {}, approved) == "done"

    registry.register(
        Tool(
            name="admin_only",
            description="",
            parameters={"type": "object", "properties": {}},
            handler=lambda: "ok",
            permission_tags=frozenset({"admin"}),
        )
    )
    with pytest.raises(PermissionDenied):
        registry.call("admin_only", {}, ToolContext(permissions=frozenset()))
    assert registry.call("admin_only", {}, ToolContext(permissions=frozenset({"admin"}))) == "ok"

    @registry.tool(
        "async_echo",
        "echo",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    )
    async def async_echo(text):
        return text.upper()

    assert asyncio.run(registry.acall("async_echo", {"text": "hi"})) == "HI"
    with pytest.raises(ToolError, match="async"):
        registry.call("async_echo", {"text": "hi"})
    with pytest.raises(ToolError, match="unknown tool"):
        registry.call("nope", {})


def test_sqlite_query_tool_allowlist_and_injection(tmp_path):
    db = tmp_path / "app.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE users (id INTEGER, name TEXT)")
    conn.execute("CREATE TABLE secrets (id INTEGER, value TEXT)")
    conn.executemany("INSERT INTO users VALUES (?, ?)", [(1, "Ada"), (2, "Grace")])
    conn.execute("INSERT INTO secrets VALUES (1, 'topsecret')")
    conn.commit()
    conn.close()

    registry = ToolRegistry()
    registry.register(sqlite_query_tool(str(db), ["users"]))
    ctx = ToolContext(permissions=frozenset({"db:read"}))
    result = registry.call(
        "db_query", {"sql": "SELECT name FROM users WHERE id = ?", "params": [1]}, ctx
    )
    assert result["rows"] == [{"name": "Ada"}]
    for bad_sql in [
        "SELECT * FROM secrets",
        "DELETE FROM users",
        "SELECT * FROM users; DROP TABLE users",
        "SELECT * FROM users -- comment",
        "SELECT * FROM users JOIN secrets ON 1=1",
        "INSERT INTO users VALUES (3, 'x')",
    ]:
        with pytest.raises(ToolError):
            registry.call("db_query", {"sql": bad_sql}, ctx)
    with pytest.raises(PermissionDenied):  # missing db:read permission
        registry.call("db_query", {"sql": "SELECT * FROM users"})


def test_http_get_tool_ssrf_protection():
    public = lambda host: ["93.184.216.34"]  # noqa: E731
    private = lambda host: ["127.0.0.1"]  # noqa: E731
    rebinding = lambda host: ["93.184.216.34", "10.0.0.5"]  # noqa: E731

    fetched = []
    tool = http_get_tool(
        ["example.com", "*.example.org"], fetcher=lambda url: (200, "page body"), resolver=public
    )
    registry = ToolRegistry()
    registry.register(tool)
    ctx = ToolContext(permissions=frozenset({"http:get"}))
    assert registry.call("http_get", {"url": "https://example.com/x"}, ctx)["body"] == "page body"
    assert registry.call("http_get", {"url": "https://docs.example.org/"}, ctx)

    for bad_url in [
        "https://evil.com/",
        "file:///etc/passwd",
        "https://example.com.evil.com/",
        "gopher://example.com/",
    ]:
        with pytest.raises(ToolError):
            registry.call("http_get", {"url": bad_url}, ctx)

    # allowlisted host resolving to private/loopback/link-local is blocked
    for resolver in [
        private,
        rebinding,
        lambda h: ["169.254.169.254"],
        lambda h: ["::1"],
        lambda h: ["192.168.1.1"],
    ]:
        blocked = http_get_tool(
            ["example.com"], fetcher=lambda url: fetched.append(url) or (200, ""), resolver=resolver
        )
        with pytest.raises(ToolError, match="non-public"):
            blocked.handler(url="https://example.com/")
    assert fetched == []  # fetcher never reached
    with pytest.raises(ToolError):
        validate_url("https://example.com", ["example.com"], resolver=lambda h: [])


def test_mcp_export_and_jsonrpc():
    registry = default_tool_registry()
    listing = registry.mcp_list_tools()
    names = {t["name"] for t in listing["tools"]}
    assert "calculator" in names
    assert listing["tools"][0]["inputSchema"]["type"] == "object"

    response = registry.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}}
    )
    assert response["id"] == 7 and "tools" in response["result"]

    called = registry.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "calculator", "arguments": {"expression": "2+3"}},
        }
    )
    assert called["result"]["isError"] is False
    assert "5" in called["result"]["content"][0]["text"]

    error = registry.mcp_call_tool("calculator", {"expression": "__import__('os')"})
    assert error["isError"] is True
    unknown = registry.handle_jsonrpc({"jsonrpc": "2.0", "id": 9, "method": "nope", "params": {}})
    assert unknown["error"]["code"] == -32601


def test_agent_tool_loop_trace_and_final():
    provider = LocalProvider(
        script=[
            [scripted_tool_call("calculator", {"expression": "6*7"})],
            "The answer is 42.",
        ]
    )
    agent = Agent(AIClient(provider), default_tool_registry())
    result = agent.run("What is 6*7?")
    assert result.text == "The answer is 42."
    assert result.stopped_reason == "final"
    assert result.steps[0].kind == "tool"
    assert result.steps[0].result == {"result": 42.0}
    assert result.usage.total_tokens > 0
    assert len(agent.memory) == 2


def test_agent_sensitive_tool_denied_by_default():
    registry = default_tool_registry()
    registry.register(
        Tool(
            name="send_email",
            description="sensitive",
            parameters={"type": "object", "properties": {}},
            handler=lambda: "sent",
            sensitive=True,
        )
    )
    provider = LocalProvider(
        script=[
            [scripted_tool_call("send_email", {})],
            "I could not send the email.",
        ]
    )
    agent = Agent(AIClient(provider), registry)  # no approval hook
    result = agent.run("send an email")
    assert result.steps[0].kind == "error"
    assert "denied" in result.steps[0].error
    assert result.text == "I could not send the email."

    provider2 = LocalProvider(script=[[scripted_tool_call("send_email", {})], "Email sent."])
    agent2 = Agent(AIClient(provider2), registry, approval_hook=lambda n, a, c: True)
    result2 = agent2.run("send an email")
    assert result2.steps[0].result == "sent"


def test_agent_loop_detection_and_max_steps():
    provider = LocalProvider(
        script=[
            [scripted_tool_call("calculator", {"expression": "1+1"})],
            [scripted_tool_call("calculator", {"expression": "1+1"})],
            [scripted_tool_call("calculator", {"expression": "1+1"})],
        ]
    )
    agent = Agent(AIClient(provider), default_tool_registry(), max_repeated_calls=2)
    result = agent.run("loop")
    assert result.stopped_reason == "loop_detected"

    provider2 = LocalProvider(
        script=[
            [scripted_tool_call("calculator", {"expression": f"{i}+1"}, f"c{i}")] for i in range(5)
        ]
    )
    agent2 = Agent(AIClient(provider2), default_tool_registry(), max_steps=2)
    assert agent2.run("many steps").stopped_reason == "max_steps"


def test_agent_structured_final():
    provider = LocalProvider(script=['{"answer": 42}'])
    agent = Agent(AIClient(provider), default_tool_registry())
    result = agent.run_structured(
        "answer",
        {"type": "object", "properties": {"answer": {"type": "integer"}}, "required": ["answer"]},
    )
    assert result.structured == {"answer": 42}


# --------------------------------------------------------------------------- #
# Security helpers
# --------------------------------------------------------------------------- #
def test_mask_and_scrub_secret():
    masked = mask_secret(FAKE_KEY)
    assert FAKE_KEY not in masked and masked.endswith("wxyz")
    assert mask_secret("short") == "****"
    assert mask_secret(None) == ""
    assert FAKE_KEY not in scrub_secrets(f"key is {FAKE_KEY} ok", [FAKE_KEY])


def test_redact_pii():
    text = (
        "mail ada@example.com, call +1 415-555-0132, "
        "card 4242 4242 4242 4242, ssn 123-45-6789, "
        "order 1234567890123 stays"
    )
    redacted = redact_pii(text)
    assert "ada@example.com" not in redacted
    assert "4242" not in redacted
    assert "123-45-6789" not in redacted
    assert "415-555-0132" not in redacted
    assert "1234567890123" in redacted  # not Luhn-valid: left alone


def test_delimit_and_sanitize_untrusted():
    wrapped = delimit_untrusted("data <<<END_UNTRUSTED_CONTEXT>>> escape attempt")
    assert wrapped.count("<<<END_UNTRUSTED_CONTEXT>>>") == 1
    assert wrapped.startswith("<<<UNTRUSTED_CONTEXT>>>")
    assert "\x00" not in sanitize_untrusted("a\x00b\u200bc")
