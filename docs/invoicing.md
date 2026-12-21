# Invoicing (`spanstack-invoicing`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Invoicing domain core for Spanstack: customers, invoices with line items
(quantity, unit price, per-line tax rate and discount rate), exact
`Decimal` totals, payments, credit notes, aging buckets, recurring invoice
schedules, sequential numbering, and standalone print/PDF-ready HTML
rendering. Stdlib only; no network, no persistence. A plain
`InvoiceService` class holds all state, so an MVC controller can wrap it
directly.

Global-first: no locale, timezone or currency defaults. Every invoice and
credit note names its currency explicitly (3-letter code), balances and
aging are grouped per currency (never summed across), "today" comes from an
injected clock, and money rounding is half-up to a configurable number of
decimal places (2 by default; use 0 or 3 for currencies that need it).
Floats are rejected for money — pass `Decimal`, `int` or `str`.

```python
from datetime import UTC, datetime
from spanstack_invoicing import InvoiceService

svc = InvoiceService(clock=lambda: datetime.now(UTC))
customer = svc.add_customer("Acme", email="ap@acme.example")
invoice = svc.create_invoice(
    customer.id,
    "USD",
    [
        {
            "description": "Consulting",
            "quantity": "2",
            "unit_price": "50.00",
            "tax_rate": "0.20",
            "discount_rate": "0.10",
        }
    ],
    due_terms_days=30,
)
invoice.number  # "INV-0001"
invoice.total  # Decimal("108.00")  (90 net + 18 tax)
svc.send_invoice(invoice.id)
svc.record_payment(invoice.id, "50")  # partially_paid
svc.record_payment(invoice.id, "58")  # paid
svc.aging_report()  # {"current": {}, "1-30": {...}, ...} per currency
html = svc.render_invoice_html(invoice.id, seller_name="My Shop")
```

## Pieces

- Statuses: `draft → sent → partially_paid → paid`, plus `overdue`
  (derived by `invoice.effective_status(as_of)`, persisted by
  `svc.mark_overdue(as_of)`) and `void`. Lines are editable only in draft;
  an invoice with payments/credit applied cannot be voided (use a credit
  note). Payments/credit apply only to open invoices.
- Totals: per line, gross = qty × unit price, discount and tax are computed
  on the rounded amounts, each step half-up. `invoice.subtotal` is net of
  discounts; `gross_subtotal`, `discount_total`, `tax_total`, `total`,
  `amount_paid`, `credit_applied` and `balance_due` are exact Decimals.
- Payments allocate against the balance. Overpayment raises
  `OverpaymentError` unless `allow_overpayment_as_credit=True` (service or
  per-payment), in which case the excess becomes a customer credit note
  (`payment.excess_credit_note_id`).
- Credit notes (`CN-0001`, …) apply wholly or partly to an open invoice of
  the same customer and currency; unapplied balances are tracked per
  currency via `customer_credit_balance()`.
- Aging: `aging_report(as_of)` / `aging_details(as_of)` bucket open
  balances into `current`, `1-30`, `31-60`, `61-90`, `90+` days overdue.
- Recurring: `add_recurring_schedule(..., frequency="weekly|monthly|"
  "quarterly|yearly", start_date=..., occurrences=..., end_date=...)` and
  `generate_due_recurring(as_of, send=False)` create one invoice per due
  period, catching up missed periods; month-end dates clamp (Jan 31 →
  Feb 28). Numbering is configurable (`number_prefix/start/width`,
  `InvoiceNumberSequence`).
- `render_invoice_html()` returns a standalone document with inline print
  CSS (`@page` margins) suitable for browser print-to-PDF; all interpolated
  text is HTML-escaped.

## Honest limits

- In-memory, single-process domain core: no database, no multi-process
  coordination, no auth/permissions, no email sending, no payment gateway,
  no tax-rate lookup or jurisdiction rules — the host supplies rates,
  persistence, identity and delivery.
- No currency conversion (pair with spanstack-money), no partial refunds
  beyond credit notes, no dunning/reminders, no audit log beyond the
  payments/credit applications stored on each invoice.
- HTML is print-ready, not a PDF generator; rendering to PDF is the host's
  job (browser print, WeasyPrint, etc.).
- IDs are process-local sequences (`invoice-1`, …); hosts that persist must
  map or replace them. Recurring generation is pull-based — the host must
  call `generate_due_recurring` on its own schedule.
