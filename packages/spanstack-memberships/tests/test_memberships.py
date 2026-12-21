"""Tests for spanstack-memberships."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_memberships import (
    BillingInterval,
    DunningPolicy,
    DuplicateError,
    InvalidTransitionError,
    Memberships,
    NotFoundError,
    SubscriptionStatus,
    ValidationError,
    add_months,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def m():
    return Memberships(clock=lambda: NOW)


@pytest.fixture
def pro(m):
    return m.add_plan("Pro", "20", "usd", "monthly", entitlements=["Export", "api"])


def test_add_plan_normalizes(m, pro):
    assert pro.currency == "USD"
    assert pro.price == Decimal(20)
    assert pro.interval is BillingInterval.MONTHLY
    assert pro.entitlements == frozenset({"export", "api"})
    assert m.get_plan(pro.id) is pro
    assert m.list_plans(active_only=True) == [pro]


def test_plan_validation(m):
    with pytest.raises(ValidationError):
        m.add_plan(" ", "10", "USD")
    with pytest.raises(ValidationError):
        m.add_plan("X", 9.99, "USD")  # float money rejected
    with pytest.raises(ValidationError):
        m.add_plan("X", "-1", "USD")
    with pytest.raises(ValidationError):
        m.add_plan("X", "10", "US")
    with pytest.raises(ValidationError):
        m.add_plan("X", "10", "USD", "weekly")
    with pytest.raises(ValidationError):
        m.add_plan("X", "10", "USD", trial_days=-1)
    with pytest.raises(NotFoundError):
        m.get_plan("plan-999")


def test_custom_plan_id_and_duplicate(m):
    m.add_plan("A", "1", "EUR", plan_id="basic")
    with pytest.raises(DuplicateError):
        m.add_plan("B", "2", "EUR", plan_id="basic")


def test_add_months_clamps():
    assert add_months(datetime(2026, 1, 31, tzinfo=UTC), 1) == datetime(2026, 2, 28, tzinfo=UTC)
    assert add_months(datetime(2024, 1, 31, tzinfo=UTC), 1) == datetime(2024, 2, 29, tzinfo=UTC)
    assert add_months(NOW, 12) == datetime(2027, 1, 1, 12, tzinfo=UTC)


def test_subscribe_active_monthly(m, pro):
    sub = m.subscribe("cust-1", pro.id)
    assert sub.status is SubscriptionStatus.ACTIVE
    assert sub.current_period_start == NOW
    assert sub.current_period_end == datetime(2026, 2, 1, 12, tzinfo=UTC)
    assert sub.trial_end is None
    assert m.subscriptions_for("cust-1") == [sub]


def test_subscribe_yearly_period(m):
    plan = m.add_plan("Annual", "120", "USD", BillingInterval.YEARLY)
    sub = m.subscribe("c", plan.id)
    assert sub.current_period_end == datetime(2027, 1, 1, 12, tzinfo=UTC)


def test_subscribe_with_trial(m):
    plan = m.add_plan("Trial", "20", "USD", trial_days=14, entitlements=["api"])
    sub = m.subscribe("c", plan.id)
    assert sub.status is SubscriptionStatus.TRIALING
    assert sub.trial_end == NOW + timedelta(days=14)
    assert sub.current_period_end == sub.trial_end
    assert m.has_entitlement("c", "api")


def test_trial_override_and_validation(m, pro):
    sub = m.subscribe("c", pro.id, trial_days=7)
    assert sub.status is SubscriptionStatus.TRIALING
    with pytest.raises(ValidationError):
        m.subscribe("c2", pro.id, trial_days=-1)
    with pytest.raises(ValidationError):
        m.subscribe("  ", pro.id)
    with pytest.raises(ValidationError):
        m.subscribe("c3", pro.id, start=datetime(2026, 1, 1))  # naive


def test_duplicate_live_subscription(m, pro):
    m.subscribe("c", pro.id)
    with pytest.raises(DuplicateError):
        m.subscribe("c", pro.id)
    other = m.add_plan("Addon", "5", "USD")
    m.subscribe("c", other.id)  # different plan is fine
    m.subscribe("someone-else", pro.id)


def test_deactivated_plan_rejects_new_but_renews(m, pro):
    sub = m.subscribe("c", pro.id)
    m.deactivate_plan(pro.id)
    with pytest.raises(InvalidTransitionError):
        m.subscribe("c2", pro.id)
    charges = m.advance(datetime(2026, 2, 2, tzinfo=UTC))
    assert [c.subscription_id for c in charges] == [sub.id]


def test_trial_converts_with_charge(m):
    plan = m.add_plan("Trial", "20", "USD", trial_days=14)
    sub = m.subscribe("c", plan.id)
    assert m.advance(NOW + timedelta(days=13)) == []
    charges = m.advance(NOW + timedelta(days=14))
    assert len(charges) == 1
    assert charges[0].kind == "trial_conversion"
    assert charges[0].amount == Decimal(20)
    assert sub.status is SubscriptionStatus.ACTIVE
    assert sub.trial_end is None
    assert sub.current_period_start == NOW + timedelta(days=14)


def test_trial_cancel_at_period_end_expires_without_charge(m):
    plan = m.add_plan("Trial", "20", "USD", trial_days=14)
    sub = m.subscribe("c", plan.id)
    m.cancel(sub.id)
    assert m.advance(NOW + timedelta(days=20)) == []
    assert sub.status is SubscriptionStatus.EXPIRED
    assert sub.canceled_at == NOW + timedelta(days=14)


def test_renewal_catch_up_multiple_periods(m, pro):
    sub = m.subscribe("c", pro.id)
    charges = m.generate_renewals(datetime(2026, 4, 15, tzinfo=UTC))
    assert [c.period_start.month for c in charges] == [2, 3, 4]
    assert all(c.amount == Decimal(20) and c.kind == "renewal" for c in charges)
    assert sub.current_period_end == datetime(2026, 5, 1, 12, tzinfo=UTC)
    assert len(m.renewals(sub.id)) == 3
    assert m.advance(datetime(2026, 4, 15, tzinfo=UTC)) == []  # idempotent


def test_cancel_at_period_end_keeps_access_then_expires(m, pro):
    sub = m.subscribe("c", pro.id)
    m.cancel(sub.id, now=NOW + timedelta(days=5))
    assert sub.status is SubscriptionStatus.ACTIVE
    assert sub.cancel_at_period_end
    assert m.has_entitlement("c", "export", now=NOW + timedelta(days=10))
    assert not m.has_entitlement("c", "export", now=datetime(2026, 2, 1, 12, tzinfo=UTC))
    assert m.advance(datetime(2026, 2, 1, 12, tzinfo=UTC)) == []
    assert sub.status is SubscriptionStatus.EXPIRED


def test_cancel_immediate(m, pro):
    sub = m.subscribe("c", pro.id)
    m.cancel(sub.id, immediate=True, now=NOW + timedelta(days=2))
    assert sub.status is SubscriptionStatus.CANCELED
    assert sub.canceled_at == NOW + timedelta(days=2)
    assert not m.has_entitlement("c", "export")
    with pytest.raises(InvalidTransitionError):
        m.cancel(sub.id)
    m.subscribe("c", pro.id)  # resubscribe after cancel is allowed


def test_resume_undoes_scheduled_cancel(m, pro):
    sub = m.subscribe("c", pro.id)
    with pytest.raises(InvalidTransitionError):
        m.resume(sub.id)
    m.cancel(sub.id)
    m.resume(sub.id)
    assert not sub.cancel_at_period_end
    charges = m.advance(datetime(2026, 2, 2, tzinfo=UTC))
    assert len(charges) == 1


def test_proration_upgrade_same_interval_exact(m):
    basic = m.add_plan("Basic", "10", "USD")
    pro = m.add_plan("Pro", "20", "USD")
    start = datetime(2026, 4, 1, tzinfo=UTC)  # 30-day period
    sub = m.subscribe("c", basic.id, start=start)
    result = m.change_plan(sub.id, pro.id, now=datetime(2026, 4, 16, tzinfo=UTC))
    assert result.credit == Decimal(5)  # half of 10 unused
    assert result.debit == Decimal(10)  # half of 20 remaining
    assert result.net_due == Decimal(5)
    assert result.new_period_end == datetime(2026, 5, 1, tzinfo=UTC)
    assert sub.plan_id == pro.id


def test_proration_downgrade_is_credit(m):
    basic = m.add_plan("Basic", "10", "USD")
    pro = m.add_plan("Pro", "20", "USD")
    sub = m.subscribe("c", pro.id, start=datetime(2026, 4, 1, tzinfo=UTC))
    result = m.change_plan(sub.id, basic.id, now=datetime(2026, 4, 16, tzinfo=UTC))
    assert result.net_due == Decimal(-5)


def test_proration_interval_change_starts_fresh_period(m):
    monthly = m.add_plan("M", "30", "USD", "monthly")
    yearly = m.add_plan("Y", "300", "USD", "yearly")
    sub = m.subscribe("c", monthly.id, start=datetime(2026, 4, 1, tzinfo=UTC))
    result = m.change_plan(sub.id, yearly.id, now=datetime(2026, 4, 16, tzinfo=UTC))
    assert result.credit == Decimal(15)
    assert result.debit == Decimal(300)  # full new price
    assert result.net_due == Decimal(285)
    assert sub.current_period_start == datetime(2026, 4, 16, tzinfo=UTC)
    assert result.new_period_end == datetime(2027, 4, 16, tzinfo=UTC)


def test_change_plan_trialing_is_free(m):
    a = m.add_plan("A", "10", "USD", trial_days=14)
    b = m.add_plan("B", "99", "USD")
    sub = m.subscribe("c", a.id)
    result = m.change_plan(sub.id, b.id, now=NOW + timedelta(days=3))
    assert result.credit == result.debit == result.net_due == Decimal(0)
    assert sub.trial_end == NOW + timedelta(days=14)


def test_change_plan_validation(m, pro):
    sub = m.subscribe("c", pro.id)
    eur = m.add_plan("Euro", "20", "EUR")
    with pytest.raises(ValidationError):
        m.change_plan(sub.id, pro.id)  # same plan
    with pytest.raises(ValidationError):
        m.change_plan(sub.id, eur.id)  # cross-currency
    with pytest.raises(NotFoundError):
        m.change_plan(sub.id, "plan-999")
    m.cancel(sub.id, immediate=True)
    other = m.add_plan("Other", "1", "USD")
    with pytest.raises(InvalidTransitionError):
        m.change_plan(sub.id, other.id)


def test_dunning_schedule_and_final_cancel(m, pro):
    sub = m.subscribe("c", pro.id)
    failed = NOW + timedelta(days=31)
    m.mark_payment_failed(sub.id, now=failed)
    assert sub.status is SubscriptionStatus.PAST_DUE
    assert sub.next_retry_at == failed + timedelta(days=1)
    assert sub.grace_end == failed + timedelta(days=14)
    assert m.process_dunning(failed + timedelta(hours=12)) == []
    actions = m.process_dunning(failed + timedelta(days=3))
    assert [(a.kind, a.attempt) for a in actions] == [("retry", 1), ("retry", 2)]
    assert sub.next_retry_at == failed + timedelta(days=7)
    actions = m.process_dunning(failed + timedelta(days=7))
    assert [(a.kind, a.attempt) for a in actions] == [("retry", 3)]
    assert sub.next_retry_at is None
    assert m.process_dunning(failed + timedelta(days=13)) == []
    actions = m.process_dunning(failed + timedelta(days=14))
    assert [(a.kind, a.attempt) for a in actions] == [("canceled", 3)]
    assert sub.status is SubscriptionStatus.CANCELED
    assert sub.canceled_at == failed + timedelta(days=14)


def test_dunning_recovery(m, pro):
    sub = m.subscribe("c", pro.id)
    with pytest.raises(InvalidTransitionError):
        m.mark_payment_succeeded(sub.id)
    m.mark_payment_failed(sub.id, now=NOW + timedelta(days=31))
    assert m.has_entitlement("c", "api", now=NOW + timedelta(days=35))  # grace access
    assert not m.has_entitlement("c", "api", now=NOW + timedelta(days=60))
    m.mark_payment_succeeded(sub.id, now=NOW + timedelta(days=35))
    assert sub.status is SubscriptionStatus.ACTIVE
    assert sub.dunning_attempts == 0 and sub.next_retry_at is None
    charges = m.advance(NOW + timedelta(days=35))  # catches up the missed period
    assert len(charges) == 1


def test_dunning_policy_validation():
    with pytest.raises(ValidationError):
        DunningPolicy(retry_offsets_days=(3, 1))
    with pytest.raises(ValidationError):
        DunningPolicy(retry_offsets_days=(1, 30), grace_days=14)
    with pytest.raises(ValidationError):
        DunningPolicy(grace_days=-1)
    custom = Memberships(clock=lambda: NOW, dunning=DunningPolicy((2,), grace_days=5))
    plan = custom.add_plan("P", "10", "USD")
    sub = custom.subscribe("c", plan.id)
    custom.mark_payment_failed(sub.id, now=NOW)
    assert sub.next_retry_at == NOW + timedelta(days=2)
    assert sub.grace_end == NOW + timedelta(days=5)


def test_past_due_not_renewed_by_advance(m, pro):
    sub = m.subscribe("c", pro.id)
    m.mark_payment_failed(sub.id, now=datetime(2026, 2, 1, 12, tzinfo=UTC))
    assert m.advance(datetime(2026, 3, 1, tzinfo=UTC)) == []
    assert sub.status is SubscriptionStatus.PAST_DUE


def test_entitlements_union_and_unknown_customer(m, pro):
    addon = m.add_plan("Addon", "5", "USD", entitlements=["sso"])
    m.subscribe("c", pro.id)
    m.subscribe("c", addon.id)
    assert m.customer_entitlements("c") == frozenset({"export", "api", "sso"})
    assert m.has_entitlement("c", "SSO")  # case-insensitive
    assert not m.has_entitlement("c", "billing")
    assert m.customer_entitlements("nobody") == frozenset()


def test_mrr_per_currency(m):
    monthly = m.add_plan("M", "20", "USD")
    yearly = m.add_plan("Y", "120", "USD", "yearly")
    euro = m.add_plan("E", "30", "EUR")
    m.subscribe("a", monthly.id)
    m.subscribe("b", yearly.id)
    m.subscribe("c", euro.id)
    assert m.mrr() == {"USD": Decimal(30), "EUR": Decimal(30)}  # 20 + 120/12
    assert m.arr() == {"USD": Decimal(360), "EUR": Decimal(360)}


def test_mrr_excludes_trialing_past_due_canceled(m):
    plan = m.add_plan("P", "20", "USD", trial_days=14)
    trial = m.subscribe("a", plan.id)
    assert m.mrr() == {}
    assert m.mrr(include_trialing=True) == {"USD": Decimal(20)}
    m.advance(NOW + timedelta(days=14))
    assert m.mrr() == {"USD": Decimal(20)}
    m.mark_payment_failed(trial.id, now=NOW + timedelta(days=20))
    assert m.mrr() == {}
    m.mark_payment_succeeded(trial.id, now=NOW + timedelta(days=21))
    m.cancel(trial.id, immediate=True)
    assert m.mrr() == {}


def test_mrr_yearly_exact_decimal(m):
    plan = m.add_plan("Y", "99", "USD", "yearly")
    m.subscribe("a", plan.id)
    m.subscribe("b", plan.id)
    m.subscribe("c", plan.id)
    assert m.mrr() == {"USD": Decimal("24.75")}  # 3 * 99/12, exact Decimal


def test_history_recorded(m, pro):
    sub = m.subscribe("c", pro.id)
    m.cancel(sub.id)
    m.resume(sub.id)
    m.advance(datetime(2026, 2, 2, tzinfo=UTC))
    assert [e.kind for e in sub.history] == ["subscribed", "cancel_scheduled", "resumed", "renewed"]


def test_unknown_subscription(m):
    with pytest.raises(NotFoundError):
        m.get_subscription("subscription-999")
    with pytest.raises(NotFoundError):
        m.cancel("subscription-999")
    with pytest.raises(NotFoundError):
        m.renewals("subscription-999")
