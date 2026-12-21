"""Spanstack Revisions: model versioning, diffs, restore, blame, retention."""

from spanstack_revisions.core import (
    BlameEntry,
    Diff,
    FieldChange,
    FieldHistoryEntry,
    PruneResult,
    RetentionPolicy,
    Revisions,
    diff_records,
    text_diff,
)
from spanstack_revisions.models import (
    MISSING,
    Revision,
    RevisionError,
    RevisionNotFoundError,
    ensure_utc,
)
from spanstack_revisions.store import (
    InMemoryRevisionStore,
    RevisionStore,
    SQLiteRevisionStore,
)

__version__ = "0.19.0-alpha"

__all__ = [
    "MISSING",
    "BlameEntry",
    "Diff",
    "FieldChange",
    "FieldHistoryEntry",
    "InMemoryRevisionStore",
    "PruneResult",
    "RetentionPolicy",
    "Revision",
    "RevisionError",
    "RevisionNotFoundError",
    "RevisionStore",
    "Revisions",
    "SQLiteRevisionStore",
    "__version__",
    "diff_records",
    "ensure_utc",
    "text_diff",
]
