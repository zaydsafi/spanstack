"""Errors raised by spanstack-commerce."""

from __future__ import annotations


class CommerceError(Exception):
    """Base class for all commerce errors."""


class InvalidProductError(CommerceError, ValueError):
    """A product or variant failed validation."""


class DuplicateSKUError(CommerceError, ValueError):
    """A SKU was registered twice in one catalog."""


class UnknownSKUError(CommerceError, KeyError):
    """A SKU is not present in the catalog / inventory."""


class InsufficientStockError(CommerceError):
    """A reservation asked for more than the available stock (no oversell)."""


class InvalidReservationError(CommerceError, ValueError):
    """A reservation operation is invalid (unknown id, wrong state, bad qty)."""


class InvalidCartError(CommerceError, ValueError):
    """A cart operation is invalid (bad quantity, unknown line, empty cart)."""


class CouponError(CommerceError, ValueError):
    """Base class for coupon validation failures."""


class CouponExpiredError(CouponError):
    """The coupon is past its expiry (or not yet active)."""


class CouponUsageError(CouponError):
    """The coupon hit its total or per-customer usage limit."""


class CouponMinimumError(CouponError):
    """The cart subtotal is below the coupon's minimum subtotal."""


class InvalidOrderTransitionError(CommerceError, ValueError):
    """The requested order status transition is not allowed from the current status."""
