"""Errors raised by spanstack-reviews."""

from __future__ import annotations


class ReviewsError(Exception):
    """Base class for all reviews errors."""


class InvalidReviewError(ReviewsError, ValueError):
    """A review, vote, report or configuration value failed validation."""


class InvalidRatingError(InvalidReviewError):
    """A rating is outside 1-5 or not an allowed step (whole / half stars)."""


class UnknownReviewError(ReviewsError, KeyError):
    """A review id is not present in the store."""


class UnknownReportError(ReviewsError, KeyError):
    """An abuse-report id is not present in the store."""


class SelfVoteError(InvalidReviewError):
    """A user tried to vote their own review helpful."""


class DuplicateReportError(InvalidReviewError):
    """The user already has an open abuse report on this review."""


class InvalidModerationError(InvalidReviewError):
    """A moderation/report-resolution transition is not allowed from this state."""
