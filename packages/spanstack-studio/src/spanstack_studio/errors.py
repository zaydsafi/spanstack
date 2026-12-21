# Studio service errors: carry an HTTP status for the API layer.
from __future__ import annotations


class StudioError(Exception):
    """An error the API returns as ``{"error": message}`` with ``status``."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
