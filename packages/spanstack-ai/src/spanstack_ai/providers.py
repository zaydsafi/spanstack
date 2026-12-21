"""HTTP provider adapters.

Every adapter maps between spanstack-ai types and the provider's wire format and
talks only through the injectable transport callable. In tests a mock
transport returns recorded-shape fixtures; no network and no real API keys
are involved, so live behaviour against the real APIs is NOT verified here —
request/response mapping is unit-tested against documented shapes only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from spanstack_ai.security import mask_secret
from spanstack_ai.types import (
    AudioResult,
    AuthenticationError,
    BaseProvider,
    Capabilities,
    ChatRequest,
    ChatResponse,
    EmbeddingResult,
    ImageResult,
    Message,
    ProviderError,
    StreamChunk,
    ToolCall,
    Transport,
    TransportResponse,
    UrllibTransport,
    Usage,
    error_for_status,
    parse_sse,
)


def _loads_maybe(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except ValueError:
            return {"_raw": value}
    return {}


class HttpProvider(BaseProvider):
    """Base for HTTP adapters: key handling, error mapping, streaming lines."""

    default_base_url = ""
    requires_key = True

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        transport: Transport | None = None,
        timeout: float | None = None,
    ) -> None:
        self.api_key = api_key
        self.default_model = model or self.default_model
        self.base_url = (base_url or self.default_base_url).rstrip("/")
        self.transport: Transport = transport or UrllibTransport()
        self.timeout = timeout

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(name={self.name!r}, model={self.default_model!r}, "
            f"base_url={self.base_url!r}, api_key={mask_secret(self.api_key)!r})"
        )

    def _headers(self) -> dict[str, str]:
        return {}

    def _require_key(self) -> None:
        if self.requires_key and not self.api_key:
            raise AuthenticationError(
                f"no API key for provider {self.name!r}: set the provider's "
                "environment variable (see spanstack_ai.config.PROVIDER_KEY_ENV)",
                provider=self.name,
            )

    def _call(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> TransportResponse:
        self._require_key()
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        try:
            response = self.transport(
                method,
                url,
                self._headers(),
                dict(body) if body is not None else None,
                timeout if timeout is not None else self.timeout,
            )
        except Exception as exc:  # transport-level failure: retryable, key-scrubbed
            raise error_for_status(
                self.name, 503, f"transport error: {exc}", secrets=[self.api_key]
            ) from exc
        if response.status >= 400:
            raise error_for_status(
                self.name,
                response.status,
                response.json if response.json is not None else response.text,
                secrets=[self.api_key],
            )
        return response

    def _json(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        response = self._call(method, path, body, timeout=timeout)
        if response.json is None:
            raise ProviderError(
                f"provider {self.name!r} returned a non-JSON response",
                provider=self.name,
                retryable=True,
            )
        return response.json

    def _stream_lines(
        self, path: str, body: Mapping[str, Any], *, timeout: float | None = None
    ) -> Iterator[str]:
        response = self._call("POST", path, body, timeout=timeout)
        if response.lines is not None:
            yield from response.lines
        elif response.text:
            yield from response.text.splitlines()


# --------------------------------------------------------------------------- #
# OpenAI + OpenAI-compatible family
# --------------------------------------------------------------------------- #
def _openai_message(message: Message) -> dict[str, Any]:
    if message.role == "tool":
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.text}
    if isinstance(message.content, str):
        out: dict[str, Any] = {"role": message.role, "content": message.content}
    else:
        parts: list[dict[str, Any]] = []
        for part in message.parts:
            if part.type == "image":
                parts.append({"type": "image_url", "image_url": {"url": part.data_uri()}})
            else:
                parts.append({"type": "text", "text": part.text or ""})
        out = {"role": message.role, "content": parts}
    if message.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
            }
            for tc in message.tool_calls
        ]
        if not out.get("content"):
            out["content"] = None
    if message.name:
        out["name"] = message.name
    return out


class OpenAICompatibleProvider(HttpProvider):
    """Generic OpenAI-compatible chat-completions adapter (also the base for
    OpenAI, Mistral, Groq, LM Studio, llama.cpp and Hugging Face router)."""

    name = "openai-compatible"
    default_base_url = "https://api.openai.com/v1"
    default_model = "gpt-4o-mini"
    embedding_model = "text-embedding-3-small"
    capabilities = Capabilities(
        streaming=True,
        tools=True,
        vision=True,
        embeddings=True,
        structured=True,
        image_generation=True,
        audio_stt=True,
        audio_tts=True,
    )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    # -- request building (separated so mapping is directly unit-testable) -- #
    def build_chat_body(self, request: ChatRequest, *, stream: bool = False) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": request.model or self.default_model,
            "messages": [_openai_message(m) for m in request.messages],
        }
        if stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.max_tokens is not None:
            body["max_tokens"] = request.max_tokens
        if request.stop:
            body["stop"] = request.stop
        if request.response_format:
            body["response_format"] = request.response_format
        tools = request.tool_definitions()
        if tools:
            body["tools"] = [{"type": "function", "function": t.to_dict()} for t in tools]
            if request.tool_choice:
                body["tool_choice"] = (
                    {"type": "function", "function": {"name": request.tool_choice}}
                    if request.tool_choice not in ("auto", "none", "required")
                    else request.tool_choice
                )
        return body

    def parse_chat_response(self, data: Mapping[str, Any]) -> ChatResponse:
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        tool_calls = [
            ToolCall(
                id=tc.get("id", ""),
                name=(tc.get("function") or {}).get("name", ""),
                arguments=_loads_maybe((tc.get("function") or {}).get("arguments")),
            )
            for tc in message.get("tool_calls") or []
        ]
        usage = data.get("usage") or {}
        return ChatResponse(
            text=message.get("content") or "",
            tool_calls=tool_calls,
            usage=Usage(
                prompt_tokens=usage.get("prompt_tokens", 0),
                completion_tokens=usage.get("completion_tokens", 0),
            ),
            model=data.get("model", self.default_model),
            provider=self.name,
            finish_reason=choice.get("finish_reason"),
            raw=data,
        )

    def chat(self, request: ChatRequest) -> ChatResponse:
        data = self._json(
            "POST", "/chat/completions", self.build_chat_body(request), timeout=request.timeout
        )
        return self.parse_chat_response(data)

    def chat_stream(self, request: ChatRequest) -> Iterator[StreamChunk]:
        lines = self._stream_lines(
            "/chat/completions", self.build_chat_body(request, stream=True), timeout=request.timeout
        )
        for event in parse_sse(lines):
            if not isinstance(event, Mapping):
                continue
            choice = (event.get("choices") or [{}])[0]
            delta = choice.get("delta") or {}
            tool_calls = [
                ToolCall(
                    id=tc.get("id", ""),
                    name=(tc.get("function") or {}).get("name", ""),
                    arguments=_loads_maybe((tc.get("function") or {}).get("arguments")),
                )
                for tc in delta.get("tool_calls") or []
                if (tc.get("function") or {}).get("name")
            ]
            usage = None
            if event.get("usage"):
                u = event["usage"]
                usage = Usage(
                    prompt_tokens=u.get("prompt_tokens", 0),
                    completion_tokens=u.get("completion_tokens", 0),
                )
            yield StreamChunk(
                delta=delta.get("content") or "",
                tool_calls=tool_calls,
                finish_reason=choice.get("finish_reason"),
                usage=usage,
                model=event.get("model", self.default_model),
                provider=self.name,
            )

    def embed(self, texts: Sequence[str], model: str | None = None) -> EmbeddingResult:
        if not self.capabilities.embeddings:
            raise self._unsupported("embeddings")
        use_model = model or self.embedding_model
        data = self._json("POST", "/embeddings", {"model": use_model, "input": list(texts)})
        items = sorted(data.get("data") or [], key=lambda d: d.get("index", 0))
        usage = data.get("usage") or {}
        return EmbeddingResult(
            vectors=[list(item.get("embedding") or []) for item in items],
            usage=Usage(embedding_tokens=usage.get("prompt_tokens", usage.get("total_tokens", 0))),
            model=data.get("model", use_model),
            provider=self.name,
        )

    def list_models(self) -> list[str]:
        data = self._json("GET", "/models")
        return [m.get("id", "") for m in data.get("data") or []]

    def generate_image(
        self, prompt: str, *, model: str | None = None, size: str | None = None, n: int = 1
    ) -> ImageResult:
        if not self.capabilities.image_generation:
            raise self._unsupported("image generation")
        body: dict[str, Any] = {"model": model or "gpt-image-1", "prompt": prompt, "n": n}
        if size:
            body["size"] = size
        data = self._json("POST", "/images/generations", body)
        images = [
            {"url": item.get("url"), "base64": item.get("b64_json")}
            for item in data.get("data") or []
        ]
        return ImageResult(images=images, model=body["model"], provider=self.name, raw=data)

    def transcribe(
        self, audio_base64: str, *, model: str | None = None, language: str | None = None
    ) -> AudioResult:
        """STT request mapping (JSON/base64 form; real APIs may need multipart,
        which the JSON transport does not carry — mapping-tested only)."""
        if not self.capabilities.audio_stt:
            raise self._unsupported("audio transcription (STT)")
        body: dict[str, Any] = {"model": model or "whisper-1", "audio_base64": audio_base64}
        if language:
            body["language"] = language
        data = self._json("POST", "/audio/transcriptions", body)
        return AudioResult(
            text=data.get("text", ""), model=body["model"], provider=self.name, raw=data
        )

    def synthesize(
        self, text: str, *, model: str | None = None, voice: str | None = None
    ) -> AudioResult:
        if not self.capabilities.audio_tts:
            raise self._unsupported("audio synthesis (TTS)")
        body = {"model": model or "tts-1", "input": text, "voice": voice or "alloy"}
        response = self._call("POST", "/audio/speech", body)
        data = response.json if isinstance(response.json, Mapping) else {}
        return AudioResult(
            audio_base64=data.get("audio_base64") or response.text or None,
            model=body["model"],
            provider=self.name,
            raw=data,
        )


class OpenAIProvider(OpenAICompatibleProvider):
    name = "openai"


class MistralProvider(OpenAICompatibleProvider):
    name = "mistral"
    default_base_url = "https://api.mistral.ai/v1"
    default_model = "mistral-small-latest"
    embedding_model = "mistral-embed"
    capabilities = Capabilities(
        streaming=True, tools=True, vision=True, embeddings=True, structured=True
    )


class GroqProvider(OpenAICompatibleProvider):
    name = "groq"
    default_base_url = "https://api.groq.com/openai/v1"
    default_model = "llama-3.3-70b-versatile"
    capabilities = Capabilities(
        streaming=True, tools=True, vision=True, embeddings=False, structured=True, audio_stt=True
    )


class LMStudioProvider(OpenAICompatibleProvider):
    """Local LM Studio server (OpenAI-compatible, no key)."""

    name = "lmstudio"
    default_base_url = "http://localhost:1234/v1"
    default_model = "local-model"
    embedding_model = "local-embedding-model"
    requires_key = False
    capabilities = Capabilities(
        streaming=True, tools=True, vision=True, embeddings=True, structured=True
    )


class LlamaCppProvider(OpenAICompatibleProvider):
    """Local llama.cpp server (OpenAI-compatible, no key by default)."""

    name = "llamacpp"
    default_base_url = "http://localhost:8080/v1"
    default_model = "local-model"
    embedding_model = "local-embedding-model"
    requires_key = False
    capabilities = Capabilities(streaming=True, tools=True, embeddings=True, structured=True)


class HuggingFaceProvider(OpenAICompatibleProvider):
    """Hugging Face Inference router (OpenAI-compatible chat completions)."""

    name = "huggingface"
    default_base_url = "https://router.huggingface.co/v1"
    default_model = "meta-llama/Llama-3.1-8B-Instruct"
    embedding_model = "sentence-transformers/all-MiniLM-L6-v2"
    capabilities = Capabilities(streaming=True, tools=True, embeddings=True, structured=True)


# --------------------------------------------------------------------------- #
# Anthropic
# --------------------------------------------------------------------------- #
class AnthropicProvider(HttpProvider):
    name = "anthropic"
    default_base_url = "https://api.anthropic.com"
    default_model = "claude-sonnet-4-5"
    capabilities = Capabilities(
        streaming=True, tools=True, vision=True, embeddings=False, structured=True
    )

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key or "", "anthropic-version": "2023-06-01"}

    def build_chat_body(self, request: ChatRequest, *, stream: bool = False) -> dict[str, Any]:
        system = "\n\n".join(m.text for m in request.messages if m.role == "system")
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == "system":
                continue
            if message.role == "tool":
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": message.tool_call_id,
                                "content": message.text,
                            }
                        ],
                    }
                )
                continue
            blocks: list[dict[str, Any]] = []
            for part in message.parts:
                if part.type == "image":
                    if part.image_base64:
                        blocks.append(
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": part.media_type,
                                    "data": part.image_base64,
                                },
                            }
                        )
                    else:
                        blocks.append(
                            {"type": "image", "source": {"type": "url", "url": part.image_url}}
                        )
                elif part.text:
                    blocks.append({"type": "text", "text": part.text})
            for tc in message.tool_calls:
                blocks.append(
                    {"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments}
                )
            messages.append({"role": message.role, "content": blocks})
        body: dict[str, Any] = {
            "model": request.model or self.default_model,
            "max_tokens": request.max_tokens or 1024,
            "messages": messages,
        }
        if system:
            body["system"] = system
        if stream:
            body["stream"] = True
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.stop:
            body["stop_sequences"] = request.stop
        tools = request.tool_definitions()
        if tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in tools
            ]
        return body

    def parse_chat_response(self, data: Mapping[str, Any]) -> ChatResponse:
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in data.get("content") or []:
            if block.get("type") == "text":
                text_parts.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=block.get("id", ""),
                        name=block.get("name", ""),
                        arguments=block.get("input") or {},
                    )
                )
        usage = data.get("usage") or {}
        stop = data.get("stop_reason")
        finish = {"end_turn": "stop", "tool_use": "tool_calls", "max_tokens": "length"}.get(
            str(stop), stop
        )
        return ChatResponse(
            text="".join(text_parts),
            tool_calls=tool_calls,
            usage=Usage(
                prompt_tokens=usage.get("input_tokens", 0),
                completion_tokens=usage.get("output_tokens", 0),
            ),
            model=data.get("model", self.default_model),
            provider=self.name,
            finish_reason=finish,
            raw=data,
        )

    def chat(self, request: ChatRequest) -> ChatResponse:
        data = self._json(
            "POST", "/v1/messages", self.build_chat_body(request), timeout=request.timeout
        )
        return self.parse_chat_response(data)

    def chat_stream(self, request: ChatRequest) -> Iterator[StreamChunk]:
        lines = self._stream_lines(
            "/v1/messages", self.build_chat_body(request, stream=True), timeout=request.timeout
        )
        prompt_tokens = 0
        for event in parse_sse(lines):
            if not isinstance(event, Mapping):
                continue
            kind = event.get("type")
            if kind == "message_start":
                usage = (event.get("message") or {}).get("usage") or {}
                prompt_tokens = usage.get("input_tokens", 0)
            elif kind == "content_block_delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "text_delta":
                    yield StreamChunk(
                        delta=delta.get("text", ""), provider=self.name, model=self.default_model
                    )
            elif kind == "message_delta":
                usage = event.get("usage") or {}
                stop = (event.get("delta") or {}).get("stop_reason")
                yield StreamChunk(
                    finish_reason={"end_turn": "stop", "tool_use": "tool_calls"}.get(
                        str(stop), stop
                    ),
                    usage=Usage(
                        prompt_tokens=prompt_tokens, completion_tokens=usage.get("output_tokens", 0)
                    ),
                    provider=self.name,
                    model=self.default_model,
                )

    def embed(self, texts: Sequence[str], model: str | None = None) -> EmbeddingResult:
        raise self._unsupported("embeddings (use a dedicated embedding provider)")

    def list_models(self) -> list[str]:
        data = self._json("GET", "/v1/models")
        return [m.get("id", "") for m in data.get("data") or []]


# --------------------------------------------------------------------------- #
# Gemini
# --------------------------------------------------------------------------- #
class GeminiProvider(HttpProvider):
    name = "gemini"
    default_base_url = "https://generativelanguage.googleapis.com/v1beta"
    default_model = "gemini-2.5-flash"
    embedding_model = "text-embedding-004"
    capabilities = Capabilities(
        streaming=True, tools=True, vision=True, embeddings=True, structured=True
    )

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key or ""}

    def build_chat_body(self, request: ChatRequest) -> dict[str, Any]:
        system = "\n\n".join(m.text for m in request.messages if m.role == "system")
        contents: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == "system":
                continue
            if message.role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": message.name or "",
                                    "response": {"result": message.text},
                                }
                            }
                        ],
                    }
                )
                continue
            parts: list[dict[str, Any]] = []
            for part in message.parts:
                if part.type == "image":
                    if part.image_base64:
                        parts.append(
                            {"inlineData": {"mimeType": part.media_type, "data": part.image_base64}}
                        )
                    else:
                        parts.append(
                            {"fileData": {"mimeType": part.media_type, "fileUri": part.image_url}}
                        )
                elif part.text:
                    parts.append({"text": part.text})
            for tc in message.tool_calls:
                parts.append({"functionCall": {"name": tc.name, "args": tc.arguments}})
            role = "model" if message.role == "assistant" else "user"
            contents.append({"role": role, "parts": parts})
        body: dict[str, Any] = {"contents": contents}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        generation: dict[str, Any] = {}
        if request.temperature is not None:
            generation["temperature"] = request.temperature
        if request.max_tokens is not None:
            generation["maxOutputTokens"] = request.max_tokens
        if request.stop:
            generation["stopSequences"] = request.stop
        if request.response_format and request.response_format.get("type") == "json_object":
            generation["responseMimeType"] = "application/json"
        if generation:
            body["generationConfig"] = generation
        tools = request.tool_definitions()
        if tools:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {"name": t.name, "description": t.description, "parameters": t.parameters}
                        for t in tools
                    ]
                }
            ]
        return body

    def parse_chat_response(
        self, data: Mapping[str, Any], model: str | None = None
    ) -> ChatResponse:
        candidate = (data.get("candidates") or [{}])[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for part in parts:
            if "text" in part:
                text_parts.append(part["text"])
            elif "functionCall" in part:
                call = part["functionCall"]
                tool_calls.append(
                    ToolCall(
                        id=call.get("id", call.get("name", "")),
                        name=call.get("name", ""),
                        arguments=call.get("args") or {},
                    )
                )
        usage = data.get("usageMetadata") or {}
        finish = candidate.get("finishReason")
        return ChatResponse(
            text="".join(text_parts),
            tool_calls=tool_calls,
            usage=Usage(
                prompt_tokens=usage.get("promptTokenCount", 0),
                completion_tokens=usage.get("candidatesTokenCount", 0),
            ),
            model=model or self.default_model,
            provider=self.name,
            finish_reason="tool_calls"
            if tool_calls
            else (finish.lower() if isinstance(finish, str) else finish),
            raw=data,
        )

    def chat(self, request: ChatRequest) -> ChatResponse:
        model = request.model or self.default_model
        data = self._json(
            "POST",
            f"/models/{model}:generateContent",
            self.build_chat_body(request),
            timeout=request.timeout,
        )
        return self.parse_chat_response(data, model)

    def chat_stream(self, request: ChatRequest) -> Iterator[StreamChunk]:
        model = request.model or self.default_model
        lines = self._stream_lines(
            f"/models/{model}:streamGenerateContent?alt=sse",
            self.build_chat_body(request),
            timeout=request.timeout,
        )
        for event in parse_sse(lines):
            if not isinstance(event, Mapping):
                continue
            parsed = self.parse_chat_response(event, model)
            yield StreamChunk(
                delta=parsed.text,
                tool_calls=parsed.tool_calls,
                finish_reason=parsed.finish_reason,
                usage=parsed.usage if parsed.usage.total_tokens else None,
                model=model,
                provider=self.name,
            )

    def embed(self, texts: Sequence[str], model: str | None = None) -> EmbeddingResult:
        use_model = model or self.embedding_model
        body = {
            "requests": [
                {"model": f"models/{use_model}", "content": {"parts": [{"text": t}]}} for t in texts
            ]
        }
        data = self._json("POST", f"/models/{use_model}:batchEmbedContents", body)
        vectors = [list(e.get("values") or []) for e in data.get("embeddings") or []]
        return EmbeddingResult(vectors=vectors, model=use_model, provider=self.name)

    def list_models(self) -> list[str]:
        data = self._json("GET", "/models")
        return [str(m.get("name", "")).removeprefix("models/") for m in data.get("models") or []]


# --------------------------------------------------------------------------- #
# Cohere
# --------------------------------------------------------------------------- #
class CohereProvider(HttpProvider):
    name = "cohere"
    default_base_url = "https://api.cohere.com"
    default_model = "command-a-03-2025"
    embedding_model = "embed-english-v3.0"
    capabilities = Capabilities(streaming=True, tools=True, embeddings=True, structured=True)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def build_chat_body(self, request: ChatRequest, *, stream: bool = False) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == "tool":
                messages.append(
                    {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.text}
                )
                continue
            entry: dict[str, Any] = {"role": message.role, "content": message.text}
            if message.tool_calls:
                entry["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                    }
                    for tc in message.tool_calls
                ]
                entry["content"] = message.text or ""
            messages.append(entry)
        body: dict[str, Any] = {"model": request.model or self.default_model, "messages": messages}
        if stream:
            body["stream"] = True
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.max_tokens is not None:
            body["max_tokens"] = request.max_tokens
        tools = request.tool_definitions()
        if tools:
            body["tools"] = [{"type": "function", "function": t.to_dict()} for t in tools]
        return body

    def parse_chat_response(self, data: Mapping[str, Any]) -> ChatResponse:
        message = data.get("message") or {}
        content = message.get("content") or []
        if isinstance(content, str):
            text = content
        else:
            text = "".join(
                part.get("text", "")
                for part in content
                if isinstance(part, Mapping) and part.get("type") == "text"
            )
        tool_calls = [
            ToolCall(
                id=tc.get("id", ""),
                name=(tc.get("function") or {}).get("name", ""),
                arguments=_loads_maybe((tc.get("function") or {}).get("arguments")),
            )
            for tc in message.get("tool_calls") or []
        ]
        tokens = (data.get("usage") or {}).get("tokens") or {}
        return ChatResponse(
            text=text,
            tool_calls=tool_calls,
            usage=Usage(
                prompt_tokens=tokens.get("input_tokens", 0),
                completion_tokens=tokens.get("output_tokens", 0),
            ),
            model=self.default_model,
            provider=self.name,
            finish_reason=data.get("finish_reason"),
            raw=data,
        )

    def chat(self, request: ChatRequest) -> ChatResponse:
        data = self._json(
            "POST", "/v2/chat", self.build_chat_body(request), timeout=request.timeout
        )
        return self.parse_chat_response(data)

    def chat_stream(self, request: ChatRequest) -> Iterator[StreamChunk]:
        lines = self._stream_lines(
            "/v2/chat", self.build_chat_body(request, stream=True), timeout=request.timeout
        )
        for event in parse_sse(lines):
            if not isinstance(event, Mapping):
                continue
            if event.get("type") == "content-delta":
                delta = ((event.get("delta") or {}).get("message") or {}).get("content") or {}
                yield StreamChunk(
                    delta=delta.get("text", ""), provider=self.name, model=self.default_model
                )
            elif event.get("type") == "message-end":
                delta = event.get("delta") or {}
                tokens = ((delta.get("usage") or {}).get("tokens")) or {}
                yield StreamChunk(
                    finish_reason=delta.get("finish_reason"),
                    usage=Usage(
                        prompt_tokens=tokens.get("input_tokens", 0),
                        completion_tokens=tokens.get("output_tokens", 0),
                    ),
                    provider=self.name,
                    model=self.default_model,
                )

    def embed(self, texts: Sequence[str], model: str | None = None) -> EmbeddingResult:
        use_model = model or self.embedding_model
        data = self._json(
            "POST",
            "/v2/embed",
            {
                "model": use_model,
                "texts": list(texts),
                "input_type": "search_document",
                "embedding_types": ["float"],
            },
        )
        floats = (data.get("embeddings") or {}).get("float") or []
        return EmbeddingResult(
            vectors=[list(v) for v in floats], model=use_model, provider=self.name
        )

    def list_models(self) -> list[str]:
        data = self._json("GET", "/v1/models")
        return [m.get("name", "") for m in data.get("models") or []]


# --------------------------------------------------------------------------- #
# Ollama (local, NDJSON streaming)
# --------------------------------------------------------------------------- #
class OllamaProvider(HttpProvider):
    name = "ollama"
    default_base_url = "http://localhost:11434"
    default_model = "llama3.1"
    embedding_model = "nomic-embed-text"
    requires_key = False
    capabilities = Capabilities(
        streaming=True, tools=True, vision=True, embeddings=True, structured=True
    )

    def build_chat_body(self, request: ChatRequest, *, stream: bool = False) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            entry: dict[str, Any] = {"role": message.role, "content": message.text}
            images = [p.image_base64 for p in message.parts if p.type == "image" and p.image_base64]
            if images:
                entry["images"] = images
            if message.tool_calls:
                entry["tool_calls"] = [
                    {"function": {"name": tc.name, "arguments": tc.arguments}}
                    for tc in message.tool_calls
                ]
            messages.append(entry)
        body: dict[str, Any] = {
            "model": request.model or self.default_model,
            "messages": messages,
            "stream": stream,
        }
        options: dict[str, Any] = {}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.max_tokens is not None:
            options["num_predict"] = request.max_tokens
        if options:
            body["options"] = options
        tools = request.tool_definitions()
        if tools:
            body["tools"] = [{"type": "function", "function": t.to_dict()} for t in tools]
        return body

    def parse_chat_response(self, data: Mapping[str, Any]) -> ChatResponse:
        message = data.get("message") or {}
        tool_calls = [
            ToolCall(
                id=tc.get("id", (tc.get("function") or {}).get("name", "")),
                name=(tc.get("function") or {}).get("name", ""),
                arguments=_loads_maybe((tc.get("function") or {}).get("arguments")),
            )
            for tc in message.get("tool_calls") or []
        ]
        return ChatResponse(
            text=message.get("content") or "",
            tool_calls=tool_calls,
            usage=Usage(
                prompt_tokens=data.get("prompt_eval_count", 0),
                completion_tokens=data.get("eval_count", 0),
            ),
            model=data.get("model", self.default_model),
            provider=self.name,
            finish_reason="tool_calls"
            if tool_calls
            else ("stop" if data.get("done") else data.get("done_reason")),
            raw=data,
        )

    def chat(self, request: ChatRequest) -> ChatResponse:
        data = self._json(
            "POST", "/api/chat", self.build_chat_body(request), timeout=request.timeout
        )
        return self.parse_chat_response(data)

    def chat_stream(self, request: ChatRequest) -> Iterator[StreamChunk]:
        lines = self._stream_lines(
            "/api/chat", self.build_chat_body(request, stream=True), timeout=request.timeout
        )
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            parsed = self.parse_chat_response(event)
            yield StreamChunk(
                delta=parsed.text,
                tool_calls=parsed.tool_calls,
                finish_reason=parsed.finish_reason if event.get("done") else None,
                usage=parsed.usage if event.get("done") else None,
                model=parsed.model,
                provider=self.name,
            )

    def embed(self, texts: Sequence[str], model: str | None = None) -> EmbeddingResult:
        use_model = model or self.embedding_model
        data = self._json("POST", "/api/embed", {"model": use_model, "input": list(texts)})
        return EmbeddingResult(
            vectors=[list(v) for v in data.get("embeddings") or []],
            usage=Usage(embedding_tokens=data.get("prompt_eval_count", 0)),
            model=use_model,
            provider=self.name,
        )

    def list_models(self) -> list[str]:
        data = self._json("GET", "/api/tags")
        return [m.get("name", "") for m in data.get("models") or []]
