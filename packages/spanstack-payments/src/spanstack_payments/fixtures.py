"""Test-mode fixtures for local development (no real cards, no charges)."""

from __future__ import annotations

import json
import time
from typing import Any

from .gateway import FakeGateway
from .models import Event, LineItem
from .webhooks import sign_payload

# Stripe's well-known test card numbers (test mode only).
TEST_CARDS = {
    "visa": "4242424242424242",
    "visa_debit": "4000056655665556",
    "mastercard": "5555555555554444",
    "amex": "378282246310005",
    "declined": "4000000000000002",
    "insufficient_funds": "4000000000009995",
    "requires_authentication": "4000002500003155",
}

TEST_WEBHOOK_SECRET = "whsec_test_spanstack_fixture"


def make_test_event(
    event_type: str = "checkout.session.completed",
    obj: dict[str, Any] | None = None,
    event_id: str = "evt_test_fixture",
) -> Event:
    return Event(
        id=event_id,
        type=event_type,
        data={"object": obj or {"id": "cs_test_fixture", "amount_total": 2000, "currency": "usd"}},
        created=int(time.time()),
        livemode=False,
    )


def signed_test_delivery(
    event: Event | None = None, secret: str = TEST_WEBHOOK_SECRET
) -> tuple[bytes, str]:
    """Return ``(raw_payload, stripe_signature_header)`` for a test event."""
    payload = json.dumps((event or make_test_event()).to_dict()).encode()
    return payload, sign_payload(payload, secret)


def seeded_fake_gateway() -> FakeGateway:
    """A FakeGateway with one customer, plan, completed checkout and invoice."""
    gateway = FakeGateway()
    customer = gateway.create_customer(email="test@example.com", name="Test User")
    plan = gateway.create_plan("Pro", 2000, "usd", interval="month")
    gateway.create_subscription(customer.id, plan)
    session = gateway.create_checkout_session(
        [LineItem("Pro plan", 2000, "usd")],
        success_url="https://example.test/success",
        cancel_url="https://example.test/cancel",
        customer_id=customer.id,
    )
    gateway.complete_checkout_session(session.id)
    return gateway
