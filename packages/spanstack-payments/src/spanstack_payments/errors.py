"""Errors for spanstack-payments."""


class PaymentsError(Exception):
    """Base error for this package."""


class InvalidRequestError(PaymentsError, ValueError):
    """Bad parameters (amount, currency, missing field, ...)."""


class NotFoundError(PaymentsError):
    """Referenced object does not exist in the gateway."""


class InvalidStateError(PaymentsError):
    """Operation not allowed in the object's current lifecycle state."""


class WebhookVerificationError(PaymentsError):
    """Signature missing/invalid or timestamp outside tolerance."""


class GatewayError(PaymentsError):
    """Transport/gateway returned an error response."""

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
