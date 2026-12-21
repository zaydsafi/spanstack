"""Errors raised by spanstack-surveys."""

from __future__ import annotations


class SurveyError(Exception):
    """Base class for all survey errors."""


class InvalidSurveyError(SurveyError, ValueError):
    """A survey, poll or question definition failed validation."""


class DuplicateSurveyError(SurveyError, ValueError):
    """A survey id is already registered."""


class SurveyNotFoundError(SurveyError, KeyError):
    """No survey exists for the requested id."""


class SurveyClosedError(SurveyError):
    """The survey is not open at the supplied time."""


class InvalidResponseError(SurveyError, ValueError):
    """A response failed validation against the survey definition."""


class InvalidTokenError(SurveyError, ValueError):
    """A response token is missing, unknown or already used."""
