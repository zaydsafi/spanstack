"""Tests for spanstack-pos."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_pos import (
    POS,
    DuplicateError,
    InsufficientPaymentError,
    InvalidTransitionError,
    NotFoundError,
    PaymentMethod,
    SaleStatus,
    ShiftStatus,
    ValidationError,
)

NOW = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)
DAY = date(2026, 1, 5)


@pytest.fixture
def pos():
    return POS(clock=lambda: NOW)


@pytest.fixture
def shop(pos):
    register = pos.add_register("Front", "USD")
    shift = pos.open_shift(register.id, "Ada", opening_float="100")
    pos.add_product("COFFEE", "Coffee", "4.50", "USD", tax_rate="0.10", stock=20)
    pos.add_product("MUG", "Mug", "12.00", "USD", tax_rate="0.10")
    pos.add_product("WATER", "Water", "1.00", "USD")  # untaxed, untracked
    return register, shift


def test_register_validation(pos):
    register = pos.add_register("Front", "usd")
    assert register.currency == "USD"
    with pytest.raises(DuplicateError):
        pos.add_register("front", "USD")
    with pytest.raises(ValidationError):
        pos.add_register("Back", "US")
    with pytest.raises(ValidationError):
        pos.add_register("  ", "USD")
    with pytest.raises(NotFoundError):
        pos.get_register("register-999")


def test_shift_open_close_variance(pos, shop):
    register, shift = shop
    with pytest.raises(InvalidTransitionError):
        pos.open_shift(register.id, "Ben", "50")  # already open
    pos.record_sale(register.id, [("COFFEE", 2)], [("cash", "20")])
    # Total 9.90, change 10.10, cash applied 9.90 -> expected 109.90.
    closed = pos.close_shift(shift.id, counted_cash="109.40")
    assert closed.status is ShiftStatus.CLOSED
    assert closed.expected_cash == Decimal("109.90")
    assert closed.variance == Decimal("-0.50")
    assert closed.closed_at == NOW
    with pytest.raises(InvalidTransitionError):
        pos.close_shift(shift.id, "0")
    # A new shift can open after closing.
    pos.open_shift(register.id, "Ben", "50")
    assert pos.open_shift_for(register.id).cashier == "Ben"


def test_sale_requires_open_shift(pos):
    register = pos.add_register("Front", "USD")
    pos.add_product("COFFEE", "Coffee", "4.50", "USD")
    with pytest.raises(InvalidTransitionError):
        pos.start_sale(register.id)


def test_close_shift_with_open_sale_raises(pos, shop):
    register, shift = shop
    sale = pos.start_sale(register.id)
    pos.add_line(sale.id, "COFFEE")
    with pytest.raises(InvalidTransitionError):
        pos.close_shift(shift.id, "100")
    pos.void_sale(sale.id)
    assert sale.status is SaleStatus.VOIDED
    pos.close_shift(shift.id, "100")
    assert shift.variance == Decimal("0.00")


def test_product_validation(pos):
    pos.add_product("COFFEE", "Coffee", "4.50", "USD", tax_rate="0.10", stock=5)
    with pytest.raises(DuplicateError):
        pos.add_product("coffee", "Other", "1", "USD")
    with pytest.raises(ValidationError):
        pos.add_product("X", "X", 1.5, "USD")  # float money rejected
    with pytest.raises(ValidationError):
        pos.add_product("X", "X", "-1", "USD")
    with pytest.raises(ValidationError):
        pos.add_product("X", "X", "1", "USD", tax_rate="1.5")
    with pytest.raises(ValidationError):
        pos.add_product("X", "X", "1", "USD", stock=-1)
    assert pos.get_product("coffee").sku == "COFFEE"
    with pytest.raises(NotFoundError):
        pos.get_product("NOPE")


def test_price_update_and_deactivate(pos, shop):
    register, _ = shop
    pos.update_price("WATER", "1.25")
    sale = pos.record_sale(register.id, [("WATER", 2)], [("cash", "2.50")])
    assert sale.totals.total == Decimal("2.50")
    pos.deactivate_product("WATER")
    assert [p.sku for p in pos.list_products()] == ["COFFEE", "MUG"]
    with pytest.raises(ValidationError):
        pos.record_sale(register.id, [("WATER", 1)], [("cash", "2")])


def test_sale_totals_tax_and_discounts(pos, shop):
    register, _ = shop
    sale = pos.start_sale(register.id)
    pos.add_line(sale.id, "COFFEE", 2)  # 9.00
    pos.add_line(sale.id, "MUG", 1)  # 12.00
    pos.apply_discount(sale.id, percent="10")
    totals = pos.sale_totals(sale.id)
    assert totals.subtotal == Decimal("21.00")
    assert totals.discount_total == Decimal("2.10")
    assert totals.taxable_total == Decimal("18.90")
    assert totals.tax_total == Decimal("1.89")
    assert totals.total == Decimal("20.79")


def test_line_discount_percent_and_amount(pos, shop):
    register, _ = shop
    sale = pos.start_sale(register.id)
    pos.add_line(sale.id, "MUG", 1, discount_percent="25")  # 12 -> 9
    pos.add_line(sale.id, "WATER", 2, discount_amount="0.50")  # 2 -> 1.50
    totals = pos.sale_totals(sale.id)
    assert totals.subtotal == Decimal("14.00")
    assert totals.discount_total == Decimal("3.50")
    assert totals.tax_total == Decimal("0.90")  # 9 * 10%, water untaxed
    assert totals.total == Decimal("11.40")
    with pytest.raises(ValidationError):
        pos.add_line(sale.id, "MUG", 1, discount_percent="10", discount_amount="1")
    with pytest.raises(ValidationError):
        pos.add_line(sale.id, "WATER", 1, discount_amount="5")
    with pytest.raises(ValidationError):
        pos.apply_discount(sale.id, percent="10", amount="1")
    with pytest.raises(ValidationError):
        pos.apply_discount(sale.id, percent="101")


def test_sale_discount_allocation_exact(pos):
    register = pos.add_register("Front", "USD")
    pos.open_shift(register.id, "Ada", "0")
    for sku in ("A", "B", "C"):
        pos.add_product(sku, sku, "3.33", "USD", tax_rate="0.10")
    sale = pos.record_sale(
        register.id,
        [("A", 1), ("B", 1), ("C", 1)],
        [("cash", "10")],
        discount_amount="1.00",
    )
    totals = sale.totals
    # Allocations 0.33/0.33/0.34 sum exactly to 1.00.
    assert [lt.discount for lt in totals.lines] == [
        Decimal("0.33"),
        Decimal("0.33"),
        Decimal("0.34"),
    ]
    assert totals.discount_total == Decimal("1.00")
    assert totals.taxable_total == Decimal("8.99")
    assert totals.tax_total == Decimal("0.90")  # 0.30 per line
    assert totals.total == Decimal("9.89")


def test_split_payments_and_change(pos, shop):
    register, _ = shop
    sale = pos.record_sale(
        register.id,
        [("COFFEE", 2), ("MUG", 1)],
        [("card", "10.00"), ("cash", "20.00")],
        discount_percent="10",
    )
    assert sale.totals.total == Decimal("20.79")
    assert sale.change == Decimal("9.21")
    card, cash = sale.payments
    assert card.applied == Decimal("10.00")
    assert cash.amount == Decimal("20.00")
    assert cash.applied == Decimal("10.79")  # change excluded
    assert sale.status is SaleStatus.COMPLETED
    assert sale.completed_at == NOW


def test_payment_mapping_and_other_method(pos, shop):
    register, _ = shop
    sale = pos.record_sale(
        register.id,
        [("WATER", 3)],
        [{"method": "other", "amount": "1.00", "reference": "voucher-7"}, ("cash", "2")],
    )
    assert sale.change == Decimal("0.00")
    assert sale.payments[0].method is PaymentMethod.OTHER
    assert sale.payments[0].reference == "voucher-7"


def test_insufficient_payment_leaves_sale_open(pos, shop):
    register, _ = shop
    sale = pos.start_sale(register.id)
    pos.add_line(sale.id, "MUG")
    with pytest.raises(InsufficientPaymentError):
        pos.checkout(sale.id, [("cash", "5")])  # total 13.20
    assert sale.status is SaleStatus.OPEN
    with pytest.raises(InsufficientPaymentError):
        pos.checkout(sale.id, [("card", "20")])  # card may not overpay
    with pytest.raises(ValidationError):
        pos.checkout(sale.id, [("bitcoin", "20")])
    pos.checkout(sale.id, [("cash", "13.20")])
    assert sale.change == Decimal("0.00")
    with pytest.raises(InvalidTransitionError):
        pos.checkout(sale.id, [("cash", "1")])


def test_empty_sale_and_void_completed(pos, shop):
    register, _ = shop
    sale = pos.start_sale(register.id)
    with pytest.raises(ValidationError):
        pos.checkout(sale.id, [("cash", "1")])
    pos.add_line(sale.id, "WATER")
    pos.checkout(sale.id, [("cash", "1")])
    with pytest.raises(InvalidTransitionError):
        pos.void_sale(sale.id)
    with pytest.raises(InvalidTransitionError):
        pos.add_line(sale.id, "WATER")


def test_currency_mismatch(pos, shop):
    register, _ = shop
    pos.add_product("EURO", "Euro item", "5", "EUR")
    with pytest.raises(ValidationError):
        pos.record_sale(register.id, [("EURO", 1)], [("cash", "5")])


def test_stock_decrement_and_insufficient(pos, shop):
    register, _ = shop
    pos.record_sale(register.id, [("COFFEE", 3)], [("cash", "20")])
    assert pos.get_product("COFFEE").stock == 17
    with pytest.raises(ValidationError):
        pos.record_sale(register.id, [("COFFEE", 18)], [("cash", "200")])
    assert pos.get_product("COFFEE").stock == 17  # unchanged on failure
    pos.set_stock("COFFEE", None)  # stop tracking
    pos.record_sale(register.id, [("COFFEE", 100)], [("card", "495")])
    assert pos.get_product("COFFEE").stock is None


def test_allow_negative_stock():
    pos = POS(clock=lambda: NOW, allow_negative_stock=True)
    register = pos.add_register("Front", "USD")
    pos.open_shift(register.id, "Ada", "0")
    pos.add_product("COFFEE", "Coffee", "4.50", "USD", stock=1)
    pos.record_sale(register.id, [("COFFEE", 3)], [("cash", "20")])
    assert pos.get_product("COFFEE").stock == -2


def test_full_refund_restock(pos, shop):
    register, _ = shop
    sale = pos.record_sale(register.id, [("COFFEE", 2)], [("cash", "20")])
    assert pos.get_product("COFFEE").stock == 18
    refund = pos.refund(sale.id)
    assert refund.amount == Decimal("9.90")
    assert refund.tax_amount == Decimal("0.90")
    assert refund.lines[0].restocked is True
    assert pos.get_product("COFFEE").stock == 20
    with pytest.raises(InvalidTransitionError):
        pos.refund(sale.id)  # already fully refunded


def test_partial_refund_no_restock(pos, shop):
    register, _ = shop
    sale = pos.record_sale(register.id, [("COFFEE", 4), ("MUG", 1)], [("card", "33")])
    # Coffee line total 19.80, mug 13.20, sale total 33.00.
    refund = pos.refund(sale.id, [("COFFEE", 1)], method="card", restock=False)
    assert refund.amount == Decimal("4.95")
    assert refund.tax_amount == Decimal("0.45")
    assert refund.lines[0].restocked is False
    assert pos.get_product("COFFEE").stock == 16
    with pytest.raises(ValidationError):
        pos.refund(sale.id, [("COFFEE", 4)])  # only 3 remain
    with pytest.raises(NotFoundError):
        pos.refund(sale.id, [("WATER", 1)])
    rest = pos.refund(sale.id)  # remaining 3 coffee + mug
    assert rest.amount == Decimal("33.00") - Decimal("4.95")


def test_partial_refunds_sum_exactly(pos):
    register = pos.add_register("Front", "USD")
    pos.open_shift(register.id, "Ada", "0")
    pos.add_product("CANDY", "Candy", "0.34", "USD", tax_rate="0.10")
    # 3 x 0.34 = 1.02, tax 0.10, line total 1.12 (not divisible by 3).
    sale = pos.record_sale(register.id, [("CANDY", 3)], [("cash", "2")])
    assert sale.totals.total == Decimal("1.12")
    amounts = [pos.refund(sale.id, [("CANDY", 1)]).amount for _ in range(3)]
    assert sum(amounts) == Decimal("1.12")
    assert amounts[-1] == Decimal("1.12") - amounts[0] - amounts[1]


def test_refund_open_or_voided_sale_raises(pos, shop):
    register, _ = shop
    sale = pos.start_sale(register.id)
    pos.add_line(sale.id, "WATER")
    with pytest.raises(InvalidTransitionError):
        pos.refund(sale.id)
    pos.void_sale(sale.id)
    with pytest.raises(InvalidTransitionError):
        pos.refund(sale.id)


def test_cash_refund_reduces_expected_cash(pos, shop):
    register, shift = shop
    sale = pos.record_sale(register.id, [("MUG", 1)], [("cash", "20")])
    assert pos.shift_summary(shift.id).expected_cash == Decimal("113.20")
    pos.refund(sale.id, method="cash")
    summary = pos.shift_summary(shift.id)
    assert summary.expected_cash == Decimal("100.00")
    assert summary.refunds_total == Decimal("13.20")
    assert summary.payments_by_method["cash"] == Decimal("13.20")
    closed = pos.close_shift(shift.id, "100")
    assert closed.variance == Decimal("0.00")


def test_receipt_rendering(pos, shop):
    register, _ = shop
    sale = pos.record_sale(
        register.id,
        [("COFFEE", 2), ("MUG", 1)],
        [("card", "10"), ("cash", "20")],
        discount_percent="10",
    )
    receipt = pos.render_receipt(sale.id, store_name="Hasas Store")
    assert "Hasas Store" in receipt
    assert "2 x Coffee @ 4.50" in receipt
    assert "TOTAL" in receipt and "USD 20.79" in receipt
    assert "CARD" in receipt and "CASH" in receipt
    assert "CHANGE" in receipt and "9.21" in receipt
    assert all(len(line) <= 40 for line in receipt.splitlines())
    pos.refund(sale.id, [("COFFEE", 1)])
    assert "Refunded" in pos.render_receipt(sale.id)


def test_receipt_requires_completed_sale(pos, shop):
    register, _ = shop
    sale = pos.start_sale(register.id)
    with pytest.raises(InvalidTransitionError):
        pos.render_receipt(sale.id)
    with pytest.raises(ValidationError):
        pos.render_receipt(sale.id, width=10)


def test_z_report(pos, shop):
    register, _ = shop
    pos.record_sale(register.id, [("COFFEE", 2)], [("cash", "20")])  # 9.90 cash
    mug_sale = pos.record_sale(register.id, [("MUG", 1)], [("card", "13.20")])
    pos.record_sale(register.id, [("WATER", 2)], [("other", "2")])
    pos.refund(mug_sale.id, method="card")
    report = pos.z_report(register.id, DAY)
    assert report.currency == "USD"
    assert report.sales_count == 3
    assert report.subtotal == Decimal("23.00")
    assert report.tax_total == Decimal("2.10")
    assert report.total_sales == Decimal("25.10")
    assert report.refunds_count == 1
    assert report.refunds_total == Decimal("13.20")
    assert report.net_total == Decimal("11.90")
    assert report.payments_by_method == {
        "cash": Decimal("9.90"),
        "card": Decimal("13.20"),
        "other": Decimal("2.00"),
    }
    assert report.opening_float_total == Decimal("100.00")
    # Card refund does not touch expected cash.
    assert report.expected_cash == Decimal("109.90")


def test_z_report_other_day_and_cash_refund(pos, shop):
    register, shift = shop
    sale = pos.record_sale(register.id, [("MUG", 1)], [("cash", "20")])
    pos.refund(sale.id, method="cash")
    report = pos.z_report(register.id, DAY)
    assert report.expected_cash == Decimal("100.00")  # 100 + 13.20 - 13.20
    empty = pos.z_report(register.id, DAY + timedelta(days=1))
    assert empty.sales_count == 0
    assert empty.total_sales == Decimal(0)
    assert empty.expected_cash == Decimal(0)
    with pytest.raises(ValidationError):
        pos.z_report(register.id, NOW)  # datetime is not a date
    pos.close_shift(shift.id, "100")


def test_zero_decimal_currency():
    pos = POS(clock=lambda: NOW, minor_units=0)
    register = pos.add_register("Front", "JPY")
    pos.open_shift(register.id, "Ada", "1000")
    pos.add_product("TEA", "Tea", "450", "JPY", tax_rate="0.10")
    sale = pos.record_sale(register.id, [("TEA", 1)], [("cash", "500")])
    assert sale.totals.tax_total == Decimal(45)
    assert sale.totals.total == Decimal(495)
    assert sale.change == Decimal(5)
    assert "JPY 495" in pos.render_receipt(sale.id)


def test_naive_datetime_rejected(pos, shop):
    register, _ = shop
    with pytest.raises(ValidationError):
        pos.start_sale(register.id, at=datetime(2026, 1, 5, 12, 0))
    sale = pos.start_sale(register.id)
    pos.add_line(sale.id, "WATER")
    with pytest.raises(ValidationError):
        pos.checkout(sale.id, [("cash", "1")], at=datetime(2026, 1, 5, 12, 0))


def test_record_sale_failure_voids(pos, shop):
    register, shift = shop
    with pytest.raises(InsufficientPaymentError):
        pos.record_sale(register.id, [("MUG", 1)], [("cash", "1")])
    # No open sale blocks closing the shift.
    pos.close_shift(shift.id, "100")
    assert shift.variance == Decimal("0.00")


def test_not_found_errors(pos):
    with pytest.raises(NotFoundError):
        pos.get_shift("shift-999")
    with pytest.raises(NotFoundError):
        pos.get_sale("sale-999")
    with pytest.raises(NotFoundError):
        pos.get_refund("refund-999")
