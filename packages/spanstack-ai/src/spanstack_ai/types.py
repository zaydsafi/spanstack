"""Core types, provider protocol and transport interface for spanstack-ai.

Transport contract (injectable everywhere; tests use mocks, never network)::

    transport(method, url, headers, json_body, timeout) -> TransportResponse

``TransportResponse.lines`` carries raw text lines for streaming responses
(SSE ``data: ...`` lines or NDJSON lines, depending on the provider).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from spanstack_ai.security import mask_secret, scrub_secrets

ROLES = ("system", "user", "assistant", "tool")


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class AIError(Exception):
    """Typed provider/client error. Never contains an API key."""

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        status: int | None = None,
        retryable: bool = False,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.status = status
        self.retryable = retryable
        self.code = code

    def __repr__(self) -> str:  # message is scrubbed at construction sites
        return (
            f"{type(self).__name__}({self.message!r}, provider={self.provider!r}, "
            f"status={self.status!r}, retryable={self.retryable!r})"
        )


class AuthenticationError(AIError):
    """401/403 or missing key: non-retryable."""


class RateLimitError(AIError):
    """429 (provider) or local token-bucket exhaustion: retryable."""

    def __init__(self, message: str, **kw: Any) -> None:
        kw.setdefault("retryable", True)
        super().__init__(message, **kw)


class ProviderError(AIError):
    """5xx / transport / malformed-response errors (retryable when transient)."""


class CapabilityError(AIError):
    """The provider does not support the requested capability."""


class BudgetExceeded(AIError):
    """Daily budget cap reached: hard stop, non-retryable."""


class QuotaExceeded(AIError):
    """Per-user quota hook denied the request."""


class StructuredOutputError(AIError):
    """Model output could not be parsed/validated after repair attempts."""

    def __init__(self, message: str, *, errors: Sequence[str] = (), **kw: Any) -> None:
        super().__init__(message, **kw)
        self.errors = list(errors)


class PermissionDenied(AIError):
    """Tool/RAG permission or human-approval denial."""


class ToolError(AIError):
    """A tool handler failed or was called with invalid arguments."""


def error_for_status(
    provider: str, status: int, body: Any, *, secrets: Iterable[str | None] = ()
) -> AIError:
    """Map an HTTP status + error body to a typed, key-scrubbed AIError."""
    message = _extract_error_message(body) or f"HTTP {status}"
    message = scrub_secrets(message, secrets)
    if status in (401, 403):
        return AuthenticationError(message, provider=provider, status=status)
    if status == 429:
        return RateLimitError(message, provider=provider, status=status)
    if status >= 500:
        return ProviderError(message, provider=provider, status=status, retryable=True)
    return ProviderError(message, provider=provider, status=status, retryable=False)


def _extract_error_message(body: Any) -> str | None:
    if isinstance(body, Mapping):
        err = body.get("error", body)
        if isinstance(err, Mapping):
            for key in ("message", "detail", "type", "code"):
                if err.get(key):
                    return str(err[key])
        elif isinstance(err, str):
            return err
        if body.get("message"):
            return str(body["message"])
    if isinstance(body, str) and body.strip():
        return body.strip()[:500]
    return None


# --------------------------------------------------------------------------- #
# Messages / requests / responses
# --------------------------------------------------------------------------- #
@dataclass
class ContentPart:
    """One content part: text, or an image by URL or base64 payload."""

    type: str = "text"  # "text" | "image"
    text: str | None = None
    image_url: str | None = None
    image_base64: str | None = None
    media_type: str = "image/png"

    @classmethod
    def text_part(cls, text: str) -> ContentPart:
        return cls(type="text", text=text)

    @classmethod
    def image(
        cls, *, url: str | None = None, base64: str | None = None, media_type: str = "image/png"
    ) -> ContentPart:
        if not url and not base64:
            raise ValueError("image part needs url or base64")
        return cls(type="image", image_url=url, image_base64=base64, media_type=media_type)

    def data_uri(self) -> str:
        if self.image_url:
            return self.image_url
        return f"data:{self.media_type};base64,{self.image_base64}"


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class Message:
    role: str
    content: str | list[ContentPart] = ""
    name: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"invalid role {self.role!r}; expected one of {ROLES}")

    @property
    def text(self) -> str:
        if isinstance(self.content, str):
            return self.content
        return "".join(p.text or "" for p in self.content if p.type == "text")

    @property
    def parts(self) -> list[ContentPart]:
        if isinstance(self.content, str):
            return [ContentPart.text_part(self.content)] if self.content else []
        return list(self.content)

    @classmethod
    def system(cls, text: str) -> Message:
        return cls("system", text)

    @classmethod
    def user(cls, content: str | list[ContentPart]) -> Message:
        return cls("user", content)

    @classmethod
    def assistant(cls, text: str = "", tool_calls: Sequence[ToolCall] = ()) -> Message:
        return cls("assistant", text, tool_calls=list(tool_calls))

    @classmethod
    def tool(cls, tool_call_id: str, content: str, name: str | None = None) -> Message:
        return cls("tool", content, name=name, tool_call_id=tool_call_id)


def coerce_messages(
    messages: str | Message | Sequence[Message | Mapping[str, Any]],
) -> list[Message]:
    if isinstance(messages, str):
        return [Message.user(messages)]
    if isinstance(messages, Message):
        return [messages]
    out: list[Message] = []
    for item in messages:
        if isinstance(item, Message):
            out.append(item)
        elif isinstance(item, Mapping):
            out.append(
                Message(
                    role=str(item["role"]),
                    content=item.get("content", ""),
                    name=item.get("name"),
                    tool_call_id=item.get("tool_call_id"),
                )
            )
        else:
            raise TypeError(f"cannot coerce {type(item).__name__} to Message")
    return out


@dataclass
class ToolDefinition:
    """Provider-neutral tool definition (JSON-schema parameters)."""

    name: str
    description: str = ""
    parameters: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


def normalize_tool(tool: Any) -> ToolDefinition:
    """Accept a ToolDefinition, a tools.Tool, or a plain dict (either shape)."""
    if isinstance(tool, ToolDefinition):
        return tool
    if hasattr(tool, "definition"):  # spanstack_ai.tools.Tool
        return normalize_tool(tool.definition)
    if isinstance(tool, Mapping):
        fn = tool.get("function", tool)  # OpenAI {"type":"function","function":{...}}
        return ToolDefinition(
            name=str(fn["name"]),
            description=str(fn.get("description", "")),
            parameters=dict(
                fn.get("parameters")
                or fn.get("input_schema")
                or {"type": "object", "properties": {}}
            ),
        )
    raise TypeError(f"cannot normalize tool {tool!r}")


@dataclass
class ChatRequest:
    messages: list[Message]
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    tools: list[Any] = field(default_factory=list)
    tool_choice: str | None = None  # "auto" | "none" | tool name
    response_format: dict[str, Any] | None = None  # e.g. {"type": "json_object"}
    stop: list[str] = field(default_factory=list)
    user_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    timeout: float | None = None

    def tool_definitions(self) -> list[ToolDefinition]:
        return [normalize_tool(t) for t in self.tools]


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    embedding_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens + self.embedding_tokens

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
            self.embedding_tokens + other.embedding_tokens,
        )


@dataclass
class ChatResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    provider: str = ""
    finish_reason: str | None = None
    raw: Any = None


@dataclass
class StreamChunk:
    delta: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    usage: Usage | None = None
    model: str = ""
    provider: str = ""


@dataclass
class EmbeddingResult:
    vectors: list[list[float]]
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    provider: str = ""


@dataclass
class ImageResult:
    images: list[dict[str, Any]]  # {"url": ...} and/or {"base64": ...}
    model: str = ""
    provider: str = ""
    raw: Any = None


@dataclass
class AudioResult:
    text: str | None = None  # STT transcript
    audio_base64: str | None = None  # TTS payload
    model: str = ""
    provider: str = ""
    raw: Any = None


@dataclass(frozen=True)
class Capabilities:
    streaming: bool = True
    tools: bool = False
    vision: bool = False
    embeddings: bool = False
    structured: bool = False
    image_generation: bool = False
    audio_stt: bool = False
    audio_tts: bool = False


# --------------------------------------------------------------------------- #
# Transport
# --------------------------------------------------------------------------- #
@dataclass
class TransportResponse:
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    json: Any = None
    text: str = ""
    lines: Iterable[str] | None = None  # raw streaming lines (SSE / NDJSON)


@runtime_checkable
class Transport(Protocol):
    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        json_body: Mapping[str, Any] | None,
        timeout: float | None,
    ) -> TransportResponse: ...


class UrllibTransport:
    """Default stdlib transport. Real network I/O; never used in tests."""

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        json_body: Mapping[str, Any] | None,
        timeout: float | None,
    ) -> TransportResponse:
        data = json.dumps(json_body).encode() if json_body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        for key, value in headers.items():
            request.add_header(key, value)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            response = urllib.request.urlopen(request, timeout=timeout or 60)  # noqa: S310
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            return TransportResponse(
                status=exc.code, headers=dict(exc.headers or {}), json=_maybe_json(body), text=body
            )
        content_type = response.headers.get("Content-Type", "")
        if "text/event-stream" in content_type or "ndjson" in content_type:
            lines = (line.decode("utf-8", "replace").rstrip("\n") for line in response)
            return TransportResponse(
                status=response.status, headers=dict(response.headers), lines=lines
            )
        body = response.read().decode("utf-8", "replace")
        return TransportResponse(
            status=response.status,
            headers=dict(response.headers),
            json=_maybe_json(body),
            text=body,
        )


def _maybe_json(body: str) -> Any:
    try:
        return json.loads(body)
    except (ValueError, TypeError):
        return None


def parse_sse(lines: Iterable[str]) -> Iterator[Any]:
    """Yield parsed JSON payloads from SSE ``data:`` lines (skips [DONE])."""
    for line in lines:
        line = line.strip()
        if not line or line.startswith(":") or line.startswith("event:"):
            continue
        if line.startswith("data:"):
            payload = line[5:].strip()
            if payload == "[DONE]":
                return
            try:
                yield json.loads(payload)
            except ValueError:
                continue


# --------------------------------------------------------------------------- #
# Provider protocol / base
# --------------------------------------------------------------------------- #
@runtime_checkable
class Provider(Protocol):
    name: str
    capabilities: Capabilities
    default_model: str

    def chat(self, request: ChatRequest) -> ChatResponse: ...
    def chat_stream(self, request: ChatRequest) -> Iterator[StreamChunk]: ...
    def embed(self, texts: Sequence[str], model: str | None = None) -> EmbeddingResult: ...
    def list_models(self) -> list[str]: ...


class BaseProvider:
    """Convenience base: unsupported capabilities raise CapabilityError."""

    name = "base"
    capabilities = Capabilities()
    default_model = ""

    def _unsupported(self, what: str) -> CapabilityError:
        return CapabilityError(
            f"provider {self.name!r} does not support {what}", provider=self.name
        )

    def chat(self, request: ChatRequest) -> ChatResponse:
        raise self._unsupported("chat")

    def chat_stream(self, request: ChatRequest) -> Iterator[StreamChunk]:
        if not self.capabilities.streaming:
            raise self._unsupported("streaming")
        response = self.chat(request)
        yield StreamChunk(
            delta=response.text,
            tool_calls=response.tool_calls,
            finish_reason=response.finish_reason,
            usage=response.usage,
            model=response.model,
            provider=self.name,
        )

    def embed(self, texts: Sequence[str], model: str | None = None) -> EmbeddingResult:
        raise self._unsupported("embeddings")

    def list_models(self) -> list[str]:
        return [self.default_model] if self.default_model else []

    def generate_image(
        self, prompt: str, *, model: str | None = None, size: str | None = None, n: int = 1
    ) -> ImageResult:
        raise self._unsupported("image generation")

    def transcribe(
        self, audio_base64: str, *, model: str | None = None, language: str | None = None
    ) -> AudioResult:
        raise self._unsupported("audio transcription (STT)")

    def synthesize(
        self, text: str, *, model: str | None = None, voice: str | None = None
    ) -> AudioResult:
        raise self._unsupported("audio synthesis (TTS)")

    def __repr__(self) -> str:
        return f"{type(self).__name__}(name={self.name!r}, model={self.default_model!r})"


def masked_key_repr(api_key: str | None) -> str:
    return mask_secret(api_key) or "(none)"
