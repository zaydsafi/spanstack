"""LocalProvider: a deterministic, offline stand-in — NOT a real model.

It exists so applications, RAG pipelines, agents and tests can run end to end
with no API key and no network:

- Chat is extractive/templated: when the prompt carries delimited context
  (``<<<UNTRUSTED_CONTEXT>>>`` ... ``<<<END_UNTRUSTED_CONTEXT>>>``, as built by
  the RAG pipeline) it answers by picking the context sentences/blocks that
  overlap the question most, preserving ``[n]`` citation markers. Without
  context it echoes deterministically and says plainly that it is not a model.
- Embeddings are a hashed token-overlap projection (normalized), so texts
  sharing vocabulary land near each other. Not learned semantics.
- Tool calls can be scripted (``script=[...]`` queue) for agent tests.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import deque
from collections.abc import Iterator, Sequence
from typing import Any

from spanstack_ai.security import UNTRUSTED_END, UNTRUSTED_START
from spanstack_ai.types import (
    BaseProvider,
    Capabilities,
    ChatRequest,
    ChatResponse,
    EmbeddingResult,
    StreamChunk,
    ToolCall,
    Usage,
)

_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_STOPWORDS = frozenset(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "what",
        "which",
        "who",
        "whom",
        "when",
        "where",
        "why",
        "how",
        "do",
        "does",
        "did",
        "can",
        "could",
        "should",
        "would",
        "i",
        "you",
        "he",
        "she",
        "we",
        "they",
        "me",
        "him",
        "her",
        "us",
        "them",
        "my",
        "your",
        "his",
        "our",
        "their",
        "on",
        "at",
        "for",
        "with",
        "as",
        "by",
        "from",
        "not",
        "no",
        "yes",
        "if",
        "then",
        "than",
        "so",
        "such",
        "into",
        "about",
        "over",
        "under",
    ]
)


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text)]


def content_tokens(text: str) -> set[str]:
    return {t for t in tokenize(text) if t not in _STOPWORDS and len(t) > 1}


def estimate_tokens(text: str) -> int:
    """Rough estimate (~4 chars/token for English); documented approximation."""
    return max(1, math.ceil(len(text) / 4)) if text else 0


class LocalProvider(BaseProvider):
    name = "local"
    default_model = "local-extractive-1"
    capabilities = Capabilities(
        streaming=True, tools=True, vision=False, embeddings=True, structured=True
    )

    def __init__(
        self,
        *,
        model: str | None = None,
        embedding_dim: int = 256,
        script: Sequence[ChatResponse | str | Sequence[ToolCall]] | None = None,
        max_answer_sentences: int = 3,
    ) -> None:
        self.default_model = model or self.default_model
        self.embedding_dim = embedding_dim
        self.max_answer_sentences = max_answer_sentences
        self._script: deque[ChatResponse | str | Sequence[ToolCall]] = deque(script or [])
        self.requests: list[ChatRequest] = []  # inspection hook for tests/apps

    def queue(self, item: ChatResponse | str | Sequence[ToolCall]) -> None:
        """Queue a scripted next response (text, tool calls, or full response)."""
        self._script.append(item)

    # ------------------------------------------------------------------ #
    def chat(self, request: ChatRequest) -> ChatResponse:
        self.requests.append(request)
        prompt_text = "\n".join(m.text for m in request.messages)
        if self._script:
            item = self._script.popleft()
            if isinstance(item, ChatResponse):
                item.provider = item.provider or self.name
                item.model = item.model or (request.model or self.default_model)
                return item
            if isinstance(item, str):
                text, tool_calls = item, []
            else:
                text, tool_calls = "", list(item)
            return ChatResponse(
                text=text,
                tool_calls=tool_calls,
                usage=Usage(
                    prompt_tokens=estimate_tokens(prompt_text),
                    completion_tokens=estimate_tokens(text),
                ),
                model=request.model or self.default_model,
                provider=self.name,
                finish_reason="tool_calls" if tool_calls else "stop",
            )

        last_user = next((m.text for m in reversed(request.messages) if m.role == "user"), "")
        text = self._answer(last_user)
        return ChatResponse(
            text=text,
            usage=Usage(
                prompt_tokens=estimate_tokens(prompt_text), completion_tokens=estimate_tokens(text)
            ),
            model=request.model or self.default_model,
            provider=self.name,
            finish_reason="stop",
        )

    def _answer(self, prompt: str) -> str:
        if UNTRUSTED_START in prompt and UNTRUSTED_END in prompt:
            context = prompt.split(UNTRUSTED_START, 1)[1].split(UNTRUSTED_END, 1)[0]
            after = prompt.split(UNTRUSTED_END, 1)[1]
            question = (
                re.sub(r"^\s*question\s*:", "", after.strip(), flags=re.IGNORECASE).strip()
                or prompt
            )
            answer = self._extractive(context, question)
            if answer:
                return answer
            return (
                "I could not find relevant information in the provided "
                "context to answer that question."
            )
        cleaned = " ".join(prompt.split())
        return f"[local deterministic provider — not a real model] Echo: {cleaned[:500]}"

    def _extractive(self, context: str, question: str) -> str:
        q_tokens = content_tokens(question)
        if not q_tokens:
            return ""
        # Numbered citation blocks: "[1] (source: x)\n<text>" ...
        blocks = re.findall(
            r"\[(\d+)\][^\n]*\n(.*?)(?=\n\[\d+\][^\n]*\n|\Z)", context.strip(), flags=re.DOTALL
        )
        candidates: list[tuple[float, int, str, str | None]] = []
        if blocks:
            for order, (num, block_text) in enumerate(blocks):
                for sentence in _split_sentences(block_text):
                    score = _overlap(sentence, q_tokens)
                    if score > 0:
                        candidates.append((score, order, sentence, num))
        else:
            for order, sentence in enumerate(_split_sentences(context)):
                score = _overlap(sentence, q_tokens)
                if score > 0:
                    candidates.append((score, order, sentence, None))
        if not candidates:
            return ""
        candidates.sort(key=lambda c: (-c[0], c[1]))
        picked = sorted(candidates[: self.max_answer_sentences], key=lambda c: c[1])
        parts = []
        for _score, _order, sentence, num in picked:
            sentence = sentence.strip()
            if num and f"[{num}]" not in sentence:
                sentence = f"{sentence} [{num}]"
            parts.append(sentence)
        return " ".join(parts)

    def chat_stream(self, request: ChatRequest) -> Iterator[StreamChunk]:
        response = self.chat(request)
        words = response.text.split(" ")
        for i, word in enumerate(words):
            delta = word if i == 0 else f" {word}"
            if delta:
                yield StreamChunk(delta=delta, model=response.model, provider=self.name)
        yield StreamChunk(
            tool_calls=response.tool_calls,
            finish_reason=response.finish_reason,
            usage=response.usage,
            model=response.model,
            provider=self.name,
        )

    def embed(self, texts: Sequence[str], model: str | None = None) -> EmbeddingResult:
        vectors = [self._embed_one(t) for t in texts]
        return EmbeddingResult(
            vectors=vectors,
            usage=Usage(embedding_tokens=sum(estimate_tokens(t) for t in texts)),
            model=model or self.default_model,
            provider=self.name,
        )

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.embedding_dim
        tokens = tokenize(text)
        features: list[tuple[str, float]] = [(t, 1.0) for t in tokens]
        features += [(f"{a} {b}", 0.5) for a, b in zip(tokens, tokens[1:], strict=False)]
        for feature, weight in features:
            digest = hashlib.sha256(feature.encode()).digest()
            index = int.from_bytes(digest[:4], "big") % self.embedding_dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[index] += sign * weight
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0:
            return vector
        return [v / norm for v in vector]

    def list_models(self) -> list[str]:
        return [self.default_model]


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    return [p.strip() for p in parts if p.strip()]


def _overlap(sentence: str, q_tokens: set[str]) -> float:
    s_tokens = content_tokens(sentence)
    if not s_tokens:
        return 0.0
    hits = len(q_tokens & s_tokens)
    return hits / math.sqrt(len(s_tokens)) if hits else 0.0


def scripted_tool_call(
    name: str, arguments: dict[str, Any] | None = None, call_id: str = "call_1"
) -> ToolCall:
    """Helper for scripting agent tool calls on LocalProvider."""
    return ToolCall(id=call_id, name=name, arguments=arguments or {})
