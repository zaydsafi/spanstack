"""Errors raised by spanstack-rules."""

from __future__ import annotations


class RulesError(Exception):
    """Base class for all rules errors."""


class InvalidConditionError(RulesError, ValueError):
    """A condition definition is malformed."""


class InvalidRuleError(RulesError, ValueError):
    """A rule definition is malformed."""


class UnknownActionError(RulesError, KeyError):
    """An action name is not present in the actions registry."""


class DuplicateRuleError(RulesError, ValueError):
    """A rule name was registered twice in one engine."""
