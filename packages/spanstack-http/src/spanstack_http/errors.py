# HTTP error type shared by the HTTP, routing and core packages.
from __future__ import annotations


class HTTPException(Exception):
    """An error that maps directly onto an HTTP response."""

    def __init__(
        self,
        status_code: int,
        detail: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail or f"HTTP {status_code}")
        self.status_code = status_code
        self.detail = detail
        self.headers = headers or {}
