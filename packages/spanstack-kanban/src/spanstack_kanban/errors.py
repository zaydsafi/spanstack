"""Errors raised by spanstack-kanban."""

from __future__ import annotations


class KanbanError(Exception):
    """Base class for all kanban errors."""


class InvalidKanbanError(KanbanError, ValueError):
    """A board/list/card operation failed validation."""


class UnknownBoardError(KanbanError, KeyError):
    """A board id is not present in the workspace."""


class UnknownListError(KanbanError, KeyError):
    """A list id is not present on the board."""


class UnknownCardError(KanbanError, KeyError):
    """A card id is not present on the board."""


class UnknownLabelError(KanbanError, KeyError):
    """A label id is not present on the board."""


class DuplicateLabelError(KanbanError, ValueError):
    """A label with the same (case-folded) name already exists on the board."""


class WipLimitExceededError(KanbanError):
    """Adding/moving/unarchiving a card would exceed a list's WIP limit.

    Raised before any mutation: the board is left unchanged.
    """


class ArchivedError(KanbanError, ValueError):
    """An operation targeted an archived board, list or card."""


class InvalidPositionError(KanbanError, ValueError):
    """A move/insert position (index, before/after) is invalid for the target."""
