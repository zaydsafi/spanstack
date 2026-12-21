# Visual service/model errors: carry an HTTP status for the API layer.
from __future__ import annotations


class VisualError(Exception):
    """An error the Studio API returns as ``{"error": message}``."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
