# spanstack-lms: courses, enrollment, progress, quizzes, certificates, store.
import json
from datetime import UTC, datetime, timedelta

import pytest
from spanstack_lms import (
    AttemptsExhaustedError,
    CapacityFullError,
    Course,
    EnrollmentError,
    EnrollmentStatus,
    Lesson,
    Lms,
    Module,
    NotFoundError,
    PrerequisiteError,
    Question,
    QuestionType,
    Quiz,
    QuizError,
    SqliteLmsStore,
    ValidationError,
    make_course,
    normalize_answer,
)


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


def make_lms(**course_kwargs):
    clock = FakeClock()
    lms = Lms(clock=clock)
    lms.add_course(
        make_course(
            "py101",
            "Python Basics",
            [
                ("m1", "Intro", [("l1", "Setup"), ("l2", "Variables")]),
                ("m2", "Flow", [("l3", "Loops"), ("l4", "Functions")]),
            ],
            **course_kwargs,
        )
    )
    return lms, clock


def add_quiz(lms, **kwargs):
    quiz = Quiz(
        id="q1",
        course_id="py101",
        title="Check",
        questions=[
            Question("a", "2+2?", QuestionType.MULTIPLE_CHOICE, "4", choices=["3", "4"]),
            Question("b", "Python is typed?", QuestionType.TRUE_FALSE, True),
            Question("c", "Capital of France?", QuestionType.SHORT_ANSWER, ["Paris"]),
        ],
        **kwargs,
    )
    return lms.add_quiz(quiz)


def complete_all(lms, student="ada"):
    for lesson_id in ("l1", "l2", "l3", "l4"):
        lms.complete_lesson(student, "py101", lesson_id)


def test_lessons_are_ordered_across_modules():
    lms, _ = make_lms()
    assert lms.get_course("py101").lesson_ids() == ["l1", "l2", "l3", "l4"]


def test_duplicate_course_and_lesson_ids_rejected():
    lms, _ = make_lms()
    with pytest.raises(ValidationError):
        lms.add_course(Course(id="py101", title="Again"))
    module = Module(id="m", title="M")
    module.add_lesson(Lesson(id="x", title="X"))
    with pytest.raises(ValidationError):
        module.add_lesson(Lesson(id="x", title="X2"))


def test_enroll_and_duplicate_enrollment_rejected():
    lms, _ = make_lms()
    enrollment = lms.enroll("ada", "py101")
    assert enrollment.status is EnrollmentStatus.ENROLLED
    with pytest.raises(EnrollmentError):
        lms.enroll("ada", "py101")
    with pytest.raises(NotFoundError):
        lms.enroll("ada", "nope")


def test_capacity_full_without_waitlist_raises():
    lms, _ = make_lms(capacity=1)
    lms.enroll("ada", "py101")
    with pytest.raises(CapacityFullError):
        lms.enroll("bob", "py101")


def test_waitlist_and_promotion_on_unenroll():
    lms, clock = make_lms(capacity=1)
    lms.enroll("ada", "py101")
    clock.advance(minutes=1)
    assert lms.enroll("bob", "py101", waitlist=True).status is EnrollmentStatus.WAITLISTED
    clock.advance(minutes=1)
    lms.enroll("cid", "py101", waitlist=True)
    assert [e.student_id for e in lms.waitlist("py101")] == ["bob", "cid"]
    with pytest.raises(EnrollmentError):
        lms.complete_lesson("bob", "py101", "l1")  # waitlisted cannot progress
    lms.unenroll("ada", "py101")
    assert lms.enrollment("bob", "py101").status is EnrollmentStatus.ENROLLED
    assert [e.student_id for e in lms.waitlist("py101")] == ["cid"]


def test_unlimited_capacity_never_waitlists():
    lms, _ = make_lms()
    for i in range(20):
        assert lms.enroll(f"s{i}", "py101").status is EnrollmentStatus.ENROLLED


def test_progress_percent_and_completion():
    lms, _ = make_lms()
    lms.enroll("ada", "py101")
    progress = lms.complete_lesson("ada", "py101", "l1")
    assert (progress.completed, progress.total, progress.percent) == (1, 4, 25.0)
    assert not progress.is_complete
    lms.complete_lesson("ada", "py101", "l1")  # idempotent
    assert lms.progress("ada", "py101").completed == 1
    complete_all(lms)
    progress = lms.progress("ada", "py101")
    assert progress.percent == 100.0 and progress.is_complete
    assert lms.has_completed("ada", "py101")


def test_progress_for_unenrolled_student_is_zero():
    lms, _ = make_lms()
    progress = lms.progress("ghost", "py101")
    assert progress.completed == 0 and not progress.is_complete
    with pytest.raises(EnrollmentError):
        lms.complete_lesson("ghost", "py101", "l1")


def test_unknown_lesson_rejected():
    lms, _ = make_lms()
    lms.enroll("ada", "py101")
    with pytest.raises(NotFoundError):
        lms.complete_lesson("ada", "py101", "zz")


def test_prerequisite_blocks_until_completed():
    lms, _ = make_lms()
    lms.add_course(
        make_course("py201", "Advanced", [("m", "M", [("a1", "A")])], prerequisites=["py101"])
    )
    with pytest.raises(PrerequisiteError):
        lms.enroll("ada", "py201")
    lms.enroll("ada", "py101")
    with pytest.raises(PrerequisiteError):
        lms.enroll("ada", "py201")  # enrolled but not completed
    complete_all(lms)
    assert lms.enroll("ada", "py201").status is EnrollmentStatus.ENROLLED


def test_prerequisite_must_exist_and_not_be_self():
    lms = Lms()
    with pytest.raises(NotFoundError):
        lms.add_course(Course(id="x", title="X", prerequisites=["missing"]))
    with pytest.raises(ValidationError):
        Course(id="x", title="X", prerequisites=["x"])


def test_quiz_grading_all_question_types():
    lms, _ = make_lms()
    add_quiz(lms)
    lms.enroll("ada", "py101")
    attempt = lms.submit_quiz("ada", "q1", {"a": "4", "b": "true", "c": "  PARIS! "})
    assert attempt.score_percent == 100.0 and attempt.passed
    assert attempt.per_question == {"a": True, "b": True, "c": True}
    assert lms.has_passed("ada", "q1")


def test_quiz_partial_score_and_passing_threshold():
    lms, _ = make_lms()
    add_quiz(lms, passing_score=70)
    lms.enroll("ada", "py101")
    attempt = lms.submit_quiz("ada", "q1", {"a": "4", "b": False})  # c unanswered
    assert attempt.score_percent == pytest.approx(33.33)
    assert not attempt.passed
    assert attempt.per_question["c"] is False


def test_quiz_weighted_points():
    lms, _ = make_lms()
    lms.add_quiz(
        Quiz(
            id="w",
            course_id="py101",
            title="W",
            passing_score=50,
            questions=[
                Question("a", "?", QuestionType.TRUE_FALSE, True, points=3),
                Question("b", "?", QuestionType.TRUE_FALSE, True, points=1),
            ],
        )
    )
    lms.enroll("ada", "py101")
    attempt = lms.submit_quiz("ada", "w", {"a": True, "b": False})
    assert attempt.score_percent == 75.0 and attempt.passed


def test_quiz_attempt_limit_and_retake():
    lms, _ = make_lms()
    add_quiz(lms, max_attempts=2)
    lms.enroll("ada", "py101")
    first = lms.submit_quiz("ada", "q1", {"a": "3"})
    assert first.attempt_number == 1 and not first.passed
    second = lms.submit_quiz("ada", "q1", {"a": "4", "b": True, "c": "paris"})
    assert second.attempt_number == 2 and second.passed
    with pytest.raises(AttemptsExhaustedError):
        lms.submit_quiz("ada", "q1", {"a": "4"})
    assert lms.best_score("ada", "q1") == 100.0
    assert len(lms.attempts("ada", "q1")) == 2


def test_quiz_requires_enrollment_and_known_questions():
    lms, _ = make_lms()
    add_quiz(lms)
    with pytest.raises(EnrollmentError):
        lms.submit_quiz("ghost", "q1", {})
    lms.enroll("ada", "py101")
    with pytest.raises(QuizError):
        lms.submit_quiz("ada", "q1", {"nope": 1})


def test_question_validation():
    with pytest.raises(ValidationError):
        Question("a", "?", QuestionType.MULTIPLE_CHOICE, "9", choices=["3", "4"])
    with pytest.raises(ValidationError):
        Question("a", "?", QuestionType.TRUE_FALSE, "yes")
    with pytest.raises(ValidationError):
        Quiz(id="q", course_id="c", title="T", passing_score=101)


def test_normalize_answer_accents_and_punctuation():
    assert normalize_answer("  Café—AU  lait! ") == "cafe au lait"
    assert normalize_answer("New-York") == "new york"


def test_certificate_requires_completion_and_passed_quizzes():
    lms, _ = make_lms()
    add_quiz(lms)
    lms.enroll("ada", "py101")
    with pytest.raises(EnrollmentError):
        lms.issue_certificate("ada", "py101")
    complete_all(lms)
    with pytest.raises(EnrollmentError):  # quiz not passed yet
        lms.issue_certificate("ada", "py101")
    lms.submit_quiz("ada", "q1", {"a": "4", "b": True, "c": "Paris"})
    cert = lms.issue_certificate("ada", "py101", student_name="Ada Lovelace")
    assert cert.course_title == "Python Basics"
    assert lms.verify_certificate(cert.verification_code) is cert
    assert lms.verify_certificate(cert.verification_code.lower()) is cert
    assert lms.verify_certificate("DEADBEEF") is None
    # Re-issuing returns the same certificate.
    assert lms.issue_certificate("ada", "py101") is cert


def test_certificate_html_and_json_render_escaped():
    lms, _ = make_lms()
    lms.enroll("ada", "py101")
    complete_all(lms)
    cert = lms.issue_certificate("ada", "py101", student_name="<Ada & Co>")
    html_text = cert.render_html()
    assert "&lt;Ada &amp; Co&gt;" in html_text
    assert cert.verification_code in html_text
    data = json.loads(cert.render_json())
    assert data["student_id"] == "ada" and data["course_id"] == "py101"
    assert data["verification_code"] == cert.verification_code


def test_sqlite_store_round_trip(tmp_path):
    lms, clock = make_lms(capacity=1)
    add_quiz(lms, max_attempts=3)
    lms.enroll("ada", "py101")
    lms.enroll("bob", "py101", waitlist=True)
    complete_all(lms)
    lms.submit_quiz("ada", "q1", {"a": "4", "b": True, "c": "Paris"})
    cert = lms.issue_certificate("ada", "py101")

    store = SqliteLmsStore(tmp_path / "lms.sqlite3")
    assert store.load() is None
    store.save(lms)
    assert store.exists() and store.list_names() == ["default"]
    restored = store.load(clock=clock)
    assert restored.get_course("py101").lesson_ids() == ["l1", "l2", "l3", "l4"]
    assert restored.progress("ada", "py101").is_complete
    assert restored.enrollment("bob", "py101").status is EnrollmentStatus.WAITLISTED
    assert restored.has_passed("ada", "q1")
    assert restored.verify_certificate(cert.verification_code) is not None
    assert store.delete() and not store.exists()
    store.close()


def test_to_dict_from_dict_round_trip_with_prerequisites():
    lms, clock = make_lms()
    lms.add_course(
        make_course("py201", "Advanced", [("m", "M", [("a1", "A")])], prerequisites=["py101"])
    )
    restored = Lms.from_dict(lms.to_dict(), clock=clock)
    assert restored.get_course("py201").prerequisites == ["py101"]


def test_empty_course_is_not_complete():
    lms = Lms()
    lms.add_course(Course(id="empty", title="Empty"))
    lms.enroll("ada", "empty")
    progress = lms.progress("ada", "empty")
    assert progress.total == 0 and not progress.is_complete
    with pytest.raises(EnrollmentError):
        lms.issue_certificate("ada", "empty")
