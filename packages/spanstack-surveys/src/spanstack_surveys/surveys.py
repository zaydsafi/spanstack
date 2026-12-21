"""Polls and surveys: branching, anonymous/token responses, results.

Storage is process-local only: no persistence, no network, no identity
system. Two response modes:

- **Anonymous** (``anonymous=True``): no token is required and no identity
  is stored — a token passed anyway is neither stored nor consumed, and
  exports carry no identity column values. Nothing prevents repeat
  submissions; that is the honest trade-off of anonymity.
- **Token** (default): the host issues one token per invited respondent
  via :meth:`Surveys.issue_token`. Only the SHA-256 hash is kept, each
  token accepts exactly one response, and the raw token is never stored
  or exported (exports show at most the hash).

Branching: a question may carry ``visible_if`` (a :class:`Condition` on an
earlier answer), and a survey may carry :class:`BranchRule`\\ s that skip
or gate (show-only-when) questions based on earlier answers. Answers to
questions that end up hidden are dropped, never stored.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import secrets
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from .errors import (
    DuplicateSurveyError,
    InvalidResponseError,
    InvalidSurveyError,
    InvalidTokenError,
    SurveyClosedError,
    SurveyNotFoundError,
)


class QuestionType(Enum):
    SINGLE_CHOICE = "single_choice"
    MULTI_CHOICE = "multi_choice"
    RATING = "rating"
    TEXT = "text"
    YES_NO = "yes_no"
    RANKING = "ranking"

    @classmethod
    def coerce(cls, value: QuestionType | str) -> QuestionType:
        if isinstance(value, cls):
            return value
        aliases = {"single": "single_choice", "multi": "multi_choice", "yesno": "yes_no"}
        key = str(value).strip().lower().replace("-", "_").replace("/", "_")
        key = aliases.get(key, key)
        try:
            return cls(key)
        except ValueError:
            raise InvalidSurveyError(f"unknown question type: {value!r}") from None


_OPERATORS = frozenset({"eq", "neq", "in", "not_in", "gt", "gte", "lt", "lte", "answered"})


@dataclass(frozen=True)
class Condition:
    """A predicate over a previous answer, e.g. ``Condition("q1", "eq", "yes")``.

    ``in``/``not_in`` test membership of the answer in ``value`` (or, for a
    multi-choice answer list, overlap). ``answered`` ignores ``value``.
    An unanswered antecedent makes every operator false except ``neq`` /
    ``not_in`` are also false: unknown is not "different", it is unknown.
    """

    question_id: str
    operator: str = "eq"
    value: Any = None

    def __post_init__(self) -> None:
        if not isinstance(self.question_id, str) or not self.question_id.strip():
            raise InvalidSurveyError("condition question_id must be a non-empty string")
        if self.operator not in _OPERATORS:
            raise InvalidSurveyError(f"unknown condition operator: {self.operator!r}")

    def matches(self, answers: dict[str, Any]) -> bool:
        if self.question_id not in answers or answers[self.question_id] is None:
            return False
        answer = answers[self.question_id]
        op, value = self.operator, self.value
        if op == "answered":
            return True
        if op == "eq":
            return answer == value
        if op == "neq":
            return answer != value
        if op in ("in", "not_in"):
            try:
                if isinstance(answer, (list, tuple)):
                    hit = any(item in value for item in answer)
                else:
                    hit = answer in value
            except TypeError:
                raise InvalidSurveyError(
                    f"condition value for {op!r} must be a collection"
                ) from None
            return hit if op == "in" else not hit
        try:
            if op == "gt":
                return answer > value
            if op == "gte":
                return answer >= value
            if op == "lt":
                return answer < value
            return answer <= value
        except TypeError:
            return False


@dataclass(frozen=True)
class BranchRule:
    """Skip or gate questions when ``condition`` matches earlier answers.

    ``skip``: those questions are hidden when the condition matches.
    ``show``: those questions are hidden *unless* the condition matches
    (if several show-rules target one question, any match reveals it).
    """

    condition: Condition
    skip: tuple[str, ...] = ()
    show: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "skip", tuple(self.skip))
        object.__setattr__(self, "show", tuple(self.show))
        if not self.skip and not self.show:
            raise InvalidSurveyError("branch rule needs skip and/or show targets")
        if set(self.skip) & set(self.show):
            raise InvalidSurveyError("branch rule cannot both skip and show a question")


@dataclass(frozen=True)
class Question:
    id: str
    prompt: str
    type: QuestionType | str
    options: tuple[str, ...] = ()
    required: bool = True
    min_rating: int = 1
    max_rating: int = 5
    max_length: int = 2000
    visible_if: Condition | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "type", QuestionType.coerce(self.type))
        object.__setattr__(self, "options", tuple(self.options))
        if not isinstance(self.id, str) or not self.id.strip():
            raise InvalidSurveyError("question id must be a non-empty string")
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise InvalidSurveyError("question prompt must be a non-empty string")
        needs_options = self.type in (
            QuestionType.SINGLE_CHOICE,
            QuestionType.MULTI_CHOICE,
            QuestionType.RANKING,
        )
        if needs_options:
            if len(self.options) < 2:
                raise InvalidSurveyError(f"question {self.id!r} needs at least 2 options")
            if len(set(self.options)) != len(self.options) or not all(
                isinstance(o, str) and o.strip() for o in self.options
            ):
                raise InvalidSurveyError(f"question {self.id!r} options must be unique strings")
        elif self.options:
            raise InvalidSurveyError(
                f"question {self.id!r} of type {QuestionType.coerce(self.type).value} takes no options"
            )
        if self.type is QuestionType.RATING and not (
            isinstance(self.min_rating, int)
            and isinstance(self.max_rating, int)
            and self.min_rating < self.max_rating
        ):
            raise InvalidSurveyError("rating scale needs integer min_rating < max_rating")
        if self.max_length < 1:
            raise InvalidSurveyError("max_length must be >= 1")

    def validate_answer(self, answer: Any) -> Any:
        """Return the normalized answer or raise InvalidResponseError."""
        qid = self.id
        if self.type is QuestionType.SINGLE_CHOICE:
            if answer not in self.options:
                raise InvalidResponseError(f"{qid}: {answer!r} is not one of the options")
            return answer
        if self.type is QuestionType.MULTI_CHOICE:
            if not isinstance(answer, (list, tuple)) or isinstance(answer, str):
                raise InvalidResponseError(f"{qid}: expected a list of options")
            chosen = list(answer)
            if len(set(chosen)) != len(chosen) or not set(chosen) <= set(self.options):
                raise InvalidResponseError(f"{qid}: choices must be unique options")
            if self.required and not chosen:
                raise InvalidResponseError(f"{qid}: choose at least one option")
            return chosen
        if self.type is QuestionType.RATING:
            if isinstance(answer, bool) or not isinstance(answer, int):
                raise InvalidResponseError(f"{qid}: rating must be an integer")
            if not self.min_rating <= answer <= self.max_rating:
                raise InvalidResponseError(
                    f"{qid}: rating must be {self.min_rating}..{self.max_rating}"
                )
            return answer
        if self.type is QuestionType.TEXT:
            if not isinstance(answer, str):
                raise InvalidResponseError(f"{qid}: expected text")
            text = answer.strip()
            if self.required and not text:
                raise InvalidResponseError(f"{qid}: text answer is required")
            if len(text) > self.max_length:
                raise InvalidResponseError(f"{qid}: text exceeds {self.max_length} characters")
            return text
        if self.type is QuestionType.YES_NO:
            if not isinstance(answer, bool):
                raise InvalidResponseError(f"{qid}: expected true/false")
            return answer
        # RANKING: a full permutation of the options, best first.
        if not isinstance(answer, (list, tuple)) or isinstance(answer, str):
            raise InvalidResponseError(f"{qid}: expected a ranked list of options")
        ranked = list(answer)
        if sorted(ranked) != sorted(self.options):
            raise InvalidResponseError(f"{qid}: ranking must order every option exactly once")
        return ranked

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "prompt": self.prompt,
            "type": QuestionType.coerce(self.type).value,
            "options": list(self.options),
            "required": self.required,
        }


def _aware(moment: datetime | None, name: str) -> datetime | None:
    if moment is not None and moment.tzinfo is None:
        raise InvalidSurveyError(f"{name} must be timezone-aware")
    return moment


@dataclass
class Survey:
    id: str
    title: str
    questions: tuple[Question, ...]
    description: str = ""
    anonymous: bool = False
    opens_at: datetime | None = None
    closes_at: datetime | None = None
    rules: tuple[BranchRule, ...] = ()
    _manually_closed: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        self.questions = tuple(self.questions)
        self.rules = tuple(self.rules)
        if not isinstance(self.id, str) or not self.id.strip():
            raise InvalidSurveyError("survey id must be a non-empty string")
        if not isinstance(self.title, str) or not self.title.strip():
            raise InvalidSurveyError("survey title must be a non-empty string")
        if not self.questions:
            raise InvalidSurveyError("survey needs at least one question")
        ids = [q.id for q in self.questions]
        if len(set(ids)) != len(ids):
            raise InvalidSurveyError("question ids must be unique within a survey")
        _aware(self.opens_at, "opens_at")
        _aware(self.closes_at, "closes_at")
        if self.opens_at and self.closes_at and self.closes_at <= self.opens_at:
            raise InvalidSurveyError("closes_at must be after opens_at")
        known = set(ids)
        for question in self.questions:
            if question.visible_if and question.visible_if.question_id not in known:
                raise InvalidSurveyError(
                    f"question {question.id!r} branches on unknown "
                    f"{question.visible_if.question_id!r}"
                )
            if question.visible_if and question.visible_if.question_id == question.id:
                raise InvalidSurveyError(f"question {question.id!r} cannot branch on itself")
        for rule in self.rules:
            targets = set(rule.skip) | set(rule.show)
            if rule.condition.question_id not in known or not targets <= known:
                raise InvalidSurveyError("branch rule references an unknown question")

    def question(self, question_id: str) -> Question:
        for question in self.questions:
            if question.id == question_id:
                return question
        raise InvalidSurveyError(f"unknown question: {question_id!r}")

    def visible_questions(self, answers: dict[str, Any] | None = None) -> list[Question]:
        """Questions visible given the answers so far (branching applied)."""
        answers = answers or {}
        show_gated: dict[str, bool] = {}
        skipped: set[str] = set()
        for rule in self.rules:
            matched = rule.condition.matches(answers)
            for target in rule.show:
                show_gated[target] = show_gated.get(target, False) or matched
            if matched:
                skipped.update(rule.skip)
        visible = []
        for question in self.questions:
            if question.id in skipped:
                continue
            if question.id in show_gated and not show_gated[question.id]:
                continue
            if question.visible_if is not None and not question.visible_if.matches(answers):
                continue
            visible.append(question)
        return visible

    def status(self, now: datetime | None = None) -> str:
        """``scheduled`` | ``open`` | ``closed`` at ``now`` (injected clock)."""
        moment = _aware(now, "now") or datetime.now(UTC)
        if self._manually_closed:
            return "closed"
        if self.opens_at and moment < self.opens_at:
            return "scheduled"
        if self.closes_at and moment >= self.closes_at:
            return "closed"
        return "open"

    def is_open(self, now: datetime | None = None) -> bool:
        return self.status(now) == "open"

    def close(self) -> None:
        self._manually_closed = True

    def reopen(self) -> None:
        self._manually_closed = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "anonymous": self.anonymous,
            "opens_at": self.opens_at.isoformat() if self.opens_at else None,
            "closes_at": self.closes_at.isoformat() if self.closes_at else None,
            "questions": [q.to_dict() for q in self.questions],
        }


class Poll(Survey):
    """A one-question survey. ``Poll(id, title, options=[...])`` shorthand."""

    def __init__(
        self,
        id: str,
        title: str,
        options: tuple[str, ...] | list[str] | None = None,
        *,
        question: Question | None = None,
        **kwargs: Any,
    ) -> None:
        if question is None:
            if not options:
                raise InvalidSurveyError("poll needs options or a question")
            question = Question(
                id="choice",
                prompt=title,
                type=QuestionType.SINGLE_CHOICE,
                options=tuple(options),
            )
        super().__init__(id=id, title=title, questions=(question,), **kwargs)


@dataclass(frozen=True)
class Response:
    id: str
    survey_id: str
    answers: dict[str, Any]
    submitted_at: datetime
    token_hash: str | None = None  # always None for anonymous surveys

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "survey_id": self.survey_id,
            "answers": self.answers,
            "submitted_at": self.submitted_at.isoformat(),
            "token_hash": self.token_hash,
        }


@dataclass(frozen=True)
class QuestionResult:
    question_id: str
    prompt: str
    type: str
    answered: int
    counts: dict[str, int] = field(default_factory=dict)
    percentages: dict[str, float] = field(default_factory=dict)
    average: float | None = None
    text_answers: tuple[str, ...] = ()
    average_rank: dict[str, float] = field(default_factory=dict)

    def chart_data(self) -> dict:
        """Chart-ready ``{labels, values, percentages}`` for bar/pie charts."""
        labels = list(self.counts)
        return {
            "labels": labels,
            "values": [self.counts[label] for label in labels],
            "percentages": [self.percentages.get(label, 0.0) for label in labels],
        }

    def to_dict(self) -> dict:
        return {
            "question_id": self.question_id,
            "prompt": self.prompt,
            "type": self.type,
            "answered": self.answered,
            "counts": self.counts,
            "percentages": self.percentages,
            "average": self.average,
            "text_answers": list(self.text_answers),
            "average_rank": self.average_rank,
            "chart": self.chart_data(),
        }


@dataclass(frozen=True)
class SurveyResults:
    survey_id: str
    total_responses: int
    questions: tuple[QuestionResult, ...]

    def question(self, question_id: str) -> QuestionResult:
        for result in self.questions:
            if result.question_id == question_id:
                return result
        raise InvalidSurveyError(f"unknown question: {question_id!r}")

    def to_dict(self) -> dict:
        return {
            "survey_id": self.survey_id,
            "total_responses": self.total_responses,
            "questions": [q.to_dict() for q in self.questions],
        }


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Surveys:
    """Registry of surveys, issued tokens and responses (in-memory)."""

    def __init__(self) -> None:
        self._surveys: dict[str, Survey] = {}
        self._responses: dict[str, list[Response]] = {}
        self._tokens: dict[str, dict[str, bool]] = {}  # survey -> hash -> used
        self._counter = 0
        self._lock = threading.RLock()

    def add_survey(self, survey: Survey) -> Survey:
        with self._lock:
            if survey.id in self._surveys:
                raise DuplicateSurveyError(survey.id)
            self._surveys[survey.id] = survey
            self._responses[survey.id] = []
            self._tokens[survey.id] = {}
            return survey

    def create_survey(self, *args: Any, **kwargs: Any) -> Survey:
        return self.add_survey(Survey(*args, **kwargs))

    def create_poll(self, *args: Any, **kwargs: Any) -> Poll:
        poll = Poll(*args, **kwargs)
        self.add_survey(poll)
        return poll

    def get_survey(self, survey_id: str) -> Survey:
        survey = self._surveys.get(survey_id)
        if survey is None:
            raise SurveyNotFoundError(survey_id)
        return survey

    def list_surveys(self) -> list[Survey]:
        return [self._surveys[key] for key in sorted(self._surveys)]

    def issue_token(self, survey_id: str) -> str:
        """Mint a single-use response token; only its hash is retained."""
        survey = self.get_survey(survey_id)
        if survey.anonymous:
            raise InvalidTokenError("anonymous surveys do not use tokens")
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._tokens[survey_id][_hash_token(token)] = False
        return token

    def submit(
        self,
        survey_id: str,
        answers: dict[str, Any],
        *,
        token: str | None = None,
        now: datetime | None = None,
    ) -> Response:
        survey = self.get_survey(survey_id)
        moment = _aware(now, "now") or datetime.now(UTC)
        if not survey.is_open(moment):
            raise SurveyClosedError(f"survey {survey_id!r} is {survey.status(moment)}")
        if not isinstance(answers, dict):
            raise InvalidResponseError("answers must be a dict of question_id -> answer")
        unknown = set(answers) - {q.id for q in survey.questions}
        if unknown:
            raise InvalidResponseError(f"unknown question ids: {sorted(unknown)}")
        with self._lock:
            token_hash: str | None = None
            if not survey.anonymous:
                if not token:
                    raise InvalidTokenError("this survey requires a response token")
                token_hash = _hash_token(token)
                issued = self._tokens[survey_id]
                if token_hash not in issued:
                    raise InvalidTokenError("unknown response token")
                if issued[token_hash]:
                    raise InvalidTokenError("response token already used")
            # Validate in question order against branching on the cleaned
            # answers so far: hidden questions are neither required nor
            # stored, and a hidden antecedent cannot reveal a dependent.
            cleaned: dict[str, Any] = {}
            for question in survey.questions:
                visible_ids = {q.id for q in survey.visible_questions(cleaned)}
                if question.id not in visible_ids:
                    continue
                if question.id not in answers or answers[question.id] is None:
                    if question.required:
                        raise InvalidResponseError(f"{question.id}: answer is required")
                    continue
                cleaned[question.id] = question.validate_answer(answers[question.id])
            if token_hash is not None:
                self._tokens[survey_id][token_hash] = True
            self._counter += 1
            response = Response(
                id=f"r{self._counter}",
                survey_id=survey_id,
                answers=cleaned,
                submitted_at=moment,
                token_hash=token_hash,
            )
            self._responses[survey_id].append(response)
            return response

    def responses(self, survey_id: str) -> list[Response]:
        self.get_survey(survey_id)
        with self._lock:
            return list(self._responses[survey_id])

    def results(self, survey_id: str) -> SurveyResults:
        survey = self.get_survey(survey_id)
        responses = self.responses(survey_id)
        return SurveyResults(
            survey_id=survey_id,
            total_responses=len(responses),
            questions=tuple(_aggregate(q, responses) for q in survey.questions),
        )

    def export_json(self, survey_id: str) -> str:
        """Survey definition + results + responses as JSON text."""
        survey = self.get_survey(survey_id)
        payload = {
            "survey": survey.to_dict(),
            "results": self.results(survey_id).to_dict(),
            "responses": [r.to_dict() for r in self.responses(survey_id)],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)

    def export_csv(self, survey_id: str) -> str:
        """One row per response; multi/ranking answers joined with ``;``.

        Anonymous surveys export an empty ``token_hash`` column (no identity
        was stored); token surveys export the hash, never the raw token.
        """
        survey = self.get_survey(survey_id)
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(
            ["response_id", "submitted_at", "token_hash", *[q.id for q in survey.questions]]
        )
        for response in self.responses(survey_id):
            row: list[Any] = [
                response.id,
                response.submitted_at.isoformat(),
                response.token_hash or "",
            ]
            for question in survey.questions:
                value = response.answers.get(question.id, "")
                if isinstance(value, (list, tuple)):
                    value = ";".join(str(v) for v in value)
                row.append(value)
            writer.writerow(row)
        return buffer.getvalue()

    def export_results_csv(self, survey_id: str) -> str:
        """Aggregated counts/percentages, one row per question option."""
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["question_id", "option", "count", "percentage", "average"])
        for result in self.results(survey_id).questions:
            if result.counts:
                for label, count in result.counts.items():
                    writer.writerow(
                        [
                            result.question_id,
                            label,
                            count,
                            result.percentages.get(label, 0.0),
                            "" if result.average is None else result.average,
                        ]
                    )
            else:
                writer.writerow(
                    [
                        result.question_id,
                        "",
                        result.answered,
                        "",
                        "" if result.average is None else result.average,
                    ]
                )
        return buffer.getvalue()


def _percentages(counts: dict[str, int], denominator: int) -> dict[str, float]:
    if denominator == 0:
        return {label: 0.0 for label in counts}
    return {label: round(100.0 * count / denominator, 2) for label, count in counts.items()}


def _aggregate(question: Question, responses: list[Response]) -> QuestionResult:
    answers = [r.answers[question.id] for r in responses if question.id in r.answers]
    answered = len(answers)
    base: dict[str, Any] = {
        "question_id": question.id,
        "prompt": question.prompt,
        "type": QuestionType.coerce(question.type).value,
        "answered": answered,
    }
    if question.type is QuestionType.SINGLE_CHOICE:
        counts = {option: answers.count(option) for option in question.options}
        return QuestionResult(**base, counts=counts, percentages=_percentages(counts, answered))
    if question.type is QuestionType.MULTI_CHOICE:
        counts = {option: sum(1 for a in answers if option in a) for option in question.options}
        # Percentage of respondents who picked the option (can sum > 100).
        return QuestionResult(**base, counts=counts, percentages=_percentages(counts, answered))
    if question.type is QuestionType.RATING:
        counts = {
            str(value): answers.count(value)
            for value in range(question.min_rating, question.max_rating + 1)
        }
        average = round(sum(answers) / answered, 4) if answered else None
        return QuestionResult(
            **base, counts=counts, percentages=_percentages(counts, answered), average=average
        )
    if question.type is QuestionType.YES_NO:
        counts = {"yes": sum(1 for a in answers if a), "no": sum(1 for a in answers if not a)}
        average = round(counts["yes"] / answered, 4) if answered else None
        return QuestionResult(
            **base, counts=counts, percentages=_percentages(counts, answered), average=average
        )
    if question.type is QuestionType.RANKING:
        first = {
            option: sum(1 for a in answers if a and a[0] == option) for option in question.options
        }
        average_rank = {
            option: (
                round(sum(a.index(option) + 1 for a in answers) / answered, 4) if answered else 0.0
            )
            for option in question.options
        }
        return QuestionResult(
            **base,
            counts=first,
            percentages=_percentages(first, answered),
            average_rank=average_rank,
        )
    return QuestionResult(**base, text_answers=tuple(answers))
