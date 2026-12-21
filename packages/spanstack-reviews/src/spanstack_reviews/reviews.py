"""Reviews: ratings, helpful votes, moderation, aggregates, abuse reports.

Global-first: item/user ids and text are arbitrary Unicode strings, profanity
matching is case-folded word matching over a caller-supplied list (no baked-in
language), and every timestamp is injected (timezone-aware) -- nothing reads
the wall clock or a locale.

One review per user per item: re-submitting updates that review in place
(same id, helpful votes and reports kept, moderation re-run). Only approved
reviews count toward aggregates and default listings.
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from statistics import median
from typing import Any

from .errors import (
    DuplicateReportError,
    InvalidModerationError,
    InvalidRatingError,
    InvalidReviewError,
    SelfVoteError,
    UnknownReportError,
    UnknownReviewError,
)

_LINK_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
SORTS = ("helpful", "newest", "oldest", "highest", "lowest")


class ReviewStatus(Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ReportStatus(Enum):
    OPEN = "open"
    RESOLVED_DISMISSED = "resolved_dismissed"
    RESOLVED_UPHELD = "resolved_upheld"


def _require_id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidReviewError(f"{what} must be a non-empty string id, got {value!r}")
    return value


def _check_moment(value: Any, what: str = "now") -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise InvalidReviewError(f"{what} must be a timezone-aware datetime or None")
    return value


@dataclass
class Review:
    id: str
    item_id: str
    user_id: str
    rating: float
    title: str = ""
    body: str = ""
    verified_purchase: bool = False
    status: ReviewStatus = ReviewStatus.PENDING
    flagged: bool = False
    flag_reasons: tuple[str, ...] = ()
    helpful_voters: set[str] = field(default_factory=set)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    edit_count: int = 0
    moderation_reason: str = ""

    @property
    def helpful_count(self) -> int:
        return len(self.helpful_voters)


@dataclass
class AbuseReport:
    id: str
    review_id: str
    reporter_id: str
    reason: str
    status: ReportStatus = ReportStatus.OPEN
    created_at: datetime | None = None
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    resolution_note: str = ""


@dataclass(frozen=True)
class ReviewStats:
    item_id: str
    count: int  # approved reviews only
    average: float | None  # None when count == 0
    median: float | None
    distribution: dict[float, int]  # exact rating -> count (4.5 stays 4.5)
    star_distribution: dict[int, int]  # 1..5 buckets, half stars floor (4.5 -> 4)
    verified_count: int
    verified_average: float | None
    helpful_total: int
    bayesian_average: float
    pending_count: int
    rejected_count: int


class ReviewStore:
    """In-memory review store with configurable moderation rules.

    ``allow_half_stars`` permits 0.5 steps; otherwise whole stars only.
    ``profanity`` is a caller-supplied iterable of words/phrases matched
    case-folded on word boundaries in title+body. More than ``max_links``
    links (http://, https://, www.) also flags. A flagged review is always
    held ``pending``; unflagged reviews are approved immediately only when
    ``auto_approve`` is true, otherwise they wait for a moderator.
    """

    def __init__(
        self,
        *,
        allow_half_stars: bool = False,
        auto_approve: bool = False,
        profanity: Any = (),
        max_links: int = 0,
        prior_mean: float = 3.5,
        prior_weight: float = 10.0,
    ) -> None:
        if isinstance(max_links, bool) or not isinstance(max_links, int) or max_links < 0:
            raise InvalidReviewError(f"max_links must be an int >= 0, got {max_links!r}")
        if not 1.0 <= prior_mean <= 5.0 or not math.isfinite(prior_mean):
            raise InvalidReviewError(f"prior_mean must be within 1..5, got {prior_mean!r}")
        if prior_weight < 0 or not math.isfinite(prior_weight):
            raise InvalidReviewError(f"prior_weight must be finite and >= 0, got {prior_weight!r}")
        self.allow_half_stars = bool(allow_half_stars)
        self.auto_approve = bool(auto_approve)
        self.profanity = tuple(
            word.strip().casefold() for word in profanity if isinstance(word, str) and word.strip()
        )
        self.max_links = max_links
        self.prior_mean = float(prior_mean)
        self.prior_weight = float(prior_weight)
        self._reviews: dict[str, Review] = {}
        self._by_user_item: dict[tuple[str, str], str] = {}
        self._reports: dict[str, AbuseReport] = {}
        self._counters: Counter[str] = Counter()
        self._lock = threading.RLock()

    # -- internals ---------------------------------------------------------
    def _next_id(self, prefix: str) -> str:
        self._counters[prefix] += 1
        return f"{prefix}-{self._counters[prefix]}"

    def _validate_rating(self, rating: Any) -> float:
        if isinstance(rating, bool) or rating is None:
            raise InvalidRatingError(f"rating must be a number 1..5, got {rating!r}")
        try:
            value = float(Decimal(str(rating))) if isinstance(rating, str) else float(rating)
        except (TypeError, ValueError, InvalidOperation):
            raise InvalidRatingError(f"rating must be a number 1..5, got {rating!r}") from None
        if not math.isfinite(value) or not 1.0 <= value <= 5.0:
            raise InvalidRatingError(f"rating must be within 1..5, got {rating!r}")
        step = 0.5 if self.allow_half_stars else 1.0
        if abs(value / step - round(value / step)) > 1e-9:
            kind = "whole or half stars" if self.allow_half_stars else "whole stars"
            raise InvalidRatingError(f"rating must be {kind}, got {rating!r}")
        return round(value / step) * step

    def _flag_reasons(self, title: str, body: str) -> tuple[str, ...]:
        text = f"{title}\n{body}"
        reasons: list[str] = []
        folded = text.casefold()
        for word in self.profanity:
            if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", folded):
                reasons.append(f"profanity:{word}")
        links = len(_LINK_RE.findall(text))
        if links > self.max_links:
            reasons.append(f"links:{links}>{self.max_links}")
        return tuple(reasons)

    def _apply_moderation(self, review: Review) -> None:
        review.flag_reasons = self._flag_reasons(review.title, review.body)
        review.flagged = bool(review.flag_reasons)
        review.status = (
            ReviewStatus.APPROVED
            if self.auto_approve and not review.flagged
            else ReviewStatus.PENDING
        )
        review.moderation_reason = ""

    # -- submit / update ---------------------------------------------------
    def submit(
        self,
        item_id: str,
        user_id: str,
        rating: Any,
        *,
        title: str = "",
        body: str = "",
        verified_purchase: bool = False,
        now: datetime | None = None,
    ) -> Review:
        """Create the user's review of an item, or update it if one exists.

        An update keeps the review id, helpful votes and abuse reports,
        increments ``edit_count`` and re-runs auto-flag/moderation, so an
        edited review may drop back to pending.
        """
        with self._lock:
            item = _require_id(item_id, "item_id")
            user = _require_id(user_id, "user_id")
            value = self._validate_rating(rating)
            if not isinstance(title, str) or not isinstance(body, str):
                raise InvalidReviewError("title and body must be strings")
            moment = _check_moment(now)
            existing_id = self._by_user_item.get((user, item))
            if existing_id is not None:
                review = self._reviews[existing_id]
                review.rating = value
                review.title = title.strip()
                review.body = body.strip()
                review.verified_purchase = bool(verified_purchase)
                review.edit_count += 1
                review.updated_at = moment or review.updated_at
                self._apply_moderation(review)
                return review
            review = Review(
                id=self._next_id("review"),
                item_id=item,
                user_id=user,
                rating=value,
                title=title.strip(),
                body=body.strip(),
                verified_purchase=bool(verified_purchase),
                created_at=moment,
                updated_at=moment,
            )
            self._apply_moderation(review)
            self._reviews[review.id] = review
            self._by_user_item[(user, item)] = review.id
            return review

    # Explicit alias: updating is the same one-per-user-per-item operation.
    update = submit

    def get_review(self, review_id: str) -> Review:
        try:
            return self._reviews[review_id]
        except KeyError:
            raise UnknownReviewError(review_id) from None

    def review_for(self, item_id: str, user_id: str) -> Review | None:
        review_id = self._by_user_item.get((user_id, item_id))
        return self._reviews[review_id] if review_id else None

    # -- helpful votes -----------------------------------------------------
    def vote_helpful(self, review_id: str, user_id: str) -> bool:
        """Toggle one user's helpful vote. Returns True if now voted.

        One vote per user; voting again removes it. Authors cannot vote
        their own review. Only approved reviews can receive votes.
        """
        with self._lock:
            review = self.get_review(review_id)
            user = _require_id(user_id, "user_id")
            if user == review.user_id:
                raise SelfVoteError("authors cannot vote their own review helpful")
            if review.status is not ReviewStatus.APPROVED:
                raise InvalidReviewError(f"review {review_id!r} is not approved")
            if user in review.helpful_voters:
                review.helpful_voters.discard(user)
                return False
            review.helpful_voters.add(user)
            return True

    def has_voted_helpful(self, review_id: str, user_id: str) -> bool:
        return user_id in self.get_review(review_id).helpful_voters

    # -- moderation --------------------------------------------------------
    def approve(self, review_id: str, *, moderator: str | None = None, reason: str = "") -> Review:
        return self._moderate(review_id, ReviewStatus.APPROVED, moderator, reason)

    def reject(self, review_id: str, *, moderator: str | None = None, reason: str = "") -> Review:
        return self._moderate(review_id, ReviewStatus.REJECTED, moderator, reason)

    def _moderate(self, review_id, status, moderator, reason) -> Review:
        with self._lock:
            review = self.get_review(review_id)
            if review.status is status:
                raise InvalidModerationError(f"review {review_id!r} is already {status.value}")
            review.status = status
            review.moderation_reason = reason
            if status is ReviewStatus.APPROVED:
                review.flagged = False
                review.flag_reasons = ()
            return review

    def moderation_queue(self) -> list[Review]:
        """Pending reviews, flagged first, then oldest first."""
        pending = [r for r in self._reviews.values() if r.status is ReviewStatus.PENDING]
        return sorted(
            pending, key=lambda r: (not r.flagged, r.created_at is None, r.created_at, r.id)
        )

    # -- listing / sorting -------------------------------------------------
    def list_reviews(
        self,
        item_id: str,
        *,
        sort: str = "helpful",
        status: ReviewStatus | None = ReviewStatus.APPROVED,
        verified_only: bool = False,
        min_rating: float | None = None,
    ) -> list[Review]:
        """Reviews of an item. ``status=None`` lists every status.

        Sorts: helpful (votes, then rating, then newest), newest, oldest,
        highest, lowest. Ties break deterministically by review id; reviews
        without timestamps sort as oldest.
        """
        if sort not in SORTS:
            raise InvalidReviewError(f"sort must be one of {SORTS}, got {sort!r}")
        item = _require_id(item_id, "item_id")
        result = [
            review
            for review in self._reviews.values()
            if review.item_id == item
            and (status is None or review.status is status)
            and (not verified_only or review.verified_purchase)
            and (min_rating is None or review.rating >= min_rating)
        ]

        def stamp(review: Review) -> tuple[bool, datetime | None, str]:
            # No timestamp sorts as oldest; aware datetimes compare by instant.
            return (review.created_at is not None, review.created_at, review.id)

        if sort == "helpful":
            result.sort(key=lambda r: (-r.helpful_count, -r.rating, r.id))
        elif sort == "newest":
            result.sort(key=stamp, reverse=True)
        elif sort == "oldest":
            result.sort(key=stamp)
        elif sort == "highest":
            result.sort(key=lambda r: (-r.rating, -r.helpful_count, r.id))
        else:  # lowest
            result.sort(key=lambda r: (r.rating, -r.helpful_count, r.id))
        return result

    # -- aggregates --------------------------------------------------------
    def bayesian_average(
        self,
        item_id: str,
        *,
        prior_mean: float | None = None,
        prior_weight: float | None = None,
    ) -> float:
        """(prior_weight*prior_mean + sum) / (prior_weight + count), approved
        only. With no approved reviews this is exactly the prior mean, so a
        single 5-star review cannot outrank a well-reviewed item."""
        mean = self.prior_mean if prior_mean is None else float(prior_mean)
        weight = self.prior_weight if prior_weight is None else float(prior_weight)
        if not 1.0 <= mean <= 5.0 or weight < 0 or not math.isfinite(weight):
            raise InvalidReviewError("prior_mean must be 1..5 and prior_weight finite >= 0")
        approved = self.list_reviews(item_id)
        if weight + len(approved) == 0:
            return mean
        return (weight * mean + sum(r.rating for r in approved)) / (weight + len(approved))

    def stats(self, item_id: str) -> ReviewStats:
        item = _require_id(item_id, "item_id")
        approved = self.list_reviews(item)
        ratings = [review.rating for review in approved]
        verified = [review.rating for review in approved if review.verified_purchase]
        distribution = dict(sorted(Counter(ratings).items()))
        stars = {star: 0 for star in range(1, 6)}
        for rating in ratings:
            stars[min(5, max(1, math.floor(rating)))] += 1
        return ReviewStats(
            item_id=item,
            count=len(approved),
            average=sum(ratings) / len(ratings) if ratings else None,
            median=float(median(ratings)) if ratings else None,
            distribution=distribution,
            star_distribution=stars,
            verified_count=len(verified),
            verified_average=sum(verified) / len(verified) if verified else None,
            helpful_total=sum(review.helpful_count for review in approved),
            bayesian_average=self.bayesian_average(item),
            pending_count=sum(
                1
                for r in self._reviews.values()
                if r.item_id == item and r.status is ReviewStatus.PENDING
            ),
            rejected_count=sum(
                1
                for r in self._reviews.values()
                if r.item_id == item and r.status is ReviewStatus.REJECTED
            ),
        )

    # -- abuse reports -----------------------------------------------------
    def report(
        self,
        review_id: str,
        reporter_id: str,
        reason: str,
        *,
        now: datetime | None = None,
    ) -> AbuseReport:
        """Report a review. One open report per reporter per review; after a
        report is resolved the same user may report again."""
        with self._lock:
            self.get_review(review_id)
            reporter = _require_id(reporter_id, "reporter_id")
            clean = reason.strip() if isinstance(reason, str) else ""
            if not clean:
                raise InvalidReviewError("report reason must be a non-empty string")
            for existing in self._reports.values():
                if (
                    existing.review_id == review_id
                    and existing.reporter_id == reporter
                    and existing.status is ReportStatus.OPEN
                ):
                    raise DuplicateReportError(
                        f"{reporter!r} already has an open report on {review_id!r}"
                    )
            report = AbuseReport(
                id=self._next_id("report"),
                review_id=review_id,
                reporter_id=reporter,
                reason=clean,
                created_at=_check_moment(now),
            )
            self._reports[report.id] = report
            return report

    def get_report(self, report_id: str) -> AbuseReport:
        try:
            return self._reports[report_id]
        except KeyError:
            raise UnknownReportError(report_id) from None

    def reports(
        self, *, review_id: str | None = None, status: ReportStatus | None = None
    ) -> list[AbuseReport]:
        result = [
            report
            for report in self._reports.values()
            if (review_id is None or report.review_id == review_id)
            and (status is None or report.status is status)
        ]
        return sorted(result, key=lambda report: report.id)

    def resolve_report(
        self,
        report_id: str,
        *,
        uphold: bool,
        moderator: str | None = None,
        note: str = "",
        now: datetime | None = None,
    ) -> AbuseReport:
        """Resolve an open report. Upholding rejects the review; dismissing
        leaves its status untouched. Resolving twice raises."""
        with self._lock:
            report = self.get_report(report_id)
            if report.status is not ReportStatus.OPEN:
                raise InvalidModerationError(f"report {report_id!r} is already resolved")
            report.status = (
                ReportStatus.RESOLVED_UPHELD if uphold else ReportStatus.RESOLVED_DISMISSED
            )
            report.resolved_by = moderator
            report.resolution_note = note
            report.resolved_at = _check_moment(now)
            if uphold:
                review = self.get_review(report.review_id)
                review.status = ReviewStatus.REJECTED
                review.moderation_reason = note or f"abuse report {report.id} upheld"
            return report
