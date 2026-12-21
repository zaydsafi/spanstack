"""Spanstack Helpdesk: tickets, SLA timers, assignment, canned replies, CSAT."""

from spanstack_helpdesk.core import (
    DEFAULT_SLA,
    AssignmentError,
    CannedReply,
    CsatSummary,
    Helpdesk,
    HelpdeskError,
    InvalidTransitionError,
    Message,
    NotFoundError,
    Priority,
    SlaPolicy,
    SlaStatus,
    TemplateError,
    Ticket,
    TicketStatus,
    ValidationError,
    Visibility,
)
from spanstack_helpdesk.store import SqliteHelpdeskStore

__version__ = "0.20.0-alpha"

__all__ = [
    "DEFAULT_SLA",
    "AssignmentError",
    "CannedReply",
    "CsatSummary",
    "Helpdesk",
    "HelpdeskError",
    "InvalidTransitionError",
    "Message",
    "NotFoundError",
    "Priority",
    "SlaPolicy",
    "SlaStatus",
    "SqliteHelpdeskStore",
    "TemplateError",
    "Ticket",
    "TicketStatus",
    "ValidationError",
    "Visibility",
    "__version__",
]
