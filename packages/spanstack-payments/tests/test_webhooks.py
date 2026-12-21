# spanstack-payments: Stripe-Signature verification + idempotent handling.
import json
import time

import pytest

from spanstack_payments import (
    TEST_CARDS,
    EventStore,
    InvalidRequestError,
    WebhookHandler,
    WebhookVerificationError,
    make_test_event,
    sign_payload,
    signed_test_delivery,
    verify_stripe_signature,
)

SECRET = "whsec_test_secret"


def test_sign_and_verify_round_trip():
    payload = b'{"id":"evt_1","type":"invoice.paid"}'
    header = sign_payload(payload, SECRET)
    assert verify_stripe_signature(payload, header, SECRET) > 0
    assert verify_stripe_signature(payload.decode(), header, SECRET) > 0


def test_tampered_payload_rejected():
    payload = b'{"id":"evt_1"}'
    header = sign_payload(payload, SECRET)
    with pytest.raises(WebhookVerificationError):
        verify_stripe_signature(b'{"id":"evt_2"}', header, SECRET)


def test_wrong_secret_rejected():
    payload = b"{}"
    header = sign_payload(payload, SECRET)
    with pytest.raises(WebhookVerificationError):
        verify_stripe_signature(payload, header, "whsec_other")


def test_stale_timestamp_rejected_and_tolerance_override():
    payload = b"{}"
    old = int(time.time()) - 3600
    header = sign_payload(payload, SECRET, timestamp=old)
    with pytest.raises(WebhookVerificationError):
        verify_stripe_signature(payload, header, SECRET)
    assert verify_stripe_signature(payload, header, SECRET, tolerance=7200) == old
    assert verify_stripe_signature(payload, header, SECRET, tolerance=0) == old


def test_malformed_headers_rejected():
    for header in ["", "v1=abc", "t=123", "t=notanint,v1=abc", "garbage"]:
        with pytest.raises(WebhookVerificationError):
            verify_stripe_signature(b"{}", header, SECRET)


def test_multiple_v1_signatures_accepted():
    payload = b"{}"
    good = sign_payload(payload, SECRET)
    ts, sig = good.split(",")
    header = f"{ts},v1={'0' * 64},{sig}"
    assert verify_stripe_signature(payload, header, SECRET)


def test_event_store_dedupe():
    store = EventStore()
    assert store.claim("evt_1") is True
    assert store.claim("evt_1") is False
    assert "evt_1" in store and len(store) == 1


def test_handler_dispatch_and_idempotency():
    handler = WebhookHandler(SECRET)
    seen = []
    handler.on("checkout.session.completed", lambda e: seen.append(e.id))
    payload, header = signed_test_delivery(make_test_event(), secret=SECRET)
    event, processed = handler.handle(payload, header)
    assert processed and event.type == "checkout.session.completed"
    assert event.object["amount_total"] == 2000
    # Stripe retries the same delivery: verified again, not re-processed.
    event2, processed2 = handler.handle(payload, header)
    assert not processed2 and event2.id == event.id
    assert seen == [event.id]


def test_handler_decorator_and_wildcard():
    handler = WebhookHandler(SECRET)
    seen = []

    @handler.on("invoice.paid")
    def _paid(event):
        seen.append(("paid", event.id))

    handler.on("*", lambda e: seen.append(("any", e.id)))
    event = make_test_event("invoice.paid", {"id": "in_1"}, event_id="evt_paid")
    payload, header = signed_test_delivery(event, secret=SECRET)
    handler.handle(payload, header)
    assert seen == [("paid", "evt_paid"), ("any", "evt_paid")]


def test_handler_rejects_bad_signature_before_dispatch():
    handler = WebhookHandler(SECRET)
    seen = []
    handler.on("*", lambda e: seen.append(e))
    payload, _ = signed_test_delivery(secret=SECRET)
    with pytest.raises(WebhookVerificationError):
        handler.handle(payload, sign_payload(payload, "whsec_wrong"))
    assert seen == [] and len(handler.store) == 0


def test_handler_rejects_non_json_and_bad_event():
    handler = WebhookHandler(SECRET)
    payload = b"not json"
    with pytest.raises(InvalidRequestError):
        handler.handle(payload, sign_payload(payload, SECRET))
    payload = json.dumps({"nope": True}).encode()
    with pytest.raises(InvalidRequestError):
        handler.handle(payload, sign_payload(payload, SECRET))


def test_fixtures():
    assert TEST_CARDS["visa"] == "4242424242424242"
    payload, header = signed_test_delivery()
    assert verify_stripe_signature(payload, header, "whsec_test_spanstack_fixture")
    event = make_test_event("invoice.paid", {"id": "in_9"}, event_id="evt_9")
    assert event.to_dict()["data"]["object"]["id"] == "in_9"
