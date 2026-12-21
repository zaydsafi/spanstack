"""Errors raised by spanstack-webhooks."""

from __future__ import annotations


class WebhookError(Exception):
    """Base class for all webhook errors."""


class InvalidSubscriptionError(WebhookError, ValueError):
    """A subscription failed validation (bad URL, no events, empty secret)."""


class UnknownSubscriptionError(WebhookError, KeyError):
    """A subscription id is not registered with the dispatcher."""


class InvalidEventError(WebhookError, ValueError):
    """An event type or payload failed validation."""


class UnknownDeliveryError(WebhookError, KeyError):
    """A delivery id is not present in the delivery log."""


class InvalidDeliveryStateError(WebhookError, ValueError):
    """An operation is not allowed from the delivery's current status."""


class SignatureVerificationError(WebhookError, ValueError):
    """An inbound signature is missing, malformed, or does not match."""


class ReplayError(SignatureVerificationError):
    """An inbound timestamp is outside the allowed tolerance (possible replay)."""
