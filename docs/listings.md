# Listings (`spanstack-listings`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Marketplace / real-estate listings core for Spanstack: listings with
price+currency, category, free-form attributes and optional WGS84
coordinates; draft/active/sold/expired lifecycle with featured flag and
expiry; filtered search (text, category, price range, attributes, radius
via haversine) with price/newest/distance/featured-first sorting;
per-user favorites; buyer inquiries with seller replies; view counts;
and an expiry sweep. Stdlib only; no network, no persistence.

Global-first: no locale, timezone or currency defaults. Datetimes must be
timezone-aware, every price names its currency explicitly (3-letter code),
and a price-range filter requires an explicit currency — prices are never
converted or compared across currencies implicitly.

```python
from datetime import UTC, datetime, timedelta
from spanstack_listings import Listings, SortOrder

board = Listings()  # inject clock=... for tests
flat = board.create_listing(
    "seller-1",
    "Sunny 2-bed flat",
    "185000",
    "EUR",
    "property",
    description="Near the park",
    attributes={"bedrooms": 2, "furnished": True},
    latitude=52.52,
    longitude=13.405,
    expires_at=datetime.now(UTC) + timedelta(days=30),
    featured=True,
    featured_until=datetime.now(UTC) + timedelta(days=7),
    publish=True,
)
board.search(
    "flat",
    category="property",
    currency="EUR",
    min_price="100000",
    max_price="200000",
    attributes={"bedrooms": 2},
    near=(52.52, 13.40),
    radius_km=5,
    sort=SortOrder.DISTANCE,
)
board.add_favorite("buyer-1", flat.id)
inquiry = board.send_inquiry(flat.id, "buyer-1", "Is it still available?")
board.reply_to_inquiry(inquiry.id, "seller-1", "Yes — viewings on Saturday.")
board.record_view(flat.id, viewer_id="buyer-1")
board.sweep_expired()  # expires lapsed listings, clears lapsed featured
board.mark_sold(flat.id)
```

## Pieces

- `Listings(clock=...)`: `create_listing(..., publish=False)` starts as a
  draft; `publish` (draft/expired → active, expiry must be future),
  `mark_sold` (active only, terminal), `expire`, `renew(expires_at)`,
  `update_price`, `set_featured(until=...)`. Invalid transitions raise
  `InvalidTransitionError`; bad input raises `ValidationError`.
- `search(query, category=, currency=, min_price=, max_price=,
  attributes=, near=, radius_km=, seller_id=, status=active,
  featured_only=, sort=, limit=, offset=)`: text matches title,
  description, category and attribute values (case-insensitive substring);
  attribute filters are exact (strings case-insensitive, numbers compared
  numerically); radius excludes listings without coordinates. Sorts:
  `featured` (live-featured first, then newest; the default), `newest`,
  `oldest`, `price_asc`, `price_desc`, `distance` (requires `near=`),
  `views`. `status=None` searches all statuses.
- `haversine_km(lat1, lng1, lat2, lng2)` and `distance_km(id, lat, lng)`
  (`None` when the listing has no location). Coordinates must be given as
  a pair within valid ranges.
- Favorites are per user and idempotent (`add_favorite` returns whether it
  was newly added); `favorites(user)`, `is_favorite`, `favorite_count`.
- Inquiries only on active listings, never from the seller themself;
  only sender/seller may reply; `inquiries_for_seller(unread_only=)`,
  `mark_inquiry_read`.
- `record_view` ignores the seller's own views. `sweep_expired(now=)`
  returns a `SweepResult(expired_ids, featured_cleared_ids)`; a featured
  flag past `featured_until` already stops counting in search/sorting
  before any sweep.

## Honest limits

- In-memory, single-process domain core: no database, no multi-process
  coordination, no auth/permissions (seller/buyer ids are opaque strings
  the host must authenticate), no payments, messaging transport, image
  handling, moderation or UI. The host owns persistence and identity.
- Search is a naive substring scan over all listings; no ranking,
  stemming, typo tolerance or external index. Distance is straight-line
  great-circle, not travel distance/time.
- No currency conversion (pair with spanstack-money); price sorting across
  currencies is numeric only — filter by `currency=` first for meaning.
- View counts are raw increments (no unique-visitor or bot filtering);
  attributes are untyped scalars, so schema discipline is the host's.
- IDs are process-local sequences (`listing-1`, ...); hosts that persist
  must map or replace them.
