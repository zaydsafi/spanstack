# spanstack-webhooks: subscriptions, signing, retries/DLQ/replay, verify.
import json
from datetime import UTC, datetime, timedelta

import pytest

from spanstack_webhooks import (
    DeliveryStatus,
    InvalidDeliveryStateError,
    InvalidEventError,
    InvalidSubscriptionError,
    ReplayError,
    RetryPolicy,
    SignatureVerificationError,
    UnknownDeliveryError,
    UnknownSubscriptionError,
    WebhookDispatcher,
    event_matches,
    is_valid_signature,
    sign_payload,
    verify_signature,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class Transport:
    """Scripted transport: pops status codes/exceptions, records calls."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, url, body, headers):
        self.calls.append((url, body, headers))
        result = self.results.pop(0) if self.results else 200
        if isinstance(result, Exception):
            raise result
        return result


def dispatcher(transport=None, clock=None, **kwargs):
    kwargs.setdefault("retry_policy", RetryPolicy(max_attempts=3, base_delay_seconds=10))
    return WebhookDispatcher(transport or Transport(), clock=clock or FakeClock(), **kwargs)


def subscribed(hooks, events=("order.*",), url="https://example.com/hook"):
    return hooks.subscribe(url, list(events), secret="whsec_test")


# -- subscriptions & matching -------------------------------------------------


def test_subscribe_and_match_exact_prefix_and_star():
    hooks = dispatcher()
    subscribed(hooks, ("order.created",))
    subscribed(hooks, ("order.*",), "https://example.com/b")
    subscribed(hooks, ("*",), "https://example.com/c")
    subscribed(hooks, ("user.*",), "https://example.com/d")
    assert len(hooks.matching("order.created")) == 3
    assert len(hooks.matching("order.shipped")) == 2
    assert event_matches("order.*", "order") is False  # prefix keeps the dot
    assert event_matches("*", "anything.at.all") is True


def test_invalid_subscription_rejected():
    hooks = dispatcher()
    for url, events, secret in [
        ("not-a-url", ["a.b"], "s"),
        ("ftp://example.com/x", ["a.b"], "s"),
        ("https://example.com", [], "s"),
        ("https://example.com", ["a.b"], ""),
    ]:
        with pytest.raises(InvalidSubscriptionError):
            hooks.subscribe(url, events, secret=secret)


def test_secret_hidden_from_repr():
    sub = subscribed(dispatcher())
    assert "whsec_test" not in repr(sub)


def test_disable_enable_unsubscribe_and_unknown():
    hooks = dispatcher()
    sub = subscribed(hooks)
    hooks.disable(sub.id)
    assert hooks.matching("order.created") == []
    hooks.enable(sub.id)
    assert len(hooks.matching("order.created")) == 1
    hooks.unsubscribe(sub.id)
    assert hooks.subscriptions() == []
    with pytest.raises(UnknownSubscriptionError):
        hooks.get_subscription(sub.id)


# -- dispatch -------------------------------------------------------------------


def test_dispatch_delivers_signed_envelope():
    transport, clock = Transport(200), FakeClock()
    hooks = dispatcher(transport, clock)
    sub = subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {"order_id": 42})
    assert delivery.status is DeliveryStatus.DELIVERED
    assert delivery.last_response_code == 200
    url, body, headers = transport.calls[0]
    assert url == sub.url
    envelope = json.loads(body)
    assert envelope["type"] == "order.created"
    assert envelope["data"] == {"order_id": 42}
    assert envelope["id"] == delivery.event_id
    assert headers["X-Spanstack-Event"] == "order.created"
    assert headers["X-Spanstack-Delivery"] == delivery.id
    ts = verify_signature(
        "whsec_test",
        body,
        headers["X-Spanstack-Signature"],
        timestamp_header=headers["X-Spanstack-Timestamp"],
        now=clock.now,
    )
    assert ts == int(NOW.timestamp())


def test_dispatch_no_matching_subscriptions():
    hooks = dispatcher()
    subscribed(hooks, ("user.*",))
    assert hooks.dispatch("order.created", {}) == []
    assert hooks.deliveries() == []


def test_dispatch_rejects_bad_event_and_payload():
    hooks = dispatcher()
    subscribed(hooks)
    with pytest.raises(InvalidEventError):
        hooks.dispatch("", {})
    with pytest.raises(InvalidEventError):
        hooks.dispatch("a.b", {"bad": object()})
    with pytest.raises(InvalidEventError):
        hooks.dispatch("a.b", [1, 2])


def test_response_object_with_status_code():
    class Resp:
        status_code = 204

    hooks = dispatcher(Transport(Resp()))
    subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {})
    assert delivery.status is DeliveryStatus.DELIVERED
    assert delivery.last_response_code == 204


# -- retries / backoff -------------------------------------------------------------


def test_retry_policy_schedule_and_cap():
    policy = RetryPolicy(max_attempts=5, base_delay_seconds=30, multiplier=2, max_delay_seconds=100)
    assert policy.schedule() == [30, 60, 100, 100]
    with pytest.raises(InvalidSubscriptionError):
        RetryPolicy(max_attempts=0)


def test_failure_schedules_retry_then_succeeds():
    transport, clock = Transport(500, 200), FakeClock()
    hooks = dispatcher(transport, clock)
    subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {})
    assert delivery.status is DeliveryStatus.PENDING
    assert delivery.next_attempt_at == NOW + timedelta(seconds=10)
    assert hooks.process_due() == []  # not due yet
    clock.advance(10)
    (attempted,) = hooks.process_due()
    assert attempted.status is DeliveryStatus.DELIVERED
    assert attempted.attempt_count == 2
    assert [a.response_code for a in attempted.attempts] == [500, 200]


def test_backoff_grows_between_attempts():
    transport, clock = Transport(500, 500, 200), FakeClock()
    hooks = dispatcher(transport, clock)
    subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {})
    clock.advance(10)
    hooks.process_due()
    assert delivery.next_attempt_at == NOW + timedelta(seconds=10 + 20)
    clock.advance(20)
    hooks.process_due()
    assert delivery.status is DeliveryStatus.DELIVERED


def test_transport_exception_is_failed_attempt_not_raised():
    transport, clock = Transport(ConnectionError("boom"), 200), FakeClock()
    hooks = dispatcher(transport, clock)
    subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {})
    assert delivery.status is DeliveryStatus.PENDING
    assert delivery.attempts[0].response_code is None
    assert "ConnectionError" in delivery.attempts[0].error
    clock.advance(10)
    hooks.process_due()
    assert delivery.status is DeliveryStatus.DELIVERED


def test_flush_with_fake_sleeper_no_real_sleeping():
    transport, clock = Transport(500, 500, 200), FakeClock()
    hooks = dispatcher(transport, clock)
    subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {})
    sleeps = []

    def sleeper(seconds):
        sleeps.append(seconds)
        clock.advance(seconds)

    hooks.flush(sleeper)
    assert sleeps == [10, 20]
    assert delivery.status is DeliveryStatus.DELIVERED


# -- DLQ / replay / log --------------------------------------------------------------


def test_dead_letter_after_max_attempts():
    transport, clock = Transport(500, 500, 500), FakeClock()
    hooks = dispatcher(transport, clock)
    subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {})
    clock.advance(10)
    hooks.process_due()
    clock.advance(20)
    hooks.process_due()
    assert delivery.status is DeliveryStatus.DEAD_LETTER
    assert delivery.next_attempt_at is None
    assert hooks.dead_letters() == [delivery]
    clock.advance(10_000)
    assert hooks.process_due() == []  # DLQ is terminal for the scheduler


def test_replay_dead_letter_creates_fresh_delivery():
    transport, clock = Transport(500, 200), FakeClock()
    hooks = dispatcher(transport, clock, retry_policy=RetryPolicy(max_attempts=1))
    subscribed(hooks)
    (original,) = hooks.dispatch("order.created", {"n": 1})
    assert original.status is DeliveryStatus.DEAD_LETTER
    replayed = hooks.replay(original.id)
    assert replayed.id != original.id
    assert replayed.replay_of == original.id
    assert replayed.event_id == original.event_id
    assert replayed.status is DeliveryStatus.DELIVERED
    assert hooks.dead_letters() == [original]  # original kept as audit record


def test_replay_rejects_non_dead_letter_and_unknown():
    hooks = dispatcher()
    subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {})
    with pytest.raises(InvalidDeliveryStateError):
        hooks.replay(delivery.id)
    with pytest.raises(UnknownDeliveryError):
        hooks.replay("nope")


def test_delivery_log_flattens_attempts():
    transport, clock = Transport(500, 200), FakeClock()
    hooks = dispatcher(transport, clock)
    sub = subscribed(hooks)
    hooks.dispatch("order.created", {})
    clock.advance(10)
    hooks.process_due()
    log = hooks.delivery_log()
    assert [(e.attempt_number, e.response_code) for e in log] == [(1, 500), (2, 200)]
    assert all(e.subscription_id == sub.id for e in log)
    assert all(e.status is DeliveryStatus.DELIVERED for e in log)


def test_pending_retry_skipped_when_subscription_disabled():
    transport, clock = Transport(500, 200), FakeClock()
    hooks = dispatcher(transport, clock)
    sub = subscribed(hooks)
    (delivery,) = hooks.dispatch("order.created", {})
    hooks.disable(sub.id)
    clock.advance(10)
    assert hooks.process_due() == []
    assert delivery.status is DeliveryStatus.PENDING
    hooks.enable(sub.id)
    hooks.process_due()
    assert delivery.status is DeliveryStatus.DELIVERED


# -- auto-disable -----------------------------------------------------------------------


def test_auto_disable_after_repeated_dead_letters():
    transport = Transport(500, 500)
    hooks = dispatcher(
        transport, retry_policy=RetryPolicy(max_attempts=1), disable_after_failures=2
    )
    sub = subscribed(hooks)
    hooks.dispatch("order.created", {})
    assert sub.enabled and sub.consecutive_failures == 1
    hooks.dispatch("order.created", {})
    assert not sub.enabled
    assert "auto-disabled" in sub.disabled_reason
    assert hooks.dispatch("order.created", {}) == []  # no longer receives events
    hooks.enable(sub.id)
    assert sub.enabled and sub.consecutive_failures == 0


def test_success_resets_consecutive_failures():
    transport = Transport(500, 200, 500)
    hooks = dispatcher(
        transport, retry_policy=RetryPolicy(max_attempts=1), disable_after_failures=2
    )
    sub = subscribed(hooks)
    hooks.dispatch("order.created", {})
    hooks.dispatch("order.created", {})
    assert sub.consecutive_failures == 0
    hooks.dispatch("order.created", {})
    assert sub.enabled and sub.consecutive_failures == 1


# -- inbound verification -----------------------------------------------------------------


def test_verify_round_trip_and_tamper_detection():
    body = b'{"hello":"world"}'
    header = sign_payload("secret", body, int(NOW.timestamp()))
    assert verify_signature("secret", body, header, now=NOW) == int(NOW.timestamp())
    assert is_valid_signature("secret", body, header, now=NOW)
    with pytest.raises(SignatureVerificationError):
        verify_signature("secret", b'{"hello":"evil"}', header, now=NOW)
    with pytest.raises(SignatureVerificationError):
        verify_signature("wrong", body, header, now=NOW)
    assert not is_valid_signature("wrong", body, header, now=NOW)


def test_verify_replay_protection_tolerance():
    body = b"payload"
    old = int(NOW.timestamp()) - 301
    header = sign_payload("secret", body, old)
    with pytest.raises(ReplayError):
        verify_signature("secret", body, header, now=NOW)  # default 300s
    assert verify_signature("secret", body, header, now=NOW, tolerance_seconds=600) == old
    future = sign_payload("secret", body, int(NOW.timestamp()) + 10_000)
    with pytest.raises(ReplayError):
        verify_signature("secret", body, future, now=NOW)


def test_verify_secret_rotation_and_multiple_v1():
    body = b"payload"
    header = sign_payload("new-secret", body, int(NOW.timestamp()))
    assert verify_signature(["old-secret", "new-secret"], body, header, now=NOW)
    both = header + ",v1=" + "0" * 64
    assert verify_signature("new-secret", body, both, now=NOW)


def test_verify_malformed_headers():
    for header in ["", "garbage", "v1=abc", "t=123", "t=abc,v1=def"]:
        with pytest.raises(SignatureVerificationError):
            verify_signature("secret", b"x", header, now=NOW)
    good = sign_payload("secret", b"x", int(NOW.timestamp()))
    with pytest.raises(SignatureVerificationError):
        verify_signature("secret", b"x", good, timestamp_header="999", now=NOW)


def test_naive_clock_rejected():
    hooks = WebhookDispatcher(Transport(), clock=lambda: datetime(2026, 1, 1))
    with pytest.raises(InvalidEventError):
        hooks.subscribe("https://example.com", ["a.b"], secret="s")
