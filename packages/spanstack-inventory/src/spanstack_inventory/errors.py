"""Errors raised by spanstack-inventory."""

from __future__ import annotations


class InventoryError(Exception):
    """Base class for all inventory errors."""


class ValidationError(InventoryError, ValueError):
    """Input failed validation (bad quantity/cost/sku/date)."""


class NotFoundError(InventoryError, KeyError):
    """A referenced warehouse/product/batch does not exist."""


class DuplicateError(InventoryError, ValueError):
    """A warehouse code or product SKU already exists."""


class InsufficientStockError(InventoryError, ValueError):
    """An issue/transfer exceeds available stock (negative stock disabled)."""
