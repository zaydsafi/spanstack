"""In-memory listings domain core: marketplace / real-estate listings.

Global-first: no locale, timezone or currency defaults. Every datetime must
be timezone-aware, every price names its currency explicitly (3-letter code),
and coordinates are plain WGS84 latitude/longitude. Prices in different
currencies are never converted or summed; a price-range filter therefore
requires an explicit currency.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from .errors import InvalidTransitionError, NotFoundError, ValidationError

_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
_EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometres between two WGS84 points."""
    _check_coords(lat1, lng1)
    _check_coords(lat2, lng2)
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def _check_coords(latitude: Any, longitude: Any) -> tuple[float, float]:
    for name, value, bound in (("latitude", latitude, 90.0), ("longitude", longitude, 180.0)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValidationError(f"{name} must be a number")
        if not math.isfinite(value) or not -bound <= value <= bound:
            raise ValidationError(f"{name} must be within [-{bound:g}, {bound:g}]")
    return float(latitude), float(longitude)


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{name} must be a non-empty string")
    return value.strip()


def _money(value: Decimal | int | str, currency: str) -> tuple[Decimal, str]:
    if isinstance(value, (float, bool)):
        raise ValidationError("price must be Decimal/int/str, not float")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid price: {value!r}") from exc
    if not amount.is_finite() or amount < 0:
        raise ValidationError("price must be finite and not negative")
    if not currency or not _CURRENCY_RE.match(str(currency).strip()):
        raise ValidationError("currency must be an explicit 3-letter code")
    return amount, str(currency).strip().upper()


def _clean_attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in (attributes or {}).items():
        name = _text(str(key), "attribute name").lower()
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValidationError(f"attribute {name!r} must not be blank")
        elif isinstance(value, bool) or value is None:
            pass
        elif isinstance(value, (int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                raise ValidationError(f"attribute {name!r} must be finite")
        else:
            raise ValidationError(f"attribute {name!r} must be a scalar (str/number/bool/None)")
        cleaned[name] = value
    return cleaned


def _attr_match(actual: Any, expected: Any) -> bool:
    if isinstance(actual, str) and isinstance(expected, str):
        return actual.casefold() == expected.strip().casefold()
    if isinstance(actual, bool) or isinstance(expected, bool):
        return actual is expected
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float, str)):
        try:
            return Decimal(str(actual)) == Decimal(str(expected))
        except InvalidOperation:
            return False
    return actual == expected


class ListingStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    SOLD = "sold"
    EXPIRED = "expired"


class SortOrder(StrEnum):
    FEATURED = "featured"  # live-featured first, then newest
    NEWEST = "newest"
    OLDEST = "oldest"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
    DISTANCE = "distance"  # requires near=
    VIEWS = "views"


@dataclass
class Listing:
    id: str
    seller_id: str
    title: str
    price: Decimal
    currency: str
    category: str
    description: str = ""
    attributes: dict[str, Any] = field(default_factory=dict)
    latitude: float | None = None
    longitude: float | None = None
    status: ListingStatus = ListingStatus.DRAFT
    featured: bool = False
    featured_until: datetime | None = None
    expires_at: datetime | None = None
    view_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    published_at: datetime | None = None
    sold_at: datetime | None = None

    @property
    def has_location(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    def is_featured(self, now: datetime) -> bool:
        """Featured flag still live at ``now`` (expiry honoured)."""
        _require_aware(now, "now")
        return self.featured and (self.featured_until is None or self.featured_until > now)


@dataclass
class InquiryMessage:
    author_id: str
    body: str
    at: datetime


@dataclass
class Inquiry:
    id: str
    listing_id: str
    sender_id: str
    seller_id: str
    messages: list[InquiryMessage] = field(default_factory=list)
    created_at: datetime | None = None
    read_by_seller: bool = False


@dataclass(frozen=True)
class SweepResult:
    expired_ids: tuple[str, ...] = ()
    featured_cleared_ids: tuple[str, ...] = ()


class Listings:
    """Listings board: create/publish/sell, search, favorites, inquiries."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._listings: dict[str, Listing] = {}
        self._inquiries: dict[str, Inquiry] = {}
        self._favorites: dict[str, set[str]] = {}  # user_id -> listing ids
        self._seq = 0

    def _now(self, now: datetime | None = None) -> datetime:
        return _require_aware(now if now is not None else self._clock(), "now")

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    # ------------------------------------------------------------- listings
    def create_listing(
        self,
        seller_id: str,
        title: str,
        price: Decimal | int | str,
        currency: str,
        category: str,
        *,
        description: str = "",
        attributes: Mapping[str, Any] | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        expires_at: datetime | None = None,
        featured: bool = False,
        featured_until: datetime | None = None,
        publish: bool = False,
    ) -> Listing:
        amount, code = _money(price, currency)
        if (latitude is None) != (longitude is None):
            raise ValidationError("latitude and longitude must be given together")
        lat = lng = None
        if latitude is not None:
            lat, lng = _check_coords(latitude, longitude)
        if expires_at is not None:
            _require_aware(expires_at, "expires_at")
        if featured_until is not None:
            _require_aware(featured_until, "featured_until")
            if not featured:
                raise ValidationError("featured_until requires featured=True")
        now = self._now()
        listing = Listing(
            id=self._next_id("listing"),
            seller_id=_text(seller_id, "seller_id"),
            title=_text(title, "title"),
            price=amount,
            currency=code,
            category=_text(category, "category").lower(),
            description=str(description or "").strip(),
            attributes=_clean_attributes(attributes),
            latitude=lat,
            longitude=lng,
            featured=bool(featured),
            featured_until=featured_until,
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        self._listings[listing.id] = listing
        if publish:
            self.publish(listing.id)
        return listing

    def get_listing(self, listing_id: str) -> Listing:
        try:
            return self._listings[listing_id]
        except KeyError:
            raise NotFoundError(f"unknown listing: {listing_id!r}") from None

    def publish(self, listing_id: str, *, expires_at: datetime | None = None) -> Listing:
        listing = self.get_listing(listing_id)
        if listing.status not in (ListingStatus.DRAFT, ListingStatus.EXPIRED):
            raise InvalidTransitionError(f"cannot publish a {listing.status} listing")
        if expires_at is not None:
            listing.expires_at = _require_aware(expires_at, "expires_at")
        now = self._now()
        if listing.expires_at is not None and listing.expires_at <= now:
            raise ValidationError("expires_at must be in the future to publish")
        listing.status = ListingStatus.ACTIVE
        listing.published_at = now
        listing.updated_at = now
        return listing

    def renew(self, listing_id: str, expires_at: datetime) -> Listing:
        """Re-activate an expired listing (or extend an active one's expiry)."""
        listing = self.get_listing(listing_id)
        if listing.status not in (ListingStatus.ACTIVE, ListingStatus.EXPIRED):
            raise InvalidTransitionError(f"cannot renew a {listing.status} listing")
        _require_aware(expires_at, "expires_at")
        if expires_at <= self._now():
            raise ValidationError("expires_at must be in the future to renew")
        listing.expires_at = expires_at
        listing.status = ListingStatus.ACTIVE
        listing.updated_at = self._now()
        return listing

    def mark_sold(self, listing_id: str) -> Listing:
        listing = self.get_listing(listing_id)
        if listing.status is not ListingStatus.ACTIVE:
            raise InvalidTransitionError(f"cannot mark a {listing.status} listing sold")
        listing.status = ListingStatus.SOLD
        listing.sold_at = listing.updated_at = self._now()
        return listing

    def expire(self, listing_id: str) -> Listing:
        listing = self.get_listing(listing_id)
        if listing.status is not ListingStatus.ACTIVE:
            raise InvalidTransitionError(f"cannot expire a {listing.status} listing")
        listing.status = ListingStatus.EXPIRED
        listing.updated_at = self._now()
        return listing

    def update_price(
        self, listing_id: str, price: Decimal | int | str, currency: str | None = None
    ) -> Listing:
        listing = self.get_listing(listing_id)
        if listing.status in (ListingStatus.SOLD, ListingStatus.EXPIRED):
            raise InvalidTransitionError(f"cannot reprice a {listing.status} listing")
        listing.price, listing.currency = _money(price, currency or listing.currency)
        listing.updated_at = self._now()
        return listing

    def set_featured(
        self, listing_id: str, *, until: datetime | None = None, featured: bool = True
    ) -> Listing:
        listing = self.get_listing(listing_id)
        if until is not None:
            _require_aware(until, "until")
            if not featured:
                raise ValidationError("until requires featured=True")
            if until <= self._now():
                raise ValidationError("featured until must be in the future")
        listing.featured = bool(featured)
        listing.featured_until = until if featured else None
        listing.updated_at = self._now()
        return listing

    def record_view(self, listing_id: str, *, viewer_id: str | None = None) -> int:
        """Count a view (the seller's own views are not counted)."""
        listing = self.get_listing(listing_id)
        if viewer_id is None or str(viewer_id).strip() != listing.seller_id:
            listing.view_count += 1
        return listing.view_count

    def sweep_expired(self, *, now: datetime | None = None) -> SweepResult:
        """Expire active listings past ``expires_at``; clear lapsed featured."""
        moment = self._now(now)
        expired: list[str] = []
        cleared: list[str] = []
        for listing in self._listings.values():
            if (
                listing.status is ListingStatus.ACTIVE
                and listing.expires_at is not None
                and listing.expires_at <= moment
            ):
                listing.status = ListingStatus.EXPIRED
                listing.updated_at = moment
                expired.append(listing.id)
            if (
                listing.featured
                and listing.featured_until is not None
                and listing.featured_until <= moment
            ):
                listing.featured = False
                listing.featured_until = None
                cleared.append(listing.id)
        return SweepResult(tuple(expired), tuple(cleared))

    # --------------------------------------------------------------- search
    def search(
        self,
        query: str | None = None,
        *,
        category: str | None = None,
        currency: str | None = None,
        min_price: Decimal | int | str | None = None,
        max_price: Decimal | int | str | None = None,
        attributes: Mapping[str, Any] | None = None,
        near: tuple[float, float] | None = None,
        radius_km: float | None = None,
        seller_id: str | None = None,
        status: ListingStatus | str | None = ListingStatus.ACTIVE,
        featured_only: bool = False,
        sort: SortOrder | str = SortOrder.FEATURED,
        limit: int | None = None,
        offset: int = 0,
        now: datetime | None = None,
    ) -> list[Listing]:
        """Filter + sort listings. Default: active only, featured first.

        ``status=None`` searches every status. A price range requires an
        explicit ``currency`` (no cross-currency comparison, no conversion).
        ``radius_km`` requires ``near=(lat, lng)`` and excludes listings
        without coordinates.
        """
        moment = self._now(now)
        try:
            order = SortOrder(sort)
        except ValueError:
            raise ValidationError(f"unknown sort order: {sort!r}") from None
        wanted_status: ListingStatus | None = None
        if status is not None:
            try:
                wanted_status = ListingStatus(status)
            except ValueError:
                raise ValidationError(f"unknown status: {status!r}") from None
        if (min_price is not None or max_price is not None) and not currency:
            raise ValidationError("price range requires an explicit currency")
        low = _money(min_price, currency or "")[0] if min_price is not None else None
        high = _money(max_price, currency or "")[0] if max_price is not None else None
        if low is not None and high is not None and low > high:
            raise ValidationError("min_price must not exceed max_price")
        code = _money(0, currency)[1] if currency else None
        if radius_km is not None:
            if near is None:
                raise ValidationError("radius_km requires near=(latitude, longitude)")
            if isinstance(radius_km, bool) or not isinstance(radius_km, (int, float)):
                raise ValidationError("radius_km must be a number")
            if not math.isfinite(radius_km) or radius_km < 0:
                raise ValidationError("radius_km must be finite and not negative")
        if order is SortOrder.DISTANCE and near is None:
            raise ValidationError("distance sort requires near=(latitude, longitude)")
        origin = _check_coords(*near) if near is not None else None
        if limit is not None and (not isinstance(limit, int) or limit < 0):
            raise ValidationError("limit must be a non-negative integer")
        if not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")
        needle = str(query).strip().casefold() if query else None
        wanted_attrs = _clean_attributes(attributes)

        def distance(listing: Listing) -> float | None:
            if origin is None or listing.latitude is None or listing.longitude is None:
                return None
            return haversine_km(origin[0], origin[1], listing.latitude, listing.longitude)

        results: list[Listing] = []
        for listing in self._listings.values():
            if wanted_status is not None and listing.status is not wanted_status:
                continue
            if category and listing.category != str(category).strip().lower():
                continue
            if seller_id and listing.seller_id != str(seller_id).strip():
                continue
            if code and listing.currency != code:
                continue
            if low is not None and listing.price < low:
                continue
            if high is not None and listing.price > high:
                continue
            if featured_only and not listing.is_featured(moment):
                continue
            if any(
                key not in listing.attributes or not _attr_match(listing.attributes[key], value)
                for key, value in wanted_attrs.items()
            ):
                continue
            if needle:
                haystack = " ".join(
                    [listing.title, listing.description, listing.category]
                    + [str(v) for v in listing.attributes.values()]
                ).casefold()
                if needle not in haystack:
                    continue
            if radius_km is not None:
                dist = distance(listing)
                if dist is None or dist > radius_km:
                    continue
            results.append(listing)

        epoch = datetime.min.replace(tzinfo=UTC)
        created = lambda item: item.created_at or epoch
        if order is SortOrder.FEATURED:
            results.sort(key=lambda i: (i.is_featured(moment), created(i)), reverse=True)
        elif order is SortOrder.NEWEST:
            results.sort(key=created, reverse=True)
        elif order is SortOrder.OLDEST:
            results.sort(key=created)
        elif order is SortOrder.PRICE_ASC:
            results.sort(key=lambda i: (i.price, created(i)))
        elif order is SortOrder.PRICE_DESC:
            results.sort(key=lambda i: (i.price, created(i)), reverse=True)
        elif order is SortOrder.VIEWS:
            results.sort(key=lambda i: (i.view_count, created(i)), reverse=True)
        elif order is SortOrder.DISTANCE:
            results.sort(key=lambda i: (distance(i) is None, distance(i) or 0.0))
        return results[offset : offset + limit if limit is not None else None]

    def distance_km(self, listing_id: str, latitude: float, longitude: float) -> float | None:
        """Distance from a point, or ``None`` if the listing has no location."""
        listing = self.get_listing(listing_id)
        lat, lng = _check_coords(latitude, longitude)
        if listing.latitude is None or listing.longitude is None:
            return None
        return haversine_km(lat, lng, listing.latitude, listing.longitude)

    # ------------------------------------------------------------ favorites
    def add_favorite(self, user_id: str, listing_id: str) -> bool:
        """Favorite a listing; returns False if it already was one."""
        self.get_listing(listing_id)
        favorites = self._favorites.setdefault(_text(user_id, "user_id"), set())
        if listing_id in favorites:
            return False
        favorites.add(listing_id)
        return True

    def remove_favorite(self, user_id: str, listing_id: str) -> bool:
        favorites = self._favorites.get(_text(user_id, "user_id"), set())
        if listing_id not in favorites:
            return False
        favorites.discard(listing_id)
        return True

    def is_favorite(self, user_id: str, listing_id: str) -> bool:
        return listing_id in self._favorites.get(str(user_id).strip(), set())

    def favorites(self, user_id: str) -> list[Listing]:
        """A user's favorites, newest listing first (any status)."""
        ids = self._favorites.get(str(user_id).strip(), set())
        found = [self._listings[i] for i in ids if i in self._listings]
        return sorted(
            found, key=lambda i: i.created_at or datetime.min.replace(tzinfo=UTC), reverse=True
        )

    def favorite_count(self, listing_id: str) -> int:
        self.get_listing(listing_id)
        return sum(1 for ids in self._favorites.values() if listing_id in ids)

    # ------------------------------------------------------------ inquiries
    def send_inquiry(self, listing_id: str, sender_id: str, message: str) -> Inquiry:
        listing = self.get_listing(listing_id)
        sender = _text(sender_id, "sender_id")
        if sender == listing.seller_id:
            raise ValidationError("a seller cannot inquire on their own listing")
        if listing.status is not ListingStatus.ACTIVE:
            raise InvalidTransitionError(f"cannot inquire on a {listing.status} listing")
        now = self._now()
        inquiry = Inquiry(
            id=self._next_id("inquiry"),
            listing_id=listing.id,
            sender_id=sender,
            seller_id=listing.seller_id,
            messages=[InquiryMessage(sender, _text(message, "message"), now)],
            created_at=now,
        )
        self._inquiries[inquiry.id] = inquiry
        return inquiry

    def get_inquiry(self, inquiry_id: str) -> Inquiry:
        try:
            return self._inquiries[inquiry_id]
        except KeyError:
            raise NotFoundError(f"unknown inquiry: {inquiry_id!r}") from None

    def reply_to_inquiry(self, inquiry_id: str, author_id: str, message: str) -> Inquiry:
        inquiry = self.get_inquiry(inquiry_id)
        author = _text(author_id, "author_id")
        if author not in (inquiry.sender_id, inquiry.seller_id):
            raise ValidationError("only the sender or the seller may reply to an inquiry")
        inquiry.messages.append(InquiryMessage(author, _text(message, "message"), self._now()))
        if author == inquiry.seller_id:
            inquiry.read_by_seller = True
        return inquiry

    def mark_inquiry_read(self, inquiry_id: str, seller_id: str) -> Inquiry:
        inquiry = self.get_inquiry(inquiry_id)
        if str(seller_id).strip() != inquiry.seller_id:
            raise ValidationError("only the seller may mark an inquiry read")
        inquiry.read_by_seller = True
        return inquiry

    def inquiries_for_listing(self, listing_id: str) -> list[Inquiry]:
        self.get_listing(listing_id)
        return [i for i in self._inquiries.values() if i.listing_id == listing_id]

    def inquiries_for_seller(self, seller_id: str, *, unread_only: bool = False) -> list[Inquiry]:
        seller = str(seller_id).strip()
        return [
            i
            for i in self._inquiries.values()
            if i.seller_id == seller and not (unread_only and i.read_by_seller)
        ]

    def listings_for_seller(
        self, seller_id: str, *, status: ListingStatus | str | None = None
    ) -> list[Listing]:
        return self.search(seller_id=seller_id, status=status, sort=SortOrder.NEWEST)

    def categories(self) -> list[str]:
        return sorted({listing.category for listing in self._listings.values()})

    def stats(self) -> dict[str, int]:
        counts = {status.value: 0 for status in ListingStatus}
        for listing in self._listings.values():
            counts[listing.status.value] += 1
        counts["total"] = len(self._listings)
        counts["inquiries"] = len(self._inquiries)
        return counts


__all__ = [
    "Inquiry",
    "InquiryMessage",
    "Listing",
    "ListingStatus",
    "Listings",
    "SortOrder",
    "SweepResult",
    "haversine_km",
]
