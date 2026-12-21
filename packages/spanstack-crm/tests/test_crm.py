"""Tests for spanstack-crm."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_crm import (
    CRM,
    DealStatus,
    DuplicateError,
    ImportStrategy,
    InvalidTransitionError,
    LeadScorer,
    NotFoundError,
    ScoringRule,
    ValidationError,
    normalize_email,
    normalize_phone,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def crm():
    return CRM(clock=lambda: NOW)


def test_normalize_email_and_phone():
    assert normalize_email("  ADA@Example.COM ") == "ada@example.com"
    assert normalize_email("") is None
    assert normalize_phone("+1 (555) 010-2030") == "+15550102030"
    assert normalize_phone("555.010.2030") == "5550102030"
    with pytest.raises(ValidationError):
        normalize_email("not-an-email")
    with pytest.raises(ValidationError):
        normalize_phone("12")


def test_add_contact_and_company(crm):
    company = crm.add_company("Acme", domain="ACME.example", tags=["VIP"])
    contact = crm.add_contact("Ada", email="ada@acme.example", company_id=company.id)
    assert contact.email == "ada@acme.example"
    assert company.domain == "acme.example"
    assert company.tags == {"vip"}
    assert crm.get_contact(contact.id) is contact


def test_contact_validation(crm):
    with pytest.raises(ValidationError):
        crm.add_contact("  ")
    with pytest.raises(NotFoundError):
        crm.add_contact("Ada", company_id="company-999")
    with pytest.raises(ValidationError):
        crm.add_company("")


def test_duplicate_contact_by_email_and_phone(crm):
    crm.add_contact("Ada", email="ada@example.com", phone="+15550102030")
    with pytest.raises(DuplicateError):
        crm.add_contact("Other", email="ADA@example.com")
    with pytest.raises(DuplicateError):
        crm.add_contact("Other", phone="+1 555 010 2030")
    allowed = crm.add_contact("Twin", email="ada@example.com", allow_duplicate=True)
    assert allowed.name == "Twin"


def test_search_contacts(crm):
    company = crm.add_company("Globex")
    crm.add_contact(
        "Ada Lovelace", email="ada@globex.example", company_id=company.id, tags=["engaged"]
    )
    crm.add_contact("Ben", email="ben@other.example")
    assert [c.name for c in crm.search_contacts("globex")] == ["Ada Lovelace"]
    assert [c.name for c in crm.search_contacts(tag="ENGAGED")] == ["Ada Lovelace"]
    assert [c.name for c in crm.search_contacts(company_id=company.id)] == ["Ada Lovelace"]
    assert len(crm.search_contacts()) == 2


def test_tags_add_remove_counts(crm):
    contact = crm.add_contact("Ada", tags=["Lead"])
    deal = crm.add_deal("Big", "100", "USD", tags=["lead"])
    crm.add_tag("contact", contact.id, " Engaged ")
    assert contact.tags == {"lead", "engaged"}
    assert crm.tag_counts() == {"engaged": 1, "lead": 2}
    crm.remove_tag("deal", deal.id, "LEAD")
    assert deal.tags == set()
    with pytest.raises(ValidationError):
        crm.add_tag("widget", contact.id, "x")
    with pytest.raises(NotFoundError):
        crm.add_tag("contact", "contact-999", "x")


def test_deal_defaults_and_validation(crm):
    deal = crm.add_deal("Rollout", "12000.50", "usd")
    assert deal.stage == "lead"
    assert deal.value == Decimal("12000.50")
    assert deal.currency == "USD"
    assert deal.status is DealStatus.OPEN
    assert deal.history[0].kind == "created"
    with pytest.raises(ValidationError):
        crm.add_deal("X", 1.5, "USD")  # floats rejected
    with pytest.raises(ValidationError):
        crm.add_deal("X", "-1", "USD")
    with pytest.raises(ValidationError):
        crm.add_deal("X", "1", "dollars")
    with pytest.raises(ValidationError):
        crm.add_deal("X", "1", "USD", stage="nope")


def test_custom_stages_and_strict_order():
    crm = CRM(stages=["new", "working", "closing"], strict_order=True, clock=lambda: NOW)
    deal = crm.add_deal("D", "10", "EUR")
    assert deal.stage == "new"
    with pytest.raises(InvalidTransitionError):
        crm.move_deal(deal.id, "closing")  # skipping not allowed when strict
    crm.move_deal(deal.id, "working")
    crm.move_deal(deal.id, "closing")
    assert [e.kind for e in deal.history] == ["created", "moved", "moved"]
    with pytest.raises(ValidationError):
        CRM(stages=[])
    with pytest.raises(ValidationError):
        CRM(stages=["a", "a"])


def test_move_deal_validation(crm):
    deal = crm.add_deal("D", "10", "USD")
    with pytest.raises(InvalidTransitionError):
        crm.move_deal(deal.id, "lead")  # same stage
    with pytest.raises(ValidationError):
        crm.move_deal(deal.id, "unknown")
    crm.move_deal(deal.id, "negotiation")  # skipping allowed when not strict
    assert deal.stage == "negotiation"
    assert deal.history[-1].from_stage == "lead"


def test_win_lose_reopen(crm):
    won = crm.add_deal("W", "10", "USD")
    crm.win_deal(won.id)
    assert won.status is DealStatus.WON and won.closed_at == NOW
    with pytest.raises(InvalidTransitionError):
        crm.move_deal(won.id, "qualified")
    with pytest.raises(InvalidTransitionError):
        crm.win_deal(won.id)
    lost = crm.add_deal("L", "5", "USD")
    crm.lose_deal(lost.id, reason="budget")
    assert lost.lost_reason == "budget"
    crm.reopen_deal(lost.id)
    assert lost.status is DealStatus.OPEN and lost.lost_reason is None
    with pytest.raises(InvalidTransitionError):
        crm.reopen_deal(lost.id)


def test_pipeline_totals_per_stage_and_currency(crm):
    crm.add_deal("A", "100", "USD")
    crm.add_deal("B", "50", "USD")
    crm.add_deal("C", "70", "EUR")
    moved = crm.add_deal("D", "30", "USD")
    crm.move_deal(moved.id, "qualified")
    closed = crm.add_deal("E", "999", "USD")
    crm.win_deal(closed.id)  # closed deals excluded from open pipeline
    totals = crm.pipeline_totals()
    assert totals["lead"] == {"USD": Decimal(150), "EUR": Decimal(70)}
    assert totals["qualified"] == {"USD": Decimal(30)}
    assert totals["proposal"] == {}
    summary = crm.pipeline_summary()
    assert summary["lead"]["count"] == 3


def test_conversion_stats(crm):
    assert crm.conversion_stats()["win_rate"] == 0.0
    for title in ["A", "B", "C", "D"]:
        crm.add_deal(title, "100", "USD")
    deals = list(crm.deals.values())
    crm.win_deal(deals[0].id)
    crm.win_deal(deals[1].id)
    crm.lose_deal(deals[2].id)
    stats = crm.conversion_stats()
    assert stats["total"] == 4 and stats["open"] == 1
    assert stats["won"] == 2 and stats["lost"] == 1
    assert stats["win_rate"] == pytest.approx(2 / 3)
    assert stats["conversion_rate"] == pytest.approx(0.5)
    assert stats["won_totals"] == {"USD": Decimal(200)}


def test_search_deals(crm):
    crm.add_deal("Platform rollout", "500", "USD", tags=["enterprise"])
    small = crm.add_deal("Pilot", "50", "USD")
    crm.win_deal(small.id)
    assert [d.title for d in crm.search_deals("platform")] == ["Platform rollout"]
    assert [d.title for d in crm.search_deals(status="won")] == ["Pilot"]
    assert [d.title for d in crm.search_deals(min_value="100")] == ["Platform rollout"]
    assert [d.title for d in crm.search_deals(tag="enterprise")] == ["Platform rollout"]
    assert [d.title for d in crm.search_deals(stage="lead")] == [
        "Platform rollout",
        "Pilot",
    ]


def test_activities_overdue_with_now_param(crm):
    contact = crm.add_contact("Ada")
    past = crm.add_activity("Call", NOW - timedelta(days=1), contact_id=contact.id)
    crm.add_activity("Future", NOW + timedelta(days=1))
    done = crm.add_activity("Old done", NOW - timedelta(days=2))
    crm.complete_activity(done.id)
    assert [a.id for a in crm.overdue_activities()] == [past.id]  # injected clock
    assert crm.overdue_activities(NOW - timedelta(days=2)) == []  # explicit now
    with pytest.raises(InvalidTransitionError):
        crm.complete_activity(done.id)


def test_activities_validation_and_due_window(crm):
    with pytest.raises(ValidationError):
        crm.add_activity("Naive", datetime(2026, 1, 1))  # tz-aware required
    with pytest.raises(NotFoundError):
        crm.add_activity("X", NOW, contact_id="contact-999")
    crm.add_activity("A", NOW + timedelta(hours=1), assignee="sam")
    crm.add_activity("B", NOW + timedelta(hours=2), assignee="kim")
    window = crm.due_activities(NOW, NOW + timedelta(hours=3), assignee="sam")
    assert [a.title for a in window] == ["A"]


def test_notes(crm):
    contact = crm.add_contact("Ada")
    deal = crm.add_deal("D", "10", "USD", contact_id=contact.id)
    note = crm.add_note("Met at expo", author="sam", contact_id=contact.id)
    crm.add_note("Terms sent", deal_id=deal.id)
    assert note.created_at == NOW
    assert [n.body for n in crm.notes_for(contact_id=contact.id)] == ["Met at expo"]
    assert [n.body for n in crm.notes_for(deal_id=deal.id)] == ["Terms sent"]
    with pytest.raises(ValidationError):
        crm.add_note("orphan")
    with pytest.raises(ValidationError):
        crm.add_note("  ", contact_id=contact.id)


def test_lead_scoring_default_explainable(crm):
    company = crm.add_company("Acme")
    contact = crm.add_contact(
        "Ada",
        email="ada@acme.example",
        phone="+15550102030",
        company_id=company.id,
        tags=["engaged"],
        fields={"title": "Chief Engineer", "employees": 80, "budget": "50k"},
    )
    result = crm.score_lead(contact.id)
    # 10 email + 10 phone + 15 company + 20 chief + 15 team + 15 budget + 10 tag
    assert result.total == 95
    matched = {c.rule for c in result.breakdown if c.matched}
    assert "decision maker" in matched and "manager title" not in matched
    assert "total=95" in result.explain()
    bare = crm.add_contact("Ben")
    assert crm.score_lead(bare.id).total == 0


def test_lead_scoring_custom_rules_and_negative_points():
    scorer = LeadScorer(
        [
            ScoringRule("in region", "region", "in", ("emea", "apac"), 5),
            ScoringRule("small", "employees", "lte", 5, -10),
            ScoringRule("exact", "source", "eq", "referral", 7),
        ]
    )
    crm = CRM(scorer=scorer, clock=lambda: NOW)
    contact = crm.add_contact(
        "Ada", fields={"region": "emea", "employees": 3, "source": "referral"}
    )
    result = crm.score_lead(contact.id)
    assert result.total == 2
    assert [c.points for c in result.breakdown] == [5, -10, 7]
    with pytest.raises(ValidationError):
        ScoringRule("bad", "x", "approx", 1, 1)


def test_import_creates_and_skips_duplicates(crm):
    crm.add_contact("Ada", email="ada@example.com")
    report = crm.import_contacts(
        [
            {"name": "Ada Clone", "email": "ADA@example.com"},
            {"name": "Ben", "email": "ben@example.com", "phone": "+44 20 7946 0958"},
            {"name": "Ben Clone", "phone": "+442079460958"},
        ]
    )
    assert report.created == 1
    assert report.skipped == 2
    assert report.duplicates == 2
    assert report.errors == []
    assert len(crm.contacts) == 2


def test_import_merge_fills_blanks_only(crm):
    existing = crm.add_contact(
        "Ada", email="ada@example.com", tags=["lead"], fields={"title": "Engineer"}
    )
    report = crm.import_contacts(
        [
            {
                "name": "Ada Lovelace",
                "email": "ada@example.com",
                "phone": "+15550102030",
                "tags": ["engaged"],
                "fields": {"title": "Chief", "budget": "10k"},
            }
        ],
        strategy=ImportStrategy.MERGE,
    )
    assert report.merged == 1 and report.created == 0
    assert existing.phone == "+15550102030"  # blank filled
    assert existing.name == "Ada"  # non-empty not overwritten
    assert existing.fields == {"title": "Engineer", "budget": "10k"}
    assert existing.tags == {"lead", "engaged"}


def test_import_bad_rows_reported_not_fatal(crm):
    report = crm.import_contacts(
        [
            {"name": "Ok", "email": "ok@example.com"},
            {"name": "Bad", "email": "nope"},
            {"email": "noname@example.com"},
            {"name": "Also ok", "email": "also@example.com"},
        ],
        strategy="skip",
    )
    assert report.created == 2
    assert len(report.errors) == 2
    assert report.errors[0].startswith("row 1")


def test_import_dedupe_within_batch(crm):
    report = crm.import_contacts(
        [
            {"name": "Ada", "email": "ada@example.com"},
            {"name": "Ada Again", "email": "ada@example.com"},
        ],
        strategy="merge",
    )
    assert report.created == 1 and report.merged == 1
    assert len(crm.contacts) == 1


def test_unknown_entities_raise_not_found(crm):
    with pytest.raises(NotFoundError):
        crm.get_deal("deal-999")
    with pytest.raises(NotFoundError):
        crm.get_company("company-999")
    with pytest.raises(NotFoundError):
        crm.complete_activity("activity-999")
    with pytest.raises(NotFoundError):
        crm.score_lead("contact-999")


def test_deal_links_validated(crm):
    with pytest.raises(NotFoundError):
        crm.add_deal("D", "10", "USD", contact_id="contact-999")
    with pytest.raises(NotFoundError):
        crm.add_deal("D", "10", "USD", company_id="company-999")


def test_version():
    import spanstack_crm

    assert spanstack_crm.__version__ == "0.22.0-alpha"
