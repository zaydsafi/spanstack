"""In-memory HR domain core: org, leave, attendance, document checklists.

Global-first: no locale, timezone, currency or workweek is assumed silently.
Datetimes must be timezone-aware, the working week is a constructor parameter
(weekday numbers, Monday=0), leave is counted in Decimal days (half days
allowed), and no holiday calendar is built in -- the host supplies explicit
day counts or its own calendar when a range spans public holidays.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from .errors import (
    DuplicateError,
    InsufficientBalanceError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_name(value: str, what: str) -> str:
    name = str(value).strip()
    if not name:
        raise ValidationError(f"{what} name must not be blank")
    return name


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _as_date(value: date, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValidationError(f"{name} must be a datetime.date (not datetime)")
    return value


def _days(value: Decimal | int | str, name: str) -> Decimal:
    if isinstance(value, (float, bool)):
        raise ValidationError(f"{name} must be Decimal/int/str, not float")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid {name}: {value!r}") from exc
    if not amount.is_finite():
        raise ValidationError(f"{name} must be finite")
    return amount


class EmploymentStatus(StrEnum):
    ACTIVE = "active"
    TERMINATED = "terminated"


class LeaveStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class DocumentStatus(StrEnum):
    MISSING = "missing"
    SUBMITTED = "submitted"
    VERIFIED = "verified"


@dataclass
class Department:
    id: str
    name: str
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class Employee:
    id: str
    name: str
    email: str | None = None
    title: str = ""
    department_id: str | None = None
    manager_id: str | None = None
    hire_date: date | None = None
    status: EmploymentStatus = EmploymentStatus.ACTIVE
    terminated_at: datetime | None = None
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class OrgNode:
    employee: Employee
    children: list[OrgNode] = field(default_factory=list)


@dataclass
class LeaveType:
    id: str
    name: str
    annual_allowance: Decimal = Decimal(0)
    accrual_per_month: Decimal | None = None  # default: annual_allowance / 12
    max_balance: Decimal | None = None  # accrual cap; grants are not capped

    @property
    def monthly_accrual(self) -> Decimal:
        if self.accrual_per_month is not None:
            return self.accrual_per_month
        return self.annual_allowance / Decimal(12)


@dataclass
class LeaveRequest:
    id: str
    employee_id: str
    leave_type_id: str
    start_date: date
    end_date: date
    days: Decimal
    reason: str = ""
    status: LeaveStatus = LeaveStatus.PENDING
    created_at: datetime | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None


@dataclass
class AttendanceRecord:
    id: str
    employee_id: str
    clock_in: datetime
    clock_out: datetime | None = None
    break_minutes: int = 0

    @property
    def is_open(self) -> bool:
        return self.clock_out is None


@dataclass
class AttendanceSummary:
    employee_id: str
    day: date
    total_hours: Decimal
    regular_hours: Decimal
    overtime_hours: Decimal
    record_count: int
    has_open_record: bool


@dataclass
class EmployeeDocument:
    employee_id: str
    document: str
    status: DocumentStatus = DocumentStatus.SUBMITTED
    reference: str | None = None
    submitted_at: datetime | None = None
    verified_at: datetime | None = None


@dataclass
class ChecklistItem:
    document: str
    status: DocumentStatus
    reference: str | None = None
    submitted_at: datetime | None = None
    verified_at: datetime | None = None


class HR:
    """Departments, employees, leave, attendance and document checklists."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        workdays: Iterable[int] = (0, 1, 2, 3, 4),
        required_documents: Iterable[str] = (),
    ) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        days = frozenset(int(d) for d in workdays)
        if not days or not days <= set(range(7)):
            raise ValidationError("workdays must be a non-empty subset of 0..6 (Mon=0)")
        self.workdays = days
        self._departments: dict[str, Department] = {}
        self._employees: dict[str, Employee] = {}
        self._leave_types: dict[str, LeaveType] = {}
        self._leave_requests: dict[str, LeaveRequest] = {}
        self._balances: dict[tuple[str, str], Decimal] = {}
        self._attendance: dict[str, AttendanceRecord] = {}
        self._required_documents: dict[str, str] = {}  # normalized -> display
        self._documents: dict[tuple[str, str], EmployeeDocument] = {}
        self._counters: dict[str, int] = {}
        for document in required_documents:
            self.add_required_document(document)

    # -- internals ---------------------------------------------------------
    def _next_id(self, prefix: str) -> str:
        self._counters[prefix] = self._counters.get(prefix, 0) + 1
        return f"{prefix}-{self._counters[prefix]}"

    def _now(self, at: datetime | None) -> datetime:
        return _require_aware(at if at is not None else self._clock(), "at")

    # -- departments -------------------------------------------------------
    def add_department(self, name: str, *, fields: dict[str, Any] | None = None) -> Department:
        clean = _clean_name(name, "department")
        if any(d.name.lower() == clean.lower() for d in self._departments.values()):
            raise DuplicateError(f"department already exists: {clean!r}")
        dept = Department(id=self._next_id("department"), name=clean, fields=dict(fields or {}))
        self._departments[dept.id] = dept
        return dept

    def get_department(self, department_id: str) -> Department:
        try:
            return self._departments[department_id]
        except KeyError:
            raise NotFoundError(f"department not found: {department_id}") from None

    def list_departments(self) -> list[Department]:
        return list(self._departments.values())

    # -- employees / org chart ---------------------------------------------
    def add_employee(
        self,
        name: str,
        *,
        email: str | None = None,
        title: str = "",
        department_id: str | None = None,
        manager_id: str | None = None,
        hire_date: date | None = None,
        fields: dict[str, Any] | None = None,
    ) -> Employee:
        clean = _clean_name(name, "employee")
        clean_email = None
        if email is not None and str(email).strip():
            clean_email = str(email).strip().lower()
            if not _EMAIL_RE.match(clean_email):
                raise ValidationError(f"invalid email: {email!r}")
            if any(e.email == clean_email for e in self._employees.values()):
                raise DuplicateError(f"employee email already exists: {clean_email}")
        if department_id is not None:
            self.get_department(department_id)
        if manager_id is not None:
            self.get_employee(manager_id)
        employee = Employee(
            id=self._next_id("employee"),
            name=clean,
            email=clean_email,
            title=str(title).strip(),
            department_id=department_id,
            manager_id=manager_id,
            hire_date=_as_date(hire_date, "hire_date") if hire_date is not None else None,
            fields=dict(fields or {}),
        )
        self._employees[employee.id] = employee
        return employee

    def get_employee(self, employee_id: str) -> Employee:
        try:
            return self._employees[employee_id]
        except KeyError:
            raise NotFoundError(f"employee not found: {employee_id}") from None

    def list_employees(
        self, *, department_id: str | None = None, include_terminated: bool = False
    ) -> list[Employee]:
        result = []
        for employee in self._employees.values():
            if not include_terminated and employee.status is EmploymentStatus.TERMINATED:
                continue
            if department_id is not None and employee.department_id != department_id:
                continue
            result.append(employee)
        return result

    def set_manager(self, employee_id: str, manager_id: str | None) -> Employee:
        employee = self.get_employee(employee_id)
        if manager_id is not None:
            self.get_employee(manager_id)
            if manager_id == employee_id:
                raise ValidationError("an employee cannot manage themselves")
            # Cycle check: walking up from the new manager must not reach us.
            seen: set[str] = set()
            cursor: str | None = manager_id
            while cursor is not None and cursor not in seen:
                if cursor == employee_id:
                    raise ValidationError("manager link would create a cycle")
                seen.add(cursor)
                cursor = self._employees[cursor].manager_id
        employee.manager_id = manager_id
        return employee

    def transfer_department(self, employee_id: str, department_id: str | None) -> Employee:
        employee = self.get_employee(employee_id)
        if department_id is not None:
            self.get_department(department_id)
        employee.department_id = department_id
        return employee

    def terminate_employee(self, employee_id: str, *, at: datetime | None = None) -> Employee:
        employee = self.get_employee(employee_id)
        if employee.status is EmploymentStatus.TERMINATED:
            raise InvalidTransitionError(f"employee already terminated: {employee_id}")
        employee.status = EmploymentStatus.TERMINATED
        employee.terminated_at = self._now(at)
        return employee

    def direct_reports(
        self, employee_id: str, *, include_terminated: bool = False
    ) -> list[Employee]:
        self.get_employee(employee_id)
        return [
            e
            for e in self._employees.values()
            if e.manager_id == employee_id
            and (include_terminated or e.status is not EmploymentStatus.TERMINATED)
        ]

    def all_reports(self, employee_id: str, *, include_terminated: bool = False) -> list[Employee]:
        """All transitive reports, breadth-first."""
        result: list[Employee] = []
        queue = self.direct_reports(employee_id, include_terminated=True)
        seen: set[str] = set()
        while queue:
            current = queue.pop(0)
            if current.id in seen:
                continue
            seen.add(current.id)
            if include_terminated or current.status is not EmploymentStatus.TERMINATED:
                result.append(current)
            queue.extend(self.direct_reports(current.id, include_terminated=True))
        return result

    def reports_chain(self, employee_id: str) -> list[Employee]:
        """Managers above the employee, immediate manager first, root last."""
        chain: list[Employee] = []
        seen = {employee_id}
        cursor = self.get_employee(employee_id).manager_id
        while cursor is not None and cursor not in seen:
            seen.add(cursor)
            manager = self._employees[cursor]
            chain.append(manager)
            cursor = manager.manager_id
        return chain

    def org_subtree(self, employee_id: str, *, include_terminated: bool = False) -> OrgNode:
        employee = self.get_employee(employee_id)
        return OrgNode(
            employee=employee,
            children=[
                self.org_subtree(e.id, include_terminated=include_terminated)
                for e in self.direct_reports(employee_id, include_terminated=include_terminated)
            ],
        )

    def org_chart(self, *, include_terminated: bool = False) -> list[OrgNode]:
        """Root nodes: active employees whose manager is absent or terminated."""
        roots = []
        for employee in self._employees.values():
            if not include_terminated and employee.status is EmploymentStatus.TERMINATED:
                continue
            manager = self._employees.get(employee.manager_id or "")
            if manager is None or (
                not include_terminated and manager.status is EmploymentStatus.TERMINATED
            ):
                roots.append(self.org_subtree(employee.id, include_terminated=include_terminated))
        return roots

    def headcount_by_department(self) -> dict[str | None, int]:
        """Active headcount per department id; ``None`` key = unassigned."""
        counts: dict[str | None, int] = {dept_id: 0 for dept_id in self._departments}
        for employee in self._employees.values():
            if employee.status is EmploymentStatus.TERMINATED:
                continue
            counts[employee.department_id] = counts.get(employee.department_id, 0) + 1
        if counts.get(None, 0) == 0:
            counts.pop(None, None)
        return counts

    def total_headcount(self) -> int:
        return sum(
            1 for e in self._employees.values() if e.status is not EmploymentStatus.TERMINATED
        )

    # -- leave -------------------------------------------------------------
    def add_leave_type(
        self,
        name: str,
        *,
        annual_allowance: Decimal | int | str = "0",
        accrual_per_month: Decimal | int | str | None = None,
        max_balance: Decimal | int | str | None = None,
    ) -> LeaveType:
        clean = _clean_name(name, "leave type")
        if any(t.name.lower() == clean.lower() for t in self._leave_types.values()):
            raise DuplicateError(f"leave type already exists: {clean!r}")
        allowance = _days(annual_allowance, "annual_allowance")
        accrual = (
            _days(accrual_per_month, "accrual_per_month") if accrual_per_month is not None else None
        )
        cap = _days(max_balance, "max_balance") if max_balance is not None else None
        if allowance < 0 or (accrual is not None and accrual < 0) or (cap is not None and cap < 0):
            raise ValidationError("leave allowance/accrual/max_balance must not be negative")
        leave_type = LeaveType(
            id=self._next_id("leave-type"),
            name=clean,
            annual_allowance=allowance,
            accrual_per_month=accrual,
            max_balance=cap,
        )
        self._leave_types[leave_type.id] = leave_type
        return leave_type

    def get_leave_type(self, leave_type_id: str) -> LeaveType:
        try:
            return self._leave_types[leave_type_id]
        except KeyError:
            raise NotFoundError(f"leave type not found: {leave_type_id}") from None

    def leave_balance(self, employee_id: str, leave_type_id: str) -> Decimal:
        self.get_employee(employee_id)
        self.get_leave_type(leave_type_id)
        return self._balances.get((employee_id, leave_type_id), Decimal(0))

    def leave_balances(self, employee_id: str) -> dict[str, Decimal]:
        self.get_employee(employee_id)
        return {t.id: self.leave_balance(employee_id, t.id) for t in self._leave_types.values()}

    def grant_leave(
        self, employee_id: str, leave_type_id: str, days: Decimal | int | str
    ) -> Decimal:
        """Add (or, with negative days, adjust) a balance; returns new balance."""
        amount = _days(days, "days")
        if amount == 0:
            raise ValidationError("grant days must not be zero")
        new_balance = self.leave_balance(employee_id, leave_type_id) + amount
        if new_balance < 0:
            raise ValidationError("leave balance must not go negative")
        self._balances[(employee_id, leave_type_id)] = new_balance
        return new_balance

    def accrue_leave(self, employee_id: str, leave_type_id: str, *, months: int = 1) -> Decimal:
        """Accrue ``months`` of the type's monthly rate, capped at max_balance."""
        if not isinstance(months, int) or isinstance(months, bool) or months <= 0:
            raise ValidationError("months must be a positive integer")
        leave_type = self.get_leave_type(leave_type_id)
        new_balance = self.leave_balance(employee_id, leave_type_id)
        new_balance += leave_type.monthly_accrual * months
        if leave_type.max_balance is not None:
            new_balance = min(new_balance, leave_type.max_balance)
        self._balances[(employee_id, leave_type_id)] = new_balance
        return new_balance

    def accrue_all(self, leave_type_id: str, *, months: int = 1) -> dict[str, Decimal]:
        """Accrue for every active employee; returns {employee_id: balance}."""
        self.get_leave_type(leave_type_id)
        return {
            e.id: self.accrue_leave(e.id, leave_type_id, months=months)
            for e in self.list_employees()
        }

    def business_days(self, start: date, end: date) -> int:
        """Configured-workday count in the inclusive range (no holidays)."""
        start = _as_date(start, "start_date")
        end = _as_date(end, "end_date")
        if end < start:
            raise ValidationError("end_date must not be before start_date")
        count = 0
        cursor = start
        while cursor <= end:
            if cursor.weekday() in self.workdays:
                count += 1
            cursor += timedelta(days=1)
        return count

    def _overlapping(
        self, employee_id: str, start: date, end: date, statuses: set[LeaveStatus]
    ) -> list[LeaveRequest]:
        return [
            r
            for r in self._leave_requests.values()
            if r.employee_id == employee_id
            and r.status in statuses
            and r.start_date <= end
            and start <= r.end_date
        ]

    def request_leave(
        self,
        employee_id: str,
        leave_type_id: str,
        start_date: date,
        end_date: date,
        *,
        reason: str = "",
        days: Decimal | int | str | None = None,
        at: datetime | None = None,
    ) -> LeaveRequest:
        """Create a pending request.

        ``days`` defaults to the workday count in the range; pass it
        explicitly for half days or ranges spanning public holidays.
        Overlap with a pending/approved request raises. Balance is checked
        at approval time, not here.
        """
        employee = self.get_employee(employee_id)
        if employee.status is EmploymentStatus.TERMINATED:
            raise InvalidTransitionError("terminated employees cannot request leave")
        self.get_leave_type(leave_type_id)
        start = _as_date(start_date, "start_date")
        end = _as_date(end_date, "end_date")
        if end < start:
            raise ValidationError("end_date must not be before start_date")
        amount = (
            _days(days, "days") if days is not None else Decimal(self.business_days(start, end))
        )
        if amount <= 0:
            raise ValidationError("leave days must be positive (range has no workdays?)")
        if self._overlapping(employee_id, start, end, {LeaveStatus.PENDING, LeaveStatus.APPROVED}):
            raise ValidationError("leave overlaps an existing pending/approved request")
        request = LeaveRequest(
            id=self._next_id("leave-request"),
            employee_id=employee_id,
            leave_type_id=leave_type_id,
            start_date=start,
            end_date=end,
            days=amount,
            reason=str(reason).strip(),
            created_at=self._now(at),
        )
        self._leave_requests[request.id] = request
        return request

    def get_leave_request(self, request_id: str) -> LeaveRequest:
        try:
            return self._leave_requests[request_id]
        except KeyError:
            raise NotFoundError(f"leave request not found: {request_id}") from None

    def list_leave_requests(
        self,
        *,
        employee_id: str | None = None,
        status: LeaveStatus | None = None,
    ) -> list[LeaveRequest]:
        return [
            r
            for r in self._leave_requests.values()
            if (employee_id is None or r.employee_id == employee_id)
            and (status is None or r.status is status)
        ]

    def _decide(self, request: LeaveRequest, by: str | None, at: datetime | None) -> None:
        if by is not None:
            self.get_employee(by)
        request.decided_by = by
        request.decided_at = self._now(at)

    def approve_leave(
        self, request_id: str, *, approver_id: str | None = None, at: datetime | None = None
    ) -> LeaveRequest:
        request = self.get_leave_request(request_id)
        if request.status is not LeaveStatus.PENDING:
            raise InvalidTransitionError(f"leave request is not pending: {request.status}")
        if self._overlapping(
            request.employee_id, request.start_date, request.end_date, {LeaveStatus.APPROVED}
        ):
            raise ValidationError("leave overlaps an approved request")
        balance = self.leave_balance(request.employee_id, request.leave_type_id)
        if balance < request.days:
            raise InsufficientBalanceError(
                f"leave balance {balance} is below requested {request.days} days"
            )
        self._balances[(request.employee_id, request.leave_type_id)] = balance - request.days
        request.status = LeaveStatus.APPROVED
        self._decide(request, approver_id, at)
        return request

    def reject_leave(
        self, request_id: str, *, approver_id: str | None = None, at: datetime | None = None
    ) -> LeaveRequest:
        request = self.get_leave_request(request_id)
        if request.status is not LeaveStatus.PENDING:
            raise InvalidTransitionError(f"leave request is not pending: {request.status}")
        request.status = LeaveStatus.REJECTED
        self._decide(request, approver_id, at)
        return request

    def cancel_leave(self, request_id: str, *, at: datetime | None = None) -> LeaveRequest:
        """Cancel a pending or approved request; approved days are refunded."""
        request = self.get_leave_request(request_id)
        if request.status not in (LeaveStatus.PENDING, LeaveStatus.APPROVED):
            raise InvalidTransitionError(f"leave request cannot be cancelled: {request.status}")
        if request.status is LeaveStatus.APPROVED:
            key = (request.employee_id, request.leave_type_id)
            self._balances[key] = self._balances.get(key, Decimal(0)) + request.days
        request.status = LeaveStatus.CANCELLED
        self._decide(request, request.decided_by, at)
        return request

    # -- attendance --------------------------------------------------------
    def open_attendance(self, employee_id: str) -> AttendanceRecord | None:
        self.get_employee(employee_id)
        for record in self._attendance.values():
            if record.employee_id == employee_id and record.is_open:
                return record
        return None

    def clock_in(self, employee_id: str, *, at: datetime | None = None) -> AttendanceRecord:
        employee = self.get_employee(employee_id)
        if employee.status is EmploymentStatus.TERMINATED:
            raise InvalidTransitionError("terminated employees cannot clock in")
        if self.open_attendance(employee_id) is not None:
            raise InvalidTransitionError("employee is already clocked in")
        record = AttendanceRecord(
            id=self._next_id("attendance"), employee_id=employee_id, clock_in=self._now(at)
        )
        self._attendance[record.id] = record
        return record

    def clock_out(
        self, employee_id: str, *, at: datetime | None = None, break_minutes: int = 0
    ) -> AttendanceRecord:
        record = self.open_attendance(employee_id)
        if record is None:
            raise InvalidTransitionError("employee is not clocked in")
        out = self._now(at)
        if out <= record.clock_in:
            raise ValidationError("clock_out must be after clock_in")
        if (
            not isinstance(break_minutes, int)
            or isinstance(break_minutes, bool)
            or break_minutes < 0
        ):
            raise ValidationError("break_minutes must be a non-negative integer")
        if timedelta(minutes=break_minutes) >= out - record.clock_in:
            raise ValidationError("break_minutes must be shorter than the shift")
        record.clock_out = out
        record.break_minutes = break_minutes
        return record

    def attendance_on(self, employee_id: str, day: date) -> list[AttendanceRecord]:
        """Records whose clock-in falls on ``day`` in the record's own timezone."""
        self.get_employee(employee_id)
        day = _as_date(day, "day")
        return [
            r
            for r in self._attendance.values()
            if r.employee_id == employee_id and r.clock_in.date() == day
        ]

    def daily_hours(self, employee_id: str, day: date, *, now: datetime | None = None) -> Decimal:
        """Worked hours that day (breaks excluded), 2dp Decimal.

        An open record counts up to ``now`` (or the injected clock).
        Overnight shifts count entirely on their clock-in day.
        """
        total_seconds = Decimal(0)
        for record in self.attendance_on(employee_id, day):
            end = record.clock_out if record.clock_out is not None else self._now(now)
            seconds = Decimal(str((end - record.clock_in).total_seconds()))
            seconds -= Decimal(record.break_minutes * 60)
            total_seconds += max(seconds, Decimal(0))
        hours = total_seconds / Decimal(3600)
        return hours.quantize(Decimal("0.01"))

    def daily_summary(
        self,
        employee_id: str,
        day: date,
        *,
        standard_hours: Decimal | int | str = "8",
        now: datetime | None = None,
    ) -> AttendanceSummary:
        standard = _days(standard_hours, "standard_hours")
        if standard < 0:
            raise ValidationError("standard_hours must not be negative")
        records = self.attendance_on(employee_id, day)
        total = self.daily_hours(employee_id, day, now=now)
        regular = min(total, standard)
        return AttendanceSummary(
            employee_id=employee_id,
            day=_as_date(day, "day"),
            total_hours=total,
            regular_hours=regular,
            overtime_hours=total - regular,
            record_count=len(records),
            has_open_record=any(r.is_open for r in records),
        )

    # -- documents ---------------------------------------------------------
    def add_required_document(self, name: str) -> str:
        clean = _clean_name(name, "document")
        key = clean.lower()
        if key in self._required_documents:
            raise DuplicateError(f"required document already exists: {clean!r}")
        self._required_documents[key] = clean
        return clean

    def required_documents(self) -> list[str]:
        return list(self._required_documents.values())

    def submit_document(
        self,
        employee_id: str,
        document: str,
        *,
        reference: str | None = None,
        at: datetime | None = None,
    ) -> EmployeeDocument:
        """Record a submitted document (required or extra). Re-submitting a
        verified document keeps it verified only if the reference is unchanged."""
        self.get_employee(employee_id)
        clean = _clean_name(document, "document")
        key = (employee_id, clean.lower())
        existing = self._documents.get(key)
        if (
            existing is not None
            and existing.status is DocumentStatus.VERIFIED
            and (reference is None or reference == existing.reference)
        ):
            return existing
        record = EmployeeDocument(
            employee_id=employee_id,
            document=self._required_documents.get(clean.lower(), clean),
            status=DocumentStatus.SUBMITTED,
            reference=reference,
            submitted_at=self._now(at),
        )
        self._documents[key] = record
        return record

    def verify_document(
        self, employee_id: str, document: str, *, at: datetime | None = None
    ) -> EmployeeDocument:
        self.get_employee(employee_id)
        clean = _clean_name(document, "document")
        record = self._documents.get((employee_id, clean.lower()))
        if record is None:
            raise InvalidTransitionError("document has not been submitted")
        if record.status is DocumentStatus.VERIFIED:
            raise InvalidTransitionError("document is already verified")
        record.status = DocumentStatus.VERIFIED
        record.verified_at = self._now(at)
        return record

    def document_checklist(self, employee_id: str) -> list[ChecklistItem]:
        self.get_employee(employee_id)
        items = []
        for key, display in self._required_documents.items():
            record = self._documents.get((employee_id, key))
            if record is None:
                items.append(ChecklistItem(document=display, status=DocumentStatus.MISSING))
            else:
                items.append(
                    ChecklistItem(
                        document=display,
                        status=record.status,
                        reference=record.reference,
                        submitted_at=record.submitted_at,
                        verified_at=record.verified_at,
                    )
                )
        return items

    def document_completion(self, employee_id: str) -> Decimal:
        """Percent of required documents submitted or verified (0-100, 1dp).

        100 when no documents are required.
        """
        checklist = self.document_checklist(employee_id)
        if not checklist:
            return Decimal("100.0")
        done = sum(1 for item in checklist if item.status is not DocumentStatus.MISSING)
        percent = Decimal(done) * Decimal(100) / Decimal(len(checklist))
        return percent.quantize(Decimal("0.1"))
