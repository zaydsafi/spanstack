"""Errors raised by spanstack-experiments."""


class ExperimentError(Exception):
    """Base class for experiment/flag errors."""


class InvalidExperimentError(ExperimentError, ValueError):
    """An experiment, flag, rule or statistic input is invalid."""


class UnknownExperimentError(ExperimentError, KeyError):
    """No experiment/flag is registered under that key."""
