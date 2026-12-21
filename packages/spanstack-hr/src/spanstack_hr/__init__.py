"""Spanstack HR: departments, employees/org chart, leave, attendance, documents."""

from .errors import (
    DuplicateError,
    HrError,
    InsufficientBalanceError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)
from .hr import (
    HR,
    AttendanceRecord,
    AttendanceSummary,
    ChecklistItem,
    Department,
    DocumentStatus,
    Employee,
    EmployeeDocument,
    EmploymentStatus,
    LeaveRequest,
    LeaveStatus,
    LeaveType,
    OrgNode,
)

__version__ = "0.24.0-alpha"

__all__ = [
    "HR",
    "AttendanceRecord",
    "AttendanceSummary",
    "ChecklistItem",
    "Department",
    "DocumentStatus",
    "DuplicateError",
    "Employee",
    "EmployeeDocument",
    "EmploymentStatus",
    "HrError",
    "InsufficientBalanceError",
    "InvalidTransitionError",
    "LeaveRequest",
    "LeaveStatus",
    "LeaveType",
    "NotFoundError",
    "OrgNode",
    "ValidationError",
    "__version__",
]
