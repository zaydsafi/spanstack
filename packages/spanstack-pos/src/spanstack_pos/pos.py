"""In-memory point-of-sale domain core.

Global-first: no locale, timezone or currency is assumed. Every register and
product names its currency explicitly (3-letter code) and a sale only accepts
products priced in the register's currency. Money is Decimal, quantized to a
configurable number of minor units (default 2, ROUND_HALF_UP) -- pass
``minor_units=0`` for zero-decimal currencies. Tax rates are explicit
fractions per product (``Decimal("0.10")`` = 10%); there is no built-in tax
table. Datetimes must be timezone-aware.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from .errors import (
    DuplicateError,
    InsufficientPaymentError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)

_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")


def _clean_name(value: str, what: str) -> str:
    name = str(value).strip()
    if not name:
        raise ValidationError(f"{what} must not be blank")
    return name


def _currency(value: str) -> str:
    if not value or not _CURRENCY_RE.match(str(value).strip()):
        raise ValidationError("currency must be an explicit 3-letter code")
    return str(value).strip().upper()


def _decimal(value: Decimal | int | str, name: str) -> Decimal:
    if isinstance(value, (float, bool)):
        raise ValidationError(f"{name} must be Decimal/int/str, not float")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid {name}: {value!r}") from exc
    if not amount.is_finite():
        raise ValidationError(f"{name} must be finite")
    return amount


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


class PaymentMethod(StrEnum):
    CASH = "cash"
    CARD = "card"
    OTHER = "other"


class ShiftStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class SaleStatus(StrEnum):
    OPEN = "open"
    COMPLETED = "completed"
    VOIDED = "voided"


@dataclass
class Register:
    id: str
    name: str
    currency: str


@dataclass
class Shift:
    id: str
    register_id: str
    cashier: str
    opening_float: Decimal
    opened_at: datetime
    status: ShiftStatus = ShiftStatus.OPEN
    closed_at: datetime | None = None
    counted_cash: Decimal | None = None
    expected_cash: Decimal | None = None
    variance: Decimal | None = None


@dataclass
class Product:
    id: str
    sku: str
    name: str
    price: Decimal
    currency: str
    tax_rate: Decimal = Decimal(0)
    stock: int | None = None  # None = stock not tracked
    active: bool = True
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class SaleLine:
    product_id: str
    sku: str
    name: str
    quantity: int
    unit_price: Decimal
    tax_rate: Decimal
    discount_percent: Decimal = Decimal(0)
    discount_amount: Decimal = Decimal(0)
    refunded_quantity: int = 0
    refunded_amount: Decimal = Decimal(0)
    refunded_tax: Decimal = Decimal(0)


@dataclass
class LineTotals:
    line: SaleLine
    gross: Decimal
    discount: Decimal  # line discount + allocated sale discount
    taxable: Decimal
    tax: Decimal
    total: Decimal


@dataclass
class SaleTotals:
    subtotal: Decimal  # gross, before any discount
    discount_total: Decimal
    taxable_total: Decimal
    tax_total: Decimal
    total: Decimal
    lines: list[LineTotals] = field(default_factory=list)


@dataclass
class Payment:
    method: PaymentMethod
    amount: Decimal  # tendered
    applied: Decimal = Decimal(0)  # portion kept (cash may return change)
    reference: str | None = None


@dataclass
class Sale:
    id: str
    register_id: str
    shift_id: str
    cashier: str
    currency: str
    created_at: datetime
    lines: list[SaleLine] = field(default_factory=list)
    status: SaleStatus = SaleStatus.OPEN
    discount_percent: Decimal = Decimal(0)
    discount_amount: Decimal = Decimal(0)
    payments: list[Payment] = field(default_factory=list)
    change: Decimal = Decimal(0)
    completed_at: datetime | None = None
    totals: SaleTotals | None = None  # snapshot at checkout


@dataclass
class RefundLine:
    sku: str
    quantity: int
    amount: Decimal
    tax: Decimal
    restocked: bool


@dataclass
class Refund:
    id: str
    sale_id: str
    register_id: str
    shift_id: str | None
    method: PaymentMethod
    amount: Decimal
    tax_amount: Decimal
    restock: bool
    lines: list[RefundLine]
    created_at: datetime
    reason: str = ""


@dataclass
class ShiftSummary:
    shift_id: str
    register_id: str
    currency: str
    sales_count: int
    total_sales: Decimal
    tax_total: Decimal
    refunds_total: Decimal
    payments_by_method: dict[str, Decimal]
    opening_float: Decimal
    expected_cash: Decimal


@dataclass
class ZReport:
    register_id: str
    day: date
    currency: str
    sales_count: int
    subtotal: Decimal
    discount_total: Decimal
    tax_total: Decimal
    total_sales: Decimal
    refunds_count: int
    refunds_total: Decimal
    net_total: Decimal
    payments_by_method: dict[str, Decimal]
    opening_float_total: Decimal
    expected_cash: Decimal


class POS:
    """Registers, shifts, catalog, sales, refunds, receipts, Z reports."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        minor_units: int = 2,
        allow_negative_stock: bool = False,
    ) -> None:
        if not isinstance(minor_units, int) or isinstance(minor_units, bool) or minor_units < 0:
            raise ValidationError("minor_units must be a non-negative integer")
        self._clock = clock or (lambda: datetime.now(UTC))
        self.minor_units = minor_units
        self.allow_negative_stock = allow_negative_stock
        self._registers: dict[str, Register] = {}
        self._shifts: dict[str, Shift] = {}
        self._products: dict[str, Product] = {}
        self._sales: dict[str, Sale] = {}
        self._refunds: dict[str, Refund] = {}
        self._counters: dict[str, int] = {}

    # -- internals ---------------------------------------------------------
    def _next_id(self, prefix: str) -> str:
        self._counters[prefix] = self._counters.get(prefix, 0) + 1
        return f"{prefix}-{self._counters[prefix]}"

    def _now(self, at: datetime | None) -> datetime:
        return _require_aware(at if at is not None else self._clock(), "at")

    def _money(self, value: Decimal | int | str, name: str) -> Decimal:
        amount = _decimal(value, name)
        if amount < 0:
            raise ValidationError(f"{name} must not be negative")
        return self._quantize(amount)

    def _quantize(self, amount: Decimal) -> Decimal:
        quantum = Decimal(1).scaleb(-self.minor_units)
        return amount.quantize(quantum, rounding=ROUND_HALF_UP)

    def _percent(self, value: Decimal | int | str, name: str) -> Decimal:
        percent = _decimal(value, name)
        if percent < 0 or percent > 100:
            raise ValidationError(f"{name} must be between 0 and 100")
        return percent

    # -- registers & shifts --------------------------------------------------
    def add_register(self, name: str, currency: str) -> Register:
        clean = _clean_name(name, "register name")
        if any(r.name.lower() == clean.lower() for r in self._registers.values()):
            raise DuplicateError(f"register already exists: {clean!r}")
        register = Register(id=self._next_id("register"), name=clean, currency=_currency(currency))
        self._registers[register.id] = register
        return register

    def get_register(self, register_id: str) -> Register:
        try:
            return self._registers[register_id]
        except KeyError:
            raise NotFoundError(f"register not found: {register_id}") from None

    def open_shift(
        self,
        register_id: str,
        cashier: str,
        opening_float: Decimal | int | str = "0",
        *,
        at: datetime | None = None,
    ) -> Shift:
        self.get_register(register_id)
        if self.open_shift_for(register_id) is not None:
            raise InvalidTransitionError(f"register already has an open shift: {register_id}")
        shift = Shift(
            id=self._next_id("shift"),
            register_id=register_id,
            cashier=_clean_name(cashier, "cashier"),
            opening_float=self._money(opening_float, "opening_float"),
            opened_at=self._now(at),
        )
        self._shifts[shift.id] = shift
        return shift

    def get_shift(self, shift_id: str) -> Shift:
        try:
            return self._shifts[shift_id]
        except KeyError:
            raise NotFoundError(f"shift not found: {shift_id}") from None

    def open_shift_for(self, register_id: str) -> Shift | None:
        self.get_register(register_id)
        for shift in self._shifts.values():
            if shift.register_id == register_id and shift.status is ShiftStatus.OPEN:
                return shift
        return None

    def _shift_cash(self, shift_id: str) -> tuple[Decimal, Decimal]:
        """(cash applied from sales, cash refunds) recorded on a shift."""
        cash_sales = sum(
            (
                payment.applied
                for sale in self._sales.values()
                if sale.shift_id == shift_id and sale.status is SaleStatus.COMPLETED
                for payment in sale.payments
                if payment.method is PaymentMethod.CASH
            ),
            Decimal(0),
        )
        cash_refunds = sum(
            (
                refund.amount
                for refund in self._refunds.values()
                if refund.shift_id == shift_id and refund.method is PaymentMethod.CASH
            ),
            Decimal(0),
        )
        return cash_sales, cash_refunds

    def shift_summary(self, shift_id: str) -> ShiftSummary:
        shift = self.get_shift(shift_id)
        register = self.get_register(shift.register_id)
        sales = [
            s
            for s in self._sales.values()
            if s.shift_id == shift_id and s.status is SaleStatus.COMPLETED
        ]
        payments: dict[str, Decimal] = {method.value: Decimal(0) for method in PaymentMethod}
        for sale in sales:
            for payment in sale.payments:
                payments[payment.method.value] += payment.applied
        refunds_total = sum(
            (r.amount for r in self._refunds.values() if r.shift_id == shift_id), Decimal(0)
        )
        cash_sales, cash_refunds = self._shift_cash(shift_id)
        return ShiftSummary(
            shift_id=shift_id,
            register_id=shift.register_id,
            currency=register.currency,
            sales_count=len(sales),
            total_sales=sum((s.totals.total for s in sales if s.totals), Decimal(0)),
            tax_total=sum((s.totals.tax_total for s in sales if s.totals), Decimal(0)),
            refunds_total=refunds_total,
            payments_by_method=payments,
            opening_float=shift.opening_float,
            expected_cash=shift.opening_float + cash_sales - cash_refunds,
        )

    def close_shift(
        self,
        shift_id: str,
        counted_cash: Decimal | int | str,
        *,
        at: datetime | None = None,
    ) -> Shift:
        """Close with the physically counted cash; variance = counted - expected."""
        shift = self.get_shift(shift_id)
        if shift.status is not ShiftStatus.OPEN:
            raise InvalidTransitionError(f"shift is not open: {shift_id}")
        if any(
            s.shift_id == shift_id and s.status is SaleStatus.OPEN for s in self._sales.values()
        ):
            raise InvalidTransitionError("shift has open sales; complete or void them first")
        shift.counted_cash = self._money(counted_cash, "counted_cash")
        shift.expected_cash = self.shift_summary(shift_id).expected_cash
        shift.variance = shift.counted_cash - shift.expected_cash
        shift.closed_at = self._now(at)
        shift.status = ShiftStatus.CLOSED
        return shift

    # -- catalog -------------------------------------------------------------
    def add_product(
        self,
        sku: str,
        name: str,
        price: Decimal | int | str,
        currency: str,
        *,
        tax_rate: Decimal | int | str = "0",
        stock: int | None = None,
        fields: dict[str, Any] | None = None,
    ) -> Product:
        clean_sku = _clean_name(sku, "sku")
        if any(p.sku.lower() == clean_sku.lower() for p in self._products.values()):
            raise DuplicateError(f"product sku already exists: {clean_sku!r}")
        rate = _decimal(tax_rate, "tax_rate")
        if rate < 0 or rate > 1:
            raise ValidationError("tax_rate must be a fraction between 0 and 1")
        if stock is not None and (
            not isinstance(stock, int) or isinstance(stock, bool) or stock < 0
        ):
            raise ValidationError("stock must be a non-negative integer or None")
        product = Product(
            id=self._next_id("product"),
            sku=clean_sku,
            name=_clean_name(name, "product name"),
            price=self._money(price, "price"),
            currency=_currency(currency),
            tax_rate=rate,
            stock=stock,
            fields=dict(fields or {}),
        )
        self._products[product.id] = product
        return product

    def get_product(self, sku_or_id: str) -> Product:
        if sku_or_id in self._products:
            return self._products[sku_or_id]
        for product in self._products.values():
            if product.sku.lower() == str(sku_or_id).lower():
                return product
        raise NotFoundError(f"product not found: {sku_or_id}")

    def update_price(self, sku_or_id: str, price: Decimal | int | str) -> Product:
        product = self.get_product(sku_or_id)
        product.price = self._money(price, "price")
        return product

    def set_stock(self, sku_or_id: str, stock: int | None) -> Product:
        product = self.get_product(sku_or_id)
        if stock is not None and (
            not isinstance(stock, int) or isinstance(stock, bool) or stock < 0
        ):
            raise ValidationError("stock must be a non-negative integer or None")
        product.stock = stock
        return product

    def deactivate_product(self, sku_or_id: str) -> Product:
        product = self.get_product(sku_or_id)
        product.active = False
        return product

    def list_products(self, *, include_inactive: bool = False) -> list[Product]:
        return [p for p in self._products.values() if include_inactive or p.active]

    # -- sales ---------------------------------------------------------------
    def start_sale(
        self, register_id: str, *, cashier: str | None = None, at: datetime | None = None
    ) -> Sale:
        register = self.get_register(register_id)
        shift = self.open_shift_for(register_id)
        if shift is None:
            raise InvalidTransitionError(f"register has no open shift: {register_id}")
        sale = Sale(
            id=self._next_id("sale"),
            register_id=register_id,
            shift_id=shift.id,
            cashier=_clean_name(cashier, "cashier") if cashier else shift.cashier,
            currency=register.currency,
            created_at=self._now(at),
        )
        self._sales[sale.id] = sale
        return sale

    def get_sale(self, sale_id: str) -> Sale:
        try:
            return self._sales[sale_id]
        except KeyError:
            raise NotFoundError(f"sale not found: {sale_id}") from None

    def _open_sale(self, sale_id: str) -> Sale:
        sale = self.get_sale(sale_id)
        if sale.status is not SaleStatus.OPEN:
            raise InvalidTransitionError(f"sale is not open: {sale_id} ({sale.status})")
        return sale

    def add_line(
        self,
        sale_id: str,
        sku_or_id: str,
        quantity: int = 1,
        *,
        discount_percent: Decimal | int | str | None = None,
        discount_amount: Decimal | int | str | None = None,
    ) -> SaleLine:
        sale = self._open_sale(sale_id)
        product = self.get_product(sku_or_id)
        if not product.active:
            raise ValidationError(f"product is inactive: {product.sku}")
        if product.currency != sale.currency:
            raise ValidationError(
                f"product currency {product.currency} != register currency {sale.currency}"
            )
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            raise ValidationError("quantity must be a positive integer")
        if discount_percent is not None and discount_amount is not None:
            raise ValidationError("pass discount_percent or discount_amount, not both")
        percent = (
            self._percent(discount_percent, "discount_percent")
            if discount_percent is not None
            else Decimal(0)
        )
        amount = (
            self._money(discount_amount, "discount_amount")
            if discount_amount is not None
            else Decimal(0)
        )
        if amount > product.price * quantity:
            raise ValidationError("line discount exceeds line gross")
        line = SaleLine(
            product_id=product.id,
            sku=product.sku,
            name=product.name,
            quantity=quantity,
            unit_price=product.price,
            tax_rate=product.tax_rate,
            discount_percent=percent,
            discount_amount=amount,
        )
        sale.lines.append(line)
        return line

    def apply_discount(
        self,
        sale_id: str,
        *,
        percent: Decimal | int | str | None = None,
        amount: Decimal | int | str | None = None,
    ) -> Sale:
        """Sale-level discount, allocated across lines pro-rata for tax."""
        sale = self._open_sale(sale_id)
        if (percent is None) == (amount is None):
            raise ValidationError("pass exactly one of percent/amount")
        sale.discount_percent = (
            self._percent(percent, "discount_percent") if percent is not None else Decimal(0)
        )
        sale.discount_amount = (
            self._money(amount, "discount_amount") if amount is not None else Decimal(0)
        )
        return sale

    def sale_totals(self, sale_id: str) -> SaleTotals:
        sale = self.get_sale(sale_id)
        if sale.totals is not None:
            return sale.totals
        grosses: list[Decimal] = []
        bases: list[Decimal] = []  # after line discount, before sale discount
        line_discounts: list[Decimal] = []
        for line in sale.lines:
            gross = self._quantize(line.unit_price * line.quantity)
            discount = line.discount_amount + self._quantize(
                gross * line.discount_percent / Decimal(100)
            )
            discount = min(discount, gross)
            grosses.append(gross)
            line_discounts.append(discount)
            bases.append(gross - discount)
        base_total = sum(bases, Decimal(0))
        if sale.discount_percent:
            sale_discount = self._quantize(base_total * sale.discount_percent / Decimal(100))
        else:
            sale_discount = min(sale.discount_amount, base_total)
        # Allocate the sale discount pro-rata; last non-zero line takes the
        # rounding remainder so allocations sum exactly to sale_discount.
        allocations = [Decimal(0)] * len(sale.lines)
        if sale_discount > 0 and base_total > 0:
            allocated = Decimal(0)
            last = max(i for i, base in enumerate(bases) if base > 0)
            for i, base in enumerate(bases):
                if base == 0:
                    continue
                if i == last:
                    allocations[i] = sale_discount - allocated
                else:
                    allocations[i] = self._quantize(sale_discount * base / base_total)
                    allocated += allocations[i]
        lines: list[LineTotals] = []
        for i, line in enumerate(sale.lines):
            taxable = bases[i] - allocations[i]
            tax = self._quantize(taxable * line.tax_rate)
            lines.append(
                LineTotals(
                    line=line,
                    gross=grosses[i],
                    discount=line_discounts[i] + allocations[i],
                    taxable=taxable,
                    tax=tax,
                    total=taxable + tax,
                )
            )
        return SaleTotals(
            subtotal=sum(grosses, Decimal(0)),
            discount_total=sum((lt.discount for lt in lines), Decimal(0)),
            taxable_total=sum((lt.taxable for lt in lines), Decimal(0)),
            tax_total=sum((lt.tax for lt in lines), Decimal(0)),
            total=sum((lt.total for lt in lines), Decimal(0)),
            lines=lines,
        )

    def _normalize_payments(
        self,
        payments: Iterable[
            Payment | tuple[str | PaymentMethod, Decimal | int | str] | Mapping[str, Any]
        ],
    ) -> list[Payment]:
        normalized: list[Payment] = []
        for entry in payments:
            raw_method: Any
            amount: Any
            reference: Any
            if isinstance(entry, Payment):
                raw_method, amount, reference = entry.method, entry.amount, entry.reference
            elif isinstance(entry, Mapping):
                raw_method = entry.get("method")
                amount = entry.get("amount")
                reference = entry.get("reference")
            else:
                raw_method, amount = entry
                reference = None
            try:
                method = PaymentMethod(str(raw_method).lower())
            except ValueError:
                raise ValidationError(f"unknown payment method: {raw_method!r}") from None
            normalized.append(
                Payment(
                    method=method,
                    amount=self._money(amount, "payment amount"),  # type: ignore[arg-type]
                    reference=str(reference) if reference is not None else None,
                )
            )
        return normalized

    def checkout(
        self,
        sale_id: str,
        payments: Iterable[
            Payment | tuple[str | PaymentMethod, Decimal | int | str] | Mapping[str, Any]
        ],
        *,
        at: datetime | None = None,
    ) -> Sale:
        """Complete a sale with split payments; only cash may overpay (change).

        On insufficient payment or insufficient stock the sale stays open.
        """
        sale = self._open_sale(sale_id)
        if not sale.lines:
            raise ValidationError("cannot check out an empty sale")
        totals = self.sale_totals(sale_id)
        normalized = self._normalize_payments(payments)
        if not normalized and totals.total > 0:
            raise InsufficientPaymentError("no payments provided")
        non_cash = sum(
            (p.amount for p in normalized if p.method is not PaymentMethod.CASH), Decimal(0)
        )
        cash_tendered = sum(
            (p.amount for p in normalized if p.method is PaymentMethod.CASH), Decimal(0)
        )
        if non_cash > totals.total:
            raise InsufficientPaymentError("card/other payments exceed the sale total")
        cash_due = totals.total - non_cash
        if cash_tendered < cash_due:
            raise InsufficientPaymentError(
                f"payments cover {non_cash + cash_tendered} of {totals.total} {sale.currency}"
            )
        # Stock check across all lines before mutating anything.
        needed: dict[str, int] = {}
        for line in sale.lines:
            needed[line.product_id] = needed.get(line.product_id, 0) + line.quantity
        for product_id, quantity in needed.items():
            product = self._products[product_id]
            if (
                product.stock is not None
                and not self.allow_negative_stock
                and product.stock < quantity
            ):
                raise ValidationError(
                    f"insufficient stock for {product.sku}: {product.stock} < {quantity}"
                )
        for product_id, quantity in needed.items():
            product = self._products[product_id]
            if product.stock is not None:
                product.stock -= quantity
        remaining_cash_due = cash_due
        for payment in normalized:
            if payment.method is PaymentMethod.CASH:
                payment.applied = min(payment.amount, remaining_cash_due)
                remaining_cash_due -= payment.applied
            else:
                payment.applied = payment.amount
        sale.payments = normalized
        sale.change = cash_tendered - cash_due
        sale.totals = totals
        sale.completed_at = self._now(at)
        sale.status = SaleStatus.COMPLETED
        return sale

    def record_sale(
        self,
        register_id: str,
        items: Iterable[tuple[str, int] | Mapping[str, Any]],
        payments: Iterable[
            Payment | tuple[str | PaymentMethod, Decimal | int | str] | Mapping[str, Any]
        ],
        *,
        cashier: str | None = None,
        discount_percent: Decimal | int | str | None = None,
        discount_amount: Decimal | int | str | None = None,
        at: datetime | None = None,
    ) -> Sale:
        """One-shot sale: start, add items, discount, checkout.

        Items are ``(sku, quantity)`` tuples or mappings with ``sku``,
        ``quantity`` and optional line discount keys. On failure the sale
        is voided and the error re-raised.
        """
        sale = self.start_sale(register_id, cashier=cashier, at=at)
        try:
            for item in items:
                if isinstance(item, Mapping):
                    self.add_line(
                        sale.id,
                        str(item["sku"]),
                        int(item.get("quantity", 1)),
                        discount_percent=item.get("discount_percent"),
                        discount_amount=item.get("discount_amount"),
                    )
                else:
                    sku, quantity = item
                    self.add_line(sale.id, sku, quantity)
            if discount_percent is not None or discount_amount is not None:
                self.apply_discount(sale.id, percent=discount_percent, amount=discount_amount)
            return self.checkout(sale.id, payments, at=at)
        except Exception:
            sale.status = SaleStatus.VOIDED
            raise

    def void_sale(self, sale_id: str) -> Sale:
        sale = self._open_sale(sale_id)
        sale.status = SaleStatus.VOIDED
        return sale

    # -- refunds ---------------------------------------------------------------
    def refund(
        self,
        sale_id: str,
        lines: Iterable[tuple[str, int] | Mapping[str, Any]] | None = None,
        *,
        method: str | PaymentMethod = PaymentMethod.CASH,
        restock: bool = True,
        reason: str = "",
        at: datetime | None = None,
    ) -> Refund:
        """Refund a completed sale, fully (``lines=None``) or per line.

        ``lines`` entries are ``(sku, quantity)`` or ``{"sku":, "quantity":}``.
        Amounts are pro-rata to the checked-out line totals; refunding the
        last remaining units of a line returns the exact remainder, so
        partial refunds always sum to the line total. Cash refunds recorded
        while a shift is open on the register reduce its expected cash.
        """
        sale = self.get_sale(sale_id)
        if sale.status is not SaleStatus.COMPLETED or sale.totals is None:
            raise InvalidTransitionError("only completed sales can be refunded")
        try:
            method = PaymentMethod(str(method).lower())
        except ValueError:
            raise ValidationError(f"unknown payment method: {method!r}") from None
        totals_by_line = {id(lt.line): lt for lt in sale.totals.lines}
        if lines is None:
            wanted: dict[str, int] = {}
            for line in sale.lines:
                remaining = line.quantity - line.refunded_quantity
                if remaining:
                    wanted[line.sku] = wanted.get(line.sku, 0) + remaining
            if not wanted:
                raise InvalidTransitionError("sale is already fully refunded")
        else:
            wanted = {}
            for entry in lines:
                if isinstance(entry, Mapping):
                    sku, quantity = str(entry["sku"]), int(entry.get("quantity", 1))
                else:
                    sku, quantity = entry
                if quantity <= 0:
                    raise ValidationError("refund quantity must be positive")
                wanted[str(sku)] = wanted.get(str(sku), 0) + quantity
            if not wanted:
                raise ValidationError("refund lines must not be empty")
        # Plan first (validate everything), then mutate.
        plan: list[tuple[SaleLine, int, Decimal, Decimal]] = []
        for sku, quantity in wanted.items():
            candidates = [line for line in sale.lines if line.sku.lower() == sku.lower()]
            if not candidates:
                raise NotFoundError(f"sku not on sale: {sku}")
            remaining_total = sum(c.quantity - c.refunded_quantity for c in candidates)
            if quantity > remaining_total:
                raise ValidationError(
                    f"refund quantity {quantity} exceeds remaining {remaining_total} for {sku}"
                )
            left = quantity
            for line in candidates:
                if left == 0:
                    break
                take = min(left, line.quantity - line.refunded_quantity)
                if take == 0:
                    continue
                line_totals = totals_by_line[id(line)]
                if line.refunded_quantity + take == line.quantity:
                    amount = line_totals.total - line.refunded_amount
                    tax = line_totals.tax - line.refunded_tax
                else:
                    amount = self._quantize(line_totals.total * take / line.quantity)
                    tax = self._quantize(line_totals.tax * take / line.quantity)
                plan.append((line, take, amount, tax))
                left -= take
        refund_lines: list[RefundLine] = []
        for line, take, amount, tax in plan:
            line.refunded_quantity += take
            line.refunded_amount += amount
            line.refunded_tax += tax
            restocked = False
            if restock:
                product = self._products[line.product_id]
                if product.stock is not None:
                    product.stock += take
                    restocked = True
            refund_lines.append(
                RefundLine(sku=line.sku, quantity=take, amount=amount, tax=tax, restocked=restocked)
            )
        open_shift = self.open_shift_for(sale.register_id)
        refund = Refund(
            id=self._next_id("refund"),
            sale_id=sale.id,
            register_id=sale.register_id,
            shift_id=open_shift.id if open_shift else None,
            method=method,
            amount=sum((rl.amount for rl in refund_lines), Decimal(0)),
            tax_amount=sum((rl.tax for rl in refund_lines), Decimal(0)),
            restock=restock,
            lines=refund_lines,
            created_at=self._now(at),
            reason=str(reason).strip(),
        )
        self._refunds[refund.id] = refund
        return refund

    def get_refund(self, refund_id: str) -> Refund:
        try:
            return self._refunds[refund_id]
        except KeyError:
            raise NotFoundError(f"refund not found: {refund_id}") from None

    def list_refunds(self, *, sale_id: str | None = None) -> list[Refund]:
        return [r for r in self._refunds.values() if sale_id is None or r.sale_id == sale_id]

    # -- receipt & Z report ----------------------------------------------------
    def _fmt(self, amount: Decimal) -> str:
        return f"{amount:.{self.minor_units}f}"

    def render_receipt(
        self, sale_id: str, *, store_name: str | None = None, width: int = 40
    ) -> str:
        """Plain-text receipt for a completed sale."""
        if width < 24:
            raise ValidationError("receipt width must be at least 24")
        sale = self.get_sale(sale_id)
        if sale.status is not SaleStatus.COMPLETED or sale.totals is None:
            raise InvalidTransitionError("receipts are only for completed sales")
        register = self.get_register(sale.register_id)
        totals = sale.totals

        def row(label: str, value: str) -> str:
            return f"{label:<{width - len(value)}}{value}"[:width]

        lines = ["=" * width]
        if store_name:
            lines.append(_clean_name(store_name, "store_name").center(width)[:width])
        lines.append(row(f"Register: {register.name}", sale.id))
        lines.append(row(f"Cashier: {sale.cashier}", sale.currency))
        if sale.completed_at is not None:
            lines.append(sale.completed_at.isoformat())
        lines.append("-" * width)
        for lt in totals.lines:
            lines.append(
                row(
                    f"{lt.line.quantity} x {lt.line.name} @ {self._fmt(lt.line.unit_price)}",
                    self._fmt(lt.gross),
                )
            )
            if lt.discount:
                lines.append(row("  discount", f"-{self._fmt(lt.discount)}"))
        lines.append("-" * width)
        lines.append(row("Subtotal", self._fmt(totals.subtotal)))
        if totals.discount_total:
            lines.append(row("Discount", f"-{self._fmt(totals.discount_total)}"))
        lines.append(row("Tax", self._fmt(totals.tax_total)))
        lines.append(row("TOTAL", f"{sale.currency} {self._fmt(totals.total)}"))
        for payment in sale.payments:
            label = payment.method.value.upper()
            if payment.reference:
                label += f" ({payment.reference})"
            lines.append(row(label, self._fmt(payment.amount)))
        if sale.change:
            lines.append(row("CHANGE", self._fmt(sale.change)))
        refunded = sum(
            (r.amount for r in self._refunds.values() if r.sale_id == sale.id), Decimal(0)
        )
        if refunded:
            lines.append(row("Refunded", f"-{self._fmt(refunded)}"))
        lines.append("=" * width)
        return "\n".join(lines)

    def z_report(self, register_id: str, day: date) -> ZReport:
        """Daily totals for a register.

        Sales count on their completion day, refunds on their creation day
        (each in the timestamp's own timezone). Expected cash is the day's
        opening floats plus cash applied that day minus cash refunds that
        day -- a shift spanning midnight therefore splits across two days.
        """
        register = self.get_register(register_id)
        if isinstance(day, datetime) or not isinstance(day, date):
            raise ValidationError("day must be a datetime.date (not datetime)")
        sales = [
            s
            for s in self._sales.values()
            if s.register_id == register_id
            and s.status is SaleStatus.COMPLETED
            and s.completed_at is not None
            and s.completed_at.date() == day
        ]
        refunds = [
            r
            for r in self._refunds.values()
            if r.register_id == register_id and r.created_at.date() == day
        ]
        payments: dict[str, Decimal] = {method.value: Decimal(0) for method in PaymentMethod}
        for sale in sales:
            for payment in sale.payments:
                payments[payment.method.value] += payment.applied
        opening_floats = sum(
            (
                s.opening_float
                for s in self._shifts.values()
                if s.register_id == register_id and s.opened_at.date() == day
            ),
            Decimal(0),
        )
        cash_refunds = sum(
            (r.amount for r in refunds if r.method is PaymentMethod.CASH), Decimal(0)
        )
        total_sales = sum((s.totals.total for s in sales if s.totals), Decimal(0))
        refunds_total = sum((r.amount for r in refunds), Decimal(0))
        return ZReport(
            register_id=register_id,
            day=day,
            currency=register.currency,
            sales_count=len(sales),
            subtotal=sum((s.totals.subtotal for s in sales if s.totals), Decimal(0)),
            discount_total=sum((s.totals.discount_total for s in sales if s.totals), Decimal(0)),
            tax_total=sum((s.totals.tax_total for s in sales if s.totals), Decimal(0)),
            total_sales=total_sales,
            refunds_count=len(refunds),
            refunds_total=refunds_total,
            net_total=total_sales - refunds_total,
            payments_by_method=payments,
            opening_float_total=opening_floats,
            expected_cash=opening_floats + payments[PaymentMethod.CASH.value] - cash_refunds,
        )
