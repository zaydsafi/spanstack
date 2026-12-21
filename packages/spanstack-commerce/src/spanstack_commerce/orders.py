"""Orders: lifecycle state machine, events log, and ``place_order``.

Lifecycle::

    pending -> paid -> fulfilled -> shipped -> delivered
    pending / paid / fulfilled -> cancelled
    paid / fulfilled / shipped / delivered -> refunded

``cancelled`` and ``refunded`` are terminal. Every transition (including
creation) appends an :class:`OrderEvent` to the order's log. Illegal
transitions raise :class:`InvalidOrderTransitionError` and change nothing.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum

from spanstack_money import Money

from ._util import quantize
from .cart import Cart
from .coupons import Coupon
from .errors import InvalidOrderTransitionError
from .inventory import Inventory
from .pricing import CheckoutTotals, ShippingMethod, TaxCalculator, checkout


class OrderStatus(Enum):
    PENDING = "pending"
    PAID = "paid"
    FULFILLED = "fulfilled"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING: frozenset({OrderStatus.PAID, OrderStatus.CANCELLED}),
    OrderStatus.PAID: frozenset(
        {OrderStatus.FULFILLED, OrderStatus.CANCELLED, OrderStatus.REFUNDED}
    ),
    OrderStatus.FULFILLED: frozenset(
        {OrderStatus.SHIPPED, OrderStatus.CANCELLED, OrderStatus.REFUNDED}
    ),
    OrderStatus.SHIPPED: frozenset({OrderStatus.DELIVERED, OrderStatus.REFUNDED}),
    OrderStatus.DELIVERED: frozenset({OrderStatus.REFUNDED}),
    OrderStatus.CANCELLED: frozenset(),
    OrderStatus.REFUNDED: frozenset(),
}


@dataclass(frozen=True)
class OrderLine:
    """Snapshot of a cart line at order time (immune to later price edits)."""

    sku: str
    quantity: int
    unit_price: Money
    name: str = ""

    @property
    def line_total(self) -> Money:
        return quantize(self.unit_price * self.quantity)


@dataclass(frozen=True)
class OrderEvent:
    """One entry in an order's append-only events log."""

    kind: str  # "created" or "status_changed"
    at: datetime
    from_status: OrderStatus | None = None
    to_status: OrderStatus | None = None
    note: str = ""


def _moment(at: datetime | None) -> datetime:
    moment = at or datetime.now(UTC)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise InvalidOrderTransitionError(f"event time must be timezone-aware, got {moment!r}")
    return moment


@dataclass
class Order:
    lines: tuple[OrderLine, ...]
    totals: CheckoutTotals
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    customer_id: str | None = None
    status: OrderStatus = OrderStatus.PENDING
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    events: list[OrderEvent] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.lines = tuple(self.lines)
        if not self.lines:
            raise InvalidOrderTransitionError("an order needs at least one line")
        _moment(self.created_at)
        if not self.events:
            self.events.append(
                OrderEvent(kind="created", at=self.created_at, to_status=self.status)
            )

    @property
    def total(self) -> Money:
        return self.totals.total

    @property
    def currency(self) -> str:
        return self.totals.currency

    @property
    def is_terminal(self) -> bool:
        return not ALLOWED_TRANSITIONS[self.status]

    def can_transition(self, to: OrderStatus) -> bool:
        return to in ALLOWED_TRANSITIONS[self.status]

    def transition(
        self, to: OrderStatus, *, at: datetime | None = None, note: str = ""
    ) -> OrderEvent:
        """Move to ``to`` if allowed; appends an event, else raises."""
        if isinstance(to, str):
            try:
                to = OrderStatus(to)
            except ValueError:
                raise InvalidOrderTransitionError(f"unknown order status: {to!r}") from None
        if not self.can_transition(to):
            allowed = sorted(s.value for s in ALLOWED_TRANSITIONS[self.status])
            raise InvalidOrderTransitionError(
                f"cannot move order {self.id} from {self.status.value} to {to.value}; "
                f"allowed: {allowed or 'none (terminal)'}"
            )
        event = OrderEvent(
            kind="status_changed",
            at=_moment(at),
            from_status=self.status,
            to_status=to,
            note=note,
        )
        self.status = to
        self.events.append(event)
        return event

    # Convenience wrappers ---------------------------------------------------
    def pay(self, **kwargs: object) -> OrderEvent:
        return self.transition(OrderStatus.PAID, **kwargs)  # type: ignore[arg-type]

    def fulfill(self, **kwargs: object) -> OrderEvent:
        return self.transition(OrderStatus.FULFILLED, **kwargs)  # type: ignore[arg-type]

    def ship(self, **kwargs: object) -> OrderEvent:
        return self.transition(OrderStatus.SHIPPED, **kwargs)  # type: ignore[arg-type]

    def deliver(self, **kwargs: object) -> OrderEvent:
        return self.transition(OrderStatus.DELIVERED, **kwargs)  # type: ignore[arg-type]

    def cancel(self, **kwargs: object) -> OrderEvent:
        return self.transition(OrderStatus.CANCELLED, **kwargs)  # type: ignore[arg-type]

    def refund(self, **kwargs: object) -> OrderEvent:
        return self.transition(OrderStatus.REFUNDED, **kwargs)  # type: ignore[arg-type]


def place_order(
    cart: Cart,
    *,
    coupon: Coupon | None = None,
    tax: TaxCalculator | None = None,
    shipping: ShippingMethod | None = None,
    inventory: Inventory | None = None,
    customer_id: str | None = None,
    now: datetime | None = None,
) -> Order:
    """Check out ``cart`` into a pending :class:`Order`.

    Side effects, all-or-nothing as far as this process can make them:
    totals are computed (validating the coupon), then — when ``inventory``
    is given — every line is reserved and committed (a failure releases
    the reservations already made and no order is created), and finally
    the coupon is redeemed. The cart itself is left untouched.
    """
    totals = checkout(
        cart, coupon=coupon, tax=tax, shipping=shipping, now=now, customer_id=customer_id
    )
    reservations = []
    if inventory is not None:
        try:
            for line in cart.lines():
                reservations.append(inventory.reserve(line.sku, line.quantity))
        except Exception:
            for reservation in reservations:
                inventory.release(reservation.id)
            raise
        for reservation in reservations:
            inventory.commit(reservation.id)
    if coupon is not None:
        coupon.redeem(customer_id)
    order = Order(
        lines=tuple(
            OrderLine(
                sku=line.sku, quantity=line.quantity, unit_price=line.unit_price, name=line.name
            )
            for line in cart.lines()
        ),
        totals=totals,
        customer_id=customer_id,
        created_at=_moment(now),
    )
    return order
