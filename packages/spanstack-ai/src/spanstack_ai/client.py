"""AIClient facade: retries, fallback chain, rate limiting, cost/budget/audit.

All time/randomness/sleep hooks are injectable so behaviour is deterministic
in tests. Prompt text is NOT logged by default; opt-in prompt logging stores
only a PII-redacted, truncated copy.
"""

from __future__ import annotations

import random
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from spanstack_ai.local import estimate_tokens
from spanstack_ai.security import apply_filter, redact_pii
from spanstack_ai.types import (
    AIError,
    BaseProvider,
    BudgetExceeded,
    ChatRequest,
    ChatResponse,
    EmbeddingResult,
    Message,
    QuotaExceeded,
    RateLimitError,
    StreamChunk,
    Usage,
    coerce_messages,
)

__all__ = [
    "AIClient",
    "AuditEntry",
    "AuditLog",
    "Price",
    "TokenBucket",
    "UsageLedger",
    "UsageRecord",
    "estimate_message_tokens",
    "estimate_tokens",
]


def estimate_message_tokens(messages: Sequence[Message]) -> int:
    """Approximate prompt tokens (~4 chars/token + small per-message overhead)."""
    return sum(estimate_tokens(m.text) + 4 for m in messages)


@dataclass(frozen=True)
class Price:
    """USD per 1,000 tokens. Configure for your provider; defaults are zero
    (cost tracking only counts what you price — no invented prices)."""

    input_per_1k: float = 0.0
    output_per_1k: float = 0.0
    embedding_per_1k: float = 0.0

    def cost(self, usage: Usage) -> float:
        return (
            usage.prompt_tokens * self.input_per_1k
            + usage.completion_tokens * self.output_per_1k
            + usage.embedding_tokens * self.embedding_per_1k
        ) / 1000.0


@dataclass
class UsageRecord:
    provider: str
    model: str
    usage: Usage
    cost_usd: float
    user_id: str | None = None
    kind: str = "chat"  # chat | stream | embed
    timestamp: float = field(default_factory=time.time)

    @property
    def day(self) -> str:
        return datetime.fromtimestamp(self.timestamp, tz=UTC).strftime("%Y-%m-%d")


class UsageLedger:
    """In-memory usage ledger with optional stdlib-sqlite persistence."""

    def __init__(self, sqlite_path: str | Path | None = None) -> None:
        self.records: list[UsageRecord] = []
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        if sqlite_path is not None:
            self._conn = sqlite3.connect(str(sqlite_path), check_same_thread=False)
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS ai_usage ("
                "id INTEGER PRIMARY KEY, ts REAL, day TEXT, provider TEXT, "
                "model TEXT, kind TEXT, user_id TEXT, prompt_tokens INTEGER, "
                "completion_tokens INTEGER, embedding_tokens INTEGER, cost_usd REAL)"
            )
            self._conn.commit()

    def record(self, record: UsageRecord) -> None:
        with self._lock:
            self.records.append(record)
            if self._conn is not None:
                self._conn.execute(
                    "INSERT INTO ai_usage (ts, day, provider, model, kind, user_id,"
                    " prompt_tokens, completion_tokens, embedding_tokens, cost_usd)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        record.timestamp,
                        record.day,
                        record.provider,
                        record.model,
                        record.kind,
                        record.user_id,
                        record.usage.prompt_tokens,
                        record.usage.completion_tokens,
                        record.usage.embedding_tokens,
                        record.cost_usd,
                    ),
                )
                self._conn.commit()

    def total_cost(self, *, day: str | None = None, user_id: str | None = None) -> float:
        return sum(
            r.cost_usd
            for r in self.records
            if (day is None or r.day == day) and (user_id is None or r.user_id == user_id)
        )

    def cost_today(self, now: float | None = None) -> float:
        day = datetime.fromtimestamp(now or time.time(), tz=UTC).strftime("%Y-%m-%d")
        return self.total_cost(day=day)

    def total_usage(self, *, user_id: str | None = None) -> Usage:
        total = Usage()
        for record in self.records:
            if user_id is None or record.user_id == user_id:
                total = total + record.usage
        return total

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


@dataclass
class AuditEntry:
    event: str  # chat | stream | embed | fallback | error | budget_stop
    provider: str
    model: str
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    user_id: str | None = None
    detail: str = ""
    prompt_redacted: str | None = None  # only when log_prompts=True
    timestamp: float = field(default_factory=time.time)


class AuditLog:
    def __init__(self, sink: Callable[[AuditEntry], None] | None = None) -> None:
        self.entries: list[AuditEntry] = []
        self._sink = sink

    def add(self, entry: AuditEntry) -> None:
        self.entries.append(entry)
        if self._sink is not None:
            self._sink(entry)


class TokenBucket:
    """Thread-safe token bucket with injectable clock."""

    def __init__(
        self,
        capacity: float,
        refill_per_second: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if capacity <= 0 or refill_per_second <= 0:
            raise ValueError("capacity and refill_per_second must be positive")
        self.capacity = capacity
        self.refill = refill_per_second
        self._clock = clock
        self._tokens = capacity
        self._updated = clock()
        self._lock = threading.Lock()

    def try_acquire(self, tokens: float = 1.0) -> bool:
        with self._lock:
            now = self._clock()
            self._tokens = min(self.capacity, self._tokens + (now - self._updated) * self.refill)
            self._updated = now
            if self._tokens >= tokens:
                self._tokens -= tokens
                return True
            return False

    def wait_seconds(self, tokens: float = 1.0) -> float:
        with self._lock:
            deficit = tokens - self._tokens
            return max(0.0, deficit / self.refill)


class AIClient:
    """Facade over one provider plus an ordered fallback chain.

    ``AIClient(provider)`` / ``AIClient.from_env()`` /
    ``AIClient.from_config({...})``. Providers may be provider objects or
    names/config dicts (resolved via the registry; keys from env).
    """

    def __init__(
        self,
        provider: BaseProvider | str | Mapping[str, Any] | None = None,
        *,
        fallbacks: Sequence[BaseProvider | str | Mapping[str, Any]] = (),
        transport: Any = None,
        max_retries: int = 2,
        backoff_base: float = 0.5,
        backoff_max: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        random_fn: Callable[[], float] = random.random,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        price_table: Mapping[str, Price | tuple[float, float]] | None = None,
        daily_budget_usd: float | None = None,
        ledger: UsageLedger | None = None,
        audit_log: AuditLog | None = None,
        log_prompts: bool = False,
        rate_limit: tuple[float, float] | None = None,  # (capacity, refill/sec)
        rate_limit_wait: bool = False,
        max_concurrency: int | None = None,
        quota_hook: Callable[[str | None, ChatRequest], bool] | None = None,
        content_filter: Callable[..., bool | str | None] | None = None,
        output_validator: Callable[..., bool | str | None] | None = None,
        default_model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        from spanstack_ai.config import create_provider

        def resolve(p: Any) -> BaseProvider:
            if isinstance(p, BaseProvider):
                return p
            return create_provider(p, transport=transport)

        self.providers: list[BaseProvider] = [resolve(provider)] + [resolve(p) for p in fallbacks]
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self._sleep = sleep
        self._random = random_fn
        self._clock = clock
        self._wall_clock = wall_clock
        self.prices: dict[str, Price] = {}
        for model, price in (price_table or {}).items():
            self.prices[model] = (
                price
                if isinstance(price, Price)
                else Price(input_per_1k=price[0], output_per_1k=price[1])
            )
        self.daily_budget_usd = daily_budget_usd
        self.ledger = ledger or UsageLedger()
        self.audit = audit_log or AuditLog()
        self.log_prompts = log_prompts
        self.rate_limit = rate_limit
        self.rate_limit_wait = rate_limit_wait
        self._buckets: dict[tuple[str, str], TokenBucket] = {}
        self._buckets_lock = threading.Lock()
        self._semaphore = threading.BoundedSemaphore(max_concurrency) if max_concurrency else None
        self.quota_hook = quota_hook
        self.content_filter = content_filter
        self.output_validator = output_validator
        self.default_model = default_model
        self.timeout = timeout

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, **kw: Any) -> AIClient:
        from spanstack_ai.config import ProviderConfig, create_provider

        return cls(create_provider(ProviderConfig.from_env(environ)), **kw)

    @classmethod
    def from_config(cls, config: Mapping[str, Any], **kw: Any) -> AIClient:
        from spanstack_ai.config import create_provider

        fallbacks = config.get("fallbacks") or ()
        primary = {k: v for k, v in config.items() if k != "fallbacks"}
        return cls(
            create_provider(primary), fallbacks=[create_provider(f) for f in fallbacks], **kw
        )

    @property
    def provider(self) -> BaseProvider:
        return self.providers[0]

    # ------------------------------------------------------------------ #
    def _price(self, model: str) -> Price:
        return self.prices.get(model, Price())

    def _check_budget(self, request: ChatRequest, provider: BaseProvider) -> None:
        if self.daily_budget_usd is None:
            return
        spent = self.ledger.cost_today(self._wall_clock())
        model = request.model or self.default_model or provider.default_model
        estimate = self._price(model).cost(
            Usage(
                prompt_tokens=estimate_message_tokens(request.messages),
                completion_tokens=request.max_tokens or 0,
            )
        )
        if spent >= self.daily_budget_usd or spent + estimate > self.daily_budget_usd:
            self.audit.add(
                AuditEntry(
                    event="budget_stop",
                    provider=provider.name,
                    model=model,
                    user_id=request.user_id,
                    detail=f"spent {spent:.6f} of daily budget {self.daily_budget_usd}",
                )
            )
            raise BudgetExceeded(
                f"daily AI budget of ${self.daily_budget_usd} reached "
                f"(spent ${spent:.6f} today); request blocked",
                provider=provider.name,
            )

    def _check_quota(self, request: ChatRequest) -> None:
        if self.quota_hook is not None and not self.quota_hook(request.user_id, request):
            raise QuotaExceeded(f"quota exceeded for user {request.user_id!r}")

    def _acquire_rate(self, provider: BaseProvider, model: str) -> None:
        if self.rate_limit is None:
            return
        key = (provider.name, model)
        with self._buckets_lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = TokenBucket(self.rate_limit[0], self.rate_limit[1], clock=self._clock)
                self._buckets[key] = bucket
        while not bucket.try_acquire():
            if not self.rate_limit_wait:
                raise RateLimitError(
                    f"local rate limit for {provider.name}/{model} exhausted",
                    provider=provider.name,
                )
            self._sleep(min(bucket.wait_seconds(), 5.0))

    def _record(
        self,
        event: str,
        provider: BaseProvider,
        model: str,
        usage: Usage,
        latency_ms: float,
        request: ChatRequest | None,
        user_id: str | None = None,
    ) -> float:
        cost = self._price(model).cost(usage)
        uid = user_id or (request.user_id if request else None)
        self.ledger.record(
            UsageRecord(
                provider=provider.name,
                model=model,
                usage=usage,
                cost_usd=cost,
                user_id=uid,
                kind=event,
                timestamp=self._wall_clock(),
            )
        )
        prompt = None
        if self.log_prompts and request is not None:
            prompt = redact_pii("\n".join(m.text for m in request.messages))[:1000]
        self.audit.add(
            AuditEntry(
                event=event,
                provider=provider.name,
                model=model,
                usage=usage,
                cost_usd=cost,
                latency_ms=latency_ms,
                user_id=uid,
                prompt_redacted=prompt,
            )
        )
        return cost

    def _backoff(self, attempt: int) -> None:
        delay = min(self.backoff_max, self.backoff_base * (2**attempt))
        delay *= 0.5 + self._random()  # jitter in [0.5x, 1.5x)
        self._sleep(delay)

    def _prepare(self, messages: Any, kw: dict[str, Any]) -> ChatRequest:
        request = ChatRequest(
            messages=coerce_messages(messages),
            model=kw.pop("model", None) or self.default_model,
            timeout=kw.pop("timeout", None) or self.timeout,
            **kw,
        )
        if self.content_filter is not None:
            for message in request.messages:
                if message.role == "user" and isinstance(message.content, str):
                    message.content = apply_filter(
                        self.content_filter, message.content, stage="input"
                    )
        return request

    # ------------------------------------------------------------------ #
    def chat(self, messages: Any, **kw: Any) -> ChatResponse:
        request = self._prepare(messages, kw)
        self._check_quota(request)
        last_error: AIError | None = None
        for index, provider in enumerate(self.providers):
            self._check_budget(request, provider)
            model = request.model or provider.default_model
            for attempt in range(self.max_retries + 1):
                self._acquire_rate(provider, model)
                started = self._clock()
                try:
                    if self._semaphore is not None:
                        self._semaphore.acquire()
                    try:
                        response = provider.chat(request)
                    finally:
                        if self._semaphore is not None:
                            self._semaphore.release()
                except AIError as exc:
                    last_error = exc
                    self.audit.add(
                        AuditEntry(
                            event="error",
                            provider=provider.name,
                            model=model,
                            user_id=request.user_id,
                            detail=f"{type(exc).__name__}: {exc.message}",
                        )
                    )
                    if exc.retryable and attempt < self.max_retries:
                        self._backoff(attempt)
                        continue
                    break
                latency = (self._clock() - started) * 1000
                if self.output_validator is not None and response.text:
                    response.text = apply_filter(
                        self.output_validator, response.text, stage="output"
                    )
                if not response.usage.total_tokens:
                    response.usage = Usage(
                        prompt_tokens=estimate_message_tokens(request.messages),
                        completion_tokens=estimate_tokens(response.text),
                    )
                self._record(
                    "chat", provider, response.model or model, response.usage, latency, request
                )
                return response
            if index + 1 < len(self.providers):
                self.audit.add(
                    AuditEntry(
                        event="fallback",
                        provider=provider.name,
                        model=model,
                        user_id=request.user_id,
                        detail=f"falling back to {self.providers[index + 1].name}",
                    )
                )
        assert last_error is not None
        raise last_error

    def stream(self, messages: Any, **kw: Any) -> Iterator[StreamChunk]:
        """Streaming chat. Retries/fallback apply only before the first chunk."""
        request = self._prepare(messages, kw)
        self._check_quota(request)
        last_error: AIError | None = None
        for index, provider in enumerate(self.providers):
            self._check_budget(request, provider)
            model = request.model or provider.default_model
            for attempt in range(self.max_retries + 1):
                self._acquire_rate(provider, model)
                started = self._clock()
                collected: list[str] = []
                usage: Usage | None = None
                try:
                    for chunk in provider.chat_stream(request):
                        if chunk.delta:
                            collected.append(chunk.delta)
                        if chunk.usage is not None:
                            usage = chunk.usage
                        yield chunk
                except AIError as exc:
                    if collected:
                        raise  # mid-stream failure: cannot safely retry/fallback
                    last_error = exc
                    if exc.retryable and attempt < self.max_retries:
                        self._backoff(attempt)
                        continue
                    break
                latency = (self._clock() - started) * 1000
                final_usage = usage or Usage(
                    prompt_tokens=estimate_message_tokens(request.messages),
                    completion_tokens=estimate_tokens("".join(collected)),
                )
                self._record("stream", provider, model, final_usage, latency, request)
                return
            if index + 1 < len(self.providers):
                self.audit.add(
                    AuditEntry(
                        event="fallback",
                        provider=provider.name,
                        model=model,
                        user_id=request.user_id,
                        detail=f"falling back to {self.providers[index + 1].name}",
                    )
                )
        assert last_error is not None
        raise last_error

    def embed(
        self, texts: str | Sequence[str], *, model: str | None = None, user_id: str | None = None
    ) -> EmbeddingResult:
        items = [texts] if isinstance(texts, str) else list(texts)
        request = ChatRequest(messages=[], model=model, user_id=user_id)
        self._check_quota(request)
        last_error: AIError | None = None
        for index, provider in enumerate(self.providers):
            if not provider.capabilities.embeddings:
                last_error = AIError(
                    f"provider {provider.name!r} does not support embeddings",
                    provider=provider.name,
                )
                continue
            self._check_budget(request, provider)
            for attempt in range(self.max_retries + 1):
                self._acquire_rate(provider, model or provider.default_model)
                started = self._clock()
                try:
                    result = provider.embed(items, model=model)
                except AIError as exc:
                    last_error = exc
                    if exc.retryable and attempt < self.max_retries:
                        self._backoff(attempt)
                        continue
                    break
                latency = (self._clock() - started) * 1000
                if not result.usage.total_tokens:
                    result.usage = Usage(embedding_tokens=sum(estimate_tokens(t) for t in items))
                self._record(
                    "embed", provider, result.model or model or "", result.usage, latency, request
                )
                return result
            if index + 1 < len(self.providers):
                self.audit.add(
                    AuditEntry(
                        event="fallback",
                        provider=provider.name,
                        model=model or provider.default_model,
                        user_id=user_id,
                        detail=f"falling back to {self.providers[index + 1].name}",
                    )
                )
        assert last_error is not None
        raise last_error

    def structured(self, messages: Any, schema: Any, *, max_repairs: int = 2, **kw: Any) -> Any:
        """Chat returning parsed, schema-validated JSON (repair-retry loop)."""
        from spanstack_ai.prompting import structured_output

        return structured_output(self, messages, schema, max_repairs=max_repairs, **kw)

    def list_models(self) -> list[str]:
        return self.provider.list_models()
