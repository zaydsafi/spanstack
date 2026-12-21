# Payments (`spanstack-payments`, 0.16.0-alpha)

Checkout sessions, plans/subscriptions, invoices and refunds for Spanstack.
**TESTED-MOCK only**: no HTTP client, no network, no real charges. Amounts
are integer minor units (cents) + ISO currency — deliberately independent
of `spanstack-money`.

```python
from spanstack_payments import FakeGateway, LineItem

gw = FakeGateway()  # in-memory test-mode gateway for local dev/tests
customer = gw.create_customer(email="a@example.com")
session = gw.create_checkout_session(
    [LineItem("Pro plan", 2000, "usd")],
    success_url="https://app.test/ok",
    cancel_url="https://app.test/no",
    customer_id=customer.id,
)
gw.complete_checkout_session(session.id)  # or expire_checkout_session(...)
plan = gw.create_plan("Pro", 2000, interval="month", trial_days=14)
sub = gw.create_subscription(customer.id, plan)
gw.cancel_subscription(sub.id, at_period_end=True)
```

Stripe-shaped adapter over an injectable transport (you supply the HTTPS
callable; tests use `MockTransport`):

```python
from spanstack_payments import MockTransport, StripeAdapter, LineItem

adapter = StripeAdapter(MockTransport(), api_key="sk_test_...")
adapter.create_checkout_session(
    [LineItem("Pro", 2000)], "https://x/ok", "https://x/no", idempotency_key="order-42"
)
# POST /v1/checkout/sessions, bracket form params, Bearer + Idempotency-Key
```

The adapter refuses non-test keys unless `allow_live_key=True`.

Webhooks: Stripe-Signature (`t=...,v1=...` HMAC-SHA256, 300s tolerance)
verification plus idempotent dispatch (event-id dedupe store):

```python
from spanstack_payments import WebhookHandler

handler = WebhookHandler("whsec_...")


@handler.on("checkout.session.completed")
def paid(event): ...


event, processed = handler.handle(raw_body_bytes, signature_header)
# processed=False on a retried duplicate delivery
```

Fixtures: `TEST_CARDS`, `make_test_event`, `signed_test_delivery`,
`seeded_fake_gateway`.
