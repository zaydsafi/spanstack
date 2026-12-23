"""Spanstack CRM: contacts, companies, deals pipeline, activities, scoring."""

from .crm import (
    CRM,
    DEFAULT_STAGES,
    Activity,
    Company,
    Contact,
    Deal,
    DealEvent,
    DealStatus,
    ImportReport,
    ImportStrategy,
    LeadScorer,
    Note,
    ScoreContribution,
    ScoreResult,
    ScoringRule,
    normalize_email,
    normalize_phone,
)
from .errors import (
    CrmError,
    DuplicateError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)

__version__ = "0.25.0-alpha"

__all__ = [
    "CRM",
    "DEFAULT_STAGES",
    "Activity",
    "Company",
    "Contact",
    "CrmError",
    "Deal",
    "DealEvent",
    "DealStatus",
    "DuplicateError",
    "ImportReport",
    "ImportStrategy",
    "InvalidTransitionError",
    "LeadScorer",
    "NotFoundError",
    "Note",
    "ScoreContribution",
    "ScoreResult",
    "ScoringRule",
    "ValidationError",
    "__version__",
    "normalize_email",
    "normalize_phone",
]
