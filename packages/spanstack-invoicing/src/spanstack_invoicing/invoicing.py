"""In-memory invoicing domain core: customers, invoices, payments, credit.

Global-first: no locale, timezone or currency defaults. Every invoice names
its currency explicitly (3-letter code), amounts are exact ``Decimal``
(floats are rejected), rounding is half-up to a configurable number of
decimal places, and "today" comes from an injected clock.

A plain service class (:class:`InvoiceService`) holds all state, so an MVC
controller can wrap it directly; there is no persistence or network here.
"""

from __future__ import annotations

import calendar
import html
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from .errors import (
    InvalidTransitionError,
    NotFoundError,
    OverpaymentError,
    ValidationError,
)

_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ZERO = Decimal(0)

#: Aging bucket names, in report order.
AGING_BUCKETS: tuple[str, ...] = ("current", "1-30", "31-60", "61-90", "90+")


def _decimal(value: Decimal | int | str, name: str) -> Decimal:
    if isinstance(value, (float, bool)):
        raise ValidationError(f"{name} must be Decimal/int/str, not float")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid {name}: {value!r}") from exc
    if not result.is_finite():
        raise ValidationError(f"{name} must be finite")
    return result


def _currency(value: str) -> str:
    if not value or not _CURRENCY_RE.match(str(value).strip()):
        raise ValidationError("currency must be an explicit 3-letter code")
    return str(value).strip().upper()


def _quantum(places: int) -> Decimal:
    return Decimal(1).scaleb(-places)


def _round(amount: Decimal, places: int) -> Decimal:
    return amount.quantize(_quantum(places), rounding=ROUND_HALF_UP)


class InvoiceStatus(StrEnum):
    DRAFT = "draft"
    SENT = "sent"
    PAID = "paid"
    PARTIALLY_PAID = "partially_paid"
    OVERDUE = "overdue"
    VOID = "void"


class CreditNoteStatus(StrEnum):
    OPEN = "open"
    PARTIALLY_APPLIED = "partially_applied"
    APPLIED = "applied"
    VOID = "void"


class Frequency(StrEnum):
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


@dataclass(frozen=True)
class LineItem:
    """One invoice line. ``tax_rate``/``discount_rate`` are fractions (0.2 = 20%)."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    tax_rate: Decimal = ZERO
    discount_rate: Decimal = ZERO

    def __post_init__(self) -> None:
        if not str(self.description).strip():
            raise ValidationError("line description must not be empty")
        for name in ("quantity", "unit_price", "tax_rate", "discount_rate"):
            object.__setattr__(self, name, _decimal(getattr(self, name), name))
        if self.quantity <= 0:
            raise ValidationError("line quantity must be positive")
        if self.unit_price < 0:
            raise ValidationError("line unit_price must not be negative")
        if self.tax_rate < 0:
            raise ValidationError("line tax_rate must not be negative")
        if not ZERO <= self.discount_rate <= 1:
            raise ValidationError("line discount_rate must be between 0 and 1")

    def gross(self, places: int = 2) -> Decimal:
        return _round(self.quantity * self.unit_price, places)

    def discount(self, places: int = 2) -> Decimal:
        return _round(self.gross(places) * self.discount_rate, places)

    def net(self, places: int = 2) -> Decimal:
        """Amount after discount, before tax (the taxable amount)."""
        return self.gross(places) - self.discount(places)

    def tax(self, places: int = 2) -> Decimal:
        return _round(self.net(places) * self.tax_rate, places)

    def total(self, places: int = 2) -> Decimal:
        return self.net(places) + self.tax(places)


@dataclass
class Customer:
    id: str
    name: str
    email: str | None = None
    address: str = ""
    tax_id: str = ""


@dataclass
class Payment:
    id: str
    invoice_id: str
    amount: Decimal  # amount allocated to the invoice
    currency: str
    paid_on: date
    method: str = ""
    reference: str = ""
    excess_credit_note_id: str | None = None  # set when overpayment became credit


@dataclass
class CreditApplication:
    credit_note_id: str
    amount: Decimal


@dataclass
class Invoice:
    id: str
    number: str
    customer_id: str
    currency: str
    lines: list[LineItem]
    issue_date: date
    due_date: date
    status: InvoiceStatus = InvoiceStatus.DRAFT
    notes: str = ""
    decimal_places: int = 2
    payments: list[Payment] = field(default_factory=list)
    credit_applications: list[CreditApplication] = field(default_factory=list)
    recurring_schedule_id: str | None = None

    @property
    def gross_subtotal(self) -> Decimal:
        return sum((line.gross(self.decimal_places) for line in self.lines), ZERO)

    @property
    def discount_total(self) -> Decimal:
        return sum((line.discount(self.decimal_places) for line in self.lines), ZERO)

    @property
    def subtotal(self) -> Decimal:
        """Net of discounts, before tax."""
        return sum((line.net(self.decimal_places) for line in self.lines), ZERO)

    @property
    def tax_total(self) -> Decimal:
        return sum((line.tax(self.decimal_places) for line in self.lines), ZERO)

    @property
    def total(self) -> Decimal:
        return self.subtotal + self.tax_total

    @property
    def amount_paid(self) -> Decimal:
        return sum((p.amount for p in self.payments), ZERO)

    @property
    def credit_applied(self) -> Decimal:
        return sum((c.amount for c in self.credit_applications), ZERO)

    @property
    def balance_due(self) -> Decimal:
        return self.total - self.amount_paid - self.credit_applied

    @property
    def is_open(self) -> bool:
        return self.status in (
            InvoiceStatus.SENT,
            InvoiceStatus.PARTIALLY_PAID,
            InvoiceStatus.OVERDUE,
        )

    def effective_status(self, as_of: date) -> InvoiceStatus:
        """Stored status, with sent/partially-paid past due shown as overdue."""
        if (
            self.status in (InvoiceStatus.SENT, InvoiceStatus.PARTIALLY_PAID)
            and self.balance_due > 0
            and as_of > self.due_date
        ):
            return InvoiceStatus.OVERDUE
        return self.status


@dataclass
class CreditNote:
    id: str
    number: str
    customer_id: str
    currency: str
    amount: Decimal
    reason: str = ""
    issued_on: date | None = None
    applied_amount: Decimal = ZERO
    status: CreditNoteStatus = CreditNoteStatus.OPEN

    @property
    def remaining(self) -> Decimal:
        return self.amount - self.applied_amount


@dataclass
class RecurringSchedule:
    id: str
    customer_id: str
    currency: str
    lines: tuple[LineItem, ...]
    frequency: Frequency
    next_run: date
    due_terms_days: int = 30
    end_date: date | None = None
    occurrences_remaining: int | None = None
    active: bool = True
    notes: str = ""
    generated_invoice_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AgingEntry:
    invoice_id: str
    number: str
    customer_id: str
    currency: str
    bucket: str
    days_overdue: int
    balance_due: Decimal
    due_date: date


def _bucket_for(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "current"
    if days_overdue <= 30:
        return "1-30"
    if days_overdue <= 60:
        return "31-60"
    if days_overdue <= 90:
        return "61-90"
    return "90+"


def _add_months(day: date, months: int) -> date:
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def _advance(day: date, frequency: Frequency) -> date:
    if frequency is Frequency.WEEKLY:
        return day + timedelta(days=7)
    if frequency is Frequency.MONTHLY:
        return _add_months(day, 1)
    if frequency is Frequency.QUARTERLY:
        return _add_months(day, 3)
    return _add_months(day, 12)


class InvoiceNumberSequence:
    """Monotonic document numbers like ``INV-0001`` (prefix/start/width)."""

    def __init__(self, prefix: str = "INV-", start: int = 1, width: int = 4) -> None:
        if start < 0 or width < 1:
            raise ValidationError("number start must be >= 0 and width >= 1")
        self.prefix = prefix
        self.width = width
        self._next = start

    def peek(self) -> str:
        return f"{self.prefix}{self._next:0{self.width}d}"

    def next(self) -> str:
        value = self.peek()
        self._next += 1
        return value


LineInput = LineItem | Mapping[str, Any]


def _coerce_line(item: LineInput) -> LineItem:
    if isinstance(item, LineItem):
        return item
    if isinstance(item, Mapping):
        try:
            return LineItem(
                description=str(item["description"]),
                quantity=item["quantity"],
                unit_price=item["unit_price"],
                tax_rate=item.get("tax_rate", ZERO),
                discount_rate=item.get("discount_rate", ZERO),
            )
        except KeyError as exc:
            raise ValidationError(f"line is missing {exc}") from exc
    raise ValidationError(f"unsupported line item: {item!r}")


class InvoiceService:
    """Plain in-memory service: customers, invoices, payments, credit, aging.

    ``clock`` returns a timezone-aware datetime (defaults to UTC now);
    ``decimal_places`` controls half-up money rounding (2 for most
    currencies, 0/3 for others). Overpayments raise unless
    ``allow_overpayment_as_credit`` (or a per-payment override) turns the
    excess into a customer credit note.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        decimal_places: int = 2,
        number_prefix: str = "INV-",
        number_start: int = 1,
        number_width: int = 4,
        credit_number_prefix: str = "CN-",
        allow_overpayment_as_credit: bool = False,
    ) -> None:
        if decimal_places < 0:
            raise ValidationError("decimal_places must be >= 0")
        self._clock = clock or (lambda: datetime.now(UTC))
        self.decimal_places = decimal_places
        self.allow_overpayment_as_credit = allow_overpayment_as_credit
        self._numbers = InvoiceNumberSequence(number_prefix, number_start, number_width)
        self._credit_numbers = InvoiceNumberSequence(credit_number_prefix, 1, number_width)
        self._customers: dict[str, Customer] = {}
        self._invoices: dict[str, Invoice] = {}
        self._credit_notes: dict[str, CreditNote] = {}
        self._schedules: dict[str, RecurringSchedule] = {}
        self._seq = 0

    # -- helpers ---------------------------------------------------------
    def _id(self, kind: str) -> str:
        self._seq += 1
        return f"{kind}-{self._seq}"

    def today(self) -> date:
        now = self._clock()
        if now.tzinfo is None:
            raise ValidationError("clock must return a timezone-aware datetime")
        return now.date()

    def _amount(self, value: Decimal | int | str, name: str = "amount") -> Decimal:
        amount = _round(_decimal(value, name), self.decimal_places)
        if amount <= 0:
            raise ValidationError(f"{name} must be positive")
        return amount

    # -- customers -------------------------------------------------------
    def add_customer(
        self, name: str, *, email: str | None = None, address: str = "", tax_id: str = ""
    ) -> Customer:
        if not str(name).strip():
            raise ValidationError("customer name must not be empty")
        clean_email: str | None = None
        if email is not None and str(email).strip():
            clean_email = str(email).strip().lower()
            if not _EMAIL_RE.match(clean_email):
                raise ValidationError(f"invalid email: {email!r}")
        customer = Customer(
            id=self._id("customer"),
            name=str(name).strip(),
            email=clean_email,
            address=address,
            tax_id=tax_id,
        )
        self._customers[customer.id] = customer
        return customer

    def get_customer(self, customer_id: str) -> Customer:
        try:
            return self._customers[customer_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown customer: {customer_id}") from exc

    def list_customers(self) -> list[Customer]:
        return list(self._customers.values())

    # -- invoices --------------------------------------------------------
    def create_invoice(
        self,
        customer_id: str,
        currency: str,
        lines: Iterable[LineInput],
        *,
        issue_date: date | None = None,
        due_date: date | None = None,
        due_terms_days: int = 30,
        notes: str = "",
    ) -> Invoice:
        self.get_customer(customer_id)
        coerced = [_coerce_line(line) for line in lines]
        if not coerced:
            raise ValidationError("an invoice needs at least one line")
        issued = issue_date or self.today()
        due = due_date or (issued + timedelta(days=due_terms_days))
        if due < issued:
            raise ValidationError("due_date must not be before issue_date")
        invoice = Invoice(
            id=self._id("invoice"),
            number=self._numbers.next(),
            customer_id=customer_id,
            currency=_currency(currency),
            lines=coerced,
            issue_date=issued,
            due_date=due,
            notes=notes,
            decimal_places=self.decimal_places,
        )
        self._invoices[invoice.id] = invoice
        return invoice

    def get_invoice(self, invoice_id: str) -> Invoice:
        try:
            return self._invoices[invoice_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown invoice: {invoice_id}") from exc

    def list_invoices(
        self,
        *,
        customer_id: str | None = None,
        status: InvoiceStatus | str | None = None,
        as_of: date | None = None,
    ) -> list[Invoice]:
        result = list(self._invoices.values())
        if customer_id is not None:
            result = [i for i in result if i.customer_id == customer_id]
        if status is not None:
            wanted = InvoiceStatus(status)
            when = as_of or self.today()
            result = [i for i in result if i.effective_status(when) is wanted]
        return result

    def _require_draft(self, invoice: Invoice, action: str) -> None:
        if invoice.status is not InvoiceStatus.DRAFT:
            raise InvalidTransitionError(f"cannot {action} a {invoice.status} invoice")

    def add_line(self, invoice_id: str, line: LineInput) -> Invoice:
        invoice = self.get_invoice(invoice_id)
        self._require_draft(invoice, "edit")
        invoice.lines.append(_coerce_line(line))
        return invoice

    def remove_line(self, invoice_id: str, index: int) -> Invoice:
        invoice = self.get_invoice(invoice_id)
        self._require_draft(invoice, "edit")
        if not 0 <= index < len(invoice.lines):
            raise ValidationError(f"line index out of range: {index}")
        if len(invoice.lines) == 1:
            raise ValidationError("an invoice needs at least one line")
        del invoice.lines[index]
        return invoice

    def send_invoice(self, invoice_id: str) -> Invoice:
        invoice = self.get_invoice(invoice_id)
        self._require_draft(invoice, "send")
        invoice.status = InvoiceStatus.SENT
        return invoice

    def void_invoice(self, invoice_id: str) -> Invoice:
        invoice = self.get_invoice(invoice_id)
        if invoice.status is InvoiceStatus.VOID:
            raise InvalidTransitionError("invoice is already void")
        if invoice.payments or invoice.credit_applications:
            raise InvalidTransitionError(
                "cannot void an invoice with payments/credit applied; use a credit note"
            )
        invoice.status = InvoiceStatus.VOID
        return invoice

    def mark_overdue(self, as_of: date | None = None) -> list[Invoice]:
        """Persist overdue status on open invoices past their due date."""
        when = as_of or self.today()
        changed = []
        for invoice in self._invoices.values():
            if invoice.effective_status(when) is InvoiceStatus.OVERDUE and (
                invoice.status is not InvoiceStatus.OVERDUE
            ):
                invoice.status = InvoiceStatus.OVERDUE
                changed.append(invoice)
        return changed

    def _refresh_status(self, invoice: Invoice) -> None:
        if invoice.status in (InvoiceStatus.DRAFT, InvoiceStatus.VOID):
            return
        if invoice.balance_due <= 0:
            invoice.status = InvoiceStatus.PAID
        elif invoice.amount_paid + invoice.credit_applied > 0:
            invoice.status = InvoiceStatus.PARTIALLY_PAID
        else:
            invoice.status = InvoiceStatus.SENT

    # -- payments --------------------------------------------------------
    def record_payment(
        self,
        invoice_id: str,
        amount: Decimal | int | str,
        *,
        paid_on: date | None = None,
        method: str = "",
        reference: str = "",
        allow_overpayment_as_credit: bool | None = None,
    ) -> Payment:
        invoice = self.get_invoice(invoice_id)
        if not invoice.is_open:
            raise InvalidTransitionError(f"cannot pay a {invoice.status} invoice; send it first")
        paid = self._amount(amount, "payment amount")
        excess = paid - invoice.balance_due
        allow_credit = (
            self.allow_overpayment_as_credit
            if allow_overpayment_as_credit is None
            else allow_overpayment_as_credit
        )
        credit_id: str | None = None
        allocated = paid
        if excess > 0:
            if not allow_credit:
                raise OverpaymentError(
                    f"payment {paid} exceeds balance due {invoice.balance_due} {invoice.currency}"
                )
            allocated = invoice.balance_due
            note = self.create_credit_note(
                invoice.customer_id,
                excess,
                invoice.currency,
                reason=f"overpayment on {invoice.number}",
            )
            credit_id = note.id
        payment = Payment(
            id=self._id("payment"),
            invoice_id=invoice.id,
            amount=allocated,
            currency=invoice.currency,
            paid_on=paid_on or self.today(),
            method=method,
            reference=reference,
            excess_credit_note_id=credit_id,
        )
        invoice.payments.append(payment)
        self._refresh_status(invoice)
        return payment

    # -- credit notes ----------------------------------------------------
    def create_credit_note(
        self,
        customer_id: str,
        amount: Decimal | int | str,
        currency: str,
        *,
        reason: str = "",
        issued_on: date | None = None,
    ) -> CreditNote:
        self.get_customer(customer_id)
        note = CreditNote(
            id=self._id("credit"),
            number=self._credit_numbers.next(),
            customer_id=customer_id,
            currency=_currency(currency),
            amount=self._amount(amount, "credit amount"),
            reason=reason,
            issued_on=issued_on or self.today(),
        )
        self._credit_notes[note.id] = note
        return note

    def get_credit_note(self, credit_note_id: str) -> CreditNote:
        try:
            return self._credit_notes[credit_note_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown credit note: {credit_note_id}") from exc

    def apply_credit_note(
        self,
        credit_note_id: str,
        invoice_id: str,
        amount: Decimal | int | str | None = None,
    ) -> CreditApplication:
        note = self.get_credit_note(credit_note_id)
        invoice = self.get_invoice(invoice_id)
        if note.status is CreditNoteStatus.VOID:
            raise InvalidTransitionError("cannot apply a void credit note")
        if not invoice.is_open:
            raise InvalidTransitionError(f"cannot apply credit to a {invoice.status} invoice")
        if note.customer_id != invoice.customer_id:
            raise ValidationError("credit note belongs to a different customer")
        if note.currency != invoice.currency:
            raise ValidationError("credit note currency does not match invoice currency")
        applied = (
            min(note.remaining, invoice.balance_due)
            if amount is None
            else self._amount(amount, "credit amount")
        )
        if applied > note.remaining:
            raise ValidationError("credit amount exceeds the credit note balance")
        if applied > invoice.balance_due:
            raise OverpaymentError("credit amount exceeds the invoice balance due")
        note.applied_amount += applied
        note.status = (
            CreditNoteStatus.APPLIED if note.remaining == 0 else CreditNoteStatus.PARTIALLY_APPLIED
        )
        application = CreditApplication(credit_note_id=note.id, amount=applied)
        invoice.credit_applications.append(application)
        self._refresh_status(invoice)
        return application

    def void_credit_note(self, credit_note_id: str) -> CreditNote:
        note = self.get_credit_note(credit_note_id)
        if note.applied_amount > 0:
            raise InvalidTransitionError("cannot void a credit note already applied")
        note.status = CreditNoteStatus.VOID
        return note

    def customer_credit_balance(self, customer_id: str) -> dict[str, Decimal]:
        """Unapplied credit per currency (never summed across currencies)."""
        self.get_customer(customer_id)
        balances: dict[str, Decimal] = {}
        for note in self._credit_notes.values():
            if (
                note.customer_id == customer_id
                and note.status is not CreditNoteStatus.VOID
                and note.remaining > 0
            ):
                balances[note.currency] = balances.get(note.currency, ZERO) + note.remaining
        return balances

    def customer_balance(self, customer_id: str) -> dict[str, Decimal]:
        """Open invoice balance per currency."""
        self.get_customer(customer_id)
        balances: dict[str, Decimal] = {}
        for invoice in self._invoices.values():
            if invoice.customer_id == customer_id and invoice.is_open:
                balances[invoice.currency] = (
                    balances.get(invoice.currency, ZERO) + invoice.balance_due
                )
        return balances

    # -- aging -----------------------------------------------------------
    def aging_details(
        self, as_of: date | None = None, *, customer_id: str | None = None
    ) -> list[AgingEntry]:
        when = as_of or self.today()
        entries = []
        for invoice in self._invoices.values():
            if not invoice.is_open or invoice.balance_due <= 0:
                continue
            if customer_id is not None and invoice.customer_id != customer_id:
                continue
            days = (when - invoice.due_date).days
            entries.append(
                AgingEntry(
                    invoice_id=invoice.id,
                    number=invoice.number,
                    customer_id=invoice.customer_id,
                    currency=invoice.currency,
                    bucket=_bucket_for(days),
                    days_overdue=max(days, 0),
                    balance_due=invoice.balance_due,
                    due_date=invoice.due_date,
                )
            )
        return entries

    def aging_report(
        self, as_of: date | None = None, *, customer_id: str | None = None
    ) -> dict[str, dict[str, Decimal]]:
        """Balance due per aging bucket, grouped per currency inside each."""
        report: dict[str, dict[str, Decimal]] = {bucket: {} for bucket in AGING_BUCKETS}
        for entry in self.aging_details(as_of, customer_id=customer_id):
            per_currency = report[entry.bucket]
            per_currency[entry.currency] = (
                per_currency.get(entry.currency, ZERO) + entry.balance_due
            )
        return report

    # -- recurring -------------------------------------------------------
    def add_recurring_schedule(
        self,
        customer_id: str,
        currency: str,
        lines: Iterable[LineInput],
        *,
        frequency: Frequency | str,
        start_date: date,
        due_terms_days: int = 30,
        end_date: date | None = None,
        occurrences: int | None = None,
        notes: str = "",
    ) -> RecurringSchedule:
        self.get_customer(customer_id)
        coerced = tuple(_coerce_line(line) for line in lines)
        if not coerced:
            raise ValidationError("a recurring schedule needs at least one line")
        if occurrences is not None and occurrences < 1:
            raise ValidationError("occurrences must be >= 1")
        if end_date is not None and end_date < start_date:
            raise ValidationError("end_date must not be before start_date")
        schedule = RecurringSchedule(
            id=self._id("schedule"),
            customer_id=customer_id,
            currency=_currency(currency),
            lines=coerced,
            frequency=Frequency(frequency),
            next_run=start_date,
            due_terms_days=due_terms_days,
            end_date=end_date,
            occurrences_remaining=occurrences,
            notes=notes,
        )
        self._schedules[schedule.id] = schedule
        return schedule

    def get_schedule(self, schedule_id: str) -> RecurringSchedule:
        try:
            return self._schedules[schedule_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown schedule: {schedule_id}") from exc

    def cancel_recurring_schedule(self, schedule_id: str) -> RecurringSchedule:
        schedule = self.get_schedule(schedule_id)
        schedule.active = False
        return schedule

    def generate_due_recurring(
        self, as_of: date | None = None, *, send: bool = False
    ) -> list[Invoice]:
        """Create invoices for every occurrence due on/before ``as_of``.

        Missed occurrences are caught up (one invoice per period). Schedules
        deactivate when their end date passes or occurrences run out.
        """
        when = as_of or self.today()
        generated: list[Invoice] = []
        for schedule in self._schedules.values():
            while schedule.active and schedule.next_run <= when:
                if schedule.end_date is not None and schedule.next_run > schedule.end_date:
                    schedule.active = False
                    break
                invoice = self.create_invoice(
                    schedule.customer_id,
                    schedule.currency,
                    list(schedule.lines),
                    issue_date=schedule.next_run,
                    due_terms_days=schedule.due_terms_days,
                    notes=schedule.notes,
                )
                invoice.recurring_schedule_id = schedule.id
                if send:
                    self.send_invoice(invoice.id)
                schedule.generated_invoice_ids.append(invoice.id)
                generated.append(invoice)
                schedule.next_run = _advance(schedule.next_run, schedule.frequency)
                if schedule.occurrences_remaining is not None:
                    schedule.occurrences_remaining -= 1
                    if schedule.occurrences_remaining <= 0:
                        schedule.active = False
                if schedule.end_date is not None and schedule.next_run > schedule.end_date:
                    schedule.active = False
        return generated

    # -- rendering -------------------------------------------------------
    def render_invoice_html(
        self,
        invoice_id: str,
        *,
        seller_name: str = "",
        seller_address: str = "",
        as_of: date | None = None,
    ) -> str:
        """Standalone, print/PDF-ready HTML for one invoice (all text escaped)."""
        invoice = self.get_invoice(invoice_id)
        customer = self.get_customer(invoice.customer_id)
        places = invoice.decimal_places
        status = invoice.effective_status(as_of or self.today())

        def money(amount: Decimal) -> str:
            return f"{_round(amount, places):.{places}f} {invoice.currency}"

        rows = []
        for line in invoice.lines:
            rows.append(
                "<tr>"
                f"<td>{html.escape(line.description)}</td>"
                f"<td class='num'>{line.quantity}</td>"
                f"<td class='num'>{money(line.unit_price)}</td>"
                f"<td class='num'>{line.discount_rate * 100}%</td>"
                f"<td class='num'>{line.tax_rate * 100}%</td>"
                f"<td class='num'>{money(line.total(places))}</td>"
                "</tr>"
            )
        seller = ""
        if seller_name:
            seller = f"<p class='seller'>{html.escape(seller_name)}"
            if seller_address:
                seller += f"<br>{html.escape(seller_address)}"
            seller += "</p>"
        notes = f"<p class='notes'>{html.escape(invoice.notes)}</p>" if invoice.notes else ""
        address = f"<br>{html.escape(customer.address)}" if customer.address else ""
        tax_id = f"<br>Tax ID: {html.escape(customer.tax_id)}" if customer.tax_id else ""
        return (
            "<!DOCTYPE html>\n<html><head><meta charset='utf-8'>"
            f"<title>Invoice {html.escape(invoice.number)}</title>"
            "<style>@page{margin:2cm}body{font-family:sans-serif;color:#111}"
            "table{border-collapse:collapse;width:100%}"
            "th,td{border-bottom:1px solid #ccc;padding:6px;text-align:left}"
            ".num{text-align:right}.totals{margin-left:auto;width:40%}"
            ".status{text-transform:uppercase}</style></head><body>"
            f"<h1>Invoice {html.escape(invoice.number)}</h1>{seller}"
            f"<p class='status'>Status: {html.escape(status.value)}</p>"
            f"<p>Issued: {invoice.issue_date.isoformat()}<br>"
            f"Due: {invoice.due_date.isoformat()}</p>"
            f"<p>Billed to: {html.escape(customer.name)}{address}{tax_id}</p>"
            "<table><thead><tr><th>Description</th><th class='num'>Qty</th>"
            "<th class='num'>Unit price</th><th class='num'>Discount</th>"
            "<th class='num'>Tax</th><th class='num'>Line total</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
            "<table class='totals'>"
            f"<tr><td>Subtotal</td><td class='num'>{money(invoice.gross_subtotal)}</td></tr>"
            f"<tr><td>Discount</td><td class='num'>-{money(invoice.discount_total)}</td></tr>"
            f"<tr><td>Tax</td><td class='num'>{money(invoice.tax_total)}</td></tr>"
            f"<tr><td><strong>Total</strong></td>"
            f"<td class='num'><strong>{money(invoice.total)}</strong></td></tr>"
            f"<tr><td>Paid</td><td class='num'>{money(invoice.amount_paid)}</td></tr>"
            f"<tr><td>Credit applied</td>"
            f"<td class='num'>{money(invoice.credit_applied)}</td></tr>"
            f"<tr><td><strong>Balance due</strong></td>"
            f"<td class='num'><strong>{money(invoice.balance_due)}</strong></td></tr>"
            "</table>"
            f"{notes}</body></html>"
        )
