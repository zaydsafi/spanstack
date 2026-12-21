"""Spanstack LMS: courses, enrollment, progress, quizzes, certificates.

In-memory service (:class:`Lms`) with ordered course/module/lesson
structure, capacity + waitlist enrollment, prerequisite gating, lesson
progress, graded quizzes (multiple-choice, true/false, short-answer)
with attempt limits, and verifiable completion certificates.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import unicodedata
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

__all__ = [
    "AttemptsExhaustedError",
    "CapacityFullError",
    "Certificate",
    "Course",
    "Enrollment",
    "EnrollmentError",
    "EnrollmentStatus",
    "Lesson",
    "Lms",
    "LmsError",
    "Module",
    "NotFoundError",
    "PrerequisiteError",
    "Progress",
    "Question",
    "QuestionType",
    "Quiz",
    "QuizAttempt",
    "QuizError",
    "ValidationError",
    "normalize_answer",
]


class LmsError(Exception):
    """Base error for the LMS package."""


class NotFoundError(LmsError):
    """A course, lesson, quiz, enrollment or certificate does not exist."""


class ValidationError(LmsError):
    """Invalid definition or input (duplicate ids, bad scores, ...)."""


class EnrollmentError(LmsError):
    """Enrollment is not allowed or not in the required state."""


class CapacityFullError(EnrollmentError):
    """Course is at capacity and no waitlist was requested/allowed."""


class PrerequisiteError(EnrollmentError):
    """A prerequisite course has not been completed."""


class QuizError(LmsError):
    """Quiz submission is invalid."""


class AttemptsExhaustedError(QuizError):
    """The student has used all allowed quiz attempts."""


class EnrollmentStatus(StrEnum):
    ENROLLED = "enrolled"
    WAITLISTED = "waitlisted"


class QuestionType(StrEnum):
    MULTIPLE_CHOICE = "multiple_choice"
    TRUE_FALSE = "true_false"
    SHORT_ANSWER = "short_answer"


def _now() -> datetime:
    return datetime.now(UTC)


def normalize_answer(text: str) -> str:
    """Normalize a short answer: casefold, strip accents/punctuation/space."""
    decomposed = unicodedata.normalize("NFKD", str(text))
    ascii_text = "".join(c for c in decomposed if not unicodedata.combining(c))
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", ascii_text.casefold())
    return " ".join(cleaned.split())


@dataclass
class Lesson:
    id: str
    title: str
    content: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "content": self.content}


@dataclass
class Module:
    id: str
    title: str
    lessons: list[Lesson] = field(default_factory=list)

    def add_lesson(self, lesson: Lesson) -> Lesson:
        if any(existing.id == lesson.id for existing in self.lessons):
            raise ValidationError(f"duplicate lesson id {lesson.id!r} in module {self.id!r}")
        self.lessons.append(lesson)
        return lesson

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "lessons": [lesson.to_dict() for lesson in self.lessons],
        }


@dataclass
class Course:
    id: str
    title: str
    description: str = ""
    modules: list[Module] = field(default_factory=list)
    capacity: int | None = None  # None = unlimited
    prerequisites: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.id or not self.title:
            raise ValidationError("course id and title are required")
        if self.capacity is not None and self.capacity < 0:
            raise ValidationError("capacity must be >= 0 or None")
        if self.id in self.prerequisites:
            raise ValidationError("a course cannot be its own prerequisite")

    def add_module(self, module: Module) -> Module:
        if any(existing.id == module.id for existing in self.modules):
            raise ValidationError(f"duplicate module id {module.id!r} in course {self.id!r}")
        self.modules.append(module)
        return module

    @property
    def lessons(self) -> list[Lesson]:
        """All lessons in course order (module order, then lesson order)."""
        return [lesson for module in self.modules for lesson in module.lessons]

    def lesson_ids(self) -> list[str]:
        return [lesson.id for lesson in self.lessons]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "capacity": self.capacity,
            "prerequisites": list(self.prerequisites),
            "modules": [module.to_dict() for module in self.modules],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Course:
        course = cls(
            id=data["id"],
            title=data["title"],
            description=data.get("description", ""),
            capacity=data.get("capacity"),
            prerequisites=list(data.get("prerequisites", [])),
        )
        for module_data in data.get("modules", []):
            module = Module(id=module_data["id"], title=module_data["title"])
            for lesson_data in module_data.get("lessons", []):
                module.add_lesson(Lesson(**lesson_data))
            course.add_module(module)
        return course


@dataclass
class Question:
    id: str
    prompt: str
    type: QuestionType
    # MCQ: correct choice text; true/false: bool; short-answer: accepted
    # answer or list of accepted answers (compared normalized).
    answer: Any
    choices: list[str] = field(default_factory=list)
    points: float = 1.0

    def __post_init__(self) -> None:
        self.type = QuestionType(self.type)
        if self.points <= 0:
            raise ValidationError("question points must be > 0")
        if self.type is QuestionType.MULTIPLE_CHOICE:
            if len(self.choices) < 2:
                raise ValidationError("multiple-choice needs at least two choices")
            if self.answer not in self.choices:
                raise ValidationError("multiple-choice answer must be one of the choices")
        if self.type is QuestionType.TRUE_FALSE and not isinstance(self.answer, bool):
            raise ValidationError("true/false answer must be a bool")

    def grade(self, given: Any) -> bool:
        if self.type is QuestionType.MULTIPLE_CHOICE:
            return given == self.answer
        if self.type is QuestionType.TRUE_FALSE:
            if isinstance(given, str):
                given = {"true": True, "false": False}.get(given.strip().casefold())
            return given is self.answer
        accepted = self.answer if isinstance(self.answer, (list, tuple)) else [self.answer]
        return normalize_answer(str(given)) in {normalize_answer(str(a)) for a in accepted}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "prompt": self.prompt,
            "type": self.type.value,
            "answer": self.answer,
            "choices": list(self.choices),
            "points": self.points,
        }


@dataclass
class Quiz:
    id: str
    course_id: str
    title: str
    questions: list[Question] = field(default_factory=list)
    passing_score: float = 70.0  # percent, 0-100
    max_attempts: int | None = None  # None = unlimited retakes

    def __post_init__(self) -> None:
        if not 0 <= self.passing_score <= 100:
            raise ValidationError("passing_score must be between 0 and 100")
        if self.max_attempts is not None and self.max_attempts < 1:
            raise ValidationError("max_attempts must be >= 1 or None")
        ids = [q.id for q in self.questions]
        if len(ids) != len(set(ids)):
            raise ValidationError("duplicate question ids in quiz")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "course_id": self.course_id,
            "title": self.title,
            "passing_score": self.passing_score,
            "max_attempts": self.max_attempts,
            "questions": [q.to_dict() for q in self.questions],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Quiz:
        return cls(
            id=data["id"],
            course_id=data["course_id"],
            title=data["title"],
            passing_score=data.get("passing_score", 70.0),
            max_attempts=data.get("max_attempts"),
            questions=[Question(**q) for q in data.get("questions", [])],
        )


@dataclass
class Enrollment:
    student_id: str
    course_id: str
    status: EnrollmentStatus
    enrolled_at: datetime
    completed_lessons: list[str] = field(default_factory=list)  # completion order

    def to_dict(self) -> dict[str, Any]:
        return {
            "student_id": self.student_id,
            "course_id": self.course_id,
            "status": self.status.value,
            "enrolled_at": self.enrolled_at.isoformat(),
            "completed_lessons": list(self.completed_lessons),
        }


@dataclass(frozen=True)
class Progress:
    student_id: str
    course_id: str
    completed: int
    total: int
    percent: float
    is_complete: bool


@dataclass
class QuizAttempt:
    student_id: str
    quiz_id: str
    attempt_number: int
    score_percent: float
    passed: bool
    per_question: dict[str, bool]
    submitted_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "student_id": self.student_id,
            "quiz_id": self.quiz_id,
            "attempt_number": self.attempt_number,
            "score_percent": self.score_percent,
            "passed": self.passed,
            "per_question": dict(self.per_question),
            "submitted_at": self.submitted_at.isoformat(),
        }


@dataclass
class Certificate:
    id: str
    student_id: str
    student_name: str
    course_id: str
    course_title: str
    issued_at: datetime
    verification_code: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "student_id": self.student_id,
            "student_name": self.student_name,
            "course_id": self.course_id,
            "course_title": self.course_title,
            "issued_at": self.issued_at.isoformat(),
            "verification_code": self.verification_code,
        }

    def render_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)

    def render_html(self) -> str:
        issued = self.issued_at.date().isoformat()
        return (
            '<!DOCTYPE html>\n<html><head><meta charset="utf-8">'
            f"<title>Certificate - {html.escape(self.course_title)}</title></head><body>"
            '<div class="certificate">'
            "<h1>Certificate of Completion</h1>"
            f"<p>This certifies that <strong>{html.escape(self.student_name)}</strong> "
            f"has completed <strong>{html.escape(self.course_title)}</strong>.</p>"
            f"<p>Issued: {issued}</p>"
            f"<p>Verification code: <code>{html.escape(self.verification_code)}</code></p>"
            "</div></body></html>\n"
        )


class Lms:
    """In-memory learning management service.

    ``clock`` is injectable for deterministic tests. ``secret`` salts
    certificate verification codes; keep it stable if codes must verify
    across restarts (they are also stored, so lookup works regardless).
    """

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = _now,
        secret: str = "spanstack-lms",
    ) -> None:
        self._clock = clock
        self._secret = secret
        self.courses: dict[str, Course] = {}
        self.quizzes: dict[str, Quiz] = {}
        self._enrollments: dict[tuple[str, str], Enrollment] = {}
        self._attempts: list[QuizAttempt] = []
        self._certificates: dict[str, Certificate] = {}  # by verification code

    # -- courses ---------------------------------------------------------
    def add_course(self, course: Course) -> Course:
        if course.id in self.courses:
            raise ValidationError(f"duplicate course id {course.id!r}")
        for prereq in course.prerequisites:
            if prereq not in self.courses:
                raise NotFoundError(f"prerequisite course {prereq!r} does not exist")
        lesson_ids = course.lesson_ids()
        if len(lesson_ids) != len(set(lesson_ids)):
            raise ValidationError(f"duplicate lesson ids in course {course.id!r}")
        self.courses[course.id] = course
        return course

    def get_course(self, course_id: str) -> Course:
        try:
            return self.courses[course_id]
        except KeyError:
            raise NotFoundError(f"unknown course {course_id!r}") from None

    def add_quiz(self, quiz: Quiz) -> Quiz:
        self.get_course(quiz.course_id)
        if quiz.id in self.quizzes:
            raise ValidationError(f"duplicate quiz id {quiz.id!r}")
        if not quiz.questions:
            raise ValidationError("quiz needs at least one question")
        self.quizzes[quiz.id] = quiz
        return quiz

    def get_quiz(self, quiz_id: str) -> Quiz:
        try:
            return self.quizzes[quiz_id]
        except KeyError:
            raise NotFoundError(f"unknown quiz {quiz_id!r}") from None

    # -- enrollment ------------------------------------------------------
    def _enrolled_count(self, course_id: str) -> int:
        return sum(
            1
            for e in self._enrollments.values()
            if e.course_id == course_id and e.status is EnrollmentStatus.ENROLLED
        )

    def enrollment(self, student_id: str, course_id: str) -> Enrollment | None:
        return self._enrollments.get((student_id, course_id))

    def enroll(self, student_id: str, course_id: str, *, waitlist: bool = False) -> Enrollment:
        course = self.get_course(course_id)
        existing = self.enrollment(student_id, course_id)
        if existing is not None:
            raise EnrollmentError(f"{student_id!r} already {existing.status} in {course_id!r}")
        missing = [p for p in course.prerequisites if not self.has_completed(student_id, p)]
        if missing:
            raise PrerequisiteError(f"{student_id!r} must complete {missing} before {course_id!r}")
        status = EnrollmentStatus.ENROLLED
        if course.capacity is not None and self._enrolled_count(course_id) >= course.capacity:
            if not waitlist:
                raise CapacityFullError(f"course {course_id!r} is at capacity")
            status = EnrollmentStatus.WAITLISTED
        enrollment = Enrollment(student_id, course_id, status, self._clock())
        self._enrollments[(student_id, course_id)] = enrollment
        return enrollment

    def unenroll(self, student_id: str, course_id: str) -> Enrollment:
        """Remove an enrollment; promotes the longest-waiting waitlisted student."""
        enrollment = self.enrollment(student_id, course_id)
        if enrollment is None:
            raise NotFoundError(f"{student_id!r} is not enrolled in {course_id!r}")
        del self._enrollments[(student_id, course_id)]
        if enrollment.status is EnrollmentStatus.ENROLLED:
            self._promote_waitlist(course_id)
        return enrollment

    def _promote_waitlist(self, course_id: str) -> None:
        course = self.get_course(course_id)
        while course.capacity is None or self._enrolled_count(course_id) < course.capacity:
            waiting = [
                e
                for e in self._enrollments.values()
                if e.course_id == course_id and e.status is EnrollmentStatus.WAITLISTED
            ]
            if not waiting:
                return
            waiting.sort(key=lambda e: e.enrolled_at)
            waiting[0].status = EnrollmentStatus.ENROLLED

    def waitlist(self, course_id: str) -> list[Enrollment]:
        self.get_course(course_id)
        waiting = [
            e
            for e in self._enrollments.values()
            if e.course_id == course_id and e.status is EnrollmentStatus.WAITLISTED
        ]
        return sorted(waiting, key=lambda e: e.enrolled_at)

    def _require_enrolled(self, student_id: str, course_id: str) -> Enrollment:
        enrollment = self.enrollment(student_id, course_id)
        if enrollment is None:
            raise EnrollmentError(f"{student_id!r} is not enrolled in {course_id!r}")
        if enrollment.status is not EnrollmentStatus.ENROLLED:
            raise EnrollmentError(f"{student_id!r} is waitlisted for {course_id!r}")
        return enrollment

    # -- progress --------------------------------------------------------
    def complete_lesson(self, student_id: str, course_id: str, lesson_id: str) -> Progress:
        course = self.get_course(course_id)
        enrollment = self._require_enrolled(student_id, course_id)
        if lesson_id not in course.lesson_ids():
            raise NotFoundError(f"unknown lesson {lesson_id!r} in course {course_id!r}")
        if lesson_id not in enrollment.completed_lessons:
            enrollment.completed_lessons.append(lesson_id)
        return self.progress(student_id, course_id)

    def progress(self, student_id: str, course_id: str) -> Progress:
        course = self.get_course(course_id)
        enrollment = self.enrollment(student_id, course_id)
        total = len(course.lessons)
        done = 0
        if enrollment is not None:
            valid = set(course.lesson_ids())
            done = len([lid for lid in enrollment.completed_lessons if lid in valid])
        percent = 100.0 if total == 0 else round(done * 100.0 / total, 2)
        return Progress(student_id, course_id, done, total, percent, total > 0 and done == total)

    def has_completed(self, student_id: str, course_id: str) -> bool:
        if course_id not in self.courses:
            return False
        return self.progress(student_id, course_id).is_complete

    # -- quizzes ---------------------------------------------------------
    def attempts(self, student_id: str, quiz_id: str) -> list[QuizAttempt]:
        self.get_quiz(quiz_id)
        return [a for a in self._attempts if a.student_id == student_id and a.quiz_id == quiz_id]

    def best_score(self, student_id: str, quiz_id: str) -> float | None:
        attempts = self.attempts(student_id, quiz_id)
        return max((a.score_percent for a in attempts), default=None)

    def has_passed(self, student_id: str, quiz_id: str) -> bool:
        return any(a.passed for a in self.attempts(student_id, quiz_id))

    def submit_quiz(self, student_id: str, quiz_id: str, answers: dict[str, Any]) -> QuizAttempt:
        """Grade a submission. Retakes allowed until ``max_attempts`` is used."""
        quiz = self.get_quiz(quiz_id)
        self._require_enrolled(student_id, quiz.course_id)
        prior = self.attempts(student_id, quiz_id)
        if quiz.max_attempts is not None and len(prior) >= quiz.max_attempts:
            raise AttemptsExhaustedError(
                f"{student_id!r} used all {quiz.max_attempts} attempts for {quiz_id!r}"
            )
        unknown = set(answers) - {q.id for q in quiz.questions}
        if unknown:
            raise QuizError(f"unknown question ids: {sorted(unknown)}")
        per_question: dict[str, bool] = {}
        earned = 0.0
        possible = 0.0
        for question in quiz.questions:
            possible += question.points
            correct = question.id in answers and question.grade(answers[question.id])
            per_question[question.id] = correct
            if correct:
                earned += question.points
        score = round(earned * 100.0 / possible, 2) if possible else 0.0
        attempt = QuizAttempt(
            student_id=student_id,
            quiz_id=quiz_id,
            attempt_number=len(prior) + 1,
            score_percent=score,
            passed=score >= quiz.passing_score,
            per_question=per_question,
            submitted_at=self._clock(),
        )
        self._attempts.append(attempt)
        return attempt

    # -- certificates ----------------------------------------------------
    def issue_certificate(
        self, student_id: str, course_id: str, *, student_name: str | None = None
    ) -> Certificate:
        """Issue (or return the existing) certificate for a completed course.

        Requires all lessons complete and every quiz in the course passed.
        """
        course = self.get_course(course_id)
        for cert in self._certificates.values():
            if cert.student_id == student_id and cert.course_id == course_id:
                return cert
        if not self.progress(student_id, course_id).is_complete:
            raise EnrollmentError(f"{student_id!r} has not completed {course_id!r}")
        unpassed = [
            q.id
            for q in self.quizzes.values()
            if q.course_id == course_id and not self.has_passed(student_id, q.id)
        ]
        if unpassed:
            raise EnrollmentError(f"{student_id!r} has not passed quizzes {unpassed}")
        issued_at = self._clock()
        cert_id = uuid.uuid4().hex[:16]
        material = f"{self._secret}|{cert_id}|{student_id}|{course_id}|{issued_at.isoformat()}"
        code = hashlib.sha256(material.encode()).hexdigest()[:20].upper()
        certificate = Certificate(
            id=cert_id,
            student_id=student_id,
            student_name=student_name or student_id,
            course_id=course_id,
            course_title=course.title,
            issued_at=issued_at,
            verification_code=code,
        )
        self._certificates[code] = certificate
        return certificate

    def verify_certificate(self, verification_code: str) -> Certificate | None:
        return self._certificates.get(verification_code.strip().upper())

    def certificates_for(self, student_id: str) -> list[Certificate]:
        return [c for c in self._certificates.values() if c.student_id == student_id]

    # -- serialization (used by the SQLite store) ------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "courses": [c.to_dict() for c in self.courses.values()],
            "quizzes": [q.to_dict() for q in self.quizzes.values()],
            "enrollments": [e.to_dict() for e in self._enrollments.values()],
            "attempts": [a.to_dict() for a in self._attempts],
            "certificates": [c.to_dict() for c in self._certificates.values()],
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        clock: Callable[[], datetime] = _now,
        secret: str = "spanstack-lms",
    ) -> Lms:
        lms = cls(clock=clock, secret=secret)
        # Prerequisites reference earlier courses; restore in stored order,
        # deferring any course whose prerequisites are not restored yet.
        pending = [Course.from_dict(c) for c in data.get("courses", [])]
        while pending:
            progressed = False
            for course in list(pending):
                if all(p in lms.courses for p in course.prerequisites):
                    lms.add_course(course)
                    pending.remove(course)
                    progressed = True
            if not progressed:
                raise ValidationError("stored courses have unresolvable prerequisites")
        for quiz_data in data.get("quizzes", []):
            lms.add_quiz(Quiz.from_dict(quiz_data))
        for e in data.get("enrollments", []):
            enrollment = Enrollment(
                student_id=e["student_id"],
                course_id=e["course_id"],
                status=EnrollmentStatus(e["status"]),
                enrolled_at=datetime.fromisoformat(e["enrolled_at"]),
                completed_lessons=list(e.get("completed_lessons", [])),
            )
            lms._enrollments[(enrollment.student_id, enrollment.course_id)] = enrollment
        for a in data.get("attempts", []):
            lms._attempts.append(
                QuizAttempt(
                    student_id=a["student_id"],
                    quiz_id=a["quiz_id"],
                    attempt_number=a["attempt_number"],
                    score_percent=a["score_percent"],
                    passed=a["passed"],
                    per_question=dict(a["per_question"]),
                    submitted_at=datetime.fromisoformat(a["submitted_at"]),
                )
            )
        for c in data.get("certificates", []):
            certificate = Certificate(
                id=c["id"],
                student_id=c["student_id"],
                student_name=c["student_name"],
                course_id=c["course_id"],
                course_title=c["course_title"],
                issued_at=datetime.fromisoformat(c["issued_at"]),
                verification_code=c["verification_code"],
            )
            lms._certificates[certificate.verification_code] = certificate
        return lms


def make_course(
    course_id: str,
    title: str,
    modules: Iterable[tuple[str, str, Iterable[tuple[str, str]]]] = (),
    **kwargs: Any,
) -> Course:
    """Convenience builder: modules as (id, title, [(lesson_id, title), ...])."""
    course = Course(id=course_id, title=title, **kwargs)
    for module_id, module_title, lessons in modules:
        module = Module(id=module_id, title=module_title)
        for lesson_id, lesson_title in lessons:
            module.add_lesson(Lesson(id=lesson_id, title=lesson_title))
        course.add_module(module)
    return course
