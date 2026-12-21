"""Errors raised by spanstack-forum."""

from __future__ import annotations


class ForumError(Exception):
    """Base class for all forum errors."""


class ValidationError(ForumError, ValueError):
    """Input failed validation (empty title/body, bad role, bad config)."""


class NotFoundError(ForumError, KeyError):
    """A referenced category/board/thread/post does not exist."""


class PermissionDeniedError(ForumError, PermissionError):
    """The supplied role may not perform this action."""


class ThreadLockedError(ForumError, ValueError):
    """A post was attempted on a locked thread."""


class DeletedError(ForumError, ValueError):
    """An action was attempted on a soft-deleted thread or post."""
