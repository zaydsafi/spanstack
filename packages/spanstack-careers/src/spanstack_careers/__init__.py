"""Spanstack careers: companies, job posts, applications pipeline, alerts."""

from .careers import (
    DEFAULT_MAX_RESUME_BYTES,
    DEFAULT_RESUME_TYPES,
    PIPELINE,
    TERMINAL_STAGES,
    Application,
    Careers,
    Company,
    Job,
    JobAlert,
    JobStatus,
    ResumeMeta,
    Stage,
    StageEvent,
)
from .errors import (
    CareersError,
    DuplicateError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)

__version__ = "0.24.0-alpha"

__all__ = [
    "DEFAULT_MAX_RESUME_BYTES",
    "DEFAULT_RESUME_TYPES",
    "PIPELINE",
    "TERMINAL_STAGES",
    "Application",
    "Careers",
    "CareersError",
    "Company",
    "DuplicateError",
    "InvalidTransitionError",
    "Job",
    "JobAlert",
    "JobStatus",
    "NotFoundError",
    "ResumeMeta",
    "Stage",
    "StageEvent",
    "ValidationError",
    "__version__",
]
