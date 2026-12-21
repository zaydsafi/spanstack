"""Errors raised by spanstack-wiki."""

from __future__ import annotations


class WikiError(Exception):
    """Base class for all wiki errors."""


class InvalidPageError(WikiError, ValueError):
    """A page, slug or title failed validation."""


class DuplicatePageError(WikiError, ValueError):
    """A slug is already used by another page."""


class PageNotFoundError(WikiError, KeyError):
    """No page exists for the requested slug."""


class RevisionNotFoundError(WikiError, KeyError):
    """No revision exists for the requested page/number."""


class PermissionDeniedError(WikiError, PermissionError):
    """The actor's role does not allow this operation on this page."""
