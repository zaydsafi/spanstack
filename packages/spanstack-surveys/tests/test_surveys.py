# spanstack-surveys: polls/surveys, branching, tokens, results, export, windows.
import csv
import io
import json
from datetime import UTC, datetime, timedelta

import pytest

from spanstack_surveys import (
    BranchRule,
    Condition,
    DuplicateSurveyError,
    InvalidResponseError,
    InvalidSurveyError,
    InvalidTokenError,
    Poll,
    Question,
    QuestionType,
    Survey,
    SurveyClosedError,
    SurveyNotFoundError,
    Surveys,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def feedback(**kwargs):
    return Survey(
        id="feedback",
        title="Feedback",
        questions=[
            Question("happy", "Happy?", "yes_no"),
            Question(
                "why_not",
                "What went wrong?",
                "text",
                visible_if=Condition("happy", "eq", False),
            ),
            Question("score", "Score", "rating", min_rating=1, max_rating=5),
            Question("topics", "Topics", "multi_choice", options=("a", "b", "c"), required=False),
        ],
        **kwargs,
    )


def anon_surveys():
    surveys = Surveys()
    surveys.add_survey(feedback(anonymous=True))
    return surveys


def test_poll_shorthand_and_results():
    surveys = Surveys()
    surveys.create_poll("lunch", "Lunch?", options=["Pizza", "Sushi"], anonymous=True)
    surveys.submit("lunch", {"choice": "Pizza"}, now=NOW)
    surveys.submit("lunch", {"choice": "Pizza"}, now=NOW)
    surveys.submit("lunch", {"choice": "Sushi"}, now=NOW)
    result = surveys.results("lunch").question("choice")
    assert result.counts == {"Pizza": 2, "Sushi": 1}
    assert result.percentages == {"Pizza": 66.67, "Sushi": 33.33}
    assert result.chart_data() == {
        "labels": ["Pizza", "Sushi"],
        "values": [2, 1],
        "percentages": [66.67, 33.33],
    }


def test_poll_requires_options_or_question():
    with pytest.raises(InvalidSurveyError):
        Poll("p", "Title")
    poll = Poll("p", "Title", question=Question("q", "Ok?", "yes_no"))
    assert poll.questions[0].type is QuestionType.YES_NO


def test_question_validation():
    with pytest.raises(InvalidSurveyError):
        Question("q", "Pick", "single_choice", options=("only",))
    with pytest.raises(InvalidSurveyError):
        Question("q", "Pick", "single_choice", options=("a", "a"))
    with pytest.raises(InvalidSurveyError):
        Question("q", "Rate", "rating", min_rating=5, max_rating=5)
    with pytest.raises(InvalidSurveyError):
        Question("q", "Text", "text", options=("a", "b"))
    with pytest.raises(InvalidSurveyError):
        Question("q", "?", "bogus_type")


def test_survey_validation():
    with pytest.raises(InvalidSurveyError):
        Survey(id="s", title="T", questions=[])
    with pytest.raises(InvalidSurveyError):
        Survey(
            id="s", title="T", questions=[Question("q", "A", "text"), Question("q", "B", "text")]
        )
    with pytest.raises(InvalidSurveyError):
        Survey(
            id="s", title="T", questions=[Question("q", "A", "text")], opens_at=NOW, closes_at=NOW
        )
    with pytest.raises(InvalidSurveyError):
        Survey(
            id="s",
            title="T",
            questions=[Question("q", "A", "text", visible_if=Condition("ghost", "eq", 1))],
        )


def test_duplicate_and_unknown_survey():
    surveys = anon_surveys()
    with pytest.raises(DuplicateSurveyError):
        surveys.add_survey(feedback(anonymous=True))
    with pytest.raises(SurveyNotFoundError):
        surveys.get_survey("nope")


def test_branching_visible_if_show_and_hide():
    survey = feedback(anonymous=True)
    assert [q.id for q in survey.visible_questions({})] == ["happy", "score", "topics"]
    assert "why_not" in [q.id for q in survey.visible_questions({"happy": False})]
    assert "why_not" not in [q.id for q in survey.visible_questions({"happy": True})]


def test_branching_hidden_answer_dropped_and_not_required():
    surveys = anon_surveys()
    response = surveys.submit("feedback", {"happy": True, "why_not": "sneaky", "score": 5}, now=NOW)
    assert "why_not" not in response.answers
    with pytest.raises(InvalidResponseError):
        surveys.submit("feedback", {"happy": False, "score": 2}, now=NOW)


def test_branch_rule_skip_and_show():
    survey = Survey(
        id="s",
        title="T",
        questions=[
            Question("age", "Age group", "single_choice", options=("kid", "adult")),
            Question("beer", "Beer?", "yes_no", required=False),
            Question("juice", "Juice?", "yes_no", required=False),
        ],
        rules=[
            BranchRule(Condition("age", "eq", "kid"), skip=("beer",)),
            BranchRule(Condition("age", "eq", "kid"), show=("juice",)),
        ],
        anonymous=True,
    )
    assert [q.id for q in survey.visible_questions({})] == ["age", "beer"]
    assert [q.id for q in survey.visible_questions({"age": "kid"})] == ["age", "juice"]
    assert [q.id for q in survey.visible_questions({"age": "adult"})] == ["age", "beer"]


def test_condition_operators():
    assert Condition("q", "gt", 3).matches({"q": 4})
    assert not Condition("q", "gt", 3).matches({})
    assert Condition("q", "in", ["a", "b"]).matches({"q": ["b", "c"]})
    assert Condition("q", "not_in", ["a"]).matches({"q": "z"})
    assert Condition("q", "answered").matches({"q": False})
    assert not Condition("q", "neq", "a").matches({})  # unknown is not "different"
    with pytest.raises(InvalidSurveyError):
        Condition("q", "contains", "a")


def test_all_question_types_submit_and_aggregate():
    surveys = Surveys()
    surveys.create_survey(
        "all",
        "All types",
        anonymous=True,
        questions=[
            Question("single", "One", "single_choice", options=("x", "y")),
            Question("multi", "Many", "multi_choice", options=("a", "b", "c")),
            Question("rating", "Rate", "rating", min_rating=1, max_rating=5),
            Question("text", "Words", "text"),
            Question("yn", "Yes?", "yes_no"),
            Question("rank", "Rank", "ranking", options=("p", "q", "r")),
        ],
    )
    surveys.submit(
        "all",
        {
            "single": "x",
            "multi": ["a", "b"],
            "rating": 4,
            "text": "great",
            "yn": True,
            "rank": ["p", "q", "r"],
        },
        now=NOW,
    )
    surveys.submit(
        "all",
        {
            "single": "x",
            "multi": ["a"],
            "rating": 2,
            "text": "meh",
            "yn": False,
            "rank": ["q", "p", "r"],
        },
        now=NOW,
    )
    results = surveys.results("all")
    assert results.total_responses == 2
    assert results.question("multi").percentages == {"a": 100.0, "b": 50.0, "c": 0.0}
    assert results.question("rating").average == 3.0
    assert results.question("rating").counts["4"] == 1
    assert results.question("text").text_answers == ("great", "meh")
    assert results.question("yn").counts == {"yes": 1, "no": 1}
    assert results.question("yn").average == 0.5
    rank = results.question("rank")
    assert rank.counts == {"p": 1, "q": 1, "r": 0}
    assert rank.average_rank == {"p": 1.5, "q": 1.5, "r": 3.0}


def test_invalid_answers_rejected():
    surveys = anon_surveys()
    bad = [
        {"happy": "yes", "score": 3},  # yes_no needs bool
        {"happy": True, "score": 9},  # rating out of range
        {"happy": True, "score": True},  # bool is not a rating
        {"happy": True, "score": 3, "topics": ["a", "a"]},  # duplicate choice
        {"happy": True, "score": 3, "topics": ["zzz"]},  # unknown option
        {"happy": True, "score": 3, "ghost": 1},  # unknown question
        {"score": 3},  # missing required
    ]
    for answers in bad:
        with pytest.raises(InvalidResponseError):
            surveys.submit("feedback", answers, now=NOW)
    assert surveys.results("feedback").total_responses == 0


def test_ranking_must_be_full_permutation():
    surveys = Surveys()
    surveys.create_survey(
        "r",
        "Rank",
        anonymous=True,
        questions=[Question("rank", "Rank", "ranking", options=("a", "b", "c"))],
    )
    with pytest.raises(InvalidResponseError):
        surveys.submit("r", {"rank": ["a", "b"]}, now=NOW)
    with pytest.raises(InvalidResponseError):
        surveys.submit("r", {"rank": ["a", "a", "c"]}, now=NOW)


def test_text_max_length_and_strip():
    surveys = Surveys()
    surveys.create_survey(
        "t", "T", anonymous=True, questions=[Question("note", "Note", "text", max_length=5)]
    )
    assert surveys.submit("t", {"note": "  hi "}, now=NOW).answers["note"] == "hi"
    with pytest.raises(InvalidResponseError):
        surveys.submit("t", {"note": "too long text"}, now=NOW)


def test_anonymous_stores_no_identity():
    surveys = anon_surveys()
    response = surveys.submit("feedback", {"happy": True, "score": 5}, token="some-token", now=NOW)
    assert response.token_hash is None
    assert "some-token" not in surveys.export_json("feedback")
    assert "some-token" not in surveys.export_csv("feedback")
    with pytest.raises(InvalidTokenError):
        surveys.issue_token("feedback")


def test_token_one_response_per_token():
    surveys = Surveys()
    surveys.add_survey(feedback())  # token mode
    token = surveys.issue_token("feedback")
    response = surveys.submit("feedback", {"happy": True, "score": 4}, token=token, now=NOW)
    assert response.token_hash and token not in response.token_hash
    with pytest.raises(InvalidTokenError):
        surveys.submit("feedback", {"happy": True, "score": 4}, token=token, now=NOW)


def test_token_required_and_unknown_rejected():
    surveys = Surveys()
    surveys.add_survey(feedback())
    with pytest.raises(InvalidTokenError):
        surveys.submit("feedback", {"happy": True, "score": 4}, now=NOW)
    with pytest.raises(InvalidTokenError):
        surveys.submit("feedback", {"happy": True, "score": 4}, token="forged", now=NOW)


def test_failed_validation_does_not_burn_token():
    surveys = Surveys()
    surveys.add_survey(feedback())
    token = surveys.issue_token("feedback")
    with pytest.raises(InvalidResponseError):
        surveys.submit("feedback", {"happy": True, "score": 99}, token=token, now=NOW)
    assert (
        surveys.submit("feedback", {"happy": True, "score": 4}, token=token, now=NOW).answers[
            "score"
        ]
        == 4
    )


def test_open_close_windows_injected_now():
    surveys = Surveys()
    surveys.add_survey(feedback(anonymous=True, opens_at=NOW, closes_at=NOW + timedelta(days=7)))
    survey = surveys.get_survey("feedback")
    assert survey.status(NOW - timedelta(seconds=1)) == "scheduled"
    assert survey.status(NOW) == "open"
    assert survey.status(NOW + timedelta(days=7)) == "closed"
    with pytest.raises(SurveyClosedError):
        surveys.submit("feedback", {"happy": True, "score": 1}, now=NOW - timedelta(seconds=1))
    with pytest.raises(SurveyClosedError):
        surveys.submit("feedback", {"happy": True, "score": 1}, now=NOW + timedelta(days=7))
    surveys.submit("feedback", {"happy": True, "score": 1}, now=NOW)


def test_manual_close_and_reopen():
    surveys = anon_surveys()
    survey = surveys.get_survey("feedback")
    survey.close()
    assert not survey.is_open(NOW)
    with pytest.raises(SurveyClosedError):
        surveys.submit("feedback", {"happy": True, "score": 1}, now=NOW)
    survey.reopen()
    surveys.submit("feedback", {"happy": True, "score": 1}, now=NOW)


def test_naive_datetimes_rejected():
    with pytest.raises(InvalidSurveyError):
        feedback(opens_at=datetime(2026, 1, 1))
    with pytest.raises(InvalidSurveyError):
        anon_surveys().submit("feedback", {"happy": True, "score": 1}, now=datetime(2026, 1, 1))


def test_export_csv_responses():
    surveys = anon_surveys()
    surveys.submit(
        "feedback",
        {"happy": False, "why_not": "slow, buggy", "score": 2, "topics": ["a", "b"]},
        now=NOW,
    )
    rows = list(csv.reader(io.StringIO(surveys.export_csv("feedback"))))
    assert rows[0] == [
        "response_id",
        "submitted_at",
        "token_hash",
        "happy",
        "why_not",
        "score",
        "topics",
    ]
    assert rows[1][2] == ""  # anonymous: no identity
    assert rows[1][4] == "slow, buggy"  # csv quoting round-trips
    assert rows[1][6] == "a;b"


def test_export_json_structure():
    surveys = anon_surveys()
    surveys.submit("feedback", {"happy": True, "score": 5}, now=NOW)
    payload = json.loads(surveys.export_json("feedback"))
    assert payload["survey"]["id"] == "feedback"
    assert payload["results"]["total_responses"] == 1
    assert payload["responses"][0]["answers"] == {"happy": True, "score": 5}
    assert payload["responses"][0]["token_hash"] is None


def test_export_results_csv():
    surveys = Surveys()
    surveys.create_poll("lunch", "Lunch?", options=["Pizza", "Sushi"], anonymous=True)
    surveys.submit("lunch", {"choice": "Pizza"}, now=NOW)
    rows = list(csv.reader(io.StringIO(surveys.export_results_csv("lunch"))))
    assert rows[0] == ["question_id", "option", "count", "percentage", "average"]
    assert ["choice", "Pizza", "1", "100.0", ""] in rows
    assert ["choice", "Sushi", "0", "0.0", ""] in rows


def test_empty_results_are_zeroed():
    results = anon_surveys().results("feedback")
    assert results.total_responses == 0
    score = results.question("score")
    assert score.average is None
    assert set(score.counts.values()) == {0}
    assert set(score.percentages.values()) == {0.0}


def test_optional_question_may_be_skipped():
    surveys = anon_surveys()
    response = surveys.submit("feedback", {"happy": True, "score": 3}, now=NOW)
    assert "topics" not in response.answers
    assert surveys.results("feedback").question("topics").answered == 0
