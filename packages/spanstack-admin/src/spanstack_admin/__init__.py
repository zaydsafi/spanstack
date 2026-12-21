"""Spanstack Admin: model-driven CRUD admin over dict-record repositories."""

from spanstack_admin.audit import AuditEntry, AuditStore, InMemoryAuditStore
from spanstack_admin.repository import (
    InMemoryRepository,
    Record,
    Repository,
    SQLiteRepository,
)
from spanstack_admin.resource import (
    PERMISSION_ACTIONS,
    AdminError,
    AdminField,
    AdminNotFound,
    AdminPermissionDenied,
    AdminResource,
    BulkAction,
    FilterSpec,
    PermissionCallback,
)
from spanstack_admin.site import (
    AdminSite,
    DashboardData,
    ListPage,
    Widget,
    mount_admin,
)

__version__ = "0.19.0-alpha"

__all__ = [
    "PERMISSION_ACTIONS",
    "AdminError",
    "AdminField",
    "AdminNotFound",
    "AdminPermissionDenied",
    "AdminResource",
    "AdminSite",
    "AuditEntry",
    "AuditStore",
    "BulkAction",
    "DashboardData",
    "FilterSpec",
    "InMemoryAuditStore",
    "InMemoryRepository",
    "ListPage",
    "PermissionCallback",
    "Record",
    "Repository",
    "SQLiteRepository",
    "Widget",
    "__version__",
    "mount_admin",
]
