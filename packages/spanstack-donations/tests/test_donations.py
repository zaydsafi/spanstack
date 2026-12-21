"""Tests for spanstack-donations."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_donations import (
    CampaignStatus,
    Donations,
    DonationStatus,
    InvalidTransitionError,
    NotFoundError,
    PledgeFrequency,
    PledgeStatus,
    ValidationError,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
DEADLINE = NOW + timedelta(days=90)


@pytest.fixture
def donations():
    return Donations(clock=lambda: NOW, platform_fee_percent="2.9")


@pytest.fixture
def campaign(donations):
    return donations.create_campaign("Library", "10000", "USD", DEADLINE)


def test_campaign_creation(donations, campaign):
    assert campaign.status is CampaignStatus.ACTIVE
    assert campaign.goal == Decimal(10000) and campaign.currency == "USD"
    assert donations.get_campaign(campaign.id) is campaign
    assert [c.id for c in donations.list_campaigns(status="active")] == [campaign.id]


def test_campaign_validation(donations):
    with pytest.raises(ValidationError):
        donations.create_campaign("X", "0", "USD", DEADLINE)
    with pytest.raises(ValidationError):  # float goal rejected
        donations.create_campaign("X", 100.0, "USD", DEADLINE)
    with pytest.raises(ValidationError):
        donations.create_campaign("X", "100", "US", DEADLINE)
    with pytest.raises(ValidationError):  # naive deadline
        donations.create_campaign("X", "100", "USD", DEADLINE.replace(tzinfo=None))
    with pytest.raises(ValidationError):  # cannot be born closed
        donations.create_campaign("X", "100", "USD", DEADLINE, status="closed")
    with pytest.raises(ValidationError):  # fee out of range
        donations.create_campaign("X", "100", "USD", DEADLINE, platform_fee_percent="101")


def test_campaign_status_transitions(donations):
    draft = donations.create_campaign("X", "100", "USD", DEADLINE, status="draft")
    with pytest.raises(InvalidTransitionError):
        donations.donate(draft.id, "10", "USD", donor_name="Ada")
    donations.activate_campaign(draft.id)
    with pytest.raises(InvalidTransitionError):
        donations.activate_campaign(draft.id)
    donations.close_campaign(draft.id)
    with pytest.raises(InvalidTransitionError):
        donations.close_campaign(draft.id)
    with pytest.raises(InvalidTransitionError):
        donations.donate(draft.id, "10", "USD", donor_name="Ada")


def test_donate_records_fee_and_receipt_number(donations, campaign):
    donation = donations.donate(
        campaign.id, "100.00", "usd", donor_name="Ada", donor_email="ADA@x.example"
    )
    assert donation.amount == Decimal("100.00")
    assert donation.fee == Decimal("2.90")  # 2.9% of 100, exact Decimal
    assert donation.net == Decimal("97.10")
    assert donation.receipt_number == "RCPT-000001"
    assert donation.donor_email == "ada@x.example"
    second = donations.donate(campaign.id, "50", "USD", donor_name="Ben")
    assert second.receipt_number == "RCPT-000002"


def test_donate_validation(donations, campaign):
    with pytest.raises(ValidationError):  # currency must match campaign
        donations.donate(campaign.id, "10", "EUR", donor_name="Ada")
    with pytest.raises(ValidationError):
        donations.donate(campaign.id, "0", "USD", donor_name="Ada")
    with pytest.raises(ValidationError):  # float rejected
        donations.donate(campaign.id, 10.5, "USD", donor_name="Ada")
    with pytest.raises(ValidationError):  # name required unless anonymous
        donations.donate(campaign.id, "10", "USD")
    with pytest.raises(ValidationError):
        donations.donate(campaign.id, "10", "USD", donor_name="Ada", donor_email="no")
    with pytest.raises(NotFoundError):
        donations.donate("campaign-999", "10", "USD", donor_name="Ada")


def test_donate_after_deadline_rejected(donations, campaign):
    with pytest.raises(InvalidTransitionError):
        donations.donate(
            campaign.id, "10", "USD", donor_name="Ada", now=DEADLINE + timedelta(seconds=1)
        )
    ok = donations.donate(campaign.id, "10", "USD", donor_name="Ada", now=DEADLINE)
    assert ok.status is DonationStatus.COMPLETED


def test_fee_calculation_exact_decimal(donations):
    # 33.33 * 2.9% = 0.96657 -> 0.97 half-up to the cent, no float involved.
    assert donations.calculate_fee("33.33", "USD", "2.9") == Decimal("0.97")
    assert donations.calculate_fee("10.00", "USD", "2.95") == Decimal("0.30")  # 0.295 -> up
    assert donations.calculate_fee("100", "USD", "0") == Decimal("0.00")
    with pytest.raises(ValidationError):
        donations.calculate_fee("100", "USD", "-1")
    with pytest.raises(ValidationError):
        donations.calculate_fee(100.0, "USD", "2.9")


def test_fee_minor_units_override():
    yen = Donations(clock=lambda: NOW, platform_fee_percent="2.9", minor_units={"JPY": 0})
    campaign = yen.create_campaign("X", "100000", "JPY", DEADLINE)
    donation = yen.donate(campaign.id, "1000", "JPY", donor_name="Ada")
    assert donation.fee == Decimal(29)  # no fractional yen


def test_campaign_fee_override(donations):
    campaign = donations.create_campaign("Free", "1000", "USD", DEADLINE, platform_fee_percent="0")
    donation = donations.donate(campaign.id, "100", "USD", donor_name="Ada")
    assert donation.fee == Decimal("0.00") and donation.net == Decimal(100)


def test_goal_progress(donations, campaign):
    donations.donate(campaign.id, "2500", "USD", donor_name="Ada", donor_email="a@x.example")
    donations.donate(campaign.id, "2500", "USD", donor_name="Ada", donor_email="a@x.example")
    progress = donations.campaign_progress(campaign.id)
    assert progress.raised == Decimal(5000)
    assert progress.percent == Decimal("50.00")
    assert progress.donation_count == 2 and progress.donor_count == 1
    assert progress.fees == Decimal("145.00")
    assert progress.net_raised == Decimal("4855.00")


def test_goal_progress_can_exceed_100(donations):
    small = donations.create_campaign("Small", "100", "USD", DEADLINE)
    donations.donate(small.id, "150", "USD", donor_name="Ada")
    assert donations.campaign_progress(small.id).percent == Decimal("150.00")


def test_anonymous_donation(donations, campaign):
    donation = donations.donate(campaign.id, "500", "USD", anonymous=True)
    assert donation.display_name == "Anonymous"
    receipt = donations.render_receipt(donation.id)
    assert "Donor: Anonymous" in receipt
    named = donations.donate(campaign.id, "500", "USD", donor_name="Secret", anonymous=True)
    assert named.display_name == "Anonymous"
    assert "Secret" not in donations.render_receipt(named.id)
    top = donations.top_donors(campaign.id)
    assert len(top) == 1 and top[0].name == "Anonymous" and top[0].anonymous
    assert top[0].total == Decimal(1000) and top[0].donations == 2


def test_receipt_rendering(donations, campaign):
    donation = donations.donate(campaign.id, "100.00", "USD", donor_name="Ada")
    receipt = donations.get_receipt(donation.id)
    assert receipt.number == "RCPT-000001" and receipt.net == Decimal("97.10")
    text = receipt.render()
    assert "Donation receipt RCPT-000001" in text
    assert "Campaign: Library" in text
    assert "Amount: 100.00 USD" in text
    assert "Platform fee: 2.90 USD" in text
    assert "Net to campaign: 97.10 USD" in text
    assert donations.render_receipt(donation.id) == text
    with pytest.raises(NotFoundError):
        donations.get_receipt("donation-999")


def test_receipt_prefix_configurable():
    custom = Donations(clock=lambda: NOW, receipt_prefix="DON")
    campaign = custom.create_campaign("X", "100", "EUR", DEADLINE)
    donation = custom.donate(campaign.id, "10", "EUR", donor_name="Ada")
    assert donation.receipt_number == "DON-000001"


def test_top_donors_ranking_and_grouping(donations, campaign):
    donations.donate(campaign.id, "100", "USD", donor_name="Ada", donor_email="a@x.example")
    donations.donate(campaign.id, "300", "USD", donor_name="Ben", donor_email="b@x.example")
    donations.donate(campaign.id, "150", "USD", donor_name="Ada L", donor_email="a@x.example")
    top = donations.top_donors(campaign.id)
    assert [(t.name, t.total) for t in top] == [
        ("Ben", Decimal(300)),
        ("Ada", Decimal(250)),  # grouped by email, first-seen name kept
    ]
    assert donations.top_donors(campaign.id, limit=1)[0].name == "Ben"
    with pytest.raises(ValidationError):
        donations.top_donors(campaign.id, limit=0)


def test_top_donors_per_currency(donations, campaign):
    eur = donations.create_campaign("EU", "1000", "EUR", DEADLINE)
    donations.donate(campaign.id, "100", "USD", donor_name="Ada", donor_email="a@x.example")
    donations.donate(eur.id, "100", "EUR", donor_name="Ada", donor_email="a@x.example")
    top = donations.top_donors()  # never summed across currencies
    assert {(t.currency, t.total) for t in top} == {
        ("USD", Decimal(100)),
        ("EUR", Decimal(100)),
    }


def test_full_refund_adjusts_totals(donations, campaign):
    donation = donations.donate(campaign.id, "1000", "USD", donor_name="Ada")
    donations.refund(donation.id)
    assert donation.status is DonationStatus.REFUNDED
    assert donation.refunded_amount == Decimal(1000)
    assert donation.refunded_fee == donation.fee
    assert donation.net == Decimal("0.00")
    progress = donations.campaign_progress(campaign.id)
    assert progress.raised == Decimal(0) and progress.percent == Decimal("0.00")
    assert "Refunded: 1000 USD" in donations.render_receipt(donation.id)
    with pytest.raises(InvalidTransitionError):
        donations.refund(donation.id)


def test_partial_refund_proportional_fee(donations, campaign):
    donation = donations.donate(campaign.id, "100.00", "USD", donor_name="Ada")
    donations.refund(donation.id, "40.00")
    assert donation.status is DonationStatus.PARTIALLY_REFUNDED
    assert donation.refunded_fee == Decimal("1.16")  # 40% of 2.90
    assert donation.net == Decimal("58.26")  # 60.00 - (2.90 - 1.16)
    assert donations.campaign_progress(campaign.id).raised == Decimal("60.00")
    donations.refund(donation.id)  # refund the rest
    assert donation.status is DonationStatus.REFUNDED
    assert donation.refunded_fee == Decimal("2.90")


def test_refund_validation(donations, campaign):
    donation = donations.donate(campaign.id, "50", "USD", donor_name="Ada")
    with pytest.raises(ValidationError):
        donations.refund(donation.id, "50.01")
    with pytest.raises(ValidationError):
        donations.refund(donation.id, "0")
    with pytest.raises(NotFoundError):
        donations.refund("donation-999")


def test_totals_per_currency(donations, campaign):
    eur = donations.create_campaign("EU", "1000", "EUR", DEADLINE)
    donations.donate(campaign.id, "100", "USD", donor_name="Ada")
    refunded = donations.donate(campaign.id, "100", "USD", donor_name="Ben")
    donations.refund(refunded.id, "25")
    donations.donate(eur.id, "200", "EUR", donor_name="Ada")
    totals = donations.totals()
    assert totals["USD"].gross == Decimal(175)
    assert totals["USD"].refunded == Decimal(25)
    assert totals["USD"].donations == 2
    assert totals["EUR"].gross == Decimal(200)
    assert totals["USD"].net == totals["USD"].gross - totals["USD"].fees


def test_create_pledge(donations, campaign):
    pledge = donations.create_pledge(
        campaign.id, "25", "USD", "monthly", donor_name="Ada", donor_email="a@x.example"
    )
    assert pledge.status is PledgeStatus.ACTIVE
    assert pledge.frequency is PledgeFrequency.MONTHLY
    assert pledge.next_due == NOW  # first donation due immediately
    assert donations.list_pledges(campaign.id, status="active") == [pledge]


def test_pledge_validation(donations, campaign):
    with pytest.raises(ValidationError):
        donations.create_pledge(campaign.id, "25", "EUR", "monthly", donor_name="Ada")
    with pytest.raises(ValidationError):
        donations.create_pledge(campaign.id, "25", "USD", "daily", donor_name="Ada")
    with pytest.raises(ValidationError):
        donations.create_pledge(campaign.id, "-5", "USD", "weekly", donor_name="Ada")
    with pytest.raises(ValidationError):  # naive first_due
        donations.create_pledge(
            campaign.id,
            "25",
            "USD",
            "weekly",
            donor_name="Ada",
            first_due=NOW.replace(tzinfo=None),
        )


def test_generate_due_monthly_pledge(donations, campaign):
    pledge = donations.create_pledge(campaign.id, "25", "USD", "monthly", donor_name="Ada")
    generated = donations.generate_due_donations(now=NOW)
    assert len(generated) == 1
    assert generated[0].amount == Decimal(25) and generated[0].pledge_id == pledge.id
    assert generated[0].receipt_number == "RCPT-000001"
    assert pledge.next_due == datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
    assert donations.generate_due_donations(now=NOW + timedelta(days=10)) == []
    generated = donations.generate_due_donations(now=NOW + timedelta(days=40))
    assert len(generated) == 1
    assert donations.campaign_progress(campaign.id).raised == Decimal(50)


def test_generate_due_weekly_catch_up(donations, campaign):
    pledge = donations.create_pledge(campaign.id, "10", "USD", "weekly", donor_name="Ada")
    generated = donations.generate_due_donations(now=NOW + timedelta(weeks=3))
    assert len(generated) == 4  # due at weeks 0, 1, 2, 3
    assert [d.created_at for d in generated] == [NOW + timedelta(weeks=w) for w in range(4)]
    assert pledge.next_due == NOW + timedelta(weeks=4)


def test_monthly_pledge_anchor_day_clamping(donations):
    campaign = donations.create_campaign("X", "10000", "USD", NOW + timedelta(days=365))
    jan31 = datetime(2026, 1, 31, 12, 0, tzinfo=UTC)
    pledge = donations.create_pledge(
        campaign.id, "10", "USD", "monthly", donor_name="Ada", first_due=jan31
    )
    donations.generate_due_donations(now=jan31)
    assert pledge.next_due == datetime(2026, 2, 28, 12, 0, tzinfo=UTC)  # clamped
    donations.generate_due_donations(now=pledge.next_due)
    assert pledge.next_due == datetime(2026, 3, 31, 12, 0, tzinfo=UTC)  # anchor restored


def test_pause_and_resume_pledge(donations, campaign):
    pledge = donations.create_pledge(campaign.id, "10", "USD", "weekly", donor_name="Ada")
    donations.pause_pledge(pledge.id)
    assert donations.generate_due_donations(now=NOW + timedelta(weeks=2)) == []
    with pytest.raises(InvalidTransitionError):
        donations.pause_pledge(pledge.id)
    later = NOW + timedelta(weeks=2)
    donations.resume_pledge(pledge.id, now=later)
    assert pledge.status is PledgeStatus.ACTIVE
    assert pledge.next_due == later  # missed periods not back-billed
    generated = donations.generate_due_donations(now=later)
    assert len(generated) == 1
    with pytest.raises(InvalidTransitionError):
        donations.resume_pledge(pledge.id)


def test_cancel_pledge(donations, campaign):
    pledge = donations.create_pledge(campaign.id, "10", "USD", "weekly", donor_name="Ada")
    donations.cancel_pledge(pledge.id)
    assert donations.generate_due_donations(now=NOW + timedelta(weeks=4)) == []
    with pytest.raises(InvalidTransitionError):
        donations.cancel_pledge(pledge.id)
    with pytest.raises(InvalidTransitionError):
        donations.pause_pledge(pledge.id)
    with pytest.raises(NotFoundError):
        donations.get_pledge("pledge-999")


def test_pledge_stops_at_campaign_deadline(donations):
    campaign = donations.create_campaign("Short", "1000", "USD", NOW + timedelta(days=10))
    pledge = donations.create_pledge(campaign.id, "10", "USD", "weekly", donor_name="Ada")
    generated = donations.generate_due_donations(now=NOW + timedelta(days=60))
    assert len(generated) == 2  # day 0 and day 7; day 14 is past the deadline
    assert pledge.status is PledgeStatus.CANCELLED


def test_pledge_on_closed_campaign_not_charged(donations, campaign):
    pledge = donations.create_pledge(campaign.id, "10", "USD", "weekly", donor_name="Ada")
    donations.close_campaign(campaign.id)
    assert donations.generate_due_donations(now=NOW) == []
    assert pledge.status is PledgeStatus.CANCELLED


def test_anonymous_pledge(donations, campaign):
    donations.create_pledge(campaign.id, "10", "USD", "monthly", anonymous=True)
    generated = donations.generate_due_donations(now=NOW)
    assert generated[0].display_name == "Anonymous"
    assert donations.top_donors(campaign.id)[0].name == "Anonymous"


def test_list_donations_filters(donations, campaign):
    donations.donate(campaign.id, "10", "USD", donor_name="Ada", donor_email="a@x.example")
    donations.donate(campaign.id, "20", "USD", donor_name="Ben", donor_email="b@x.example")
    assert len(donations.list_donations(campaign.id)) == 2
    mine = donations.list_donations(donor_email="A@x.example")
    assert len(mine) == 1 and mine[0].donor_name == "Ada"
    with pytest.raises(NotFoundError):
        donations.list_donations("campaign-999")


def test_injected_clock(donations, campaign):
    donation = donations.donate(campaign.id, "10", "USD", donor_name="Ada")
    assert donation.created_at == NOW
    with pytest.raises(ValidationError):  # naive now rejected
        donations.donate(campaign.id, "10", "USD", donor_name="Ada", now=NOW.replace(tzinfo=None))
