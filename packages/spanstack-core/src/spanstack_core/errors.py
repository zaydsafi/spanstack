# Core error types.
from __future__ import annotations


class SpanstackError(Exception):
    """Base class for all Spanstack framework errors."""


class ConfigurationError(SpanstackError):
    """Raised for invalid or missing configuration."""


class CircularDependencyError(SpanstackError):
    """Raised when DI resolution detects a dependency cycle."""

    def __init__(self, chain: list[str]) -> None:
        self.chain = chain
        super().__init__("Circular dependency detected: " + " -> ".join(chain))
