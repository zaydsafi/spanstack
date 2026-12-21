# spanstack-privacy: consent, cookie state, export/deletion, retention.
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from spanstack_privacy import (
    ConsentCategory,
    ConsentManager,
    ConsentState,
    DeletionStatus,
    ExportNotReadyError,
    ExportStatus,
    InvalidConsentError,
    InvalidCookieStateError,
    InvalidRequestStateError,
    InvalidRetentionError,
    PrivacyCenter,
    UnknownCategoryError,
    UnknownRequestError,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


def center(clock=None, **kwargs):
    return PrivacyCenter(clock=clock or FakeClock(), **kwargs)


# -- consent -------------------------------------------------------------------


def test_defaults_necessary_on_rest_opt_in():
    consent = ConsentManager(clock=FakeClock())
    state = consent.state("user-1")
    assert state.choices == {
        "necessary": True,
        "preferences": False,
        "analytics": False,
        "marketing": False,
    }
    assert consent.has_consent("user-1", "necessary")
    assert not consent.has_consent("user-1", "analytics")


def test_grant_and_withdraw():
    consent = ConsentManager(clock=FakeClock())
    consent.grant("user-1", ["analytics", "marketing"], source="banner")
    assert consent.has_consent("user-1", "analytics")
    consent.withdraw("user-1", "analytics", source="settings")
    assert not consent.has_consent("user-1", "analytics")
    assert consent.has_consent("user-1", "marketing")


def test_necessary_cannot_be_disabled():
    consent = ConsentManager(clock=FakeClock())
    with pytest.raises(InvalidConsentError):
        consent.withdraw("user-1", "necessary")
    with pytest.raises(InvalidConsentError):
        consent.set_choices("user-1", {"analytics": True, "necessary": False})
    assert not consent.has_consent("user-1", "analytics")  # nothing was written


def test_unknown_category_refused():
    consent = ConsentManager(clock=FakeClock())
    with pytest.raises(UnknownCategoryError):
        consent.grant("user-1", "tracking-xyz")
    with pytest.raises(UnknownCategoryError):
        consent.has_consent("user-1", "tracking-xyz")


def test_custom_categories_and_grant_all():
    consent = ConsentManager(
        [ConsentCategory("essential", necessary=True), ConsentCategory("ads")],
        clock=FakeClock(),
    )
    consent.grant_all("u")
    assert consent.state("u").choices == {"essential": True, "ads": True}
    consent.withdraw_all_optional("u")
    assert consent.state("u").choices == {"essential": True, "ads": False}


def test_manager_requires_a_necessary_category():
    with pytest.raises(InvalidConsentError):
        ConsentManager([ConsentCategory("analytics")], clock=FakeClock())


def test_history_records_only_actual_changes():
    clock = FakeClock()
    consent = ConsentManager(clock=clock, policy_version="2026-12")
    consent.grant("user-1", "analytics", source="banner")
    consent.grant("user-1", "analytics", source="banner")  # no change, no event
    clock.advance(days=1)
    consent.withdraw("user-1", "analytics", source="settings")
    history = consent.history("user-1")
    assert [(e.granted, e.previous, e.source) for e in history] == [
        (True, False, "banner"),
        (False, True, "settings"),
    ]
    assert history[0].policy_version == "2026-12"
    assert history[1].at == NOW + timedelta(days=1)
    assert consent.history("someone-else") == []


def test_subjects_are_isolated():
    consent = ConsentManager(clock=FakeClock())
    consent.grant("user-1", "analytics")
    assert not consent.has_consent("user-2", "analytics")


# -- cookie state -----------------------------------------------------------------


def test_cookie_round_trip():
    consent = ConsentManager(clock=FakeClock(), policy_version="v3")
    consent.grant("user-1", ["analytics"])
    value = consent.cookie_value("user-1")
    assert "=" not in value and "+" not in value and "/" not in value  # URL-safe
    parsed = ConsentState.from_cookie(value)
    assert parsed.subject_id == "user-1"
    assert parsed.choices["analytics"] is True
    assert parsed.choices["marketing"] is False
    assert parsed.policy_version == "v3"


def test_apply_cookie_stores_state():
    consent = ConsentManager(clock=FakeClock())
    consent.grant("user-1", "marketing")
    value = consent.cookie_value("user-1")
    fresh = ConsentManager(clock=FakeClock())
    fresh.apply_cookie(value)
    assert fresh.has_consent("user-1", "marketing")


def test_cookie_tampering_and_garbage_rejected():
    consent = ConsentManager(clock=FakeClock())
    for bad in ["", "not-base64!!", "aGVsbG8"]:  # last decodes to non-JSON
        with pytest.raises(InvalidCookieStateError):
            ConsentState.from_cookie(bad)
    forged = ConsentState(
        subject_id="user-1",
        choices={"necessary": False, "analytics": True},
        updated_at=NOW,
    ).to_cookie()
    with pytest.raises(InvalidCookieStateError):
        consent.apply_cookie(forged)
    unknown = ConsentState(
        subject_id="user-1", choices={"necessary": True, "mystery": True}, updated_at=NOW
    ).to_cookie()
    with pytest.raises(UnknownCategoryError):
        consent.apply_cookie(unknown)


# -- export workflow -----------------------------------------------------------------


def test_export_happy_path_assembles_providers():
    c = center()
    c.register_export_provider("profile", lambda sid: {"id": sid, "email": "a@example.com"})
    c.register_export_provider("orders", lambda sid: [{"id": 1}])
    c.consent.grant("user-1", "analytics")
    request = c.request_export("user-1")
    assert request.status is ExportStatus.PENDING
    with pytest.raises(ExportNotReadyError):
        c.export_data(request.id)
    c.process_export(request.id)
    assert request.status is ExportStatus.READY
    data = c.export_data(request.id)
    assert data["subject"] == "user-1"
    assert data["sections"]["profile"]["email"] == "a@example.com"
    assert data["sections"]["orders"] == [{"id": 1}]
    assert data["consent"]["choices"]["analytics"] is True


def test_export_expires_and_drops_payload():
    clock = FakeClock()
    c = center(clock, export_ttl_days=7)
    c.register_export_provider("profile", lambda sid: {"id": sid})
    request = c.request_export("user-1")
    c.process_export(request.id)
    clock.advance(days=7, seconds=1)
    assert c.get_export(request.id).status is ExportStatus.EXPIRED
    assert request.data is None
    with pytest.raises(ExportNotReadyError):
        c.export_data(request.id)


def test_export_provider_failure_marks_failed_and_retries():
    c = center()
    calls = {"n": 0}

    def flaky(sid):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db down")
        return {"ok": True}

    c.register_export_provider("flaky", flaky)
    request = c.request_export("user-1")
    c.process_export(request.id)
    assert request.status is ExportStatus.FAILED
    assert "db down" in request.error
    c.process_export(request.id)  # failed is reprocessable
    assert request.status is ExportStatus.READY


def test_export_non_serializable_provider_data_fails():
    c = center()
    c.register_export_provider("bad", lambda sid: {"x": object()})
    request = c.request_export("user-1")
    c.process_export(request.id)
    assert request.status is ExportStatus.FAILED


def test_export_illegal_transitions_and_unknown():
    c = center()
    request = c.request_export("user-1")
    c.process_export(request.id)
    with pytest.raises(InvalidRequestStateError):
        c.process_export(request.id)  # already ready
    with pytest.raises(UnknownRequestError):
        c.get_export("nope")
    with pytest.raises(InvalidRequestStateError):
        c.register_export_provider("dup", lambda sid: {})
        c.register_export_provider("dup", lambda sid: {})


# -- deletion workflow -----------------------------------------------------------------


def test_deletion_grace_period_then_execute():
    clock = FakeClock()
    c = center(clock, deletion_grace_days=30)
    erased = []
    c.register_eraser("profile", lambda sid: erased.append(sid) or 3)
    request = c.request_deletion("user-1")
    assert request.status is DeletionStatus.PENDING
    with pytest.raises(InvalidRequestStateError):
        c.execute_deletion(request.id)  # not approved yet
    c.approve_deletion(request.id)
    assert request.execute_after == NOW + timedelta(days=30)
    with pytest.raises(InvalidRequestStateError):
        c.execute_deletion(request.id)  # still in grace period
    assert c.due_deletions() == []
    clock.advance(days=30)
    assert c.due_deletions() == [request]
    c.execute_deletion(request.id)
    assert request.status is DeletionStatus.COMPLETED
    assert request.results == {"profile": 3}
    assert erased == ["user-1"]


def test_deletion_reject_and_cancel():
    c = center()
    rejected = c.request_deletion("user-1")
    c.reject_deletion(rejected.id, reason="identity not verified")
    assert rejected.status is DeletionStatus.REJECTED
    with pytest.raises(InvalidRequestStateError):
        c.approve_deletion(rejected.id)
    cancelled = c.request_deletion("user-2")
    c.approve_deletion(cancelled.id)
    c.cancel_deletion(cancelled.id, reason="changed my mind")
    assert cancelled.status is DeletionStatus.CANCELLED
    with pytest.raises(InvalidRequestStateError):
        c.execute_deletion(cancelled.id, force=True)


def test_deletion_force_bypasses_grace():
    c = center(deletion_grace_days=30)
    c.register_eraser("profile", lambda sid: 1)
    request = c.request_deletion("user-1")
    c.approve_deletion(request.id)
    c.execute_deletion(request.id, force=True)
    assert request.status is DeletionStatus.COMPLETED


def test_deletion_eraser_failure_resumes_without_rerunning():
    c = center(deletion_grace_days=0)
    runs = {"a": 0, "b": 0}

    def eraser_a(sid):
        runs["a"] += 1
        return 1

    def eraser_b(sid):
        runs["b"] += 1
        if runs["b"] == 1:
            raise RuntimeError("locked")
        return 2

    c.register_eraser("a", eraser_a)
    c.register_eraser("b", eraser_b)
    request = c.request_deletion("user-1")
    c.approve_deletion(request.id)
    c.execute_deletion(request.id)
    assert request.status is DeletionStatus.APPROVED  # not completed
    assert "locked" in request.error
    c.execute_deletion(request.id)
    assert request.status is DeletionStatus.COMPLETED
    assert runs == {"a": 1, "b": 2}  # finished eraser not re-run
    assert request.results == {"a": 1, "b": 2}


# -- retention ---------------------------------------------------------------------------


def test_find_expired_by_category_policy():
    c = center()
    c.set_retention("analytics", days=90)
    c.set_retention("billing", days=365)
    records = [
        {"id": 1, "category": "analytics", "created_at": NOW - timedelta(days=91)},
        {"id": 2, "category": "analytics", "created_at": NOW - timedelta(days=90)},
        {"id": 3, "category": "billing", "created_at": NOW - timedelta(days=91)},
        {"id": 4, "category": "no-policy", "created_at": NOW - timedelta(days=9999)},
    ]
    expired = c.find_expired(records)
    assert [r["id"] for r in expired] == [1]  # exactly-at-limit and no-policy kept


def test_find_expired_objects_and_custom_keys():
    c = center()
    c.set_retention("logs", days=7)
    old = SimpleNamespace(kind="logs", ts=NOW - timedelta(days=8))
    new = SimpleNamespace(kind="logs", ts=NOW - timedelta(days=1))
    assert c.find_expired([old, new], category_key="kind", created_key="ts") == [old]


def test_retention_validation_and_cutoff():
    c = center()
    with pytest.raises(InvalidRetentionError):
        c.set_retention("analytics", days=-1)
    with pytest.raises(UnknownCategoryError):
        c.retention_cutoff("analytics")
    c.set_retention("Analytics", days=90)  # names normalized
    assert c.retention_cutoff("analytics") == NOW - timedelta(days=90)
    with pytest.raises(InvalidRetentionError):
        c.find_expired([{"category": "analytics", "created_at": "yesterday"}])
    with pytest.raises(InvalidConsentError):
        c.find_expired([{"category": "analytics", "created_at": datetime(2026, 1, 1)}])


# -- rights summary ------------------------------------------------------------------------


def test_rights_summary():
    c = center()
    c.set_retention("analytics", days=90)
    c.consent.grant("user-1", "analytics")
    c.request_export("user-1")
    c.request_deletion("user-1")
    summary = c.rights_summary("user-1")
    assert summary["subject"] == "user-1"
    assert summary["consent"]["choices"]["analytics"] is True
    assert summary["consent_history_events"] == 1
    assert {row["name"]: row["granted"] for row in summary["categories"]}["necessary"] is True
    assert summary["export_requests"][0]["status"] == "pending"
    assert summary["deletion_requests"][0]["status"] == "pending"
    assert summary["retention_policies"] == [{"category": "analytics", "days": 90}]
    assert "request_deletion" in summary["actions_available"]


def test_naive_clock_rejected():
    consent = ConsentManager(clock=lambda: datetime(2026, 1, 1))
    with pytest.raises(InvalidConsentError):
        consent.state("user-1")
