"""Spanstack Payments: checkout, subscriptions, invoices, refunds,
Stripe-shaped adapter over a mock transport, signed idempotent webhooks.
TESTED-MOCK only — no network, no real charges.
"""

from .errors import (
    GatewayError,
    InvalidRequestError,
    InvalidStateError,
    NotFoundError,
    PaymentsError,
    WebhookVerificationError,
)
from .fixtures import (
    TEST_CARDS,
    TEST_WEBHOOK_SECRET,
    make_test_event,
    seeded_fake_gateway,
    signed_test_delivery,
)
from .gateway import FakeGateway, PaymentGateway
from .models import (
    CheckoutSession,
    CheckoutStatus,
    Customer,
    Event,
    Invoice,
    InvoiceStatus,
    LineItem,
    Plan,
    Refund,
    RefundStatus,
    Subscription,
    SubscriptionStatus,
)
from .stripe_adapter import MockTransport, StripeAdapter
from .webhooks import EventStore, WebhookHandler, sign_payload, verify_stripe_signature

__version__ = "0.25.0-alpha"

__all__ = [
    "TEST_CARDS",
    "TEST_WEBHOOK_SECRET",
    "CheckoutSession",
    "CheckoutStatus",
    "Customer",
    "Event",
    "EventStore",
    "FakeGateway",
    "GatewayError",
    "InvalidRequestError",
    "InvalidStateError",
    "Invoice",
    "InvoiceStatus",
    "LineItem",
    "MockTransport",
    "NotFoundError",
    "PaymentGateway",
    "PaymentsError",
    "Plan",
    "Refund",
    "RefundStatus",
    "StripeAdapter",
    "Subscription",
    "SubscriptionStatus",
    "WebhookHandler",
    "WebhookVerificationError",
    "__version__",
    "make_test_event",
    "seeded_fake_gateway",
    "sign_payload",
    "signed_test_delivery",
    "verify_stripe_signature",
]
