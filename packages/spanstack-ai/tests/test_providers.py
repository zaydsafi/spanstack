"""Provider mapping tests: mock transports only, no network, fake keys."""

import pytest
from ai_test_helpers import FAKE_KEY, MockTransport, json_response, sse_response
from spanstack_ai import (
    AnthropicProvider,
    AuthenticationError,
    CapabilityError,
    ChatRequest,
    CohereProvider,
    ContentPart,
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
    ToolCall,
    create_provider,
    list_providers,
)

TOOLS = [
    {
        "name": "calculator",
        "description": "calc",
        "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}},
    }
]


def test_registry_lists_all_providers():
    assert set(list_providers()) >= {
        "openai",
        "openai-compatible",
        "anthropic",
        "gemini",
        "mistral",
        "groq",
        "cohere",
        "ollama",
        "lmstudio",
        "llamacpp",
        "huggingface",
        "local",
    }


def test_openai_chat_mapping_and_auth_header():
    transport = MockTransport(
        json_response(
            {
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "message": {
                            "content": "hello",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "calculator",
                                        "arguments": '{"expression": "2+2"}',
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        )
    )
    provider = OpenAIProvider(api_key=FAKE_KEY, transport=transport)
    response = provider.chat(
        ChatRequest(
            messages=[
                Message.system("be brief"),
                Message.user([ContentPart.text_part("hi"), ContentPart.image(base64="AAAA")]),
            ],
            tools=TOOLS,
            temperature=0.2,
        )
    )
    call = transport.calls[0]
    assert call["url"] == "https://api.openai.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == f"Bearer {FAKE_KEY}"
    assert call["json"]["tools"][0]["function"]["name"] == "calculator"
    image_part = call["json"]["messages"][1]["content"][1]
    assert image_part["image_url"]["url"].startswith("data:image/png;base64,")
    assert response.text == "hello"
    assert response.tool_calls[0].arguments == {"expression": "2+2"}
    assert response.usage.total_tokens == 15
    assert FAKE_KEY not in repr(provider)


def test_openai_stream_sse_parsing():
    transport = MockTransport(
        sse_response(
            [
                {"model": "m", "choices": [{"delta": {"content": "Hel"}, "finish_reason": None}]},
                {
                    "model": "m",
                    "choices": [{"delta": {"content": "lo"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2},
                },
            ]
        )
    )
    provider = OpenAIProvider(api_key=FAKE_KEY, transport=transport)
    chunks = list(provider.chat_stream(ChatRequest(messages=[Message.user("hi")])))
    assert "".join(c.delta for c in chunks) == "Hello"
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].usage.total_tokens == 5
    assert transport.calls[0]["json"]["stream"] is True


def test_openai_embeddings_models_image_audio_mapping():
    transport = MockTransport(
        json_response(
            {
                "model": "text-embedding-3-small",
                "data": [{"index": 1, "embedding": [0.3]}, {"index": 0, "embedding": [0.1]}],
                "usage": {"prompt_tokens": 4},
            }
        ),
        json_response({"data": [{"id": "gpt-4o-mini"}]}),
        json_response({"data": [{"url": "https://example.invalid/i.png", "b64_json": "AAAA"}]}),
        json_response({"text": "transcribed"}),
        json_response({"audio_base64": "UklGRg=="}),
    )
    provider = OpenAIProvider(api_key=FAKE_KEY, transport=transport)
    embedded = provider.embed(["a", "b"])
    assert embedded.vectors == [[0.1], [0.3]]  # sorted by index
    assert provider.list_models() == ["gpt-4o-mini"]
    assert provider.generate_image("a cat").images[0]["url"].endswith("i.png")
    assert provider.transcribe("AAAA").text == "transcribed"
    assert provider.synthesize("hello").audio_base64 == "UklGRg=="
    urls = [c["url"] for c in transport.calls]
    assert urls[0].endswith("/embeddings") and urls[2].endswith("/images/generations")
    assert urls[3].endswith("/audio/transcriptions")
    assert urls[4].endswith("/audio/speech")


def test_error_mapping_and_key_scrubbing():
    transport = MockTransport(
        json_response({"error": {"message": f"bad key {FAKE_KEY}"}}, status=401),
        json_response({"error": {"message": "slow down"}}, status=429),
        json_response({"error": {"message": "boom"}}, status=500),
    )
    provider = OpenAIProvider(api_key=FAKE_KEY, transport=transport)
    request = ChatRequest(messages=[Message.user("hi")])
    with pytest.raises(AuthenticationError) as auth:
        provider.chat(request)
    assert not auth.value.retryable and FAKE_KEY not in str(auth.value)
    with pytest.raises(RateLimitError) as rate:
        provider.chat(request)
    assert rate.value.retryable
    with pytest.raises(Exception) as server:
        provider.chat(request)
    assert server.value.retryable and server.value.status == 500


def test_missing_key_is_clear_error_not_network():
    provider = OpenAIProvider(api_key=None, transport=MockTransport())
    with pytest.raises(AuthenticationError, match="environment variable"):
        provider.chat(ChatRequest(messages=[Message.user("hi")]))


def test_anthropic_mapping():
    transport = MockTransport(
        json_response(
            {
                "model": "claude-sonnet-4-5",
                "content": [
                    {"type": "text", "text": "answer"},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "calculator",
                        "input": {"expression": "1+1"},
                    },
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 20, "output_tokens": 7},
            }
        )
    )
    provider = AnthropicProvider(api_key=FAKE_KEY, transport=transport)
    response = provider.chat(
        ChatRequest(
            messages=[
                Message.system("sys"),
                Message.user("q"),
                Message.assistant("", [ToolCall("t1", "calculator", {"expression": "2"})]),
                Message.tool("t1", "2"),
            ],
            tools=TOOLS,
        )
    )
    call = transport.calls[0]
    assert call["url"].endswith("/v1/messages")
    assert call["headers"]["x-api-key"] == FAKE_KEY
    assert call["headers"]["anthropic-version"] == "2023-06-01"
    assert call["json"]["system"] == "sys"
    assert call["json"]["tools"][0]["input_schema"]["type"] == "object"
    assert call["json"]["messages"][1]["content"][0]["type"] == "tool_use"
    assert call["json"]["messages"][2]["content"][0]["type"] == "tool_result"
    assert response.text == "answer" and response.finish_reason == "tool_calls"
    assert response.usage.prompt_tokens == 20
    assert provider.capabilities.embeddings is False
    with pytest.raises(CapabilityError):
        provider.embed(["x"])


def test_anthropic_stream_events():
    from spanstack_ai.types import TransportResponse

    lines = [
        "event: message_start",
        'data: {"type":"message_start","message":{"usage":{"input_tokens":9}}}',
        'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}}',
        'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
        '"usage":{"output_tokens":1}}',
    ]
    provider = AnthropicProvider(
        api_key=FAKE_KEY, transport=MockTransport(TransportResponse(lines=lines))
    )
    chunks = list(provider.chat_stream(ChatRequest(messages=[Message.user("hi")])))
    assert "".join(c.delta for c in chunks) == "Hi"
    assert chunks[-1].usage.prompt_tokens == 9
    assert chunks[-1].finish_reason == "stop"


def test_gemini_mapping():
    transport = MockTransport(
        json_response(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "answer"},
                                {
                                    "functionCall": {
                                        "name": "calculator",
                                        "args": {"expression": "3*3"},
                                    }
                                },
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 4},
            }
        ),
        json_response({"embeddings": [{"values": [0.1, 0.2]}]}),
        json_response({"models": [{"name": "models/gemini-2.5-flash"}]}),
    )
    provider = GeminiProvider(api_key=FAKE_KEY, transport=transport)
    response = provider.chat(
        ChatRequest(
            messages=[
                Message.system("sys"),
                Message.user([ContentPart.text_part("q"), ContentPart.image(base64="BBBB")]),
            ],
            tools=TOOLS,
            response_format={"type": "json_object"},
        )
    )
    call = transport.calls[0]
    assert ":generateContent" in call["url"]
    assert call["headers"]["x-goog-api-key"] == FAKE_KEY
    assert FAKE_KEY not in call["url"]  # header auth, never in URL
    assert call["json"]["systemInstruction"]["parts"][0]["text"] == "sys"
    assert call["json"]["contents"][0]["parts"][1]["inlineData"]["data"] == "BBBB"
    assert call["json"]["tools"][0]["functionDeclarations"][0]["name"] == "calculator"
    assert response.tool_calls[0].arguments == {"expression": "3*3"}
    assert response.usage.total_tokens == 15
    assert provider.embed(["hello"]).vectors == [[0.1, 0.2]]
    assert ":batchEmbedContents" in transport.calls[1]["url"]
    assert provider.list_models() == ["gemini-2.5-flash"]


def test_cohere_mapping():
    transport = MockTransport(
        json_response(
            {
                "message": {
                    "content": [{"type": "text", "text": "answer"}],
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "calculator", "arguments": '{"expression":"1"}'},
                        }
                    ],
                },
                "finish_reason": "TOOL_CALL",
                "usage": {"tokens": {"input_tokens": 8, "output_tokens": 3}},
            }
        ),
        json_response({"embeddings": {"float": [[0.5, 0.6]]}}),
    )
    provider = CohereProvider(api_key=FAKE_KEY, transport=transport)
    response = provider.chat(ChatRequest(messages=[Message.user("q")], tools=TOOLS))
    assert transport.calls[0]["url"].endswith("/v2/chat")
    assert response.text == "answer" and response.usage.total_tokens == 11
    assert provider.embed(["x"]).vectors == [[0.5, 0.6]]
    assert transport.calls[1]["json"]["input_type"] == "search_document"


def test_ollama_mapping_and_ndjson_stream():
    from spanstack_ai.types import TransportResponse

    transport = MockTransport(
        json_response(
            {
                "model": "llama3.1",
                "message": {
                    "content": "answer",
                    "tool_calls": [
                        {"function": {"name": "calculator", "arguments": {"expression": "5"}}}
                    ],
                },
                "done": True,
                "prompt_eval_count": 6,
                "eval_count": 2,
            }
        ),
        TransportResponse(
            lines=[
                '{"model":"llama3.1","message":{"content":"Hel"},"done":false}',
                '{"model":"llama3.1","message":{"content":"lo"},"done":true,'
                '"prompt_eval_count":6,"eval_count":2}',
            ]
        ),
        json_response({"embeddings": [[0.1]], "prompt_eval_count": 3}),
        json_response({"models": [{"name": "llama3.1"}]}),
    )
    provider = OllamaProvider(transport=transport)  # no key needed
    response = provider.chat(ChatRequest(messages=[Message.user("q")], tools=TOOLS))
    assert transport.calls[0]["url"] == "http://localhost:11434/api/chat"
    assert response.tool_calls[0].arguments == {"expression": "5"}
    chunks = list(provider.chat_stream(ChatRequest(messages=[Message.user("q")])))
    assert "".join(c.delta for c in chunks) == "Hello"
    assert chunks[-1].usage.total_tokens == 8
    assert provider.embed(["x"]).vectors == [[0.1]]
    assert provider.list_models() == ["llama3.1"]


@pytest.mark.parametrize(
    "cls,base,embeddings",
    [
        (MistralProvider, "https://api.mistral.ai/v1", True),
        (GroqProvider, "https://api.groq.com/openai/v1", False),
        (HuggingFaceProvider, "https://router.huggingface.co/v1", True),
        (OpenAICompatibleProvider, "https://api.openai.com/v1", True),
    ],
)
def test_openai_family_presets(cls, base, embeddings):
    provider = cls(api_key=FAKE_KEY, transport=MockTransport())
    assert provider.base_url == base
    assert provider.capabilities.embeddings is embeddings
    if not embeddings:
        with pytest.raises(CapabilityError):
            provider.embed(["x"])


@pytest.mark.parametrize(
    "cls,base",
    [
        (LMStudioProvider, "http://localhost:1234/v1"),
        (LlamaCppProvider, "http://localhost:8080/v1"),
    ],
)
def test_local_openai_compatible_presets_need_no_key(cls, base):
    transport = MockTransport(
        json_response(
            {
                "model": "m",
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {},
            }
        )
    )
    provider = cls(transport=transport)
    assert provider.base_url == base
    assert provider.chat(ChatRequest(messages=[Message.user("hi")])).text == "ok"
    assert "Authorization" not in transport.calls[0]["headers"]


def test_create_provider_from_env_and_dict():
    provider = create_provider(
        {"provider": "groq", "model": "llama-x", "api_key_env": "MY_GROQ_KEY"},
        transport=MockTransport(),
    )
    assert provider.default_model == "llama-x"
    local = create_provider("local")
    assert local.name == "local"
    with pytest.raises(ValueError, match="unknown AI provider"):
        create_provider("nope")
