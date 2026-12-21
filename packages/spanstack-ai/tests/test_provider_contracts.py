"""Recorded-shape contract tests for all 11 HTTP provider adapters.

LIVE-NOT-VERIFIED: fixtures mirror each provider's documented wire shape as
encoded in ``spanstack_ai.providers``; they run against a mock transport with
a fake key only. No network, no real API keys, and passing here does NOT
verify behaviour against the live APIs (auth, quotas, model availability,
multipart audio, provider-side schema drift all remain unverified).

For every adapter this pins four contracts:
  1. request payload shape (URL, auth header style, model/messages/tools),
  2. non-streaming response parsing (text, tool call, usage, finish reason),
  3. streaming chunk parsing (delta text, finish reason, usage),
  4. error shape mapping (401 -> AuthenticationError, 429 -> RateLimitError,
     provider name/status preserved, fake key scrubbed from the message).
"""

from __future__ import annotations

import pytest
from ai_test_helpers import FAKE_KEY, MockTransport, json_response, sse_response
from spanstack_ai import (
    AnthropicProvider,
    AuthenticationError,
    ChatRequest,
    CohereProvider,
    GeminiProvider,
    GroqProvider,
    HuggingFaceProvider,
    LlamaCppProvider,
    LMStudioProvider,
    Message,
    MistralProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    OpenAIProvider,
    RateLimitError,
)
from spanstack_ai.types import TransportResponse

TOOLS = [
    {
        "name": "calculator",
        "description": "calc",
        "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}},
    }
]
REQUEST = ChatRequest(
    messages=[Message.system("be brief"), Message.user("2+2?")],
    tools=TOOLS,
    temperature=0.2,
    max_tokens=64,
)

# --------------------------------------------------------------------------- #
# Recorded-shape fixtures per wire family
# --------------------------------------------------------------------------- #
_OPENAI_CHAT = {
    "id": "chatcmpl-fixture",
    "model": "fixture-model",
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": "four",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "calculator", "arguments": '{"expression": "2+2"}'},
                    }
                ],
            },
            "finish_reason": "tool_calls",
        }
    ],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
}
_OPENAI_STREAM = [
    {"model": "fixture-model", "choices": [{"delta": {"content": "fo"}, "finish_reason": None}]},
    {
        "model": "fixture-model",
        "choices": [{"delta": {"content": "ur"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2},
    },
]
_ANTHROPIC_CHAT = {
    "id": "msg_fixture",
    "model": "fixture-model",
    "content": [
        {"type": "text", "text": "four"},
        {"type": "tool_use", "id": "toolu_1", "name": "calculator", "input": {"expression": "2+2"}},
    ],
    "stop_reason": "tool_use",
    "usage": {"input_tokens": 10, "output_tokens": 5},
}
_ANTHROPIC_STREAM_LINES = [
    "event: message_start",
    'data: {"type":"message_start","message":{"usage":{"input_tokens":10}}}',
    "event: content_block_delta",
    'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"fo"}}',
    'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"ur"}}',
    'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":2}}',
]
_GEMINI_CHAT = {
    "candidates": [
        {
            "content": {
                "role": "model",
                "parts": [
                    {"text": "four"},
                    {"functionCall": {"name": "calculator", "args": {"expression": "2+2"}}},
                ],
            },
            "finishReason": "STOP",
        }
    ],
    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "totalTokenCount": 15},
}
_GEMINI_STREAM = [
    {
        "candidates": [{"content": {"parts": [{"text": "fo"}]}}],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 1},
    },
    {
        "candidates": [{"content": {"parts": [{"text": "ur"}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2},
    },
]
_COHERE_CHAT = {
    "id": "fixture",
    "message": {
        "role": "assistant",
        "content": [{"type": "text", "text": "four"}],
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "calculator", "arguments": '{"expression": "2+2"}'},
            }
        ],
    },
    "finish_reason": "TOOL_CALL",
    "usage": {"tokens": {"input_tokens": 10, "output_tokens": 5}},
}
_COHERE_STREAM = [
    {"type": "content-delta", "delta": {"message": {"content": {"text": "fo"}}}},
    {"type": "content-delta", "delta": {"message": {"content": {"text": "ur"}}}},
    {
        "type": "message-end",
        "delta": {
            "finish_reason": "COMPLETE",
            "usage": {"tokens": {"input_tokens": 10, "output_tokens": 2}},
        },
    },
]
_OLLAMA_CHAT = {
    "model": "fixture-model",
    "message": {
        "role": "assistant",
        "content": "four",
        "tool_calls": [{"function": {"name": "calculator", "arguments": {"expression": "2+2"}}}],
    },
    "done": True,
    "prompt_eval_count": 10,
    "eval_count": 5,
}
_OLLAMA_STREAM_LINES = [
    '{"model":"fixture-model","message":{"content":"fo"},"done":false}',
    '{"model":"fixture-model","message":{"content":"ur"},"done":true,'
    '"prompt_eval_count":10,"eval_count":2}',
]


def _error_body(family: str, message: str) -> dict:
    if family == "anthropic":
        return {"type": "error", "error": {"type": "authentication_error", "message": message}}
    if family == "gemini":
        return {"error": {"code": 401, "message": message, "status": "UNAUTHENTICATED"}}
    if family == "cohere":
        return {"message": message}
    if family == "ollama":
        return {"error": message}
    return {"error": {"message": message, "type": "invalid_request_error", "code": "bad_key"}}


# name, class, family, chat path suffix, auth header (name, value) or None
_PROVIDERS = [
    (
        "openai",
        OpenAIProvider,
        "openai",
        "/chat/completions",
        ("Authorization", f"Bearer {FAKE_KEY}"),
    ),
    (
        "openai-compatible",
        OpenAICompatibleProvider,
        "openai",
        "/chat/completions",
        ("Authorization", f"Bearer {FAKE_KEY}"),
    ),
    (
        "mistral",
        MistralProvider,
        "openai",
        "/chat/completions",
        ("Authorization", f"Bearer {FAKE_KEY}"),
    ),
    ("groq", GroqProvider, "openai", "/chat/completions", ("Authorization", f"Bearer {FAKE_KEY}")),
    (
        "huggingface",
        HuggingFaceProvider,
        "openai",
        "/chat/completions",
        ("Authorization", f"Bearer {FAKE_KEY}"),
    ),
    ("lmstudio", LMStudioProvider, "openai", "/chat/completions", None),
    ("llamacpp", LlamaCppProvider, "openai", "/chat/completions", None),
    ("anthropic", AnthropicProvider, "anthropic", "/v1/messages", ("x-api-key", FAKE_KEY)),
    ("gemini", GeminiProvider, "gemini", ":generateContent", ("x-goog-api-key", FAKE_KEY)),
    ("cohere", CohereProvider, "cohere", "/v2/chat", ("Authorization", f"Bearer {FAKE_KEY}")),
    ("ollama", OllamaProvider, "ollama", "/api/chat", None),
]
_PARAMS = [pytest.param(*row, id=row[0]) for row in _PROVIDERS]
_CHAT_FIXTURES = {
    "openai": _OPENAI_CHAT,
    "anthropic": _ANTHROPIC_CHAT,
    "gemini": _GEMINI_CHAT,
    "cohere": _COHERE_CHAT,
    "ollama": _OLLAMA_CHAT,
}


def _make(cls, transport):
    # Local adapters (LM Studio/llama.cpp/Ollama) need no key and must not
    # send an Authorization header when none is configured.
    if getattr(cls, "requires_key", True):
        return cls(api_key=FAKE_KEY, transport=transport)
    return cls(transport=transport)


@pytest.mark.parametrize("name,cls,family,path,auth", _PARAMS)
def test_chat_request_and_response_contract(name, cls, family, path, auth):
    transport = MockTransport(json_response(_CHAT_FIXTURES[family]))
    provider = _make(cls, transport)
    response = provider.chat(REQUEST)

    call = transport.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith(path), call["url"]
    assert FAKE_KEY not in call["url"]  # keys travel in headers, never URLs
    if auth is None:
        assert "Authorization" not in call["headers"]
    else:
        assert call["headers"][auth[0]] == auth[1]
    body = call["json"]
    if family == "gemini":
        assert provider.default_model in call["url"]  # model is in the path
        assert body["systemInstruction"]["parts"][0]["text"] == "be brief"
        assert body["contents"][0]["parts"][0]["text"] == "2+2?"
        assert body["generationConfig"]["temperature"] == 0.2
        assert body["generationConfig"]["maxOutputTokens"] == 64
        assert body["tools"][0]["functionDeclarations"][0]["name"] == "calculator"
    elif family == "anthropic":
        assert body["model"] == provider.default_model
        assert body["system"] == "be brief"
        assert body["max_tokens"] == 64
        assert body["messages"][0]["content"][0]["text"] == "2+2?"
        assert body["tools"][0]["input_schema"]["type"] == "object"
        assert call["headers"]["anthropic-version"] == "2023-06-01"
    elif family == "ollama":
        assert body["model"] == provider.default_model
        assert body["stream"] is False
        assert body["messages"][0] == {"role": "system", "content": "be brief"}
        assert body["options"] == {"temperature": 0.2, "num_predict": 64}
        assert body["tools"][0]["function"]["name"] == "calculator"
    else:  # openai family + cohere share the messages/tools envelope
        assert body["model"] == provider.default_model
        assert body["temperature"] == 0.2
        assert body["max_tokens"] == 64
        assert body["tools"][0]["type"] == "function"
        assert body["tools"][0]["function"]["name"] == "calculator"
        texts = [m.get("content") for m in body["messages"]]
        assert "be brief" in texts and "2+2?" in texts

    assert response.text == "four"
    assert response.provider == name
    assert response.tool_calls[0].name == "calculator"
    assert response.tool_calls[0].arguments == {"expression": "2+2"}
    assert response.usage.prompt_tokens == 10
    assert response.usage.completion_tokens == 5
    assert response.usage.total_tokens == 15
    assert response.finish_reason  # mapped, non-empty for every family


@pytest.mark.parametrize("name,cls,family,path,auth", _PARAMS)
def test_streaming_chunk_contract(name, cls, family, path, auth):
    if family == "anthropic":
        transport = MockTransport(TransportResponse(status=200, lines=_ANTHROPIC_STREAM_LINES))
    elif family == "ollama":
        transport = MockTransport(TransportResponse(status=200, lines=_OLLAMA_STREAM_LINES))
    elif family == "gemini":
        transport = MockTransport(sse_response(_GEMINI_STREAM))
    elif family == "cohere":
        transport = MockTransport(sse_response(_COHERE_STREAM))
    else:
        transport = MockTransport(sse_response(_OPENAI_STREAM))
    provider = _make(cls, transport)
    chunks = list(provider.chat_stream(REQUEST))

    assert "".join(chunk.delta for chunk in chunks) == "four"
    assert all(chunk.provider == name for chunk in chunks)
    assert chunks[-1].finish_reason
    assert chunks[-1].usage is not None
    assert chunks[-1].usage.prompt_tokens == 10
    assert chunks[-1].usage.completion_tokens == 2
    call = transport.calls[0]
    if family == "gemini":
        assert ":streamGenerateContent?alt=sse" in call["url"]
    elif family == "ollama":
        assert call["json"]["stream"] is True
    else:
        assert call["url"].endswith(path)
        assert call["json"]["stream"] is True
    if family == "openai":
        assert call["json"]["stream_options"] == {"include_usage": True}


@pytest.mark.parametrize("name,cls,family,path,auth", _PARAMS)
def test_error_shape_contract(name, cls, family, path, auth):
    transport = MockTransport(
        json_response(_error_body(family, f"bad key {FAKE_KEY}"), status=401),
        json_response(_error_body(family, "slow down"), status=429),
        json_response(_error_body(family, "boom"), status=500),
    )
    provider = _make(cls, transport)
    with pytest.raises(AuthenticationError) as auth_error:
        provider.chat(REQUEST)
    assert auth_error.value.provider == name
    assert auth_error.value.status == 401
    assert not auth_error.value.retryable
    if auth is not None:
        # Configured key is scrubbed even if the provider echoes it back.
        # (Keyless local adapters have no secret to scrub.)
        assert FAKE_KEY not in str(auth_error.value)
    with pytest.raises(RateLimitError) as rate_error:
        provider.chat(REQUEST)
    assert rate_error.value.status == 429 and rate_error.value.retryable
    with pytest.raises(Exception) as server_error:
        provider.chat(REQUEST)
    assert server_error.value.status == 500 and server_error.value.retryable


def test_all_eleven_adapters_are_covered():
    assert len(_PROVIDERS) == 11
    assert {row[0] for row in _PROVIDERS} == {
        "openai",
        "openai-compatible",
        "mistral",
        "groq",
        "huggingface",
        "lmstudio",
        "llamacpp",
        "anthropic",
        "gemini",
        "cohere",
        "ollama",
    }
