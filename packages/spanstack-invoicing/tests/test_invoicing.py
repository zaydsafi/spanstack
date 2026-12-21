"""Tests for spanstack-invoicing."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_invoicing import (
    CreditNoteStatus,
    Frequency,
    InvalidTransitionError,
    InvoiceNumberSequence,
    InvoiceService,
    InvoiceStatus,
    LineItem,
    NotFoundError,
    OverpaymentError,
    ValidationError,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
TODAY = date(2026, 1, 1)


@pytest.fixture
def svc():
    return InvoiceService(clock=lambda: NOW)


@pytest.fixture
def customer(svc):
    return svc.add_customer("Acme <Ltd>", email="AP@acme.example", address="1 Road")


def make_invoice(svc, customer, **kwargs):
    kwargs.setdefault("due_terms_days", 30)
    return svc.create_invoice(
        customer.id,
        "usd",
        [{"description": "Work", "quantity": "2", "unit_price": "50.00", "tax_rate": "0.20"}],
        **kwargs,
    )


def test_customer_validation(svc, customer):
    assert customer.email == "ap@acme.example"
    with pytest.raises(ValidationError):
        svc.add_customer(" ")
    with pytest.raises(ValidationError):
        svc.add_customer("X", email="nope")
    with pytest.raises(NotFoundError):
        svc.get_customer("customer-999")


def test_totals_with_tax_and_discount(svc, customer):
    invoice = svc.create_invoice(
        customer.id,
        "EUR",
        [
            LineItem(
                "A",
                Decimal(3),
                Decimal("10.00"),
                tax_rate=Decimal("0.10"),
                discount_rate=Decimal("0.10"),
            ),
            {"description": "B", "quantity": 1, "unit_price": "5.55", "tax_rate": "0"},
        ],
    )
    # A: gross 30, discount 3, net 27, tax 2.70. B: 5.55.
    assert invoice.gross_subtotal == Decimal("35.55")
    assert invoice.discount_total == Decimal("3.00")
    assert invoice.subtotal == Decimal("32.55")
    assert invoice.tax_total == Decimal("2.70")
    assert invoice.total == Decimal("35.25")
    assert invoice.currency == "EUR"
    assert invoice.status is InvoiceStatus.DRAFT
    assert invoice.balance_due == invoice.total


def test_half_up_rounding_per_line(svc, customer):
    invoice = svc.create_invoice(
        customer.id,
        "USD",
        [{"description": "x", "quantity": "1", "unit_price": "2.675", "tax_rate": "0.075"}],
    )
    # gross rounds half-up 2.68; tax = 2.68*0.075 = 0.201 -> 0.20
    assert invoice.subtotal == Decimal("2.68")
    assert invoice.tax_total == Decimal("0.20")
    assert invoice.total == Decimal("2.88")


def test_decimal_places_zero_currency():
    svc = InvoiceService(clock=lambda: NOW, decimal_places=0)
    customer = svc.add_customer("A")
    invoice = svc.create_invoice(
        customer.id,
        "JPY",
        [{"description": "x", "quantity": 1, "unit_price": "100.5"}],
    )
    assert invoice.total == Decimal(101)


def test_float_money_rejected(svc, customer):
    with pytest.raises(ValidationError):
        LineItem("x", 1.5, Decimal(1))  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        svc.create_invoice(
            customer.id, "USD", [{"description": "x", "quantity": 1, "unit_price": 9.99}]
        )
    invoice = make_invoice(svc, customer)
    svc.send_invoice(invoice.id)
    with pytest.raises(ValidationError):
        svc.record_payment(invoice.id, 10.0)  # type: ignore[arg-type]


def test_line_validation():
    with pytest.raises(ValidationError):
        LineItem("", Decimal(1), Decimal(1))
    with pytest.raises(ValidationError):
        LineItem("x", Decimal(0), Decimal(1))
    with pytest.raises(ValidationError):
        LineItem("x", Decimal(1), Decimal(-1))
    with pytest.raises(ValidationError):
        LineItem("x", Decimal(1), Decimal(1), discount_rate=Decimal("1.5"))


def test_invoice_validation(svc, customer):
    with pytest.raises(ValidationError):
        svc.create_invoice(
            customer.id, "US", [{"description": "x", "quantity": 1, "unit_price": 1}]
        )
    with pytest.raises(ValidationError):
        svc.create_invoice(customer.id, "USD", [])
    with pytest.raises(ValidationError):
        svc.create_invoice(
            customer.id,
            "USD",
            [{"description": "x", "quantity": 1, "unit_price": 1}],
            issue_date=TODAY,
            due_date=TODAY - timedelta(days=1),
        )
    with pytest.raises(NotFoundError):
        svc.create_invoice("nope", "USD", [{"description": "x", "quantity": 1, "unit_price": 1}])


def test_numbering_sequence(svc, customer):
    first = make_invoice(svc, customer)
    second = make_invoice(svc, customer)
    assert (first.number, second.number) == ("INV-0001", "INV-0002")
    seq = InvoiceNumberSequence(prefix="2026/", start=7, width=3)
    assert seq.peek() == "2026/007"
    assert seq.next() == "2026/007"
    assert seq.next() == "2026/008"


def test_custom_numbering():
    svc = InvoiceService(clock=lambda: NOW, number_prefix="RE-", number_start=100)
    customer = svc.add_customer("A")
    invoice = make_invoice(svc, customer)
    assert invoice.number == "RE-0100"


def test_draft_editing_and_send(svc, customer):
    invoice = make_invoice(svc, customer)
    svc.add_line(invoice.id, {"description": "Extra", "quantity": 1, "unit_price": "10"})
    assert invoice.subtotal == Decimal("110.00")
    svc.remove_line(invoice.id, 1)
    assert invoice.subtotal == Decimal("100.00")
    svc.send_invoice(invoice.id)
    assert invoice.status is InvoiceStatus.SENT
    with pytest.raises(InvalidTransitionError):
        svc.add_line(invoice.id, {"description": "x", "quantity": 1, "unit_price": 1})
    with pytest.raises(InvalidTransitionError):
        svc.send_invoice(invoice.id)


def test_remove_last_line_rejected(svc, customer):
    invoice = make_invoice(svc, customer)
    with pytest.raises(ValidationError):
        svc.remove_line(invoice.id, 0)
    with pytest.raises(ValidationError):
        svc.remove_line(invoice.id, 9)


def test_partial_then_full_payment(svc, customer):
    invoice = make_invoice(svc, customer)  # total 120.00
    with pytest.raises(InvalidTransitionError):
        svc.record_payment(invoice.id, "10")  # still draft
    svc.send_invoice(invoice.id)
    payment = svc.record_payment(invoice.id, "50", method="card", reference="ref-1")
    assert payment.amount == Decimal("50.00")
    assert invoice.status is InvoiceStatus.PARTIALLY_PAID
    assert invoice.balance_due == Decimal("70.00")
    svc.record_payment(invoice.id, "70")
    assert invoice.status is InvoiceStatus.PAID
    assert invoice.balance_due == Decimal("0.00")
    with pytest.raises(InvalidTransitionError):
        svc.record_payment(invoice.id, "1")


def test_overpayment_rejected(svc, customer):
    invoice = make_invoice(svc, customer)
    svc.send_invoice(invoice.id)
    with pytest.raises(OverpaymentError):
        svc.record_payment(invoice.id, "120.01")
    assert invoice.balance_due == Decimal("120.00")
    assert invoice.payments == []


def test_overpayment_becomes_credit(svc, customer):
    invoice = make_invoice(svc, customer)
    svc.send_invoice(invoice.id)
    payment = svc.record_payment(invoice.id, "150", allow_overpayment_as_credit=True)
    assert payment.amount == Decimal("120.00")
    assert invoice.status is InvoiceStatus.PAID
    assert payment.excess_credit_note_id is not None
    note = svc.get_credit_note(payment.excess_credit_note_id)
    assert note.amount == Decimal("30.00")
    assert note.number == "CN-0001"
    assert svc.customer_credit_balance(customer.id) == {"USD": Decimal("30.00")}


def test_credit_note_apply_partial_and_full(svc, customer):
    invoice = make_invoice(svc, customer)
    svc.send_invoice(invoice.id)
    note = svc.create_credit_note(customer.id, "200", "USD", reason="goodwill")
    application = svc.apply_credit_note(note.id, invoice.id, "20")
    assert application.amount == Decimal("20.00")
    assert note.status is CreditNoteStatus.PARTIALLY_APPLIED
    assert invoice.status is InvoiceStatus.PARTIALLY_PAID
    assert invoice.balance_due == Decimal("100.00")
    svc.apply_credit_note(note.id, invoice.id)  # min(remaining, balance)
    assert invoice.status is InvoiceStatus.PAID
    assert note.remaining == Decimal("80.00")


def test_credit_note_mismatch_and_void(svc, customer):
    other = svc.add_customer("Other")
    invoice = make_invoice(svc, customer)
    svc.send_invoice(invoice.id)
    wrong_customer = svc.create_credit_note(other.id, "10", "USD")
    with pytest.raises(ValidationError):
        svc.apply_credit_note(wrong_customer.id, invoice.id)
    wrong_currency = svc.create_credit_note(customer.id, "10", "EUR")
    with pytest.raises(ValidationError):
        svc.apply_credit_note(wrong_currency.id, invoice.id)
    too_much = svc.create_credit_note(customer.id, "999", "USD")
    with pytest.raises(OverpaymentError):
        svc.apply_credit_note(too_much.id, invoice.id, "121")
    svc.void_credit_note(too_much.id)
    with pytest.raises(InvalidTransitionError):
        svc.apply_credit_note(too_much.id, invoice.id)


def test_void_invoice_rules(svc, customer):
    invoice = make_invoice(svc, customer)
    svc.void_invoice(invoice.id)
    assert invoice.status is InvoiceStatus.VOID
    with pytest.raises(InvalidTransitionError):
        svc.void_invoice(invoice.id)
    paid_partly = make_invoice(svc, customer)
    svc.send_invoice(paid_partly.id)
    svc.record_payment(paid_partly.id, "1")
    with pytest.raises(InvalidTransitionError):
        svc.void_invoice(paid_partly.id)


def test_overdue_effective_and_marked(svc, customer):
    invoice = make_invoice(svc, customer, due_terms_days=10)
    svc.send_invoice(invoice.id)
    assert invoice.effective_status(TODAY + timedelta(days=10)) is InvoiceStatus.SENT
    assert invoice.effective_status(TODAY + timedelta(days=11)) is InvoiceStatus.OVERDUE
    changed = svc.mark_overdue(TODAY + timedelta(days=11))
    assert changed == [invoice]
    assert invoice.status is InvoiceStatus.OVERDUE
    svc.record_payment(invoice.id, "120")  # overdue can still be paid
    assert invoice.status is InvoiceStatus.PAID


def test_aging_buckets(svc, customer):
    def sent(days_ago_due, amount="100"):
        invoice = svc.create_invoice(
            customer.id,
            "USD",
            [{"description": "x", "quantity": 1, "unit_price": amount}],
            issue_date=TODAY - timedelta(days=days_ago_due + 30),
            due_date=TODAY - timedelta(days=days_ago_due),
        )
        svc.send_invoice(invoice.id)
        return invoice

    sent(-5)  # current (due in future)
    sent(15)  # 1-30
    sent(45, "50")  # 31-60
    sent(75, "25")  # 61-90
    sent(120, "10")  # 90+
    draft = make_invoice(svc, customer)  # draft excluded
    assert draft.status is InvoiceStatus.DRAFT
    report = svc.aging_report(TODAY)
    assert report["current"] == {"USD": Decimal("100.00")}
    assert report["1-30"] == {"USD": Decimal("100.00")}
    assert report["31-60"] == {"USD": Decimal("50.00")}
    assert report["61-90"] == {"USD": Decimal("25.00")}
    assert report["90+"] == {"USD": Decimal("10.00")}
    details = svc.aging_details(TODAY)
    assert len(details) == 5
    assert max(d.days_overdue for d in details) == 120


def test_aging_groups_per_currency(svc, customer):
    for currency in ("USD", "EUR"):
        invoice = svc.create_invoice(
            customer.id,
            currency,
            [{"description": "x", "quantity": 1, "unit_price": "10"}],
        )
        svc.send_invoice(invoice.id)
    report = svc.aging_report(TODAY)
    assert report["current"] == {"USD": Decimal("10.00"), "EUR": Decimal("10.00")}
    assert svc.customer_balance(customer.id) == {"USD": Decimal("10.00"), "EUR": Decimal("10.00")}


def test_recurring_monthly_catch_up(svc, customer):
    schedule = svc.add_recurring_schedule(
        customer.id,
        "USD",
        [{"description": "Hosting", "quantity": 1, "unit_price": "29"}],
        frequency=Frequency.MONTHLY,
        start_date=date(2026, 1, 31),
    )
    generated = svc.generate_due_recurring(date(2026, 3, 15), send=True)
    assert [i.issue_date for i in generated] == [date(2026, 1, 31), date(2026, 2, 28)]
    assert all(i.status is InvoiceStatus.SENT for i in generated)
    assert all(i.recurring_schedule_id == schedule.id for i in generated)
    assert schedule.next_run == date(2026, 3, 28)
    assert svc.generate_due_recurring(date(2026, 3, 15)) == []


def test_recurring_occurrences_and_end_date(svc, customer):
    schedule = svc.add_recurring_schedule(
        customer.id,
        "USD",
        [{"description": "x", "quantity": 1, "unit_price": "1"}],
        frequency="weekly",
        start_date=TODAY,
        occurrences=2,
    )
    generated = svc.generate_due_recurring(TODAY + timedelta(days=60))
    assert len(generated) == 2
    assert schedule.active is False
    other = svc.add_recurring_schedule(
        customer.id,
        "USD",
        [{"description": "x", "quantity": 1, "unit_price": "1"}],
        frequency="yearly",
        start_date=TODAY,
        end_date=date(2027, 6, 1),
    )
    generated = svc.generate_due_recurring(date(2030, 1, 1))
    assert len(generated) == 2  # 2026 and 2027 only
    assert other.active is False


def test_recurring_cancel(svc, customer):
    schedule = svc.add_recurring_schedule(
        customer.id,
        "USD",
        [{"description": "x", "quantity": 1, "unit_price": "1"}],
        frequency="monthly",
        start_date=TODAY,
    )
    svc.cancel_recurring_schedule(schedule.id)
    assert svc.generate_due_recurring(TODAY) == []
    with pytest.raises(NotFoundError):
        svc.get_schedule("schedule-999")


def test_render_html_escaped(svc, customer):
    invoice = svc.create_invoice(
        customer.id,
        "USD",
        [
            {
                "description": "<script>alert(1)</script>",
                "quantity": 1,
                "unit_price": "10",
                "tax_rate": "0.1",
            }
        ],
        notes="Pay <b>soon</b>",
    )
    svc.send_invoice(invoice.id)
    page = svc.render_invoice_html(invoice.id, seller_name="Seller & Co")
    assert page.startswith("<!DOCTYPE html>")
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page
    assert "Acme &lt;Ltd&gt;" in page
    assert "Seller &amp; Co" in page
    assert "11.00 USD" in page
    assert invoice.number in page
    assert "@page" in page


def test_list_invoices_filter(svc, customer):
    first = make_invoice(svc, customer)
    second = make_invoice(svc, customer)
    svc.send_invoice(second.id)
    assert svc.list_invoices(status="draft") == [first]
    assert svc.list_invoices(status=InvoiceStatus.SENT) == [second]
    assert svc.list_invoices(customer_id=customer.id) == [first, second]
    assert svc.list_invoices(status="overdue", as_of=TODAY + timedelta(days=31)) == [second]


def test_naive_clock_rejected():
    svc = InvoiceService(clock=lambda: datetime(2026, 1, 1))
    with pytest.raises(ValidationError):
        svc.today()
