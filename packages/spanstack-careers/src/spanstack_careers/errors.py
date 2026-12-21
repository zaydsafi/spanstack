"""Errors raised by spanstack-careers."""

from __future__ import annotations


class CareersError(Exception):
    """Base class for all careers errors."""


class ValidationError(CareersError, ValueError):
    """Input failed validation (salary/currency/resume/deadline/...)."""


class NotFoundError(CareersError, KeyError):
    """A referenced company/job/application/alert does not exist."""


class DuplicateError(CareersError, ValueError):
    """The candidate already has a live application for this job."""


class InvalidTransitionError(CareersError, ValueError):
    """A job/application state transition is not allowed from this state."""
