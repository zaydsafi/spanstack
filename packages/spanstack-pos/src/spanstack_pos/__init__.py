"""Spanstack POS: registers, shifts, catalog, sales, refunds, Z reports."""

from .errors import (
    DuplicateError,
    InsufficientPaymentError,
    InvalidTransitionError,
    NotFoundError,
    PosError,
    ValidationError,
)
from .pos import (
    POS,
    LineTotals,
    Payment,
    PaymentMethod,
    Product,
    Refund,
    RefundLine,
    Register,
    Sale,
    SaleLine,
    SaleStatus,
    SaleTotals,
    Shift,
    ShiftStatus,
    ShiftSummary,
    ZReport,
)

__version__ = "0.25.0-alpha"

__all__ = [
    "POS",
    "DuplicateError",
    "InsufficientPaymentError",
    "InvalidTransitionError",
    "LineTotals",
    "NotFoundError",
    "Payment",
    "PaymentMethod",
    "PosError",
    "Product",
    "Refund",
    "RefundLine",
    "Register",
    "Sale",
    "SaleLine",
    "SaleStatus",
    "SaleTotals",
    "Shift",
    "ShiftStatus",
    "ShiftSummary",
    "ValidationError",
    "ZReport",
    "__version__",
]
