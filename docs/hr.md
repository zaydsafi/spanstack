# HR (`spanstack-hr`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

HR domain core for Spanstack: departments, employees with manager links
(org-chart tree, reports chain, cycle prevention), leave types with
balances/accrual/requests, attendance clock in/out with daily hours and
overtime, and a per-employee required-documents checklist.
Stdlib only; no network, no persistence.

Global-first: no locale, timezone or holiday calendar is assumed.
Datetimes must be timezone-aware, the working week is a constructor
parameter (`workdays`, Monday=0, default Mon-Fri), leave is counted in
Decimal days (half days allowed), and ranges spanning public holidays
take an explicit `days=` count from the host's own calendar.

```python
from datetime import UTC, date, datetime
from spanstack_hr import HR

hr = HR(required_documents=["passport", "contract"])
eng = hr.add_department("Engineering")
boss = hr.add_employee("Boss", department_id=eng.id)
ada = hr.add_employee("Ada", department_id=eng.id, manager_id=boss.id)

annual = hr.add_leave_type("Annual", annual_allowance="24")
hr.grant_leave(ada.id, annual.id, "10")
request = hr.request_leave(ada.id, annual.id, date(2026, 2, 2), date(2026, 2, 6))
hr.approve_leave(request.id, approver_id=boss.id)  # balance 10 -> 5
hr.accrue_leave(ada.id, annual.id, months=1)  # +24/12 = +2

hr.clock_in(ada.id, at=datetime(2026, 1, 5, 9, 0, tzinfo=UTC))
hr.clock_out(ada.id, at=datetime(2026, 1, 5, 18, 30, tzinfo=UTC), break_minutes=30)
hr.daily_summary(ada.id, date(2026, 1, 5))  # 9.00 total, 1.00 overtime

hr.submit_document(ada.id, "passport", reference="scan-1")
hr.document_completion(ada.id)  # Decimal("50.0")
hr.org_chart()  # [OrgNode(boss, [ada])]
hr.headcount_by_department()  # {eng.id: 2}
```

## Pieces

- `HR(clock=..., workdays=..., required_documents=...)`: injected clock for
  created/decided/submitted timestamps; every `at=`/`now=` must be aware.
- Employees: unique normalized email when given, department/manager must
  exist. `set_manager` rejects self-management and cycles.
  `direct_reports` / `all_reports` (transitive, breadth-first) /
  `reports_chain` (immediate manager first) / `org_subtree` / `org_chart`
  (roots = no manager, or manager terminated). Terminated employees are
  excluded from headcount, listings and the org chart by default.
- Leave: `add_leave_type(annual_allowance, accrual_per_month, max_balance)`
  (monthly accrual defaults to allowance/12). `grant_leave` adjusts a
  balance (never below zero); `accrue_leave`/`accrue_all` add accrual,
  capped at `max_balance`. `request_leave` counts configured workdays in
  the inclusive range unless `days=` is passed, and rejects overlap with
  pending/approved requests. Balance is checked and deducted at
  `approve_leave`; `reject_leave` leaves it untouched; cancelling an
  approved request refunds the days.
- Attendance: one open record per employee; double clock-in and
  clock-out-without-in raise. `daily_hours` excludes breaks, counts an
  open record up to now, and attributes an overnight shift entirely to
  its clock-in day (in the timestamp's own timezone).
  `daily_summary(standard_hours=...)` splits regular/overtime.
- Documents: `add_required_document`, `submit_document` (reference is an
  opaque host string), `verify_document`, `document_checklist`,
  `document_completion` (submitted-or-verified percent, 1dp; 100 when
  nothing is required). Re-submitting a verified document with a new
  reference drops it back to submitted.

## Honest limits

- In-memory, single-process domain core: no database, no auth/permissions
  (any caller can approve leave or verify documents), no payroll, no
  notifications, no UI. The host owns persistence, identity,
  authorization, file storage for documents, and backups.
- No holiday calendar, no jurisdiction-specific leave rules (carry-over
  expiry, pro-rating, sick-note rules), no shift scheduling/rostering,
  no overtime pay calculation — only hours arithmetic.
- Attendance is naive clock events: no geofencing, biometrics, rounding
  rules or tamper evidence; day attribution follows the clock-in
  timestamp's timezone and overnight shifts are not split.
- IDs are process-local sequences (`employee-1`, ...); hosts that persist
  must map or replace them.
