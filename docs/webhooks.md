# Webhooks (`spanstack-webhooks`)

Status: **TESTED-MOCK (injected transport; no real network)** (0.21.0-alpha). Package README is the source; mirrored here.

Outbound webhook subscriptions with HMAC-SHA256 signed dispatch, exponential
backoff retries, a dead-letter queue with replay, a delivery log, and an
inbound signature-verification helper with replay protection. Stdlib only,
no network: the transport is an injected callable, time is an injected
clock, and nothing here sleeps on its own.

```python
from spanstack_webhooks import RetryPolicy, WebhookDispatcher, verify_signature


def transport(url, body, headers):
    ...  # your HTTP client; return the status code (or a response object)
    return 200


hooks = WebhookDispatcher(
    transport,
    retry_policy=RetryPolicy(max_attempts=5, base_delay_seconds=30),
    disable_after_failures=3,  # optional: auto-disable after 3 DLQ'd deliveries
)
sub = hooks.subscribe("https://example.com/hook", ["order.*"], secret="whsec_...")

deliveries = hooks.dispatch("order.created", {"order_id": 42})
# attempted once immediately; failures get next_attempt_at per the backoff
hooks.process_due()  # call from your scheduler; attempts due retries
hooks.dead_letters()  # exhausted deliveries
hooks.replay(delivery_id)  # fresh delivery, replay_of set, attempted now
hooks.delivery_log()  # flattened per-attempt log

# Inbound (your HTTP handler): verify before trusting the body.
verify_signature(
    secret,
    raw_body,
    headers["X-Spanstack-Signature"],
    timestamp_header=headers["X-Spanstack-Timestamp"],
)
```

## Signing scheme

Body is a JSON envelope `{"id", "type", "created_at", "data"}` (canonical:
sorted keys, compact separators). Headers: `X-Spanstack-Event`,
`X-Spanstack-Delivery`, `X-Spanstack-Timestamp` (unix seconds) and
`X-Spanstack-Signature: t=<unix>,v1=<hex HMAC-SHA256 of "<unix>.<body>">`.
Verification is constant-time (`hmac.compare_digest`), accepts several
secrets for rotation, and rejects timestamps outside the tolerance window
(default 300s) as possible replays (`ReplayError`).

## Retries, DLQ, auto-disable

2xx is delivered; any other status, a transport exception, or a response
with no usable status code is a failed attempt. Delay after attempt *n* is
`base * multiplier**(n-1)`, capped at `max_delay_seconds`, deterministic
(no jitter). After `max_attempts` the delivery is dead-lettered. Retries
run only when you call `process_due()` (your scheduler) or `flush(sleeper)`
with an injected sleeper. With `disable_after_failures=N`, a subscription
is disabled after N consecutive dead-lettered deliveries; a success resets
the counter, and `enable()` re-arms it.

## Honest limits

- In-memory only: subscriptions, deliveries and the DLQ vanish on restart;
  no multi-process coordination, no persistence, no built-in scheduler or
  HTTP client (transport and clock are yours to inject).
- Event patterns are exact, `prefix.*`, or `*` only — no payload filtering.
- Backoff has no jitter; add it in your scheduler if receivers are fragile.
- Secrets are stored in plain memory (hidden from `repr`, not encrypted);
  protect them like any other credential. The signature proves possession
  of the secret and freshness within the tolerance window — it does not
  encrypt the payload, so use HTTPS endpoints.
- Replay creates a new delivery with the same event id; receivers should
  deduplicate on the event/delivery ids.
