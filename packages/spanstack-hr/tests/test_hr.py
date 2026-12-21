"""Tests for spanstack-hr."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_hr import (
    HR,
    DocumentStatus,
    DuplicateError,
    InsufficientBalanceError,
    InvalidTransitionError,
    LeaveStatus,
    NotFoundError,
    ValidationError,
)

NOW = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)  # a Monday


@pytest.fixture
def hr():
    return HR(clock=lambda: NOW, required_documents=["passport", "contract", "photo"])


@pytest.fixture
def org(hr):
    eng = hr.add_department("Engineering")
    ops = hr.add_department("Operations")
    boss = hr.add_employee("Boss", department_id=eng.id)
    lead = hr.add_employee("Lead", department_id=eng.id, manager_id=boss.id)
    ada = hr.add_employee("Ada", department_id=eng.id, manager_id=lead.id)
    ben = hr.add_employee("Ben", department_id=ops.id, manager_id=lead.id)
    return eng, ops, boss, lead, ada, ben


def test_department_and_employee_validation(hr):
    dept = hr.add_department("Engineering")
    with pytest.raises(DuplicateError):
        hr.add_department("engineering")
    with pytest.raises(ValidationError):
        hr.add_department("  ")
    with pytest.raises(ValidationError):
        hr.add_employee("")
    with pytest.raises(NotFoundError):
        hr.add_employee("Ada", department_id="department-999")
    with pytest.raises(NotFoundError):
        hr.add_employee("Ada", manager_id="employee-999")
    with pytest.raises(ValidationError):
        hr.add_employee("Ada", email="not-an-email")
    ada = hr.add_employee("Ada", email="ADA@Example.com", department_id=dept.id)
    assert ada.email == "ada@example.com"
    with pytest.raises(DuplicateError):
        hr.add_employee("Other", email="ada@example.com")


def test_workdays_validation():
    with pytest.raises(ValidationError):
        HR(workdays=[])
    with pytest.raises(ValidationError):
        HR(workdays=[7])
    assert HR(workdays=[5, 6]).business_days(date(2026, 1, 3), date(2026, 1, 4)) == 2


def test_org_chart_tree_and_chain(hr, org):
    _, _, boss, lead, ada, ben = org
    roots = hr.org_chart()
    assert [node.employee.id for node in roots] == [boss.id]
    assert [node.employee.id for node in roots[0].children] == [lead.id]
    assert {node.employee.id for node in roots[0].children[0].children} == {ada.id, ben.id}
    assert [e.id for e in hr.reports_chain(ada.id)] == [lead.id, boss.id]
    assert [e.id for e in hr.direct_reports(lead.id)] == [ada.id, ben.id]
    assert {e.id for e in hr.all_reports(boss.id)} == {lead.id, ada.id, ben.id}
    assert hr.reports_chain(boss.id) == []


def test_manager_cycle_prevention(hr, org):
    _, _, boss, lead, ada, _ = org
    with pytest.raises(ValidationError):
        hr.set_manager(boss.id, ada.id)  # boss -> ada -> lead -> boss
    with pytest.raises(ValidationError):
        hr.set_manager(lead.id, lead.id)
    with pytest.raises(NotFoundError):
        hr.set_manager(lead.id, "employee-999")
    hr.set_manager(ada.id, boss.id)
    assert [e.id for e in hr.reports_chain(ada.id)] == [boss.id]
    hr.set_manager(ada.id, None)
    assert {node.employee.id for node in hr.org_chart()} == {boss.id, ada.id}


def test_headcount_by_department(hr, org):
    eng, ops, _, _, ada, _ = org
    hr.add_employee("Floater")  # no department
    counts = hr.headcount_by_department()
    assert counts[eng.id] == 3
    assert counts[ops.id] == 1
    assert counts[None] == 1
    assert hr.total_headcount() == 5
    hr.terminate_employee(ada.id)
    assert hr.headcount_by_department()[eng.id] == 2
    assert hr.total_headcount() == 4


def test_terminate_employee(hr, org):
    _, _, boss, lead, ada, ben = org
    hr.terminate_employee(lead.id)
    assert lead.terminated_at == NOW
    with pytest.raises(InvalidTransitionError):
        hr.terminate_employee(lead.id)
    # Reports of a terminated manager become org-chart roots.
    assert {node.employee.id for node in hr.org_chart()} == {boss.id, ada.id, ben.id}
    assert lead.id not in {e.id for e in hr.list_employees()}
    assert {e.id for e in hr.list_employees(include_terminated=True)} >= {lead.id}
    with pytest.raises(InvalidTransitionError):
        hr.clock_in(lead.id)


def test_transfer_department(hr, org):
    eng, ops, _, _, ada, _ = org
    hr.transfer_department(ada.id, ops.id)
    assert hr.headcount_by_department()[eng.id] == 2
    assert hr.headcount_by_department()[ops.id] == 2
    with pytest.raises(NotFoundError):
        hr.transfer_department(ada.id, "department-999")


def _leave_setup(hr, org):
    ada = org[4]
    annual = hr.add_leave_type("Annual", annual_allowance="24")
    hr.grant_leave(ada.id, annual.id, "10")
    return ada, annual


def test_leave_type_and_grant_validation(hr, org):
    ada = org[4]
    annual = hr.add_leave_type("Annual", annual_allowance="24")
    with pytest.raises(DuplicateError):
        hr.add_leave_type("annual")
    with pytest.raises(ValidationError):
        hr.add_leave_type("Sick", annual_allowance="-1")
    with pytest.raises(ValidationError):
        hr.grant_leave(ada.id, annual.id, 1.5)  # float rejected
    assert hr.leave_balance(ada.id, annual.id) == Decimal(0)
    assert hr.grant_leave(ada.id, annual.id, "10") == Decimal(10)
    assert hr.grant_leave(ada.id, annual.id, "-2.5") == Decimal("7.5")
    with pytest.raises(ValidationError):
        hr.grant_leave(ada.id, annual.id, "-99")
    with pytest.raises(ValidationError):
        hr.grant_leave(ada.id, annual.id, "0")
    assert hr.leave_balances(ada.id) == {annual.id: Decimal("7.5")}


def test_leave_accrual_and_cap(hr, org):
    ada, annual = _leave_setup(hr, org)
    assert annual.monthly_accrual == Decimal(2)
    assert hr.accrue_leave(ada.id, annual.id, months=3) == Decimal(16)
    capped = hr.add_leave_type("Capped", accrual_per_month="5", max_balance="12")
    assert hr.accrue_leave(ada.id, capped.id, months=10) == Decimal(12)
    with pytest.raises(ValidationError):
        hr.accrue_leave(ada.id, annual.id, months=0)


def test_accrue_all_skips_terminated(hr, org):
    _, _, boss, _, ada, ben = org
    annual = hr.add_leave_type("Annual", annual_allowance="12")
    hr.terminate_employee(ben.id)
    balances = hr.accrue_all(annual.id)
    assert balances[ada.id] == Decimal(1)
    assert balances[boss.id] == Decimal(1)
    assert ben.id not in balances


def test_business_days_counting(hr):
    # Mon 2026-01-05 .. Sun 2026-01-11 -> 5 workdays with Mon-Fri week.
    assert hr.business_days(date(2026, 1, 5), date(2026, 1, 11)) == 5
    assert hr.business_days(date(2026, 1, 10), date(2026, 1, 11)) == 0  # weekend
    with pytest.raises(ValidationError):
        hr.business_days(date(2026, 1, 11), date(2026, 1, 5))


def test_leave_request_approve_deducts(hr, org):
    ada, annual = _leave_setup(hr, org)
    boss = org[2]
    request = hr.request_leave(ada.id, annual.id, date(2026, 2, 2), date(2026, 2, 6))
    assert request.days == Decimal(5)  # Mon-Fri
    assert request.status is LeaveStatus.PENDING
    assert request.created_at == NOW
    hr.approve_leave(request.id, approver_id=boss.id)
    assert request.status is LeaveStatus.APPROVED
    assert request.decided_by == boss.id
    assert hr.leave_balance(ada.id, annual.id) == Decimal(5)
    with pytest.raises(InvalidTransitionError):
        hr.approve_leave(request.id)


def test_leave_overlap_rejected(hr, org):
    ada, annual = _leave_setup(hr, org)
    hr.request_leave(ada.id, annual.id, date(2026, 2, 2), date(2026, 2, 6))
    with pytest.raises(ValidationError):
        hr.request_leave(ada.id, annual.id, date(2026, 2, 6), date(2026, 2, 10))
    # A different employee may take the same dates.
    ben = org[5]
    hr.grant_leave(ben.id, annual.id, "10")
    hr.request_leave(ben.id, annual.id, date(2026, 2, 2), date(2026, 2, 6))
    # After rejection the slot frees up.
    first = hr.list_leave_requests(employee_id=ada.id)[0]
    hr.reject_leave(first.id)
    hr.request_leave(ada.id, annual.id, date(2026, 2, 2), date(2026, 2, 6))


def test_leave_insufficient_balance_at_approval(hr, org):
    ada = org[4]
    annual = hr.add_leave_type("Annual", annual_allowance="24")
    hr.grant_leave(ada.id, annual.id, "3")
    request = hr.request_leave(ada.id, annual.id, date(2026, 2, 2), date(2026, 2, 6))
    with pytest.raises(InsufficientBalanceError):
        hr.approve_leave(request.id)
    assert request.status is LeaveStatus.PENDING
    assert hr.leave_balance(ada.id, annual.id) == Decimal(3)
    hr.grant_leave(ada.id, annual.id, "2")
    hr.approve_leave(request.id)
    assert hr.leave_balance(ada.id, annual.id) == Decimal(0)


def test_leave_reject_and_cancel_refund(hr, org):
    ada, annual = _leave_setup(hr, org)
    rejected = hr.request_leave(ada.id, annual.id, date(2026, 2, 2), date(2026, 2, 3))
    hr.reject_leave(rejected.id)
    assert hr.leave_balance(ada.id, annual.id) == Decimal(10)
    with pytest.raises(InvalidTransitionError):
        hr.cancel_leave(rejected.id)
    approved = hr.request_leave(ada.id, annual.id, date(2026, 3, 2), date(2026, 3, 4))
    hr.approve_leave(approved.id)
    assert hr.leave_balance(ada.id, annual.id) == Decimal(7)
    hr.cancel_leave(approved.id)
    assert approved.status is LeaveStatus.CANCELLED
    assert hr.leave_balance(ada.id, annual.id) == Decimal(10)


def test_leave_half_day_and_explicit_days(hr, org):
    ada, annual = _leave_setup(hr, org)
    half = hr.request_leave(ada.id, annual.id, date(2026, 2, 2), date(2026, 2, 2), days="0.5")
    hr.approve_leave(half.id)
    assert hr.leave_balance(ada.id, annual.id) == Decimal("9.5")
    with pytest.raises(ValidationError):  # weekend-only range, no explicit days
        hr.request_leave(ada.id, annual.id, date(2026, 2, 7), date(2026, 2, 8))
    with pytest.raises(ValidationError):
        hr.request_leave(ada.id, annual.id, date(2026, 2, 9), date(2026, 2, 8))
    with pytest.raises(ValidationError):  # datetime is not a date here
        hr.request_leave(ada.id, annual.id, NOW, date(2026, 2, 10))


def test_leave_terminated_employee(hr, org):
    ada, annual = _leave_setup(hr, org)
    hr.terminate_employee(ada.id)
    with pytest.raises(InvalidTransitionError):
        hr.request_leave(ada.id, annual.id, date(2026, 2, 2), date(2026, 2, 3))


def test_attendance_clock_in_out_and_hours(hr, org):
    ada = org[4]
    start = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    record = hr.clock_in(ada.id, at=start)
    assert record.is_open
    assert hr.open_attendance(ada.id) is record
    with pytest.raises(InvalidTransitionError):
        hr.clock_in(ada.id, at=start + timedelta(hours=1))
    hr.clock_out(ada.id, at=start + timedelta(hours=9, minutes=30), break_minutes=30)
    assert not record.is_open
    assert hr.daily_hours(ada.id, date(2026, 1, 5)) == Decimal("9.00")
    with pytest.raises(InvalidTransitionError):
        hr.clock_out(ada.id, at=start + timedelta(hours=10))


def test_attendance_overtime_summary(hr, org):
    ada = org[4]
    start = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
    hr.clock_in(ada.id, at=start)
    hr.clock_out(ada.id, at=start + timedelta(hours=10))
    summary = hr.daily_summary(ada.id, date(2026, 1, 5))
    assert summary.total_hours == Decimal("10.00")
    assert summary.regular_hours == Decimal(8)
    assert summary.overtime_hours == Decimal("2.00")
    assert summary.record_count == 1
    assert summary.has_open_record is False
    short = hr.daily_summary(ada.id, date(2026, 1, 6), standard_hours="8")
    assert short.total_hours == Decimal("0.00")
    assert short.overtime_hours == Decimal("0.00")


def test_attendance_open_record_counts_to_now(hr, org):
    ada = org[4]
    hr.clock_in(ada.id, at=datetime(2026, 1, 5, 9, 0, tzinfo=UTC))
    # Injected clock is noon: 3 hours so far.
    assert hr.daily_hours(ada.id, date(2026, 1, 5)) == Decimal("3.00")
    summary = hr.daily_summary(ada.id, date(2026, 1, 5))
    assert summary.has_open_record is True


def test_attendance_validation(hr, org):
    ada = org[4]
    with pytest.raises(ValidationError):  # naive datetime
        hr.clock_in(ada.id, at=datetime(2026, 1, 5, 9, 0))
    start = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    hr.clock_in(ada.id, at=start)
    with pytest.raises(ValidationError):
        hr.clock_out(ada.id, at=start)  # not after clock-in
    with pytest.raises(ValidationError):
        hr.clock_out(ada.id, at=start + timedelta(hours=1), break_minutes=60)
    with pytest.raises(ValidationError):
        hr.clock_out(ada.id, at=start + timedelta(hours=1), break_minutes=-5)


def test_attendance_multiple_records_same_day(hr, org):
    ada = org[4]
    hr.clock_in(ada.id, at=datetime(2026, 1, 5, 8, 0, tzinfo=UTC))
    hr.clock_out(ada.id, at=datetime(2026, 1, 5, 12, 0, tzinfo=UTC))
    hr.clock_in(ada.id, at=datetime(2026, 1, 5, 13, 0, tzinfo=UTC))
    hr.clock_out(ada.id, at=datetime(2026, 1, 5, 17, 15, tzinfo=UTC))
    assert hr.daily_hours(ada.id, date(2026, 1, 5)) == Decimal("8.25")
    assert len(hr.attendance_on(ada.id, date(2026, 1, 5))) == 2
    assert hr.attendance_on(ada.id, date(2026, 1, 6)) == []


def test_documents_checklist_and_completion(hr, org):
    ada = org[4]
    assert hr.required_documents() == ["passport", "contract", "photo"]
    assert hr.document_completion(ada.id) == Decimal("0.0")
    checklist = hr.document_checklist(ada.id)
    assert [item.status for item in checklist] == [DocumentStatus.MISSING] * 3
    hr.submit_document(ada.id, "Passport", reference="scan-1")
    assert hr.document_completion(ada.id) == Decimal("33.3")
    hr.verify_document(ada.id, "passport")
    hr.submit_document(ada.id, "contract")
    hr.submit_document(ada.id, "photo")
    assert hr.document_completion(ada.id) == Decimal("100.0")
    item = hr.document_checklist(ada.id)[0]
    assert item.status is DocumentStatus.VERIFIED
    assert item.reference == "scan-1"
    assert item.submitted_at == NOW
    assert item.verified_at == NOW


def test_documents_validation_and_resubmit(hr, org):
    ada = org[4]
    with pytest.raises(DuplicateError):
        hr.add_required_document("PASSPORT")
    with pytest.raises(InvalidTransitionError):
        hr.verify_document(ada.id, "passport")  # not submitted yet
    hr.submit_document(ada.id, "passport", reference="scan-1")
    hr.verify_document(ada.id, "passport")
    with pytest.raises(InvalidTransitionError):
        hr.verify_document(ada.id, "passport")
    # Same reference keeps verification; a new one drops back to submitted.
    assert hr.submit_document(ada.id, "passport", reference="scan-1").status is (
        DocumentStatus.VERIFIED
    )
    resubmitted = hr.submit_document(ada.id, "passport", reference="scan-2")
    assert resubmitted.status is DocumentStatus.SUBMITTED
    # Extra (non-required) documents are stored but not counted.
    hr.submit_document(ada.id, "diploma")
    assert hr.document_completion(ada.id) == Decimal("33.3")


def test_documents_none_required_is_100():
    plain = HR(clock=lambda: NOW)
    ada = plain.add_employee("Ada")
    assert plain.document_checklist(ada.id) == []
    assert plain.document_completion(ada.id) == Decimal("100.0")


def test_not_found_errors(hr):
    with pytest.raises(NotFoundError):
        hr.get_employee("employee-999")
    with pytest.raises(NotFoundError):
        hr.get_department("department-999")
    with pytest.raises(NotFoundError):
        hr.get_leave_type("leave-type-999")
    with pytest.raises(NotFoundError):
        hr.get_leave_request("leave-request-999")
