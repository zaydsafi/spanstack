# Reviews (`spanstack-reviews`)

Status: **TESTED** (0.21.0-alpha). Package README is the source; mirrored here.

Review primitives for Spanstack: 1–5 ratings (half stars optional),
verified-purchase flags, one-per-user helpful votes, moderation with
auto-flag rules, aggregate + Bayesian stats, abuse reports and sorting.
Stdlib only, in-memory, no network, no wall clock — timestamps are injected
(timezone-aware).

```python
from spanstack_reviews import ReviewStore

store = ReviewStore(
    allow_half_stars=True,
    auto_approve=True,
    profanity=["spamword"],  # your list, your language(s)
    max_links=1,
)

review = store.submit(
    "item-1",
    "user-1",
    4.5,
    title="Great",
    body="Works well",
    verified_purchase=True,
)
# Unflagged + auto_approve -> APPROVED. Flagged reviews are always held
# PENDING for a moderator, even with auto_approve.

store.vote_helpful(review.id, "user-2")  # True; again -> False (toggle)

stats = store.stats("item-1")
stats.average, stats.distribution, stats.bayesian_average

store.list_reviews("item-1", sort="helpful")  # or newest/highest/lowest
```

## Rules

- **One review per user per item.** Re-submitting updates in place: same
  id, helpful votes and abuse reports kept, `edit_count` incremented,
  auto-flag/moderation re-run (an edit can drop an approved review back to
  pending). `update` is an alias of `submit`.
- **Ratings** are 1–5, whole stars by default, 0.5 steps with
  `allow_half_stars=True`. Bools, NaN/inf and out-of-step values raise
  `InvalidRatingError`. Numeric strings are accepted.
- **Moderation**: `pending` / `approved` / `rejected`. Auto-flag rules hold
  a review pending and record `flag_reasons`: profanity from the
  caller-supplied list (case-folded, word-boundary, Unicode-aware — no
  baked-in language) and more than `max_links` links (`http://`, `https://`,
  `www.`). Without `auto_approve`, everything waits in
  `moderation_queue()` (flagged first). Moderators can approve/reject from
  any other state; approving clears flags.
- **Helpful votes**: one per user, toggle on repeat, authors cannot vote
  their own review, only approved reviews accept votes.
- **Aggregates** count approved reviews only: count, average, median,
  exact-rating `distribution`, 1–5 `star_distribution` (half stars floor:
  4.5 → 4), verified count/average, helpful total, pending/rejected counts.
  `bayesian_average` = `(prior_weight·prior_mean + Σ) / (prior_weight + n)`
  (defaults 3.5 / 10, overridable per call), so one 5-star review does not
  outrank a well-reviewed item; with no reviews it is exactly the prior.
- **Abuse reports**: one open report per reporter per review; resolving
  with `uphold=True` rejects the review, `uphold=False` leaves it untouched.
  After resolution the same user may report again.
- **Sorting**: `helpful`, `newest`, `oldest`, `highest`, `lowest`, with
  deterministic id tie-breaks; filters for status, `verified_only`,
  `min_rating`.

## Honest limits

- In-memory only: no persistence, no multi-process vote/report coordination.
  One lock guards threads in-process.
- `verified_purchase` is a caller-supplied flag — nothing here verifies a
  purchase; pair with your orders system and only set it from real data.
- Auto-flagging is literal word/link matching only: no ML, no obfuscation
  handling (`sp4mword` passes), no language detection. The profanity list
  is entirely the caller's responsibility.
- No review photos, Q&A, threaded replies, helpful-vote weighting, or
  rating decay over time. IDs are sequential per store (`review-1`, …).
- Returned dataclasses are live views; mutate through `ReviewStore`
  methods so moderation and one-per-user invariants hold.
