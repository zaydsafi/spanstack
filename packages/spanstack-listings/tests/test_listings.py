"""Tests for spanstack-listings."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_listings import (
    InvalidTransitionError,
    Listings,
    ListingStatus,
    NotFoundError,
    SortOrder,
    ValidationError,
    haversine_km,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def board(clock):
    return Listings(clock=clock)


def make(board, title="Flat", price="100000", currency="EUR", publish=True, **kw):
    return board.create_listing(
        kw.pop("seller_id", "seller-1"),
        title,
        price,
        currency,
        kw.pop("category", "property"),
        publish=publish,
        **kw,
    )


def test_create_defaults_to_draft_and_normalizes(board):
    listing = make(
        board, publish=False, category="Property", attributes={"Bedrooms": 2, "Area": " Central "}
    )
    assert listing.status is ListingStatus.DRAFT
    assert listing.category == "property"
    assert listing.attributes == {"bedrooms": 2, "area": "Central"}
    assert listing.price == Decimal(100000) and listing.currency == "EUR"
    assert listing.created_at == NOW and listing.view_count == 0
    assert board.search() == []  # drafts not in default search
    assert board.search(status=None)[0] is listing


def test_create_validation(board):
    with pytest.raises(ValidationError):
        make(board, title="  ")
    with pytest.raises(ValidationError):
        make(board, price="-1")
    with pytest.raises(ValidationError):
        make(board, price=1.5)  # float money rejected
    with pytest.raises(ValidationError):
        make(board, currency="EURO")
    with pytest.raises(ValidationError):
        make(board, currency="")
    with pytest.raises(ValidationError):
        make(board, attributes={"tags": ["a"]})  # non-scalar attribute
    with pytest.raises(ValidationError):
        make(board, featured_until=NOW + timedelta(days=1))  # needs featured=True


def test_coordinate_validation(board):
    with pytest.raises(ValidationError):
        make(board, latitude=52.5)  # longitude missing
    with pytest.raises(ValidationError):
        make(board, latitude=91, longitude=0)
    with pytest.raises(ValidationError):
        make(board, latitude=0, longitude=-181)
    with pytest.raises(ValidationError):
        make(board, latitude="52", longitude=13)
    ok = make(board, latitude=52.52, longitude=13.405)
    assert ok.has_location


def test_naive_datetimes_rejected(board):
    with pytest.raises(ValidationError):
        make(board, expires_at=datetime(2026, 2, 1))
    listing = make(board, publish=False)
    with pytest.raises(ValidationError):
        board.publish(listing.id, expires_at=datetime(2026, 2, 1))


def test_publish_sold_lifecycle(board, clock):
    listing = make(board, publish=False)
    with pytest.raises(InvalidTransitionError):
        board.mark_sold(listing.id)
    board.publish(listing.id)
    assert listing.status is ListingStatus.ACTIVE and listing.published_at == NOW
    with pytest.raises(InvalidTransitionError):
        board.publish(listing.id)
    clock.now = NOW + timedelta(days=2)
    board.mark_sold(listing.id)
    assert listing.sold_at == clock.now
    with pytest.raises(InvalidTransitionError):
        board.publish(listing.id)  # sold is terminal
    with pytest.raises(InvalidTransitionError):
        board.update_price(listing.id, "1")


def test_publish_with_past_expiry_rejected(board):
    listing = make(board, publish=False, expires_at=NOW - timedelta(days=1))
    with pytest.raises(ValidationError):
        board.publish(listing.id)
    board.publish(listing.id, expires_at=NOW + timedelta(days=5))
    assert listing.status is ListingStatus.ACTIVE


def test_expire_and_renew(board):
    listing = make(board)
    board.expire(listing.id)
    assert listing.status is ListingStatus.EXPIRED
    with pytest.raises(ValidationError):
        board.renew(listing.id, NOW - timedelta(days=1))
    board.renew(listing.id, NOW + timedelta(days=10))
    assert listing.status is ListingStatus.ACTIVE
    board.renew(listing.id, NOW + timedelta(days=20))  # extend while active
    assert listing.expires_at == NOW + timedelta(days=20)


def test_update_price_and_currency(board):
    listing = make(board)
    board.update_price(listing.id, "95000.50")
    assert listing.price == Decimal("95000.50") and listing.currency == "EUR"
    board.update_price(listing.id, "100000", currency="usd")
    assert listing.currency == "USD"


def test_unknown_listing(board):
    with pytest.raises(NotFoundError):
        board.get_listing("listing-999")
    with pytest.raises(NotFoundError):
        board.record_view("listing-999")


def test_haversine_known_distance():
    # Berlin -> Munich is roughly 504 km.
    assert haversine_km(52.52, 13.405, 48.137, 11.575) == pytest.approx(504, abs=5)
    assert haversine_km(0, 0, 0, 0) == 0
    with pytest.raises(ValidationError):
        haversine_km(100, 0, 0, 0)


def test_search_text_category_and_seller(board):
    make(board, title="Sunny flat", description="Near park")
    make(board, title="Old house", category="property", seller_id="seller-2")
    make(board, title="Road bike", category="vehicles", price="500")
    assert [x.title for x in board.search("SUNNY")] == ["Sunny flat"]
    assert [x.title for x in board.search("park")] == ["Sunny flat"]
    assert len(board.search(category="Property")) == 2
    assert [x.title for x in board.search(seller_id="seller-2")] == ["Old house"]
    assert board.categories() == ["property", "vehicles"]


def test_search_price_range_requires_currency(board):
    make(board, title="Cheap", price="50000")
    make(board, title="Pricey", price="300000")
    make(board, title="Dollar", price="60000", currency="USD")
    with pytest.raises(ValidationError):
        board.search(min_price="40000")
    found = board.search(currency="EUR", min_price="40000", max_price="100000")
    assert [x.title for x in found] == ["Cheap"]
    with pytest.raises(ValidationError):
        board.search(currency="EUR", min_price="10", max_price="5")


def test_search_attributes(board):
    make(board, title="A", attributes={"bedrooms": 2, "furnished": True, "area": "Central"})
    make(board, title="B", attributes={"bedrooms": 3, "furnished": False})
    assert [x.title for x in board.search(attributes={"bedrooms": "2"})] == ["A"]
    assert [x.title for x in board.search(attributes={"area": "central"})] == ["A"]
    assert [x.title for x in board.search(attributes={"furnished": True})] == ["A"]
    assert board.search(attributes={"bedrooms": 2, "furnished": False}) == []
    assert board.search(attributes={"garage": True}) == []


def test_search_radius(board):
    make(board, title="Near", latitude=52.52, longitude=13.405)
    make(board, title="Far", latitude=48.137, longitude=11.575)
    make(board, title="Nowhere")
    found = board.search(near=(52.52, 13.40), radius_km=10)
    assert [x.title for x in found] == ["Near"]
    with pytest.raises(ValidationError):
        board.search(radius_km=10)  # near required
    with pytest.raises(ValidationError):
        board.search(near=(52.5, 13.4), radius_km=-1)


def test_sorting_price_newest_views(board, clock):
    a = make(board, title="A", price="300")
    clock.now = NOW + timedelta(hours=1)
    b = make(board, title="B", price="100")
    clock.now = NOW + timedelta(hours=2)
    make(board, title="C", price="200")
    titles = lambda rows: [x.title for x in rows]
    assert titles(board.search(sort=SortOrder.PRICE_ASC)) == ["B", "C", "A"]
    assert titles(board.search(sort=SortOrder.PRICE_DESC)) == ["A", "C", "B"]
    assert titles(board.search(sort="newest")) == ["C", "B", "A"]
    assert titles(board.search(sort=SortOrder.OLDEST)) == ["A", "B", "C"]
    board.record_view(a.id)
    board.record_view(a.id)
    board.record_view(b.id)
    assert titles(board.search(sort=SortOrder.VIEWS)) == ["A", "B", "C"]
    with pytest.raises(ValidationError):
        board.search(sort="random")


def test_sorting_distance(board):
    make(board, title="Far", latitude=48.137, longitude=11.575)
    make(board, title="Near", latitude=52.53, longitude=13.41)
    make(board, title="Nowhere")
    found = board.search(near=(52.52, 13.405), sort=SortOrder.DISTANCE)
    assert [x.title for x in found] == ["Near", "Far", "Nowhere"]
    with pytest.raises(ValidationError):
        board.search(sort=SortOrder.DISTANCE)


def test_featured_first_and_expiry(board, clock):
    make(board, title="Plain")
    clock.now = NOW + timedelta(hours=1)
    featured = make(board, title="Featured", featured=True, featured_until=NOW + timedelta(days=1))
    clock.now = NOW + timedelta(hours=2)
    make(board, title="Newer plain")
    assert [x.title for x in board.search()] == ["Featured", "Newer plain", "Plain"]
    assert [x.title for x in board.search(featured_only=True)] == ["Featured"]
    clock.now = NOW + timedelta(days=2)  # featured lapsed, before any sweep
    assert not featured.is_featured(clock.now)
    assert board.search(featured_only=True) == []
    assert board.search()[0].title == "Newer plain"


def test_set_featured(board):
    listing = make(board)
    with pytest.raises(ValidationError):
        board.set_featured(listing.id, until=NOW - timedelta(days=1))
    board.set_featured(listing.id, until=NOW + timedelta(days=3))
    assert listing.is_featured(NOW)
    board.set_featured(listing.id, featured=False)
    assert not listing.featured and listing.featured_until is None


def test_sweep_expired(board, clock):
    lapsing = make(
        board,
        title="Lapsing",
        expires_at=NOW + timedelta(days=1),
        featured=True,
        featured_until=NOW + timedelta(days=1),
    )
    staying = make(board, title="Staying", expires_at=NOW + timedelta(days=30))
    draft = make(board, title="Draft", publish=False, expires_at=NOW - timedelta(days=1))
    clock.now = NOW + timedelta(days=2)
    result = board.sweep_expired()
    assert result.expired_ids == (lapsing.id,)
    assert result.featured_cleared_ids == (lapsing.id,)
    assert lapsing.status is ListingStatus.EXPIRED and not lapsing.featured
    assert staying.status is ListingStatus.ACTIVE
    assert draft.status is ListingStatus.DRAFT  # drafts untouched
    assert board.sweep_expired().expired_ids == ()  # idempotent


def test_favorites(board):
    a = make(board, title="A")
    b = make(board, title="B")
    assert board.add_favorite("buyer-1", a.id) is True
    assert board.add_favorite("buyer-1", a.id) is False  # idempotent
    board.add_favorite("buyer-1", b.id)
    board.add_favorite("buyer-2", a.id)
    assert board.is_favorite("buyer-1", a.id)
    assert {x.title for x in board.favorites("buyer-1")} == {"A", "B"}
    assert board.favorite_count(a.id) == 2
    assert board.remove_favorite("buyer-1", a.id) is True
    assert board.remove_favorite("buyer-1", a.id) is False
    assert board.favorites("nobody") == []
    with pytest.raises(NotFoundError):
        board.add_favorite("buyer-1", "listing-999")


def test_inquiries_flow(board):
    listing = make(board)
    inquiry = board.send_inquiry(listing.id, "buyer-1", "Still available?")
    assert inquiry.seller_id == "seller-1" and not inquiry.read_by_seller
    board.reply_to_inquiry(inquiry.id, "seller-1", "Yes!")
    assert inquiry.read_by_seller
    board.reply_to_inquiry(inquiry.id, "buyer-1", "Saturday viewing?")
    assert [m.author_id for m in inquiry.messages] == ["buyer-1", "seller-1", "buyer-1"]
    assert board.inquiries_for_listing(listing.id) == [inquiry]
    assert board.inquiries_for_seller("seller-1") == [inquiry]
    assert board.inquiries_for_seller("seller-1", unread_only=True) == []


def test_inquiry_rules(board):
    draft = make(board, publish=False)
    with pytest.raises(InvalidTransitionError):
        board.send_inquiry(draft.id, "buyer-1", "Hi")
    listing = make(board)
    with pytest.raises(ValidationError):
        board.send_inquiry(listing.id, "seller-1", "My own listing")
    with pytest.raises(ValidationError):
        board.send_inquiry(listing.id, "buyer-1", "   ")
    inquiry = board.send_inquiry(listing.id, "buyer-1", "Hi")
    with pytest.raises(ValidationError):
        board.reply_to_inquiry(inquiry.id, "stranger", "Me too")
    with pytest.raises(ValidationError):
        board.mark_inquiry_read(inquiry.id, "buyer-1")
    board.mark_inquiry_read(inquiry.id, "seller-1")
    assert inquiry.read_by_seller


def test_view_counts_ignore_seller(board):
    listing = make(board)
    assert board.record_view(listing.id, viewer_id="seller-1") == 0
    assert board.record_view(listing.id, viewer_id="buyer-1") == 1
    assert board.record_view(listing.id) == 2


def test_search_limit_offset(board):
    for i in range(5):
        make(board, title=f"L{i}", price=str(100 + i))
    page = board.search(sort=SortOrder.PRICE_ASC, limit=2, offset=2)
    assert [x.title for x in page] == ["L2", "L3"]
    with pytest.raises(ValidationError):
        board.search(limit=-1)
    with pytest.raises(ValidationError):
        board.search(offset=-1)


def test_distance_km_and_stats(board, clock):
    located = make(board, latitude=52.52, longitude=13.405)
    clock.now = NOW + timedelta(hours=1)
    unlocated = make(board, title="No place")
    assert board.distance_km(located.id, 52.52, 13.405) == pytest.approx(0, abs=0.01)
    assert board.distance_km(unlocated.id, 52.52, 13.405) is None
    board.mark_sold(unlocated.id)
    stats = board.stats()
    assert stats == {"draft": 0, "active": 1, "sold": 1, "expired": 0, "total": 2, "inquiries": 0}
    assert [x.id for x in board.listings_for_seller("seller-1")] == [unlocated.id, located.id]
