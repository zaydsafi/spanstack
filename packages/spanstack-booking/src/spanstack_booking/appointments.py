"""Appointments and the cancellation policy.

All datetimes must be timezone-aware; naive datetimes raise
:class:`NaiveDatetimeError` everywhere in this package.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import Enum

from ._util import overlaps, require_aware
from .errors import InvalidAppointmentError


class AppointmentStatus(Enum):
    BOOKED = "booked"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    NO_SHOW = "no_show"


@dataclass
class Appointment:
    resource_id: str
    customer: str
    start: datetime
    end: datetime
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: AppointmentStatus = AppointmentStatus.BOOKED
    title: str = ""
    notes: str = ""
    price: Decimal | None = None
    currency: str = "USD"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    cancelled_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.customer, str) or not self.customer.strip():
            raise InvalidAppointmentError("customer must be a non-empty string")
        require_aware(self.start, "start")
        require_aware(self.end, "end")
        require_aware(self.created_at, "created_at")
        if self.end <= self.start:
            raise InvalidAppointmentError(f"end ({self.end}) must be after start ({self.start})")
        if isinstance(self.price, float):
            raise InvalidAppointmentError("price must be Decimal/int/str, not float")
        if self.price is not None:
            self.price = Decimal(self.price)
            if self.price < 0:
                raise InvalidAppointmentError("price must not be negative")
        self.currency = self.currency.upper()

    @property
    def duration(self) -> timedelta:
        return self.end - self.start

    @property
    def is_active(self) -> bool:
        """Booked appointments hold their slot; cancelled ones free it."""
        return self.status is AppointmentStatus.BOOKED

    def overlaps(self, start: datetime, end: datetime) -> bool:
        """Half-open overlap; touching endpoints do not overlap."""
        require_aware(start, "start")
        require_aware(end, "end")
        return overlaps(self.start, self.end, start, end)


@dataclass(frozen=True)
class CancellationPolicy:
    """Free cancellation until ``free_until`` before start, then a late fee.

    The fee is ``late_fee`` (flat, in ``currency``) or, when
    ``late_fee_percent`` is set and the appointment has a price, that
    percent of the price — whichever is configured; percent wins if both.
    Cancelling exactly at the boundary counts as free (``>=``).
    """

    free_until: timedelta = timedelta(hours=24)
    late_fee: Decimal = Decimal(0)
    late_fee_percent: Decimal | None = None
    currency: str = "USD"

    def __post_init__(self) -> None:
        if not isinstance(self.free_until, timedelta) or self.free_until < timedelta(0):
            raise InvalidAppointmentError("free_until must be a non-negative timedelta")
        if isinstance(self.late_fee, float) or isinstance(self.late_fee_percent, float):
            raise InvalidAppointmentError("fees must be Decimal/int/str, not float")
        object.__setattr__(self, "late_fee", Decimal(self.late_fee))
        if self.late_fee < 0:
            raise InvalidAppointmentError("late_fee must not be negative")
        if self.late_fee_percent is not None:
            percent = Decimal(self.late_fee_percent)
            if not (Decimal(0) <= percent <= Decimal(100)):
                raise InvalidAppointmentError("late_fee_percent must be in [0, 100]")
            object.__setattr__(self, "late_fee_percent", percent)
        object.__setattr__(self, "currency", self.currency.upper())

    @classmethod
    def free_until_hours(cls, hours: float, **kwargs: object) -> CancellationPolicy:
        return cls(free_until=timedelta(hours=hours), **kwargs)  # type: ignore[arg-type]

    def evaluate(self, appointment: Appointment, now: datetime) -> CancellationResult:
        require_aware(now, "now")
        time_before = appointment.start - now
        free = time_before >= self.free_until
        if free:
            fee = Decimal(0)
        elif self.late_fee_percent is not None and appointment.price is not None:
            fee = (appointment.price * self.late_fee_percent / Decimal(100)).quantize(
                Decimal("0.01")
            )
        else:
            fee = self.late_fee
        return CancellationResult(
            appointment_id=appointment.id,
            free=free,
            fee=fee,
            currency=appointment.currency if appointment.price is not None else self.currency,
            time_before_start=time_before,
            cancelled_at=now,
        )


@dataclass(frozen=True)
class CancellationResult:
    appointment_id: str
    free: bool
    fee: Decimal
    currency: str
    time_before_start: timedelta
    cancelled_at: datetime
