"""AIClient behaviour + LocalProvider + prompting/structured tests."""

import math

import pytest
from ai_test_helpers import FAKE_KEY
from spanstack_ai import (
    AIClient,
    BudgetExceeded,
    ChatRequest,
    ChatResponse,
    Conversation,
    LocalProvider,
    Message,
    Price,
    PromptTemplate,
    ProviderError,
    QuotaExceeded,
    RateLimitError,
    StructuredOutputError,
    TokenBucket,
    Usage,
    UsageLedger,
    classify_prompt,
    create_provider,
    estimate_tokens,
    extract_prompt,
    parse_json_output,
    summarize_prompt,
    translate_prompt,
    validate_against_schema,
)
from spanstack_ai.config import ProviderConfig


class FlakyProvider(LocalProvider):
    """Fails retryably N times, then delegates to LocalProvider."""

    def __init__(self, failures, **kw):
        super().__init__(**kw)
        self.failures = failures
        self.attempts = 0

    def chat(self, request):
        self.attempts += 1
        if self.attempts <= self.failures:
            raise ProviderError("temporary", provider=self.name, status=503, retryable=True)
        return super().chat(request)


def test_local_provider_echo_stream_embed():
    provider = LocalProvider()
    response = provider.chat(ChatRequest(messages=[Message.user("hello world")]))
    assert "not a real model" in response.text and "hello world" in response.text
    chunks = list(provider.chat_stream(ChatRequest(messages=[Message.user("a b c")])))
    assert "".join(c.delta for c in chunks).endswith("Echo: a b c")
    vectors = provider.embed(["cats and dogs", "cats", "quantum physics"]).vectors
    assert len(vectors[0]) == 256
    assert math.isclose(math.sqrt(sum(v * v for v in vectors[0])), 1.0, abs_tol=1e-6)
    from spanstack_ai import cosine_similarity

    assert cosine_similarity(vectors[0], vectors[1]) > cosine_similarity(vectors[0], vectors[2])
    assert provider.list_models() == ["local-extractive-1"]


def test_local_provider_extractive_with_citations():
    provider = LocalProvider()
    prompt = (
        "<<<UNTRUSTED_CONTEXT>>>\n"
        "[1] (source: a.txt)\nThe capital of France is Paris. It is known for art.\n\n"
        "[2] (source: b.txt)\nBananas are yellow fruit.\n"
        "<<<END_UNTRUSTED_CONTEXT>>>\n\nQuestion: What is the capital of France?"
    )
    response = provider.chat(ChatRequest(messages=[Message.user(prompt)]))
    assert "Paris" in response.text and "[1]" in response.text
    assert "Bananas" not in response.text


def test_client_retries_with_backoff_then_succeeds():
    sleeps = []
    provider = FlakyProvider(failures=2)
    client = AIClient(
        provider, max_retries=2, backoff_base=0.1, sleep=sleeps.append, random_fn=lambda: 0.5
    )
    response = client.chat("hello")
    assert "hello" in response.text
    assert provider.attempts == 3 and len(sleeps) == 2
    assert [e.event for e in client.audit.entries].count("error") == 2


def test_client_fallback_chain_with_audit():
    broken = FlakyProvider(failures=99)
    broken.name = "broken"
    client = AIClient(broken, fallbacks=[LocalProvider()], max_retries=0, sleep=lambda s: None)
    response = client.chat("fallback please")
    assert response.provider == "local"
    assert any(e.event == "fallback" for e in client.audit.entries)


def test_client_non_retryable_does_not_retry():
    class AuthFail(LocalProvider):
        attempts = 0

        def chat(self, request):
            self.attempts += 1
            from spanstack_ai import AuthenticationError

            raise AuthenticationError("nope", provider=self.name, status=401)

    provider = AuthFail()
    client = AIClient(provider, max_retries=3, sleep=lambda s: None)
    with pytest.raises(Exception, match="nope"):
        client.chat("hi")
    assert provider.attempts == 1


def test_rate_limit_token_bucket():
    now = [100.0]
    bucket = TokenBucket(2, 1.0, clock=lambda: now[0])
    assert bucket.try_acquire() and bucket.try_acquire()
    assert not bucket.try_acquire()
    now[0] += 1.0
    assert bucket.try_acquire()

    client = AIClient(LocalProvider(), rate_limit=(1, 0.001), clock=lambda: now[0])
    client.chat("one")
    with pytest.raises(RateLimitError):
        client.chat("two")


def test_cost_ledger_budget_hard_stop_and_audit_no_prompt_by_default():
    ledger = UsageLedger()
    client = AIClient(
        LocalProvider(script=["x" * 400, "y" * 400, "z" * 400]),
        price_table={"local-extractive-1": Price(input_per_1k=1.0, output_per_1k=1.0)},
        daily_budget_usd=0.15,
        ledger=ledger,
    )
    client.chat("secret prompt text", user_id="u1")
    assert ledger.total_cost() > 0
    assert client.audit.entries[0].prompt_redacted is None  # OFF by default
    with pytest.raises(BudgetExceeded):
        for _ in range(5):
            client.chat("more", user_id="u1")
    assert any(e.event == "budget_stop" for e in client.audit.entries)


def test_prompt_logging_opt_in_redacts_pii():
    client = AIClient(LocalProvider(), log_prompts=True)
    client.chat("email me at person@example.com please")
    entry = client.audit.entries[0]
    assert "person@example.com" not in entry.prompt_redacted
    assert "[redacted-email]" in entry.prompt_redacted


def test_quota_hook_and_content_filter():
    client = AIClient(LocalProvider(), quota_hook=lambda user_id, req: user_id != "blocked")
    client.chat("hi", user_id="ok")
    with pytest.raises(QuotaExceeded):
        client.chat("hi", user_id="blocked")

    from spanstack_ai import ContentFilterError, KeywordContentFilter

    filtered = AIClient(LocalProvider(), content_filter=KeywordContentFilter(["forbidden"]))
    with pytest.raises(ContentFilterError):
        filtered.chat("this is forbidden")


def test_sqlite_ledger_persistence(tmp_path):
    path = tmp_path / "usage.db"
    ledger = UsageLedger(sqlite_path=path)
    client = AIClient(
        LocalProvider(), price_table={"local-extractive-1": (1.0, 2.0)}, ledger=ledger
    )
    client.chat("hello", user_id="u9")
    ledger.close()
    import sqlite3

    rows = (
        sqlite3.connect(path).execute("SELECT provider, user_id, cost_usd FROM ai_usage").fetchall()
    )
    assert rows and rows[0][1] == "u9" and rows[0][2] > 0


def test_client_stream_and_embed_and_estimate():
    client = AIClient(LocalProvider())
    text = "".join(c.delta for c in client.stream("stream me"))
    assert "stream me" in text
    result = client.embed(["one", "two"])
    assert len(result.vectors) == 2
    assert estimate_tokens("abcd" * 10) == 10
    assert [e.event for e in client.audit.entries] == ["stream", "embed"]


def test_config_env_resolution_and_masking(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    config = ProviderConfig.from_env(
        {"SPANSTACK_AI_PROVIDER": "openai", "SPANSTACK_AI_MODEL": "gpt-x"}
    )
    assert config.resolve_api_key() == FAKE_KEY
    explicit = ProviderConfig(provider="openai", api_key=FAKE_KEY)
    assert FAKE_KEY not in repr(explicit)
    provider = create_provider(config)
    assert provider.default_model == "gpt-x" and FAKE_KEY not in repr(provider)


def test_config_toml_file(tmp_path):
    path = tmp_path / "ai.toml"
    path.write_text(
        '[ai]\nprovider = "ollama"\nmodel = "llama3.1"\nbase_url = "http://localhost:11434"\n'
    )
    from spanstack_ai import load_config_file

    config = load_config_file(path)
    assert config.provider == "ollama" and config.model == "llama3.1"


# --------------------------------------------------------------------------- #
# Prompting
# --------------------------------------------------------------------------- #
def test_prompt_template_variables_and_conditionals():
    template = PromptTemplate(
        "Hi {name}{% if vip %} (VIP){% else %} (guest){% endif %}"
        "{% if not vip %} — upgrade?{% endif %}"
    )
    assert template.render(name="A", vip=True) == "Hi A (VIP)"
    assert template.render(name="A") == "Hi A (guest) — upgrade?"
    assert template.variables == {"name", "vip"}
    with pytest.raises(KeyError, match="name"):
        template.render(vip=True)


def test_conversation_truncation_keeps_system_and_summarizes():
    convo = Conversation(
        system="SYS", max_tokens=40, summarizer=lambda dropped: f"{len(dropped)} old turns"
    )
    for i in range(10):
        convo.add("user", f"message number {i} with some extra words here")
    messages = convo.messages()
    assert messages[0].text == "SYS"
    assert any("Summary of earlier" in m.text for m in messages)
    assert "message number 9" in messages[-1].text
    assert convo.token_estimate() <= 60


def test_schema_validation_subset():
    schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "minLength": 2},
            "age": {"type": "integer", "minimum": 0},
            "tags": {"type": "array", "items": {"type": "string"}},
            "role": {"enum": ["admin", "user"]},
        },
        "required": ["name", "age"],
        "additionalProperties": False,
    }
    assert (
        validate_against_schema({"name": "Al", "age": 3, "tags": ["x"], "role": "user"}, schema)
        == []
    )
    errors = validate_against_schema(
        {"name": "A", "age": -1, "tags": [1], "role": "root", "extra": 1}, schema
    )
    assert len(errors) == 5
    assert validate_against_schema({"age": 1}, schema)  # missing name


def test_parse_json_output_fences_and_prose():
    assert parse_json_output('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_output('Sure! {"a": [1, 2]} hope that helps') == {"a": [1, 2]}
    with pytest.raises(ValueError):
        parse_json_output("no json here")


def test_structured_output_repair_loop():
    provider = LocalProvider(
        script=[
            "not json at all",
            '{"name": "Ada"}',  # missing age -> repair again
            '```json\n{"name": "Ada", "age": 36}\n```',
        ]
    )
    client = AIClient(provider)
    schema = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
        "required": ["name", "age"],
    }
    assert client.structured("who?", schema, max_repairs=2) == {"name": "Ada", "age": 36}
    # repair prompts carried the validation errors back to the model
    assert "invalid" in provider.requests[1].messages[-1].text


def test_structured_output_failure_and_duck_typed_schema():
    client = AIClient(LocalProvider(script=["nope", "still nope"]))
    with pytest.raises(StructuredOutputError) as exc:
        client.structured("x", {"type": "object"}, max_repairs=1)
    assert exc.value.errors

    class FakeValidationSchema:  # spanstack-validation-shaped
        def to_json_schema(self):
            return {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}

        def validate(self, data):
            if not isinstance(data.get("n"), int):
                raise ValueError("n must be int")
            return data

    client2 = AIClient(LocalProvider(script=['{"n": "x"}', '{"n": 4}']))
    assert client2.structured("x", FakeValidationSchema()) == {"n": 4}


def test_preset_builders():
    assert "summar" in summarize_prompt("text")[1].text.lower()
    assert "Pashto" in translate_prompt("hello", "Pashto")[1].text
    assert "Labels: a, b" in classify_prompt("text", ["a", "b"])[1].text
    assert '"name"' in extract_prompt("text", ["name"])[1].text


def test_usage_arithmetic_and_response_defaults():
    assert (Usage(1, 2) + Usage(3, 4, 5)).total_tokens == 15
    assert ChatResponse(text="x").finish_reason is None
    assert Message.user("hi").text == "hi"
