"""ORM exception types."""

from __future__ import annotations

__all__ = ["MassAssignmentError", "ModelNotFoundError", "OrmError", "StaleModelError"]


class OrmError(Exception):
    """Base class for all ORM errors."""


class ModelNotFoundError(OrmError):
    """Raised by ``find_or_fail``/``refresh`` when no row exists."""


class MassAssignmentError(OrmError):
    """Raised when a non-fillable (or unknown) key is mass-assigned."""


class StaleModelError(OrmError):
    """Raised when optimistic locking detects a concurrent update."""
