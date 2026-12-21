"""Stripe-shaped adapter over an injectable transport.

TESTED-MOCK ONLY: this package ships no HTTP client and never talks to
Stripe. A transport is any callable::

    transport(method, path, params, headers) -> dict   # parsed JSON body

``params`` uses Stripe's form-encoding bracket keys (``line_items[0][...]``).
Wire a real HTTPS transport yourself if/when you go live; use test keys
(``sk_test_...``) until then. The adapter refuses live-looking keys unless
explicitly allowed, to avoid accidental real charges from local dev.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .errors import GatewayError, InvalidRequestError
from .models import (
    CheckoutSession,
    CheckoutStatus,
    Customer,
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

Transport = Callable[[str, str, dict[str, Any], dict[str, str]], dict[str, Any]]


class MockTransport:
    """Records requests and returns queued/handler-produced responses."""

    def __init__(self, handler: Callable[..., dict[str, Any]] | None = None) -> None:
        self.requests: list[dict[str, Any]] = []
        self._queue: list[dict[str, Any]] = []
        self._handler = handler

    def queue(self, response: dict[str, Any]) -> MockTransport:
        self._queue.append(response)
        return self

    def __call__(
        self, method: str, path: str, params: dict[str, Any], headers: dict[str, str]
    ) -> dict[str, Any]:
        self.requests.append(
            {"method": method, "path": path, "params": dict(params), "headers": dict(headers)}
        )
        if self._handler is not None:
            return self._handler(method, path, params, headers)
        if self._queue:
            return self._queue.pop(0)
        # Default echo shaped loosely like a Stripe object.
        prefix = path.rstrip("/").rsplit("/", 1)[-1]
        return {"id": f"{prefix}_mock_{len(self.requests):04d}", "object": prefix}


class StripeAdapter:
    def __init__(
        self, transport: Transport, api_key: str = "sk_test_mock", *, allow_live_key: bool = False
    ) -> None:
        if not api_key.startswith(("sk_test_", "rk_test_")) and not allow_live_key:
            raise InvalidRequestError(
                "refusing non-test API key; pass allow_live_key=True only in production"
            )
        self._transport = transport
        self._api_key = api_key

    def _request(
        self, method: str, path: str, params: dict[str, Any], idempotency_key: str | None = None
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        response = self._transport(method, path, params, headers)
        if not isinstance(response, dict):
            raise GatewayError("transport returned a non-dict response")
        error = response.get("error")
        if isinstance(error, dict):
            raise GatewayError(str(error.get("message", "gateway error")), code=error.get("code"))
        return response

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
        metadata: dict[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> CheckoutSession:
        if not line_items:
            raise InvalidRequestError("checkout needs at least one line item")
        params: dict[str, Any] = {
            "mode": mode,
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        for i, item in enumerate(line_items):
            params[f"line_items[{i}][quantity]"] = item.quantity
            params[f"line_items[{i}][price_data][currency]"] = item.currency
            params[f"line_items[{i}][price_data][unit_amount]"] = item.amount
            params[f"line_items[{i}][price_data][product_data][name]"] = item.name
            if mode == "subscription":
                params[f"line_items[{i}][price_data][recurring][interval]"] = "month"
        if customer_id:
            params["customer"] = customer_id
        if customer_email:
            params["customer_email"] = customer_email
        for key, value in (metadata or {}).items():
            params[f"metadata[{key}]"] = value
        data = self._request("POST", "/v1/checkout/sessions", params, idempotency_key)
        return CheckoutSession(
            id=data.get("id", ""),
            status=CheckoutStatus(data.get("status", "open")),
            mode=data.get("mode", mode),
            currency=data.get("currency") or line_items[0].currency,
            amount_total=data.get("amount_total", sum(i.total for i in line_items)),
            success_url=success_url,
            cancel_url=cancel_url,
            customer_id=data.get("customer") or customer_id,
            customer_email=customer_email,
            line_items=list(line_items),
            payment_status=data.get("payment_status", "unpaid"),
            url=data.get("url"),
            expires_at=data.get("expires_at"),
            metadata=dict(metadata or {}),
        )

    def expire_checkout_session(self, session_id: str) -> dict[str, Any]:
        return self._request("POST", f"/v1/checkout/sessions/{session_id}/expire", {})

    # -- customers / subscriptions -----------------------------------------
    def create_customer(
        self,
        email: str | None = None,
        name: str | None = None,
        metadata: dict[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> Customer:
        params: dict[str, Any] = {}
        if email:
            params["email"] = email
        if name:
            params["name"] = name
        for key, value in (metadata or {}).items():
            params[f"metadata[{key}]"] = value
        data = self._request("POST", "/v1/customers", params, idempotency_key)
        return Customer(
            id=data.get("id", ""),
            email=data.get("email", email),
            name=data.get("name", name),
            metadata=dict(metadata or {}),
        )

    def create_subscription(
        self,
        customer_id: str,
        plan: Plan,
        *,
        trial_days: int | None = None,
        idempotency_key: str | None = None,
    ) -> Subscription:
        params: dict[str, Any] = {
            "customer": customer_id,
            "items[0][price_data][currency]": plan.currency,
            "items[0][price_data][unit_amount]": plan.amount,
            "items[0][price_data][recurring][interval]": plan.interval,
            "items[0][price_data][recurring][interval_count]": plan.interval_count,
            "items[0][price_data][product_data][name]": plan.name,
        }
        trial = plan.trial_days if trial_days is None else trial_days
        if trial:
            params["trial_period_days"] = trial
        data = self._request("POST", "/v1/subscriptions", params, idempotency_key)
        return Subscription(
            id=data.get("id", ""),
            customer_id=customer_id,
            plan_id=plan.id,
            status=SubscriptionStatus(data.get("status", "active")),
            current_period_start=data.get("current_period_start", 0),
            current_period_end=data.get("current_period_end", 0),
            trial_end=data.get("trial_end"),
        )

    def cancel_subscription(self, subscription_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/v1/subscriptions/{subscription_id}", {})

    # -- invoices / refunds --------------------------------------------------
    def create_invoice(
        self,
        customer_id: str,
        amount: int,
        currency: str = "usd",
        *,
        description: str | None = None,
        idempotency_key: str | None = None,
    ) -> Invoice:
        validate_amount(amount, allow_zero=True)
        currency = validate_currency(currency)
        # Stripe flow: invoice item first, then the invoice itself.
        self._request(
            "POST",
            "/v1/invoiceitems",
            {
                "customer": customer_id,
                "amount": amount,
                "currency": currency,
                **({"description": description} if description else {}),
            },
        )
        data = self._request(
            "POST",
            "/v1/invoices",
            {"customer": customer_id, "auto_advance": "true"},
            idempotency_key,
        )
        return Invoice(
            id=data.get("id", ""),
            customer_id=customer_id,
            amount_due=data.get("amount_due", amount),
            currency=data.get("currency", currency),
            status=InvoiceStatus(data.get("status", "draft")),
            amount_paid=data.get("amount_paid", 0),
            hosted_invoice_url=data.get("hosted_invoice_url"),
        )

    def pay_invoice(self, invoice_id: str) -> dict[str, Any]:
        return self._request("POST", f"/v1/invoices/{invoice_id}/pay", {})

    def create_refund(
        self,
        amount: int,
        currency: str = "usd",
        *,
        payment_intent_id: str | None = None,
        charge_id: str | None = None,
        reason: str | None = None,
        idempotency_key: str | None = None,
    ) -> Refund:
        validate_amount(amount)
        if not payment_intent_id and not charge_id:
            raise InvalidRequestError("refund needs payment_intent_id or charge_id")
        params: dict[str, Any] = {"amount": amount}
        if payment_intent_id:
            params["payment_intent"] = payment_intent_id
        if charge_id:
            params["charge"] = charge_id
        if reason:
            params["reason"] = reason
        data = self._request("POST", "/v1/refunds", params, idempotency_key)
        return Refund(
            id=data.get("id", ""),
            amount=data.get("amount", amount),
            currency=data.get("currency", validate_currency(currency)),
            status=RefundStatus(data.get("status", "pending")),
            payment_intent_id=payment_intent_id,
            charge_id=charge_id,
            reason=reason,
        )
