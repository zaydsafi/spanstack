"""Errors raised by spanstack-seo."""

from __future__ import annotations


class SeoError(Exception):
    """Base class for all SEO errors."""


class InvalidSeoError(SeoError, ValueError):
    """An SEO input (URL, rule, tag value, ...) failed validation."""
