# Loyalty (`spanstack-loyalty`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Loyalty-points domain core for Spanstack: points accounts, earn rules
(points per currency unit, category multipliers), redemption for discount
value, tiers (lifetime thresholds, tier earn multiplier, progress to next),
points expiry via lots with FIFO consumption and an expiry sweep, coupon
issuance from points (single-use codes), and a full ledger history.
Balances never go negative. Stdlib only; no network, no persistence.

Global-first: no locale, timezone or currency defaults. Datetimes must be
timezone-aware, earn/redeem name their currency explicitly (3-letter code),
and money/rates are `Decimal` (floats rejected). Points are whole units.
There is no FX: the earn rate applies to the amount as given whatever its
currency, and redemption value is denominated in the currency named.

```python
from datetime import UTC, datetime
from decimal import Decimal
from spanstack_loyalty import Loyalty, Tier

program = Loyalty(
    points_per_unit=2,  # 2 points per currency unit
    value_per_point=Decimal("0.01"),  # 100 points = 1.00 discount
    category_multipliers={"dining": "1.5"},
    tiers=[Tier("member", 0), Tier("gold", 1000, multiplier="1.25")],
    default_expiry_days=365,
    clock=lambda: datetime(2026, 1, 1, tzinfo=UTC),
)
program.earn("customer-1", "50.00", "USD", category="dining")  # 150 points
program.balance("customer-1")  # 150
program.tier_progress("customer-1")  # current/next/points_to_next/fraction
program.redeem("customer-1", 100, "USD")  # Redemption(value=Decimal("1.00"))
coupon = program.issue_coupon("customer-1", 50, "USD", expires_in_days=30)
program.redeem_coupon(coupon.code)  # once only; second use raises
program.expire_points()  # sweep lots past expiry
program.ledger("customer-1")  # earn/redeem/coupon/expire history
```

## Pieces

- Earn: `floor(amount x points_per_unit x category_multiplier x
  tier_multiplier)`, tier taken from *before* the earn. Unknown categories
  earn at 1x. A floored-to-zero earn creates no lot and no ledger entry.
  Accounts auto-open on first earn/adjust; `open_account` is explicit.
- Tiers key off **lifetime earned** — redeeming or expiring never demotes.
  The lowest tier must start at threshold 0. `tier_progress` reports the
  next tier, points still needed, and the fraction through the tier.
- Lots: every earn is a lot with its own expiry (`expires_at` /
  `expires_in_days` / program default / never). Spending consumes
  earliest-expiry-first (never-expiring last), so points closest to
  expiring are used first. `balance(now)` already excludes expired lots;
  `expire_points(now)` sweeps remainders and writes `expire` ledger entries.
- `redeem(points, currency)` returns the discount value; overspending
  raises `InsufficientPointsError` and changes nothing.
- Coupons spend points at issuance; codes are generated (`LOYAL-0001`, ...)
  or caller-supplied (unique, case-insensitive). `redeem_coupon` succeeds
  exactly once and marks/raises on expiry. Coupon expiry is opt-in per
  coupon (the points default expiry does not apply to coupons).
- `adjust(delta, reason=)` is the manual correction path; positive
  adjustments count toward lifetime/tier, negative ones spend FIFO and
  cannot overdraw.

## Honest limits

- In-memory, single-process domain core: no database, no auth, no
  fraud/velocity checks, no referral/birthday campaigns, no UI. The host
  owns persistence, identity and abuse controls.
- No currency conversion and no per-currency earn rates — one rate applied
  to amounts as given (pair with spanstack-money for conversion).
- Coupon codes are sequential/guessable by design here; hosts exposing
  them publicly should supply their own unguessable codes.
- Time only moves when the host passes `now=` / calls `expire_points`;
  there is no scheduler. IDs are process-local sequences (`lot-1`, ...).
