from datetime import UTC, datetime, timedelta

import pytest

from spanstack_reviews import (
    DuplicateReportError,
    InvalidModerationError,
    InvalidRatingError,
    InvalidReviewError,
    ReportStatus,
    ReviewStatus,
    ReviewStore,
    SelfVoteError,
    UnknownReportError,
    UnknownReviewError,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def approved_store(**kwargs):
    return ReviewStore(auto_approve=True, **kwargs)


def test_submit_defaults_to_pending_then_approve():
    store = ReviewStore()
    review = store.submit("item-1", "user-1", 5, title="Great", now=NOW)
    assert review.status is ReviewStatus.PENDING
    assert store.list_reviews("item-1") == []  # approved only by default
    store.approve(review.id, moderator="mod")
    assert [r.id for r in store.list_reviews("item-1")] == [review.id]
    assert store.review_for("item-1", "user-1").id == review.id


def test_auto_approve_unflagged():
    store = approved_store()
    review = store.submit("item-1", "user-1", 4, body="Solid")
    assert review.status is ReviewStatus.APPROVED
    assert not review.flagged


def test_rating_validation_whole_stars():
    store = ReviewStore()
    for bad in [0, 6, 4.5, "five", None, True, float("nan"), float("inf")]:
        with pytest.raises(InvalidRatingError):
            store.submit("item-1", "user-1", bad)
    assert store.submit("item-1", "user-1", "5").rating == 5.0
    assert store.submit("item-2", "user-1", 1).rating == 1.0


def test_half_stars_optional():
    store = approved_store(allow_half_stars=True)
    assert store.submit("item-1", "user-1", 4.5).rating == 4.5
    with pytest.raises(InvalidRatingError):
        store.submit("item-1", "user-2", 4.25)
    strict = ReviewStore()
    with pytest.raises(InvalidRatingError):
        strict.submit("item-1", "user-1", 4.5)


def test_one_review_per_user_per_item_update_in_place():
    store = approved_store()
    first = store.submit("item-1", "user-1", 5, body="Loved it", now=NOW)
    store.vote_helpful(first.id, "user-2")
    updated = store.submit("item-1", "user-1", 2, body="Broke", now=NOW + timedelta(days=1))
    assert updated.id == first.id
    assert updated.rating == 2.0 and updated.edit_count == 1
    assert updated.helpful_count == 1  # votes survive an edit
    assert len(store.list_reviews("item-1", status=None)) == 1
    assert store.stats("item-1").average == 2.0


def test_update_reruns_moderation():
    store = approved_store(profanity=["spamword"])
    review = store.submit("item-1", "user-1", 5, body="Clean")
    assert review.status is ReviewStatus.APPROVED
    store.update("item-1", "user-1", 5, body="now with spamword")
    assert review.status is ReviewStatus.PENDING
    assert review.flagged
    assert store.list_reviews("item-1") == []


def test_different_users_and_items_are_separate():
    store = approved_store()
    store.submit("item-1", "user-1", 5)
    store.submit("item-1", "user-2", 3)
    store.submit("item-2", "user-1", 1)
    assert store.stats("item-1").count == 2
    assert store.stats("item-2").count == 1


def test_verified_purchase_flag_filter_and_stats():
    store = approved_store()
    store.submit("item-1", "user-1", 5, verified_purchase=True)
    store.submit("item-1", "user-2", 1)
    assert [r.user_id for r in store.list_reviews("item-1", verified_only=True)] == ["user-1"]
    stats = store.stats("item-1")
    assert stats.verified_count == 1
    assert stats.verified_average == 5.0
    assert stats.average == 3.0


def test_helpful_votes_one_per_user_and_toggle():
    store = approved_store()
    review = store.submit("item-1", "author", 5)
    assert store.vote_helpful(review.id, "user-1") is True
    assert store.vote_helpful(review.id, "user-2") is True
    assert review.helpful_count == 2
    assert store.vote_helpful(review.id, "user-1") is False  # toggle off
    assert review.helpful_count == 1
    assert store.has_voted_helpful(review.id, "user-2")
    assert not store.has_voted_helpful(review.id, "user-1")


def test_helpful_vote_rules():
    store = ReviewStore()
    pending = store.submit("item-1", "author", 5)
    with pytest.raises(InvalidReviewError):
        store.vote_helpful(pending.id, "user-1")  # not approved yet
    store.approve(pending.id)
    with pytest.raises(SelfVoteError):
        store.vote_helpful(pending.id, "author")
    with pytest.raises(UnknownReviewError):
        store.vote_helpful("review-999", "user-1")


def test_profanity_auto_flag_word_boundaries_casefold():
    store = approved_store(profanity=["SpamWord"])
    flagged = store.submit("item-1", "user-1", 5, body="this SPAMWORD here")
    assert flagged.flagged and flagged.status is ReviewStatus.PENDING
    assert flagged.flag_reasons == ("profanity:spamword",)
    clean = store.submit("item-1", "user-2", 5, body="spamwords are different")
    assert not clean.flagged and clean.status is ReviewStatus.APPROVED


def test_link_auto_flag_respects_max_links():
    store = approved_store(max_links=1)
    one = store.submit("item-1", "user-1", 5, body="see https://example.com")
    assert not one.flagged
    two = store.submit("item-1", "user-2", 5, body="https://a.example and www.b.example")
    assert two.flagged and two.flag_reasons == ("links:2>1",)
    assert two.status is ReviewStatus.PENDING


def test_approve_clears_flag_and_reject_excludes():
    store = approved_store(profanity=["badword"])
    flagged = store.submit("item-1", "user-1", 5, body="badword")
    store.approve(flagged.id)
    assert not flagged.flagged and flagged.flag_reasons == ()
    other = store.submit("item-1", "user-2", 1, body="meh")
    store.reject(other.id, reason="off-topic")
    assert [r.id for r in store.list_reviews("item-1")] == [flagged.id]
    assert store.stats("item-1").rejected_count == 1
    store.approve(other.id)  # moderator can reverse a rejection
    assert store.stats("item-1").count == 2


def test_moderation_same_status_raises():
    store = approved_store()
    review = store.submit("item-1", "user-1", 5)
    with pytest.raises(InvalidModerationError):
        store.approve(review.id)


def test_aggregate_stats_average_distribution_median():
    store = approved_store()
    for i, rating in enumerate([5, 4, 4, 2, 5]):
        store.submit("item-1", f"user-{i}", rating)
    stats = store.stats("item-1")
    assert stats.count == 5
    assert stats.average == pytest.approx(4.0)
    assert stats.median == 4.0
    assert stats.distribution == {2.0: 1, 4.0: 2, 5.0: 2}
    assert stats.star_distribution == {1: 0, 2: 1, 3: 0, 4: 2, 5: 2}


def test_half_star_distribution_buckets_floor():
    store = approved_store(allow_half_stars=True)
    store.submit("item-1", "user-1", 4.5)
    store.submit("item-1", "user-2", 5)
    stats = store.stats("item-1")
    assert stats.distribution == {4.5: 1, 5.0: 1}
    assert stats.star_distribution[4] == 1 and stats.star_distribution[5] == 1


def test_bayesian_average_shrinks_small_samples():
    store = approved_store()  # prior mean 3.5, weight 10
    assert store.bayesian_average("item-1") == 3.5  # no reviews: prior
    store.submit("item-1", "user-1", 5)
    single = store.bayesian_average("item-1")
    assert single == pytest.approx((10 * 3.5 + 5) / 11)
    assert single < 5.0
    for i in range(40):
        store.submit("item-1", f"fan-{i}", 5)
    assert store.bayesian_average("item-1") > single
    assert store.bayesian_average("item-1", prior_weight=0) == pytest.approx(5.0)


def test_empty_stats():
    store = ReviewStore()
    stats = store.stats("nothing")
    assert stats.count == 0 and stats.average is None and stats.median is None
    assert stats.distribution == {}
    assert stats.star_distribution == {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    assert stats.bayesian_average == 3.5


def test_sorting_helpful_newest_highest_lowest():
    store = approved_store()
    old = store.submit("item-1", "user-1", 3, now=NOW)
    mid = store.submit("item-1", "user-2", 5, now=NOW + timedelta(days=1))
    new = store.submit("item-1", "user-3", 1, now=NOW + timedelta(days=2))
    store.vote_helpful(old.id, "voter-1")
    store.vote_helpful(old.id, "voter-2")
    store.vote_helpful(new.id, "voter-1")
    ids = lambda sort: [r.id for r in store.list_reviews("item-1", sort=sort)]
    assert ids("helpful") == [old.id, new.id, mid.id]
    assert ids("newest") == [new.id, mid.id, old.id]
    assert ids("oldest") == [old.id, mid.id, new.id]
    assert ids("highest") == [mid.id, old.id, new.id]
    assert ids("lowest") == [new.id, old.id, mid.id]
    with pytest.raises(InvalidReviewError):
        store.list_reviews("item-1", sort="random")


def test_list_filters_min_rating_and_status():
    store = ReviewStore()
    store.submit("item-1", "user-1", 5)
    low = store.submit("item-1", "user-2", 2)
    store.approve(low.id)
    assert len(store.list_reviews("item-1", status=None)) == 2
    assert [r.id for r in store.list_reviews("item-1", min_rating=3)] == []
    store.approve(store.review_for("item-1", "user-1").id)
    assert len(store.list_reviews("item-1", min_rating=3)) == 1
    assert store.stats("item-1").pending_count == 0


def test_abuse_report_and_duplicate_open():
    store = approved_store()
    review = store.submit("item-1", "author", 5, body="buy followers")
    report = store.report(review.id, "user-1", "spam", now=NOW)
    assert report.status is ReportStatus.OPEN
    with pytest.raises(DuplicateReportError):
        store.report(review.id, "user-1", "spam again")
    store.report(review.id, "user-2", "also spam")  # different reporter is fine
    assert len(store.reports(review_id=review.id, status=ReportStatus.OPEN)) == 2


def test_resolve_report_dismiss_keeps_review():
    store = approved_store()
    review = store.submit("item-1", "author", 5)
    report = store.report(review.id, "user-1", "spam")
    resolved = store.resolve_report(report.id, uphold=False, moderator="mod", now=NOW)
    assert resolved.status is ReportStatus.RESOLVED_DISMISSED
    assert review.status is ReviewStatus.APPROVED
    again = store.report(review.id, "user-1", "new evidence")  # may report again
    assert again.id != report.id
    with pytest.raises(InvalidModerationError):
        store.resolve_report(report.id, uphold=True)


def test_resolve_report_uphold_rejects_review():
    store = approved_store()
    review = store.submit("item-1", "author", 5, body="scam")
    report = store.report(review.id, "user-1", "fraud")
    store.resolve_report(report.id, uphold=True, moderator="mod", note="confirmed")
    assert review.status is ReviewStatus.REJECTED
    assert review.moderation_reason == "confirmed"
    assert store.list_reviews("item-1") == []
    with pytest.raises(UnknownReportError):
        store.get_report("report-999")


def test_moderation_queue_flagged_first():
    store = ReviewStore(profanity=["badword"])  # manual moderation
    plain = store.submit("item-1", "user-1", 4, body="fine", now=NOW)
    flagged = store.submit("item-1", "user-2", 5, body="badword", now=NOW + timedelta(days=1))
    queue = store.moderation_queue()
    assert [r.id for r in queue] == [flagged.id, plain.id]
    store.approve(flagged.id)
    assert [r.id for r in store.moderation_queue()] == [plain.id]


def test_validation_errors():
    store = ReviewStore()
    with pytest.raises(InvalidReviewError):
        store.submit("", "user-1", 5)
    with pytest.raises(InvalidReviewError):
        store.submit("item-1", "user-1", 5, now=datetime(2026, 12, 21))  # naive
    with pytest.raises(InvalidReviewError):
        ReviewStore(max_links=-1)
    with pytest.raises(InvalidReviewError):
        ReviewStore(prior_mean=9)
    review = store.submit("item-1", "user-1", 5)
    with pytest.raises(InvalidReviewError):
        store.report(review.id, "user-2", "   ")
    with pytest.raises(UnknownReviewError):
        store.report("review-999", "user-2", "spam")


def test_unicode_text_and_profanity_casefold():
    store = approved_store(profanity=["straße"])
    review = store.submit("کالا-۱", "کاربر-۱", 5, title="عالی!", body="Die STRASSE ist lang")
    assert review.flagged  # casefold: straße -> strasse
    clean = store.submit("کالا-۱", "کاربر-۲", 4, body="ډېر ښه دی ⭐")
    assert clean.status is ReviewStatus.APPROVED
    assert store.stats("کالا-۱").count == 1
