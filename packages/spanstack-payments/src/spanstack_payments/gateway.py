"""Gateway protocol + FakeGateway: a full in-memory test-mode gateway for
local development and tests. No network, no real charges, ever."""

from __future__ import annotations

import itertools
import time
from typing import Any, Protocol, runtime_checkable

from .errors import InvalidRequestError, InvalidStateError, NotFoundError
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
    validate_amount,
    validate_currency,
)

_INTERVAL_SECONDS = {"day": 86400, "week": 604800, "month": 2592000, "year": 31536000}


@runtime_checkable
class PaymentGateway(Protocol):
    def create_customer(
        self, email: str | None = None, name: str | None = None, **kw: Any
    ) -> Customer: ...

    def create_checkout_session(
        self, line_items: list[LineItem], success_url: str, cancel_url: str, **kw: Any
    ) -> CheckoutSession: ...

    def create_subscription(self, customer_id: str, plan: Plan, **kw: Any) -> Subscription: ...

    def create_invoice(
        self, customer_id: str, amount: int, currency: str = "usd", **kw: Any
    ) -> Invoice: ...

    def create_refund(self, amount: int, currency: str = "usd", **kw: Any) -> Refund: ...


class FakeGateway:
    """Deterministic in-memory gateway (ids like ``cs_test_0001``).

    Records emitted webhook-style events in ``self.events`` so local code
    can exercise the same handling path as real webhooks.
    """

    def __init__(self) -> None:
        self.customers: dict[str, Customer] = {}
        self.sessions: dict[str, CheckoutSession] = {}
        self.plans: dict[str, Plan] = {}
        self.subscriptions: dict[str, Subscription] = {}
        self.invoices: dict[str, Invoice] = {}
        self.refunds: dict[str, Refund] = {}
        self.events: list[Event] = []
        self._counters: dict[str, itertools.count] = {}

    def _id(self, prefix: str) -> str:
        counter = self._counters.setdefault(prefix, itertools.count(1))
        return f"{prefix}_test_{next(counter):04d}"

    def _emit(self, type_: str, obj: dict[str, Any]) -> Event:
        event = Event(id=self._id("evt"), type=type_, data={"object": obj})
        self.events.append(event)
        return event

    # -- customers --------------------------------------------------------
    def create_customer(
        self,
        email: str | None = None,
        name: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> Customer:
        if email is not None and "@" not in email:
            raise InvalidRequestError(f"invalid email {email!r}")
        customer = Customer(
            id=self._id("cus"), email=email, name=name, metadata=dict(metadata or {})
        )
        self.customers[customer.id] = customer
        self._emit("customer.created", {"id": customer.id, "email": email})
        return customer

    def get_customer(self, customer_id: str) -> Customer:
        try:
            return self.customers[customer_id]
        except KeyError:
            raise NotFoundError(f"no customer {customer_id}") from None

    # -- checkout ---------------------------------------------------------
    def create_checkout_session(
        self,
        line_items: list[LineItem],
        success_url: str,
        cancel_url: str,
        *,
        mode: str = "payment",
        customer_id: str | None = None,
        customer_email: str | None = None,
        expires_in: int = 86400,
        metadata: dict[str, str] | None = None,
    ) -> CheckoutSession:
        if not line_items:
            raise InvalidRequestError("checkout needs at least one line item")
        if not success_url or not cancel_url:
            raise InvalidRequestError("success_url and cancel_url are required")
        if mode not in {"payment", "subscription", "setup"}:
            raise InvalidRequestError(f"bad checkout mode {mode!r}")
        currencies = {item.currency for item in line_items}
        if len(currencies) != 1:
            raise InvalidRequestError("all line items must share one currency")
        if customer_id is not None:
            self.get_customer(customer_id)
        session = CheckoutSession(
            id=self._id("cs"),
            mode=mode,
            currency=currencies.pop(),
            amount_total=sum(item.total for item in line_items),
            success_url=success_url,
            cancel_url=cancel_url,
            customer_id=customer_id,
            customer_email=customer_email,
            line_items=list(line_items),
            expires_at=int(time.time()) + expires_in,
            metadata=dict(metadata or {}),
        )
        session.url = f"https://checkout.fake.test/pay/{session.id}"
        self.sessions[session.id] = session
        self._emit(
            "checkout.session.created", {"id": session.id, "amount_total": session.amount_total}
        )
        return session

    def get_checkout_session(self, session_id: str) -> CheckoutSession:
        try:
            return self.sessions[session_id]
        except KeyError:
            raise NotFoundError(f"no checkout session {session_id}") from None

    def _open_session(self, session_id: str) -> CheckoutSession:
        session = self.get_checkout_session(session_id)
        if session.status is not CheckoutStatus.OPEN:
            raise InvalidStateError(f"session {session_id} is {session.status}, not open")
        if session.expires_at and time.time() > session.expires_at:
            session.status = CheckoutStatus.EXPIRED
            raise InvalidStateError(f"session {session_id} has expired")
        return session

    def complete_checkout_session(self, session_id: str) -> CheckoutSession:
        session = self._open_session(session_id)
        session.status = CheckoutStatus.COMPLETE
        session.payment_status = "paid" if session.amount_total else "no_payment_required"
        self._emit(
            "checkout.session.completed",
            {
                "id": session.id,
                "amount_total": session.amount_total,
                "payment_status": session.payment_status,
            },
        )
        return session

    def expire_checkout_session(self, session_id: str) -> CheckoutSession:
        session = self._open_session(session_id)
        session.status = CheckoutStatus.EXPIRED
        self._emit("checkout.session.expired", {"id": session.id})
        return session

    # -- plans & subscriptions ---------------------------------------------
    def create_plan(
        self,
        name: str,
        amount: int,
        currency: str = "usd",
        interval: str = "month",
        interval_count: int = 1,
        trial_days: int = 0,
    ) -> Plan:
        plan = Plan(
            id=self._id("price"),
            name=name,
            amount=amount,
            currency=currency,
            interval=interval,
            interval_count=interval_count,
            trial_days=trial_days,
        )
        self.plans[plan.id] = plan
        return plan

    def create_subscription(
        self, customer_id: str, plan: Plan | str, metadata: dict[str, str] | None = None
    ) -> Subscription:
        self.get_customer(customer_id)
        if isinstance(plan, str):
            try:
                plan = self.plans[plan]
            except KeyError:
                raise NotFoundError(f"no plan {plan}") from None
        now = int(time.time())
        period = _INTERVAL_SECONDS[plan.interval] * plan.interval_count
        trialing = plan.trial_days > 0
        sub = Subscription(
            id=self._id("sub"),
            customer_id=customer_id,
            plan_id=plan.id,
            status=SubscriptionStatus.TRIALING if trialing else SubscriptionStatus.ACTIVE,
            current_period_start=now,
            current_period_end=now + (plan.trial_days * 86400 if trialing else period),
            trial_end=now + plan.trial_days * 86400 if trialing else None,
            metadata=dict(metadata or {}),
        )
        self.subscriptions[sub.id] = sub
        if not trialing and plan.amount:
            invoice = self.create_invoice(
                customer_id, plan.amount, plan.currency, subscription_id=sub.id
            )
            self.finalize_invoice(invoice.id)
            self.pay_invoice(invoice.id)
        self._emit("customer.subscription.created", {"id": sub.id, "status": str(sub.status)})
        return sub

    def get_subscription(self, subscription_id: str) -> Subscription:
        try:
            return self.subscriptions[subscription_id]
        except KeyError:
            raise NotFoundError(f"no subscription {subscription_id}") from None

    def cancel_subscription(
        self, subscription_id: str, *, at_period_end: bool = False
    ) -> Subscription:
        sub = self.get_subscription(subscription_id)
        if sub.status is SubscriptionStatus.CANCELED:
            raise InvalidStateError(f"subscription {subscription_id} already canceled")
        if at_period_end:
            sub.cancel_at_period_end = True
        else:
            sub.status = SubscriptionStatus.CANCELED
            sub.canceled_at = int(time.time())
            self._emit("customer.subscription.deleted", {"id": sub.id})
        return sub

    def mark_subscription_past_due(self, subscription_id: str) -> Subscription:
        sub = self.get_subscription(subscription_id)
        if sub.status is SubscriptionStatus.CANCELED:
            raise InvalidStateError("canceled subscription cannot go past due")
        sub.status = SubscriptionStatus.PAST_DUE
        return sub

    # -- invoices -----------------------------------------------------------
    def create_invoice(
        self,
        customer_id: str,
        amount: int,
        currency: str = "usd",
        *,
        subscription_id: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> Invoice:
        self.get_customer(customer_id)
        validate_amount(amount, allow_zero=True)
        invoice = Invoice(
            id=self._id("in"),
            customer_id=customer_id,
            amount_due=amount,
            currency=validate_currency(currency),
            subscription_id=subscription_id,
            metadata=dict(metadata or {}),
        )
        invoice.hosted_invoice_url = f"https://invoice.fake.test/{invoice.id}"
        self.invoices[invoice.id] = invoice
        self._emit("invoice.created", {"id": invoice.id, "amount_due": amount})
        return invoice

    def get_invoice(self, invoice_id: str) -> Invoice:
        try:
            return self.invoices[invoice_id]
        except KeyError:
            raise NotFoundError(f"no invoice {invoice_id}") from None

    def finalize_invoice(self, invoice_id: str) -> Invoice:
        invoice = self.get_invoice(invoice_id)
        if invoice.status is not InvoiceStatus.DRAFT:
            raise InvalidStateError(f"invoice {invoice_id} is {invoice.status}, not draft")
        invoice.status = InvoiceStatus.OPEN
        self._emit("invoice.finalized", {"id": invoice.id})
        return invoice

    def pay_invoice(self, invoice_id: str, amount: int | None = None) -> Invoice:
        invoice = self.get_invoice(invoice_id)
        if invoice.status is InvoiceStatus.DRAFT:
            self.finalize_invoice(invoice_id)
        if invoice.status is not InvoiceStatus.OPEN:
            raise InvalidStateError(f"invoice {invoice_id} is {invoice.status}, not open")
        paid = invoice.amount_remaining if amount is None else validate_amount(amount)
        if paid > invoice.amount_remaining:
            raise InvalidRequestError("payment exceeds amount remaining")
        invoice.amount_paid += paid
        if invoice.amount_remaining == 0:
            invoice.status = InvoiceStatus.PAID
            self._emit("invoice.paid", {"id": invoice.id, "amount_paid": invoice.amount_paid})
        return invoice

    def void_invoice(self, invoice_id: str) -> Invoice:
        invoice = self.get_invoice(invoice_id)
        if invoice.status is InvoiceStatus.PAID:
            raise InvalidStateError("paid invoice cannot be voided")
        invoice.status = InvoiceStatus.VOID
        return invoice

    # -- refunds ------------------------------------------------------------
    def create_refund(
        self,
        amount: int,
        currency: str = "usd",
        *,
        payment_intent_id: str | None = None,
        charge_id: str | None = None,
        reason: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> Refund:
        validate_amount(amount)
        if reason is not None and reason not in {
            "duplicate",
            "fraudulent",
            "requested_by_customer",
        }:
            raise InvalidRequestError(f"bad refund reason {reason!r}")
        refund = Refund(
            id=self._id("re"),
            amount=amount,
            currency=validate_currency(currency),
            status=RefundStatus.SUCCEEDED,
            payment_intent_id=payment_intent_id,
            charge_id=charge_id,
            reason=reason,
            metadata=dict(metadata or {}),
        )
        self.refunds[refund.id] = refund
        self._emit("charge.refunded", {"id": refund.id, "amount": amount})
        return refund
