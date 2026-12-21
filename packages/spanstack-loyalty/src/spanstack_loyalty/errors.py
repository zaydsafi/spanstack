"""Errors raised by spanstack-loyalty."""

from __future__ import annotations


class LoyaltyError(Exception):
    """Base class for all loyalty errors."""


class ValidationError(LoyaltyError, ValueError):
    """Input failed validation (amount, currency, points, tier configuration)."""


class NotFoundError(LoyaltyError, KeyError):
    """A referenced account or coupon does not exist."""


class DuplicateError(LoyaltyError, ValueError):
    """An account or coupon code already exists."""


class InsufficientPointsError(LoyaltyError, ValueError):
    """The balance cannot cover the redemption; balances never go negative."""


class CouponError(LoyaltyError, ValueError):
    """A coupon cannot be redeemed (already used or expired)."""
