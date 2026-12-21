"""Spanstack invoicing: customers, invoices, payments, credit, aging."""

from .errors import (
    InvalidTransitionError,
    InvoicingError,
    NotFoundError,
    OverpaymentError,
    ValidationError,
)
from .invoicing import (
    AGING_BUCKETS,
    AgingEntry,
    CreditApplication,
    CreditNote,
    CreditNoteStatus,
    Customer,
    Frequency,
    Invoice,
    InvoiceNumberSequence,
    InvoiceService,
    InvoiceStatus,
    LineItem,
    Payment,
    RecurringSchedule,
)

__version__ = "0.24.0-alpha"

__all__ = [
    "AGING_BUCKETS",
    "AgingEntry",
    "CreditApplication",
    "CreditNote",
    "CreditNoteStatus",
    "Customer",
    "Frequency",
    "InvalidTransitionError",
    "Invoice",
    "InvoiceNumberSequence",
    "InvoiceService",
    "InvoiceStatus",
    "InvoicingError",
    "LineItem",
    "NotFoundError",
    "OverpaymentError",
    "Payment",
    "RecurringSchedule",
    "ValidationError",
    "__version__",
]
