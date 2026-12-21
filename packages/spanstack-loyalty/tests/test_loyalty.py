"""Tests for spanstack-loyalty."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_loyalty import (
    CouponError,
    CouponStatus,
    DuplicateError,
    InsufficientPointsError,
    Loyalty,
    NotFoundError,
    Tier,
    ValidationError,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def program():
    return Loyalty(
        points_per_unit=2,
        value_per_point=Decimal("0.01"),
        category_multipliers={"dining": "1.5"},
        tiers=[Tier("member", 0), Tier("silver", 500, "1.1"), Tier("gold", 1000, "1.25")],
        clock=lambda: NOW,
    )


def test_earn_basic_and_auto_open(program):
    result = program.earn("c1", "50.00", "usd")
    assert result.points == 100  # 50 * 2
    assert result.balance == 100
    assert result.lot_id is not None
    assert program.balance("c1") == 100
    assert program.get_account("c1").lifetime_earned == 100


def test_earn_category_multiplier(program):
    assert program.earn("c1", "50", "USD", category="DINING").points == 150
    assert program.earn("c1", "50", "USD", category="unknown").points == 100
    program.set_category_multiplier("travel", 3)
    assert program.earn("c1", "10", "USD", category="travel").points == 60


def test_earn_floors_to_whole_points(program):
    result = program.earn("c1", "0.40", "USD")  # 0.8 points -> 0
    assert result.points == 0
    assert result.lot_id is None
    assert program.balance("c1") == 0
    assert program.ledger("c1") == []
    assert program.earn("c1", "1.24", "USD").points == 2  # 2.48 -> 2


def test_earn_validation(program):
    with pytest.raises(ValidationError):
        program.earn("c1", 9.99, "USD")  # float rejected
    with pytest.raises(ValidationError):
        program.earn("c1", "0", "USD")
    with pytest.raises(ValidationError):
        program.earn("c1", "-5", "USD")
    with pytest.raises(ValidationError):
        program.earn("c1", "5", "US")
    with pytest.raises(ValidationError):
        program.earn(" ", "5", "USD")
    with pytest.raises(ValidationError):
        program.earn("c1", "5", "USD", now=datetime(2026, 1, 1))  # naive


def test_program_config_validation():
    with pytest.raises(ValidationError):
        Loyalty(points_per_unit=0)
    with pytest.raises(ValidationError):
        Loyalty(value_per_point="-0.01")
    with pytest.raises(ValidationError):
        Loyalty(tiers=[Tier("gold", 100)])  # lowest tier must start at 0
    with pytest.raises(ValidationError):
        Loyalty(tiers=[Tier("a", 0), Tier("b", 0)])  # duplicate threshold
    with pytest.raises(ValidationError):
        Loyalty(tiers=[Tier("a", 0), Tier("A", 10)])  # duplicate name
    with pytest.raises(ValidationError):
        Tier("x", -1)
    with pytest.raises(ValidationError):
        Tier("x", 0, multiplier=0)


def test_open_account_duplicate_and_unknown(program):
    program.open_account("c1")
    with pytest.raises(DuplicateError):
        program.open_account("c1")
    with pytest.raises(NotFoundError):
        program.balance("nobody")
    with pytest.raises(NotFoundError):
        program.ledger("nobody")


def test_redeem_for_value(program):
    program.earn("c1", "100", "USD")  # 200 points
    redemption = program.redeem("c1", 150, "eur")
    assert redemption.value == Decimal("1.50")
    assert redemption.currency == "EUR"
    assert redemption.balance == 50
    assert program.balance("c1") == 50


def test_redeem_never_negative(program):
    program.earn("c1", "10", "USD")  # 20 points
    with pytest.raises(InsufficientPointsError):
        program.redeem("c1", 21, "USD")
    assert program.balance("c1") == 20  # unchanged
    with pytest.raises(ValidationError):
        program.redeem("c1", 0, "USD")
    with pytest.raises(ValidationError):
        program.redeem("c1", -5, "USD")
    with pytest.raises(ValidationError):
        program.redeem("c1", 2.5, "USD")


def test_tier_thresholds_and_multiplier(program):
    program.adjust("c1", 500)  # reach silver exactly
    assert program.tier_for("c1").name == "silver"
    # Silver multiplier 1.1: 100 * 2 * 1.1 = 220
    assert program.earn("c1", "100", "USD").points == 220
    program.adjust("c1", 280)  # lifetime 1000 -> gold
    assert program.tier_for("c1").name == "gold"
    assert program.earn("c1", "100", "USD").points == 250  # 100*2*1.25


def test_tier_not_demoted_by_redeem_or_expiry(program):
    program.adjust("c1", 600, expires_in_days=10)
    assert program.tier_for("c1").name == "silver"
    program.redeem("c1", 100, "USD")
    program.expire_points(NOW + timedelta(days=11))
    assert program.balance("c1", now=NOW + timedelta(days=11)) == 0
    assert program.tier_for("c1").name == "silver"


def test_tier_progress(program):
    program.adjust("c1", 250)
    progress = program.tier_progress("c1")
    assert progress.current.name == "member"
    assert progress.next_tier.name == "silver"
    assert progress.points_to_next == 250
    assert progress.fraction == Decimal("0.5")
    program.adjust("c1", 750)  # lifetime 1000 -> gold, top tier
    progress = program.tier_progress("c1")
    assert progress.current.name == "gold"
    assert progress.next_tier is None
    assert progress.points_to_next == 0
    assert progress.fraction == Decimal(1)


def test_fifo_earliest_expiry_first(program):
    program.adjust("c1", 100, expires_in_days=90)  # lot-1, later expiry
    program.adjust("c1", 100, expires_in_days=10)  # lot-2, sooner expiry
    program.adjust("c1", 100)  # lot-3, never expires
    program.redeem("c1", 150, "USD")
    lots = {lot.id: lot.remaining for lot in program.lots("c1")}
    assert lots == {"lot-1": 50, "lot-2": 0, "lot-3": 100}


def test_balance_excludes_expired_before_sweep(program):
    program.adjust("c1", 100, expires_in_days=10)
    assert program.balance("c1", now=NOW + timedelta(days=9)) == 100
    assert program.balance("c1", now=NOW + timedelta(days=10)) == 0
    with pytest.raises(InsufficientPointsError):
        program.redeem("c1", 1, "USD", now=NOW + timedelta(days=10))


def test_expire_sweep(program):
    program.adjust("c1", 100, expires_in_days=10)
    program.adjust("c1", 50)  # never expires
    program.adjust("c2", 30, expires_in_days=5)
    results = program.expire_points(NOW + timedelta(days=10))
    by_customer = {r.customer_id: r for r in results}
    assert by_customer["c1"].points_expired == 100
    assert by_customer["c1"].balance == 50
    assert by_customer["c2"].points_expired == 30
    assert program.expire_points(NOW + timedelta(days=10)) == []  # idempotent
    kinds = [e.kind for e in program.ledger("c1")]
    assert kinds == ["adjust", "adjust", "expire"]


def test_default_expiry_days():
    program = Loyalty(default_expiry_days=30, clock=lambda: NOW)
    program.earn("c1", "10", "USD")
    lot = program.lots("c1")[0]
    assert lot.expires_at == NOW + timedelta(days=30)
    program.earn("c1", "10", "USD", expires_in_days=5)  # explicit wins
    assert program.lots("c1")[1].expires_at == NOW + timedelta(days=5)


def test_expiry_validation(program):
    with pytest.raises(ValidationError):
        program.adjust("c1", 10, expires_at=NOW - timedelta(days=1))
    with pytest.raises(ValidationError):
        program.adjust("c1", 10, expires_at=NOW + timedelta(days=1), expires_in_days=2)
    with pytest.raises(ValidationError):
        program.adjust("c1", 10, expires_in_days=0)


def test_coupon_issue_and_redeem_once(program):
    program.adjust("c1", 500)
    coupon = program.issue_coupon("c1", 200, "USD", expires_in_days=30)
    assert coupon.code == "LOYAL-0001"
    assert coupon.value == Decimal(2)
    assert coupon.status is CouponStatus.ACTIVE
    assert program.balance("c1") == 300  # points spent at issuance
    redeemed = program.redeem_coupon("loyal-0001")  # case-insensitive
    assert redeemed.status is CouponStatus.REDEEMED
    assert redeemed.redeemed_at == NOW
    with pytest.raises(CouponError):
        program.redeem_coupon(coupon.code)


def test_coupon_custom_code_and_duplicate(program):
    program.adjust("c1", 500)
    coupon = program.issue_coupon("c1", 100, "USD", code="welcome-10")
    assert coupon.code == "WELCOME-10"
    with pytest.raises(DuplicateError):
        program.issue_coupon("c1", 100, "USD", code="WELCOME-10")
    assert program.balance("c1") == 400  # failed issuance spent nothing
    with pytest.raises(ValidationError):
        program.issue_coupon("c1", 100, "USD", code="x!")
    with pytest.raises(NotFoundError):
        program.get_coupon("NOPE-404")


def test_coupon_insufficient_points(program):
    program.adjust("c1", 50)
    with pytest.raises(InsufficientPointsError):
        program.issue_coupon("c1", 51, "USD")
    assert program.balance("c1") == 50


def test_coupon_expiry(program):
    program.adjust("c1", 500)
    coupon = program.issue_coupon("c1", 100, "USD", expires_in_days=7)
    with pytest.raises(CouponError):
        program.redeem_coupon(coupon.code, now=NOW + timedelta(days=7))
    assert coupon.status is CouponStatus.EXPIRED
    no_expiry = program.issue_coupon("c1", 100, "USD")
    assert no_expiry.expires_at is None
    program.redeem_coupon(no_expiry.code, now=NOW + timedelta(days=3650))


def test_ledger_history(program):
    program.earn("c1", "100", "USD")  # +200
    program.redeem("c1", 50, "USD")  # -50
    program.issue_coupon("c1", 50, "USD")  # -50
    program.adjust("c1", -25, reason="correction")  # -25
    entries = program.ledger("c1")
    assert [(e.kind, e.points, e.balance_after) for e in entries] == [
        ("earn", 200, 200),
        ("redeem", -50, 150),
        ("coupon", -50, 100),
        ("adjust", -25, 75),
    ]


def test_adjust_validation_and_overdraw(program):
    with pytest.raises(ValidationError):
        program.adjust("c1", 0)
    program.adjust("c1", 40)
    with pytest.raises(InsufficientPointsError):
        program.adjust("c1", -41)
    assert program.adjust("c1", -40) == 0
    assert program.balance("c1") == 0


def test_lots_open_only(program):
    program.adjust("c1", 100, expires_in_days=5)
    program.adjust("c1", 100)
    program.redeem("c1", 100, "USD")  # consumes expiring lot first
    assert len(program.lots("c1")) == 2
    open_lots = program.lots("c1", open_only=True)
    assert len(open_lots) == 1
    assert open_lots[0].expires_at is None


def test_earn_in_other_currency_same_rate(program):
    # No FX by design: the rate applies to the amount as given.
    assert program.earn("c1", "10", "JPY").points == 20
    assert program.ledger("c1")[0].detail == "10 JPY"


def test_value_per_point_configurable():
    program = Loyalty(value_per_point="0.05", clock=lambda: NOW)
    program.adjust("c1", 200)
    assert program.redeem("c1", 200, "USD").value == Decimal(10)
