# spanstack-payments: fake gateway lifecycle + Stripe-shaped mock adapter.
import pytest

from spanstack_payments import (
    CheckoutStatus,
    FakeGateway,
    GatewayError,
    InvalidRequestError,
    InvalidStateError,
    InvoiceStatus,
    LineItem,
    MockTransport,
    NotFoundError,
    Plan,
    RefundStatus,
    StripeAdapter,
    SubscriptionStatus,
    seeded_fake_gateway,
)


@pytest.fixture
def gw():
    return FakeGateway()


def test_customer_create_and_lookup(gw):
    c = gw.create_customer(email="a@example.com", name="A")
    assert c.id.startswith("cus_test_") and gw.get_customer(c.id) is c
    with pytest.raises(InvalidRequestError):
        gw.create_customer(email="not-an-email")
    with pytest.raises(NotFoundError):
        gw.get_customer("cus_missing")


def test_checkout_create_totals_and_url(gw):
    s = gw.create_checkout_session(
        [LineItem("Book", 1500, "usd", quantity=2), LineItem("Pen", 500, "usd")],
        success_url="https://x.test/ok",
        cancel_url="https://x.test/no",
    )
    assert s.status is CheckoutStatus.OPEN
    assert s.amount_total == 3500 and s.currency == "usd" and s.url
    assert s.payment_status == "unpaid"


def test_checkout_validation(gw):
    with pytest.raises(InvalidRequestError):
        gw.create_checkout_session([], "https://x/ok", "https://x/no")
    with pytest.raises(InvalidRequestError):
        gw.create_checkout_session([LineItem("A", 100, "usd"), LineItem("B", 100, "eur")], "u", "v")
    with pytest.raises(InvalidRequestError):
        LineItem("A", -1, "usd")
    with pytest.raises(InvalidRequestError):
        LineItem("A", 100, "dollars")


def test_checkout_complete_and_expire(gw):
    s = gw.create_checkout_session([LineItem("A", 100)], "u", "v")
    done = gw.complete_checkout_session(s.id)
    assert done.status is CheckoutStatus.COMPLETE and done.payment_status == "paid"
    with pytest.raises(InvalidStateError):
        gw.complete_checkout_session(s.id)
    s2 = gw.create_checkout_session([LineItem("A", 100)], "u", "v")
    assert gw.expire_checkout_session(s2.id).status is CheckoutStatus.EXPIRED
    with pytest.raises(InvalidStateError):
        gw.complete_checkout_session(s2.id)


def test_checkout_emits_events(gw):
    s = gw.create_checkout_session([LineItem("A", 100)], "u", "v")
    gw.complete_checkout_session(s.id)
    types = [e.type for e in gw.events]
    assert "checkout.session.created" in types
    assert "checkout.session.completed" in types


def test_subscription_active_creates_paid_invoice(gw):
    c = gw.create_customer(email="a@example.com")
    plan = gw.create_plan("Pro", 2000, "usd", interval="month")
    sub = gw.create_subscription(c.id, plan)
    assert sub.status is SubscriptionStatus.ACTIVE
    assert sub.current_period_end > sub.current_period_start
    invoices = [i for i in gw.invoices.values() if i.subscription_id == sub.id]
    assert len(invoices) == 1 and invoices[0].status is InvoiceStatus.PAID


def test_subscription_trial_then_cancel(gw):
    c = gw.create_customer()
    plan = gw.create_plan("Pro", 2000, trial_days=14)
    sub = gw.create_subscription(c.id, plan.id)
    assert sub.status is SubscriptionStatus.TRIALING and sub.trial_end
    assert not gw.invoices  # no charge during trial
    sub = gw.cancel_subscription(sub.id, at_period_end=True)
    assert sub.cancel_at_period_end and sub.status is SubscriptionStatus.TRIALING
    sub = gw.cancel_subscription(sub.id)
    assert sub.status is SubscriptionStatus.CANCELED and sub.canceled_at
    with pytest.raises(InvalidStateError):
        gw.cancel_subscription(sub.id)


def test_subscription_past_due(gw):
    c = gw.create_customer()
    sub = gw.create_subscription(c.id, gw.create_plan("Pro", 100))
    assert gw.mark_subscription_past_due(sub.id).status is SubscriptionStatus.PAST_DUE


def test_plan_validation(gw):
    with pytest.raises(InvalidRequestError):
        gw.create_plan("Bad", 100, interval="fortnight")
    with pytest.raises(InvalidRequestError):
        Plan(id="p", name="Bad", amount=-5)


def test_invoice_lifecycle_partial_payments(gw):
    c = gw.create_customer()
    inv = gw.create_invoice(c.id, 5000, "usd")
    assert inv.status is InvoiceStatus.DRAFT and inv.amount_remaining == 5000
    gw.finalize_invoice(inv.id)
    gw.pay_invoice(inv.id, 2000)
    assert inv.status is InvoiceStatus.OPEN and inv.amount_remaining == 3000
    gw.pay_invoice(inv.id)
    assert inv.status is InvoiceStatus.PAID and inv.amount_paid == 5000
    with pytest.raises(InvalidStateError):
        gw.pay_invoice(inv.id)
    with pytest.raises(InvalidStateError):
        gw.void_invoice(inv.id)


def test_invoice_void_and_overpay(gw):
    c = gw.create_customer()
    inv = gw.create_invoice(c.id, 1000)
    gw.finalize_invoice(inv.id)
    with pytest.raises(InvalidRequestError):
        gw.pay_invoice(inv.id, 1001)
    assert gw.void_invoice(inv.id).status is InvoiceStatus.VOID


def test_refund(gw):
    r = gw.create_refund(1500, "usd", payment_intent_id="pi_test_1", reason="requested_by_customer")
    assert r.status is RefundStatus.SUCCEEDED and r.id.startswith("re_test_")
    with pytest.raises(InvalidRequestError):
        gw.create_refund(0)
    with pytest.raises(InvalidRequestError):
        gw.create_refund(100, reason="changed_mind")


def test_seeded_fixture_gateway():
    gw = seeded_fake_gateway()
    assert len(gw.customers) == len(gw.subscriptions) == 1
    assert next(iter(gw.sessions.values())).status is CheckoutStatus.COMPLETE


# -- Stripe adapter over mock transport ------------------------------------


def test_stripe_checkout_request_shape():
    transport = MockTransport().queue(
        {
            "id": "cs_test_123",
            "status": "open",
            "url": "https://checkout.stripe.test/x",
            "amount_total": 2000,
            "currency": "usd",
            "payment_status": "unpaid",
        }
    )
    adapter = StripeAdapter(transport)
    session = adapter.create_checkout_session(
        [LineItem("Pro", 2000, "usd")],
        "https://x/ok",
        "https://x/no",
        customer_email="a@example.com",
        metadata={"order": "42"},
        idempotency_key="idem-1",
    )
    assert session.id == "cs_test_123" and session.url.endswith("/x")
    req = transport.requests[0]
    assert req["method"] == "POST" and req["path"] == "/v1/checkout/sessions"
    assert req["params"]["line_items[0][price_data][unit_amount]"] == 2000
    assert req["params"]["line_items[0][price_data][currency]"] == "usd"
    assert req["params"]["metadata[order]"] == "42"
    assert req["headers"]["Authorization"] == "Bearer sk_test_mock"
    assert req["headers"]["Idempotency-Key"] == "idem-1"


def test_stripe_customer_and_subscription():
    transport = MockTransport()
    transport.queue({"id": "cus_1", "email": "a@example.com"})
    transport.queue({"id": "sub_1", "status": "trialing", "trial_end": 123})
    adapter = StripeAdapter(transport)
    customer = adapter.create_customer(email="a@example.com")
    plan = Plan(id="price_1", name="Pro", amount=2000, trial_days=7)
    sub = adapter.create_subscription(customer.id, plan)
    assert customer.id == "cus_1" and sub.status is SubscriptionStatus.TRIALING
    params = transport.requests[1]["params"]
    assert transport.requests[1]["path"] == "/v1/subscriptions"
    assert params["items[0][price_data][recurring][interval]"] == "month"
    assert params["trial_period_days"] == 7


def test_stripe_invoice_two_step_and_refund():
    transport = MockTransport()
    transport.queue({"id": "ii_1"})
    transport.queue({"id": "in_1", "status": "open", "amount_due": 5000})
    transport.queue({"id": "re_1", "status": "succeeded", "amount": 500})
    adapter = StripeAdapter(transport)
    invoice = adapter.create_invoice("cus_1", 5000, "usd", description="Work")
    assert invoice.id == "in_1" and invoice.status is InvoiceStatus.OPEN
    assert [r["path"] for r in transport.requests] == ["/v1/invoiceitems", "/v1/invoices"]
    refund = adapter.create_refund(500, payment_intent_id="pi_1")
    assert refund.status is RefundStatus.SUCCEEDED
    assert transport.requests[2]["params"]["payment_intent"] == "pi_1"
    with pytest.raises(InvalidRequestError):
        adapter.create_refund(500)  # no charge/payment_intent


def test_stripe_error_response_raises():
    transport = MockTransport().queue(
        {"error": {"message": "No such customer", "code": "resource_missing"}}
    )
    with pytest.raises(GatewayError) as exc:
        StripeAdapter(transport).create_customer(email="a@example.com")
    assert exc.value.code == "resource_missing"


def test_stripe_refuses_live_key_by_default():
    with pytest.raises(InvalidRequestError):
        StripeAdapter(MockTransport(), api_key="sk_live_real")
    StripeAdapter(MockTransport(), api_key="sk_live_real", allow_live_key=True)


def test_mock_transport_records_and_defaults():
    transport = MockTransport()
    adapter = StripeAdapter(transport)
    adapter.expire_checkout_session("cs_1")
    adapter.cancel_subscription("sub_1")
    adapter.pay_invoice("in_1")
    paths = [(r["method"], r["path"]) for r in transport.requests]
    assert paths == [
        ("POST", "/v1/checkout/sessions/cs_1/expire"),
        ("DELETE", "/v1/subscriptions/sub_1"),
        ("POST", "/v1/invoices/in_1/pay"),
    ]
