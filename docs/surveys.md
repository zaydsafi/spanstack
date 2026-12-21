# Polls/surveys (`spanstack-surveys`)

Status: **TESTED** (0.21.0-alpha). Package README is the source; mirrored here.

Polls and surveys for Spanstack: single/multi choice, rating scale, text,
yes/no and ranking questions; branching logic; anonymous vs single-use
token responses; results aggregation with chart-ready data; CSV/JSON
export; open/close windows with an injected clock. Stdlib only; no
network, no persistence.

```python
from datetime import UTC, datetime, timedelta

from spanstack_surveys import BranchRule, Condition, Question, Surveys

surveys = Surveys()
surveys.create_poll("lunch", "Lunch?", options=["Pizza", "Sushi"], anonymous=True)
surveys.submit("lunch", {"choice": "Pizza"})
surveys.results("lunch").question("choice").chart_data()
# {'labels': ['Pizza', 'Sushi'], 'values': [1, 0], 'percentages': [100.0, 0.0]}

surveys.create_survey(
    "feedback",
    "Feedback",
    questions=[
        Question("happy", "Happy?", "yes_no"),
        Question("why_not", "What went wrong?", "text", visible_if=Condition("happy", "eq", False)),
        Question("score", "Score", "rating", min_rating=1, max_rating=5),
    ],
    rules=[BranchRule(Condition("score", "gte", 4), skip=("why_not",))],
    opens_at=datetime(2026, 12, 21, tzinfo=UTC),
    closes_at=datetime(2026, 12, 28, tzinfo=UTC),
)
token = surveys.issue_token("feedback")  # one response per token
surveys.submit(
    "feedback", {"happy": True, "score": 5}, token=token, now=datetime(2026, 12, 22, tzinfo=UTC)
)
surveys.export_csv("feedback")  # token hash only, never raw
surveys.export_json("feedback")  # definition+results+responses
```

## Branching

A question's `visible_if=Condition(question_id, operator, value)`
(operators: `eq neq in not_in gt gte lt lte answered`) shows it only when
the earlier answer matches. Survey-level `BranchRule(condition, skip=...)`
hides questions when the condition matches; `show=...` gates questions so
they appear only when it matches. `survey.visible_questions(answers)`
drives a form UI; on submit, answers to hidden questions are dropped and
hidden required questions are not required.

## Anonymous vs token

Anonymous surveys store no identity at all (a token passed anyway is
neither stored nor consumed) — and therefore cannot prevent repeat
submissions. Token surveys require a token from `issue_token`; only its
SHA-256 hash is retained, each token accepts exactly one response, and
exports contain at most the hash.

## Results

Per question: `counts`, `percentages` (of respondents who answered; multi
choice can sum above 100), `average` (rating mean; yes/no = fraction yes),
`average_rank` + first-place counts for ranking, `text_answers`, and
`chart_data()` -> `{labels, values, percentages}`.

## Honest limits

- In-memory only, single process (lock-guarded); no persistence, no
  invitation/email delivery, no respondent accounts, no CAPTCHA or
  rate limiting — token distribution is the host app's job.
- Anonymous mode cannot stop ballot stuffing; token mode proves only
  possession of a token, not identity.
- Branching reads earlier answers in question order (no loops/backward
  jumps to already-answered questions); ranking requires a full ordering
  of every option; no matrix/file-upload/date question types.
- Aggregation is computed on demand by scanning responses; no incremental
  counters, weighting, cross-tabs or statistical significance.
