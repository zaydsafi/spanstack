"""Inventory with reservations: reserve / release / commit, no oversell.

Stock model per SKU::

    available = on_hand - reserved

``reserve`` moves units from available to reserved (fails with
:class:`InsufficientStockError` instead of overselling), ``release`` gives
them back, and ``commit`` removes them from ``on_hand`` for good (the sale
happened). A reservation can be released or committed exactly once.

All mutations run under a lock, so concurrent reservers in one process
cannot oversell. This is in-memory only: persistence and multi-process
coordination are the caller's job.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from enum import Enum

from ._util import require_quantity
from .errors import InsufficientStockError, InvalidReservationError, UnknownSKUError


class ReservationStatus(Enum):
    ACTIVE = "active"
    RELEASED = "released"
    COMMITTED = "committed"


@dataclass(frozen=True)
class Reservation:
    id: str
    sku: str
    quantity: int
    status: ReservationStatus = ReservationStatus.ACTIVE


class Inventory:
    """On-hand stock plus outstanding reservations, keyed by SKU."""

    def __init__(self, stock: dict[str, int] | None = None) -> None:
        self._lock = threading.Lock()
        self._on_hand: dict[str, int] = {}
        self._reservations: dict[str, Reservation] = {}
        for sku, quantity in (stock or {}).items():
            self.set_stock(sku, quantity)

    # -- stock levels ------------------------------------------------------
    def set_stock(self, sku: str, quantity: int) -> None:
        """Set absolute on-hand; may not drop below the reserved amount."""
        require_quantity(
            quantity, allow_zero=True, what="stock quantity", error=InvalidReservationError
        )
        with self._lock:
            reserved = self._reserved_locked(sku)
            if quantity < reserved:
                raise InvalidReservationError(
                    f"cannot set stock of {sku!r} to {quantity}: {reserved} reserved"
                )
            self._on_hand[sku] = quantity

    def add_stock(self, sku: str, quantity: int) -> int:
        require_quantity(quantity, what="stock quantity", error=InvalidReservationError)
        with self._lock:
            self._on_hand[sku] = self._on_hand.get(sku, 0) + quantity
            return self._on_hand[sku]

    def on_hand(self, sku: str) -> int:
        with self._lock:
            return self._on_hand.get(sku, 0)

    def reserved(self, sku: str) -> int:
        with self._lock:
            return self._reserved_locked(sku)

    def available(self, sku: str) -> int:
        with self._lock:
            return self._on_hand.get(sku, 0) - self._reserved_locked(sku)

    def known_skus(self) -> list[str]:
        with self._lock:
            return sorted(self._on_hand)

    def _reserved_locked(self, sku: str) -> int:
        return sum(
            r.quantity
            for r in self._reservations.values()
            if r.sku == sku and r.status is ReservationStatus.ACTIVE
        )

    # -- reservations --------------------------------------------------------
    def reserve(self, sku: str, quantity: int) -> Reservation:
        """Reserve ``quantity`` of ``sku``; raises instead of overselling."""
        require_quantity(quantity, what="reservation quantity", error=InvalidReservationError)
        with self._lock:
            if sku not in self._on_hand:
                raise UnknownSKUError(sku)
            available = self._on_hand[sku] - self._reserved_locked(sku)
            if quantity > available:
                raise InsufficientStockError(
                    f"cannot reserve {quantity} of {sku!r}: only {available} available"
                )
            reservation = Reservation(id=uuid.uuid4().hex, sku=sku, quantity=quantity)
            self._reservations[reservation.id] = reservation
            return reservation

    def get_reservation(self, reservation_id: str) -> Reservation:
        with self._lock:
            try:
                return self._reservations[reservation_id]
            except KeyError:
                raise InvalidReservationError(f"unknown reservation: {reservation_id!r}") from None

    def _finish(self, reservation_id: str, status: ReservationStatus) -> Reservation:
        with self._lock:
            current = self._reservations.get(reservation_id)
            if current is None:
                raise InvalidReservationError(f"unknown reservation: {reservation_id!r}")
            if current.status is not ReservationStatus.ACTIVE:
                raise InvalidReservationError(
                    f"reservation {reservation_id!r} already {current.status.value}"
                )
            finished = Reservation(
                id=current.id, sku=current.sku, quantity=current.quantity, status=status
            )
            self._reservations[reservation_id] = finished
            if status is ReservationStatus.COMMITTED:
                self._on_hand[current.sku] -= current.quantity
            return finished

    def release(self, reservation_id: str) -> Reservation:
        """Give reserved units back to the available pool."""
        return self._finish(reservation_id, ReservationStatus.RELEASED)

    def commit(self, reservation_id: str) -> Reservation:
        """Finalize a reservation: units leave on-hand stock permanently."""
        return self._finish(reservation_id, ReservationStatus.COMMITTED)
