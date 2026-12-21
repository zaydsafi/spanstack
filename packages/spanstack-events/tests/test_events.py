"""Tests for spanstack-events."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_events import (
    DuplicateCheckInError,
    EventManager,
    EventStatus,
    InvalidTransitionError,
    NotFoundError,
    OrderStatus,
    SoldOutError,
    ValidationError,
    WaitlistStatus,
    validate_timezone_name,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
START = NOW + timedelta(days=30)


@pytest.fixture
def manager():
    return EventManager(clock=lambda: NOW)


@pytest.fixture
def event(manager):
    venue = manager.add_venue("Hall", city="Kabul", country="AF", capacity=100)
    ev = manager.add_event("Conf", venue.id, START, START + timedelta(hours=4), "Asia/Kabul")
    return ev


@pytest.fixture
def published(manager, event):
    manager.publish_event(event.id)
    ticket = manager.add_ticket_type(event.id, "General", "25.00", "USD", 3)
    return event, ticket


def test_venue_and_event_creation(manager, event):
    assert event.status is EventStatus.DRAFT
    assert event.timezone == "Asia/Kabul"
    assert manager.get_event(event.id) is event
    assert [e.id for e in manager.list_events()] == [event.id]


def test_timezone_name_validation():
    assert validate_timezone_name("Europe/Berlin") == "Europe/Berlin"
    assert validate_timezone_name("UTC") == "UTC"
    with pytest.raises(ValidationError):
        validate_timezone_name("Mars/Olympus")
    with pytest.raises(ValidationError):
        validate_timezone_name("")


def test_event_validation(manager):
    venue = manager.add_venue("Hall")
    with pytest.raises(ValidationError):  # end before start
        manager.add_event("X", venue.id, START, START, "UTC")
    with pytest.raises(ValidationError):  # naive datetime
        manager.add_event("X", venue.id, START.replace(tzinfo=None), START, "UTC")
    with pytest.raises(NotFoundError):
        manager.add_event("X", "venue-999", START, START + timedelta(hours=1), "UTC")
    with pytest.raises(ValidationError):  # cannot be born cancelled
        manager.add_event(
            "X", venue.id, START, START + timedelta(hours=1), "UTC", status="cancelled"
        )


def test_event_status_transitions(manager, event):
    with pytest.raises(InvalidTransitionError):
        manager.complete_event(event.id)  # draft
    manager.publish_event(event.id)
    with pytest.raises(InvalidTransitionError):
        manager.publish_event(event.id)  # already published
    with pytest.raises(InvalidTransitionError):
        manager.complete_event(event.id, now=NOW)  # not ended
    done = manager.complete_event(event.id, now=event.end + timedelta(minutes=1))
    assert done.status is EventStatus.COMPLETED
    with pytest.raises(InvalidTransitionError):
        manager.cancel_event(event.id)


def test_cancel_event(manager, event):
    manager.cancel_event(event.id)
    assert event.status is EventStatus.CANCELLED
    with pytest.raises(InvalidTransitionError):
        manager.cancel_event(event.id)
    with pytest.raises(InvalidTransitionError):
        manager.add_ticket_type(event.id, "GA", "10", "USD", 5)


def test_ticket_type_validation(manager, event):
    with pytest.raises(ValidationError):  # float price rejected
        manager.add_ticket_type(event.id, "GA", 9.99, "USD", 5)
    with pytest.raises(ValidationError):  # negative price
        manager.add_ticket_type(event.id, "GA", "-1", "USD", 5)
    with pytest.raises(ValidationError):  # bad currency
        manager.add_ticket_type(event.id, "GA", "10", "US", 5)
    with pytest.raises(ValidationError):  # zero capacity
        manager.add_ticket_type(event.id, "GA", "10", "USD", 0)
    with pytest.raises(ValidationError):  # inverted sales window
        manager.add_ticket_type(event.id, "GA", "10", "USD", 5, sales_start=NOW, sales_end=NOW)
    ticket = manager.add_ticket_type(event.id, "Free", "0", "eur", 5)
    assert ticket.price == Decimal(0) and ticket.currency == "EUR"


def test_ticket_capacity_capped_by_venue(manager, event):
    manager.add_ticket_type(event.id, "GA", "10", "USD", 60)
    with pytest.raises(ValidationError):  # 60 + 41 > venue capacity 100
        manager.add_ticket_type(event.id, "VIP", "50", "USD", 41)
    manager.add_ticket_type(event.id, "VIP", "50", "USD", 40)
    assert len(manager.list_ticket_types(event.id)) == 2


def test_reserve_requires_published(manager, event):
    ticket = manager.add_ticket_type(event.id, "GA", "10", "USD", 5)
    with pytest.raises(InvalidTransitionError):
        manager.reserve(event.id, "Ada", {ticket.id: 1})


def test_reserve_and_confirm(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 2}, buyer_email="ADA@x.example")
    assert order.status is OrderStatus.HELD
    assert order.hold_expires_at == NOW + timedelta(minutes=15)
    assert order.totals() == {"USD": Decimal("50.00")}
    assert manager.remaining_capacity(ticket.id) == 1
    assert manager.sold_count(ticket.id) == 0  # hold is not a sale
    manager.confirm_order(order.id, attendee_names=["Ada", "Ben"])
    assert order.status is OrderStatus.CONFIRMED
    assert manager.sold_count(ticket.id) == 2
    attendees = manager.attendees(event.id)
    assert [a.name for a in attendees] == ["Ada", "Ben"]
    assert len({a.check_in_code for a in attendees}) == 2  # unique codes
    with pytest.raises(InvalidTransitionError):
        manager.confirm_order(order.id)  # already confirmed


def test_reserve_capacity_enforced(manager, published):
    event, ticket = published
    manager.reserve(event.id, "Ada", {ticket.id: 3})
    with pytest.raises(SoldOutError):
        manager.reserve(event.id, "Ben", {ticket.id: 1})
    assert manager.remaining_capacity(ticket.id) == 0


def test_reserve_merges_duplicate_items_and_validates(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", [(ticket.id, 1), (ticket.id, 1)])
    assert order.ticket_count == 2 and len(order.items) == 1
    with pytest.raises(ValidationError):
        manager.reserve(event.id, "Ada", {})
    with pytest.raises(ValidationError):
        manager.reserve(event.id, "Ada", {ticket.id: 0})
    with pytest.raises(ValidationError):
        manager.reserve(event.id, "Ada", {ticket.id: 1}, buyer_email="nope")
    with pytest.raises(NotFoundError):
        manager.reserve(event.id, "Ada", {"ticket-type-999": 1})


def test_reserve_ticket_from_other_event(manager, published):
    _event, ticket = published
    venue = manager.add_venue("Other")
    other = manager.add_event("Other", venue.id, START, START + timedelta(hours=1), "UTC")
    manager.publish_event(other.id)
    with pytest.raises(ValidationError):
        manager.reserve(other.id, "Ada", {ticket.id: 1})


def test_sales_window_enforced(manager, event):
    manager.publish_event(event.id)
    early = manager.add_ticket_type(
        event.id, "Early", "10", "USD", 5, sales_start=NOW + timedelta(days=1)
    )
    late = manager.add_ticket_type(
        event.id, "Late", "10", "USD", 5, sales_end=NOW - timedelta(days=1)
    )
    with pytest.raises(InvalidTransitionError):
        manager.reserve(event.id, "Ada", {early.id: 1})
    with pytest.raises(InvalidTransitionError):
        manager.reserve(event.id, "Ada", {late.id: 1})
    ok = manager.reserve(event.id, "Ada", {early.id: 1}, now=NOW + timedelta(days=2))
    assert ok.status is OrderStatus.HELD


def test_hold_expiry_frees_capacity(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 3}, hold=timedelta(minutes=5))
    later = NOW + timedelta(minutes=6)
    expired = manager.expire_holds(now=later)
    assert [o.id for o in expired] == [order.id]
    assert order.status is OrderStatus.EXPIRED
    assert manager.remaining_capacity(ticket.id, now=later) == 3
    with pytest.raises(InvalidTransitionError):
        manager.confirm_order(order.id, now=later)


def test_hold_expiry_is_lazy(manager, published):
    event, ticket = published
    manager.reserve(event.id, "Ada", {ticket.id: 3}, hold=timedelta(minutes=5))
    # No explicit expire call: reserving later sees the freed capacity.
    order = manager.reserve(event.id, "Ben", {ticket.id: 3}, now=NOW + timedelta(minutes=10))
    assert order.status is OrderStatus.HELD


def test_cancel_order_frees_capacity(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 3})
    manager.confirm_order(order.id)
    manager.cancel_order(order.id)
    assert order.status is OrderStatus.CANCELLED
    assert manager.remaining_capacity(ticket.id) == 3
    assert manager.attendees(event.id) == []  # cancelled order excluded
    with pytest.raises(InvalidTransitionError):
        manager.cancel_order(order.id)


def test_waitlist_promotion_on_cancellation(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 3})
    manager.confirm_order(order.id)
    entry = manager.join_waitlist(event.id, ticket.id, "Ben", 2, email="ben@x.example")
    assert entry.status is WaitlistStatus.WAITING
    manager.cancel_order(order.id)
    assert entry.status is WaitlistStatus.PROMOTED
    promoted = manager.get_order(entry.promoted_order_id)
    assert promoted.status is OrderStatus.HELD
    assert promoted.buyer_name == "Ben" and promoted.ticket_count == 2
    assert promoted.hold_expires_at == NOW + timedelta(minutes=15)
    manager.confirm_order(promoted.id)
    assert [a.name for a in manager.attendees(event.id)] == ["Ben", "Ben"]


def test_waitlist_promotion_on_hold_expiry(manager, published):
    event, ticket = published
    manager.reserve(event.id, "Ada", {ticket.id: 3}, hold=timedelta(minutes=5))
    entry = manager.join_waitlist(event.id, ticket.id, "Ben", 1)
    manager.expire_holds(now=NOW + timedelta(minutes=6))
    assert entry.status is WaitlistStatus.PROMOTED


def test_waitlist_fifo_head_blocks(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 3})
    manager.confirm_order(order.id)
    big = manager.join_waitlist(event.id, ticket.id, "Big", 3)
    small = manager.join_waitlist(event.id, ticket.id, "Small", 1)
    manager.cancel_order(order.id)
    # 3 freed: head (3) promotes, small (1) no longer fits and stays waiting.
    assert big.status is WaitlistStatus.PROMOTED
    assert small.status is WaitlistStatus.WAITING
    assert manager.remaining_capacity(ticket.id) == 0


def test_waitlist_immediate_promotion_when_capacity_free(manager, published):
    event, ticket = published
    entry = manager.join_waitlist(event.id, ticket.id, "Ben", 1)
    assert entry.status is WaitlistStatus.PROMOTED
    assert entry.promoted_order_id is not None


def test_waitlist_cancel_and_validation(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 3})
    manager.confirm_order(order.id)
    entry = manager.join_waitlist(event.id, ticket.id, "Ben", 1)
    manager.cancel_waitlist(entry.id)
    assert entry.status is WaitlistStatus.CANCELLED
    manager.cancel_order(order.id)  # must not promote the cancelled entry
    assert entry.promoted_order_id is None
    with pytest.raises(ValidationError):  # more than total capacity
        manager.join_waitlist(event.id, ticket.id, "Ben", 99)
    with pytest.raises(NotFoundError):
        manager.cancel_waitlist("waitlist-999")


def test_check_in_once_only(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 1})
    manager.confirm_order(order.id)
    code = manager.attendees(event.id)[0].check_in_code
    assert manager.verify_check_in_code(code) is True
    assert manager.verify_check_in_code(code) is True  # verify does not consume
    attendee = manager.check_in(code.lower())  # case-insensitive
    assert attendee.checked_in and attendee.checked_in_at == NOW
    assert manager.verify_check_in_code(code) is False
    with pytest.raises(DuplicateCheckInError):
        manager.check_in(code)
    assert len(manager.attendees(event.id, checked_in=True)) == 1
    assert manager.attendees(event.id, checked_in=False) == []


def test_check_in_unknown_and_cancelled_codes(manager, published):
    event, ticket = published
    assert manager.verify_check_in_code("DEADBEEF00") is False
    with pytest.raises(NotFoundError):
        manager.check_in("DEADBEEF00")
    order = manager.reserve(event.id, "Ada", {ticket.id: 1})
    manager.confirm_order(order.id)
    code = manager.attendees(event.id)[0].check_in_code
    manager.cancel_order(order.id)
    assert manager.verify_check_in_code(code) is False
    with pytest.raises(InvalidTransitionError):
        manager.check_in(code)


def test_attendee_names_must_match_ticket_count(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 2})
    with pytest.raises(ValidationError):
        manager.confirm_order(order.id, attendee_names=["Only One"])
    assert order.status is OrderStatus.HELD  # unchanged after failure


def test_revenue_summary_per_currency(manager, event):
    manager.publish_event(event.id)
    usd = manager.add_ticket_type(event.id, "GA", "25.00", "USD", 10)
    eur = manager.add_ticket_type(event.id, "GA EU", "20.00", "EUR", 10)
    held = manager.reserve(event.id, "Held", {usd.id: 5})  # not revenue yet
    order = manager.reserve(event.id, "Ada", {usd.id: 2, eur.id: 1})
    manager.confirm_order(order.id)
    cancelled = manager.reserve(event.id, "Ben", {usd.id: 1})
    manager.confirm_order(cancelled.id)
    manager.cancel_order(cancelled.id)
    summary = manager.revenue_summary(event.id)
    assert summary["USD"].gross == Decimal("50.00")
    assert summary["USD"].tickets == 2 and summary["USD"].orders == 1
    assert summary["EUR"].gross == Decimal("20.00")
    assert manager.revenue_summary() == summary  # only one event exists
    assert held.status is OrderStatus.HELD


def test_multi_currency_order_totals(manager, event):
    manager.publish_event(event.id)
    usd = manager.add_ticket_type(event.id, "A", "10", "USD", 5)
    gbp = manager.add_ticket_type(event.id, "B", "7", "GBP", 5)
    order = manager.reserve(event.id, "Ada", {usd.id: 2, gbp.id: 3})
    assert order.totals() == {"USD": Decimal(20), "GBP": Decimal(21)}


def test_list_orders_filter(manager, published):
    event, ticket = published
    held = manager.reserve(event.id, "Ada", {ticket.id: 1})
    confirmed = manager.reserve(event.id, "Ben", {ticket.id: 1})
    manager.confirm_order(confirmed.id)
    assert [o.id for o in manager.list_orders(event.id, status="held")] == [held.id]
    assert len(manager.list_orders(event.id)) == 2
    with pytest.raises(NotFoundError):
        manager.list_orders("event-999")


def test_injected_clock_and_now_override(manager, published):
    event, ticket = published
    order = manager.reserve(event.id, "Ada", {ticket.id: 1})
    assert order.created_at == NOW
    with pytest.raises(ValidationError):  # naive now rejected
        manager.reserve(event.id, "Ben", {ticket.id: 1}, now=NOW.replace(tzinfo=None))


def test_not_found_errors(manager):
    with pytest.raises(NotFoundError):
        manager.get_venue("venue-999")
    with pytest.raises(NotFoundError):
        manager.get_ticket_type("ticket-type-999")
    with pytest.raises(NotFoundError):
        manager.get_order("order-999")
    with pytest.raises(NotFoundError):
        manager.attendees("event-999")
