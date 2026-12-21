"""In-memory events domain core: venues, events, tickets, orders, check-in.

Global-first: no locale, timezone or currency defaults. Every datetime must
be timezone-aware, every event names its IANA timezone explicitly (stored as
a name string, validated against :mod:`zoneinfo`), every ticket type names
its currency explicitly (3-letter code), and revenue is grouped per currency
-- never summed across currencies. Money is :class:`~decimal.Decimal` only;
floats are rejected.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import (
    DuplicateCheckInError,
    InvalidTransitionError,
    NotFoundError,
    SoldOutError,
    ValidationError,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")

DEFAULT_HOLD = timedelta(minutes=15)


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _clean_text(value: str, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValidationError(f"{name} must not be blank")
    return text


def _optional_text(value: str | None) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _email(value: str | None, *, required: bool = False) -> str | None:
    text = _optional_text(value)
    if text is None:
        if required:
            raise ValidationError("email is required")
        return None
    text = text.lower()
    if not _EMAIL_RE.match(text):
        raise ValidationError(f"invalid email: {value!r}")
    return text


def _money(value: Decimal | int | str, currency: str, name: str = "price") -> tuple[Decimal, str]:
    if isinstance(value, (float, bool)):
        raise ValidationError(f"{name} must be Decimal/int/str, not float")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid {name}: {value!r}") from exc
    if amount < 0:
        raise ValidationError(f"{name} must not be negative")
    if not currency or not _CURRENCY_RE.match(str(currency).strip()):
        raise ValidationError("currency must be an explicit 3-letter code")
    return amount, str(currency).strip().upper()


def _positive_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(f"{name} must be a positive integer")
    return value


def validate_timezone_name(name: str) -> str:
    """Return the IANA timezone name if :mod:`zoneinfo` knows it, else raise."""
    text = _clean_text(name, "timezone")
    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationError(f"unknown IANA timezone name: {name!r}") from exc
    return text


class EventStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class OrderStatus(StrEnum):
    HELD = "held"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class WaitlistStatus(StrEnum):
    WAITING = "waiting"
    PROMOTED = "promoted"
    CANCELLED = "cancelled"


@dataclass
class Venue:
    id: str
    name: str
    address: str | None = None
    city: str | None = None
    country: str | None = None
    capacity: int | None = None
    timezone: str | None = None


@dataclass
class Event:
    id: str
    title: str
    venue_id: str
    start: datetime
    end: datetime
    timezone: str
    status: EventStatus = EventStatus.DRAFT
    description: str | None = None
    created_at: datetime | None = None


@dataclass
class TicketType:
    id: str
    event_id: str
    name: str
    price: Decimal
    currency: str
    capacity: int
    sales_start: datetime | None = None
    sales_end: datetime | None = None


@dataclass
class OrderItem:
    ticket_type_id: str
    quantity: int
    unit_price: Decimal
    currency: str

    @property
    def subtotal(self) -> Decimal:
        return self.unit_price * self.quantity


@dataclass
class Order:
    id: str
    event_id: str
    buyer_name: str
    buyer_email: str | None
    items: list[OrderItem]
    status: OrderStatus = OrderStatus.HELD
    created_at: datetime | None = None
    hold_expires_at: datetime | None = None
    confirmed_at: datetime | None = None
    cancelled_at: datetime | None = None
    waitlist_entry_id: str | None = None

    @property
    def ticket_count(self) -> int:
        return sum(item.quantity for item in self.items)

    def totals(self) -> dict[str, Decimal]:
        """Order total grouped per currency (never summed across currencies)."""
        result: dict[str, Decimal] = {}
        for item in self.items:
            result[item.currency] = result.get(item.currency, Decimal(0)) + item.subtotal
        return result


@dataclass
class Attendee:
    id: str
    event_id: str
    order_id: str
    ticket_type_id: str
    name: str
    email: str | None
    check_in_code: str
    checked_in_at: datetime | None = None

    @property
    def checked_in(self) -> bool:
        return self.checked_in_at is not None


@dataclass
class WaitlistEntry:
    id: str
    event_id: str
    ticket_type_id: str
    name: str
    email: str | None
    quantity: int
    status: WaitlistStatus = WaitlistStatus.WAITING
    created_at: datetime | None = None
    promoted_order_id: str | None = None


@dataclass
class RevenueSummary:
    currency: str
    gross: Decimal = Decimal(0)
    orders: int = 0
    tickets: int = 0


class EventManager:
    """Venues/events/tickets/orders/waitlist/check-in, all in memory.

    ``clock`` is injected for deterministic time; every time-sensitive method
    also accepts a ``now=`` override. Holds reserve capacity until they are
    confirmed, cancelled, or expire (lazily, on the next operation, or via
    :meth:`expire_holds`). Freed capacity promotes the waitlist strictly
    first-in-first-out per ticket type: a head entry that does not fit blocks
    later entries for that ticket type.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        default_hold: timedelta = DEFAULT_HOLD,
    ) -> None:
        if default_hold <= timedelta(0):
            raise ValidationError("default_hold must be positive")
        self._clock = clock or (lambda: datetime.now(UTC))
        self._default_hold = default_hold
        self._venues: dict[str, Venue] = {}
        self._events: dict[str, Event] = {}
        self._ticket_types: dict[str, TicketType] = {}
        self._orders: dict[str, Order] = {}
        self._attendees: dict[str, Attendee] = {}
        self._codes: dict[str, str] = {}  # check-in code -> attendee id
        self._waitlist: dict[str, WaitlistEntry] = {}
        self._counters: dict[str, int] = {}

    # -- plumbing ---------------------------------------------------------
    def _now(self, now: datetime | None) -> datetime:
        return _require_aware(now if now is not None else self._clock(), "now")

    def _next_id(self, kind: str) -> str:
        self._counters[kind] = self._counters.get(kind, 0) + 1
        return f"{kind}-{self._counters[kind]}"

    # -- venues & events --------------------------------------------------
    def add_venue(
        self,
        name: str,
        *,
        address: str | None = None,
        city: str | None = None,
        country: str | None = None,
        capacity: int | None = None,
        timezone: str | None = None,
    ) -> Venue:
        venue = Venue(
            id=self._next_id("venue"),
            name=_clean_text(name, "venue name"),
            address=_optional_text(address),
            city=_optional_text(city),
            country=_optional_text(country),
            capacity=_positive_int(capacity, "venue capacity") if capacity is not None else None,
            timezone=validate_timezone_name(timezone) if timezone is not None else None,
        )
        self._venues[venue.id] = venue
        return venue

    def get_venue(self, venue_id: str) -> Venue:
        try:
            return self._venues[venue_id]
        except KeyError as exc:
            raise NotFoundError(f"venue not found: {venue_id!r}") from exc

    def list_venues(self) -> list[Venue]:
        return list(self._venues.values())

    def add_event(
        self,
        title: str,
        venue_id: str,
        start: datetime,
        end: datetime,
        timezone: str,
        *,
        description: str | None = None,
        status: EventStatus | str = EventStatus.DRAFT,
        now: datetime | None = None,
    ) -> Event:
        self.get_venue(venue_id)
        _require_aware(start, "start")
        _require_aware(end, "end")
        if end <= start:
            raise ValidationError("event end must be after start")
        try:
            event_status = EventStatus(status)
        except ValueError as exc:
            raise ValidationError(f"invalid event status: {status!r}") from exc
        if event_status in (EventStatus.CANCELLED, EventStatus.COMPLETED):
            raise ValidationError("a new event must start as draft or published")
        event = Event(
            id=self._next_id("event"),
            title=_clean_text(title, "event title"),
            venue_id=venue_id,
            start=start,
            end=end,
            timezone=validate_timezone_name(timezone),
            status=event_status,
            description=_optional_text(description),
            created_at=self._now(now),
        )
        self._events[event.id] = event
        return event

    def get_event(self, event_id: str) -> Event:
        try:
            return self._events[event_id]
        except KeyError as exc:
            raise NotFoundError(f"event not found: {event_id!r}") from exc

    def list_events(self, *, status: EventStatus | str | None = None) -> list[Event]:
        events = sorted(self._events.values(), key=lambda e: e.start)
        if status is not None:
            wanted = EventStatus(status)
            events = [e for e in events if e.status is wanted]
        return events

    def publish_event(self, event_id: str) -> Event:
        event = self.get_event(event_id)
        if event.status is not EventStatus.DRAFT:
            raise InvalidTransitionError(f"cannot publish a {event.status} event")
        event.status = EventStatus.PUBLISHED
        return event

    def cancel_event(self, event_id: str) -> Event:
        event = self.get_event(event_id)
        if event.status in (EventStatus.CANCELLED, EventStatus.COMPLETED):
            raise InvalidTransitionError(f"cannot cancel a {event.status} event")
        event.status = EventStatus.CANCELLED
        return event

    def complete_event(self, event_id: str, *, now: datetime | None = None) -> Event:
        event = self.get_event(event_id)
        if event.status is not EventStatus.PUBLISHED:
            raise InvalidTransitionError(f"cannot complete a {event.status} event")
        if self._now(now) < event.end:
            raise InvalidTransitionError("event has not ended yet")
        event.status = EventStatus.COMPLETED
        return event

    # -- ticket types -----------------------------------------------------
    def add_ticket_type(
        self,
        event_id: str,
        name: str,
        price: Decimal | int | str,
        currency: str,
        capacity: int,
        *,
        sales_start: datetime | None = None,
        sales_end: datetime | None = None,
    ) -> TicketType:
        event = self.get_event(event_id)
        if event.status in (EventStatus.CANCELLED, EventStatus.COMPLETED):
            raise InvalidTransitionError(f"cannot add tickets to a {event.status} event")
        amount, code = _money(price, currency)
        _positive_int(capacity, "ticket capacity")
        if sales_start is not None:
            _require_aware(sales_start, "sales_start")
        if sales_end is not None:
            _require_aware(sales_end, "sales_end")
        if sales_start is not None and sales_end is not None and sales_end <= sales_start:
            raise ValidationError("sales_end must be after sales_start")
        venue = self.get_venue(event.venue_id)
        if venue.capacity is not None:
            existing = sum(
                t.capacity for t in self._ticket_types.values() if t.event_id == event_id
            )
            if existing + capacity > venue.capacity:
                raise ValidationError(
                    f"ticket capacities ({existing + capacity}) exceed venue capacity "
                    f"({venue.capacity})"
                )
        ticket = TicketType(
            id=self._next_id("ticket-type"),
            event_id=event_id,
            name=_clean_text(name, "ticket type name"),
            price=amount,
            currency=code,
            capacity=capacity,
            sales_start=sales_start,
            sales_end=sales_end,
        )
        self._ticket_types[ticket.id] = ticket
        return ticket

    def get_ticket_type(self, ticket_type_id: str) -> TicketType:
        try:
            return self._ticket_types[ticket_type_id]
        except KeyError as exc:
            raise NotFoundError(f"ticket type not found: {ticket_type_id!r}") from exc

    def list_ticket_types(self, event_id: str) -> list[TicketType]:
        self.get_event(event_id)
        return [t for t in self._ticket_types.values() if t.event_id == event_id]

    # -- capacity ---------------------------------------------------------
    def _reserved(self, ticket_type_id: str) -> int:
        total = 0
        for order in self._orders.values():
            if order.status in (OrderStatus.HELD, OrderStatus.CONFIRMED):
                total += sum(i.quantity for i in order.items if i.ticket_type_id == ticket_type_id)
        return total

    def remaining_capacity(self, ticket_type_id: str, *, now: datetime | None = None) -> int:
        self.expire_holds(now=now)
        ticket = self.get_ticket_type(ticket_type_id)
        return ticket.capacity - self._reserved(ticket_type_id)

    def sold_count(self, ticket_type_id: str, *, now: datetime | None = None) -> int:
        """Tickets in confirmed orders (holds do not count as sold)."""
        self.expire_holds(now=now)
        self.get_ticket_type(ticket_type_id)
        return sum(
            item.quantity
            for order in self._orders.values()
            if order.status is OrderStatus.CONFIRMED
            for item in order.items
            if item.ticket_type_id == ticket_type_id
        )

    # -- orders / reservations ---------------------------------------------
    def reserve(
        self,
        event_id: str,
        buyer_name: str,
        items: Mapping[str, int] | Iterable[tuple[str, int]],
        *,
        buyer_email: str | None = None,
        hold: timedelta | None = None,
        now: datetime | None = None,
    ) -> Order:
        """Create a held order reserving capacity until confirmed/expired."""
        moment = self._now(now)
        self.expire_holds(now=moment)
        event = self.get_event(event_id)
        if event.status is not EventStatus.PUBLISHED:
            raise InvalidTransitionError(f"cannot reserve tickets for a {event.status} event")
        pairs = list(items.items()) if isinstance(items, Mapping) else list(items)
        if not pairs:
            raise ValidationError("an order needs at least one ticket type")
        merged: dict[str, int] = {}
        for ticket_type_id, quantity in pairs:
            _positive_int(quantity, "quantity")
            merged[ticket_type_id] = merged.get(ticket_type_id, 0) + quantity
        order_items: list[OrderItem] = []
        for ticket_type_id, quantity in merged.items():
            ticket = self.get_ticket_type(ticket_type_id)
            if ticket.event_id != event_id:
                raise ValidationError(f"ticket type {ticket_type_id!r} is for another event")
            if ticket.sales_start is not None and moment < ticket.sales_start:
                raise InvalidTransitionError(f"sales for {ticket.name!r} have not started")
            if ticket.sales_end is not None and moment > ticket.sales_end:
                raise InvalidTransitionError(f"sales for {ticket.name!r} have ended")
            remaining = ticket.capacity - self._reserved(ticket_type_id)
            if quantity > remaining:
                raise SoldOutError(
                    f"only {remaining} of {ticket.name!r} remain, requested {quantity}"
                )
            order_items.append(OrderItem(ticket_type_id, quantity, ticket.price, ticket.currency))
        hold_for = self._default_hold if hold is None else hold
        if hold_for <= timedelta(0):
            raise ValidationError("hold duration must be positive")
        order = Order(
            id=self._next_id("order"),
            event_id=event_id,
            buyer_name=_clean_text(buyer_name, "buyer name"),
            buyer_email=_email(buyer_email),
            items=order_items,
            status=OrderStatus.HELD,
            created_at=moment,
            hold_expires_at=moment + hold_for,
        )
        self._orders[order.id] = order
        return order

    def get_order(self, order_id: str) -> Order:
        try:
            return self._orders[order_id]
        except KeyError as exc:
            raise NotFoundError(f"order not found: {order_id!r}") from exc

    def list_orders(
        self, event_id: str | None = None, *, status: OrderStatus | str | None = None
    ) -> list[Order]:
        orders = list(self._orders.values())
        if event_id is not None:
            self.get_event(event_id)
            orders = [o for o in orders if o.event_id == event_id]
        if status is not None:
            wanted = OrderStatus(status)
            orders = [o for o in orders if o.status is wanted]
        return orders

    def confirm_order(
        self,
        order_id: str,
        *,
        attendee_names: Iterable[str] | None = None,
        now: datetime | None = None,
    ) -> Order:
        """Confirm a held order and issue one check-in code per ticket."""
        moment = self._now(now)
        self.expire_holds(now=moment)
        order = self.get_order(order_id)
        if order.status is not OrderStatus.HELD:
            raise InvalidTransitionError(f"cannot confirm a {order.status} order")
        names = [_clean_text(n, "attendee name") for n in attendee_names] if attendee_names else []
        if names and len(names) != order.ticket_count:
            raise ValidationError(
                f"attendee_names has {len(names)} names for {order.ticket_count} tickets"
            )
        order.status = OrderStatus.CONFIRMED
        order.confirmed_at = moment
        order.hold_expires_at = None
        index = 0
        for item in order.items:
            for _ in range(item.quantity):
                name = names[index] if names else order.buyer_name
                index += 1
                attendee = Attendee(
                    id=self._next_id("attendee"),
                    event_id=order.event_id,
                    order_id=order.id,
                    ticket_type_id=item.ticket_type_id,
                    name=name,
                    email=order.buyer_email,
                    check_in_code=self._new_code(),
                )
                self._attendees[attendee.id] = attendee
                self._codes[attendee.check_in_code] = attendee.id
        return order

    def cancel_order(self, order_id: str, *, now: datetime | None = None) -> Order:
        """Cancel a held/confirmed order, freeing capacity to the waitlist."""
        moment = self._now(now)
        self.expire_holds(now=moment)
        order = self.get_order(order_id)
        if order.status not in (OrderStatus.HELD, OrderStatus.CONFIRMED):
            raise InvalidTransitionError(f"cannot cancel a {order.status} order")
        order.status = OrderStatus.CANCELLED
        order.cancelled_at = moment
        order.hold_expires_at = None
        self._promote_waitlist(order.event_id, moment)
        return order

    def expire_holds(self, *, now: datetime | None = None) -> list[Order]:
        """Expire held orders past their deadline; promote the waitlist."""
        moment = self._now(now)
        expired = [
            order
            for order in self._orders.values()
            if order.status is OrderStatus.HELD
            and order.hold_expires_at is not None
            and moment >= order.hold_expires_at
        ]
        for order in expired:
            order.status = OrderStatus.EXPIRED
            order.hold_expires_at = None
        for event_id in {order.event_id for order in expired}:
            self._promote_waitlist(event_id, moment)
        return expired

    # -- waitlist ----------------------------------------------------------
    def join_waitlist(
        self,
        event_id: str,
        ticket_type_id: str,
        name: str,
        quantity: int = 1,
        *,
        email: str | None = None,
        now: datetime | None = None,
    ) -> WaitlistEntry:
        """Queue for a ticket type; promoted at once if capacity is free.

        Promotion creates a held order (default hold) the buyer must confirm
        before it expires, exactly like a normal reservation.
        """
        moment = self._now(now)
        self.expire_holds(now=moment)
        event = self.get_event(event_id)
        if event.status is not EventStatus.PUBLISHED:
            raise InvalidTransitionError(f"cannot join the waitlist of a {event.status} event")
        ticket = self.get_ticket_type(ticket_type_id)
        if ticket.event_id != event_id:
            raise ValidationError(f"ticket type {ticket_type_id!r} is for another event")
        _positive_int(quantity, "quantity")
        if quantity > ticket.capacity:
            raise ValidationError("waitlist quantity exceeds total ticket capacity")
        entry = WaitlistEntry(
            id=self._next_id("waitlist"),
            event_id=event_id,
            ticket_type_id=ticket_type_id,
            name=_clean_text(name, "name"),
            email=_email(email),
            quantity=quantity,
            created_at=moment,
        )
        self._waitlist[entry.id] = entry
        self._promote_waitlist(event_id, moment)
        return entry

    def cancel_waitlist(self, entry_id: str, *, now: datetime | None = None) -> WaitlistEntry:
        moment = self._now(now)
        entry = self._waitlist.get(entry_id)
        if entry is None:
            raise NotFoundError(f"waitlist entry not found: {entry_id!r}")
        if entry.status is not WaitlistStatus.WAITING:
            raise InvalidTransitionError(f"cannot cancel a {entry.status} waitlist entry")
        entry.status = WaitlistStatus.CANCELLED
        # A cancelled head entry may unblock later entries if capacity is free.
        self._promote_waitlist(entry.event_id, moment)
        return entry

    def list_waitlist(
        self, event_id: str, *, status: WaitlistStatus | str | None = None
    ) -> list[WaitlistEntry]:
        self.get_event(event_id)
        entries = [e for e in self._waitlist.values() if e.event_id == event_id]
        if status is not None:
            wanted = WaitlistStatus(status)
            entries = [e for e in entries if e.status is wanted]
        return entries

    def _promote_waitlist(self, event_id: str, moment: datetime) -> None:
        event = self._events.get(event_id)
        if event is None or event.status is not EventStatus.PUBLISHED:
            return
        waiting = [
            e
            for e in self._waitlist.values()
            if e.event_id == event_id and e.status is WaitlistStatus.WAITING
        ]
        blocked: set[str] = set()
        for entry in waiting:  # insertion order == FIFO
            if entry.ticket_type_id in blocked:
                continue
            ticket = self._ticket_types[entry.ticket_type_id]
            remaining = ticket.capacity - self._reserved(entry.ticket_type_id)
            if entry.quantity > remaining:
                blocked.add(entry.ticket_type_id)
                continue
            order = Order(
                id=self._next_id("order"),
                event_id=event_id,
                buyer_name=entry.name,
                buyer_email=entry.email,
                items=[
                    OrderItem(entry.ticket_type_id, entry.quantity, ticket.price, ticket.currency)
                ],
                status=OrderStatus.HELD,
                created_at=moment,
                hold_expires_at=moment + self._default_hold,
                waitlist_entry_id=entry.id,
            )
            self._orders[order.id] = order
            entry.status = WaitlistStatus.PROMOTED
            entry.promoted_order_id = order.id

    # -- attendees & check-in ----------------------------------------------
    def _new_code(self) -> str:
        while True:
            code = secrets.token_hex(5).upper()  # 10 hex chars, unique-checked
            if code not in self._codes:
                return code

    def attendees(self, event_id: str, *, checked_in: bool | None = None) -> list[Attendee]:
        """Attendees of confirmed orders (cancelled orders are excluded)."""
        self.get_event(event_id)
        result = [
            a
            for a in self._attendees.values()
            if a.event_id == event_id and self._orders[a.order_id].status is OrderStatus.CONFIRMED
        ]
        if checked_in is not None:
            result = [a for a in result if a.checked_in is checked_in]
        return result

    def _attendee_for_code(self, code: str) -> Attendee:
        attendee_id = self._codes.get(str(code or "").strip().upper())
        if attendee_id is None:
            raise NotFoundError(f"check-in code not found: {code!r}")
        return self._attendees[attendee_id]

    def verify_check_in_code(self, code: str) -> bool:
        """True if the code exists, its order is confirmed, and it is unused.

        Verification does not consume the code; :meth:`check_in` does.
        """
        try:
            attendee = self._attendee_for_code(code)
        except NotFoundError:
            return False
        return (
            not attendee.checked_in
            and self._orders[attendee.order_id].status is OrderStatus.CONFIRMED
        )

    def check_in(self, code: str, *, now: datetime | None = None) -> Attendee:
        """Check an attendee in exactly once; a repeat raises."""
        attendee = self._attendee_for_code(code)
        if self._orders[attendee.order_id].status is not OrderStatus.CONFIRMED:
            raise InvalidTransitionError("check-in code belongs to a non-confirmed order")
        if attendee.checked_in:
            raise DuplicateCheckInError(f"code {attendee.check_in_code} already checked in")
        attendee.checked_in_at = self._now(now)
        return attendee

    # -- revenue -----------------------------------------------------------
    def revenue_summary(self, event_id: str | None = None) -> dict[str, RevenueSummary]:
        """Confirmed-order revenue grouped per currency (holds excluded)."""
        if event_id is not None:
            self.get_event(event_id)
        result: dict[str, RevenueSummary] = {}
        for order in self._orders.values():
            if order.status is not OrderStatus.CONFIRMED:
                continue
            if event_id is not None and order.event_id != event_id:
                continue
            for currency, total in order.totals().items():
                summary = result.setdefault(currency, RevenueSummary(currency))
                summary.gross += total
                summary.orders += 1
            for item in order.items:
                result[item.currency].tickets += item.quantity
        return result


# Friendly alias matching the package name.
Events = EventManager

__all__ = [
    "DEFAULT_HOLD",
    "Attendee",
    "Event",
    "EventManager",
    "EventStatus",
    "Events",
    "Order",
    "OrderItem",
    "OrderStatus",
    "RevenueSummary",
    "TicketType",
    "Venue",
    "WaitlistEntry",
    "WaitlistStatus",
    "validate_timezone_name",
]
