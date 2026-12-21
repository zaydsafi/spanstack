# LMS (`spanstack-lms`)

Status: **TESTED (snapshot store; no content hosting)** (0.18.0-alpha). Package README is the source; mirrored here.

Learning management for Spanstack: courses/modules/lessons, enrollment,
progress, quizzes and certificates. Stdlib-only (SQLite for the store).

```python
from spanstack_lms import Lms, Question, QuestionType, Quiz, SqliteLmsStore, make_course

lms = Lms()
lms.add_course(
    make_course(
        "py101",
        "Python Basics",
        [("m1", "Intro", [("l1", "Setup"), ("l2", "Variables")])],
        capacity=30,  # None = unlimited
    )
)
lms.add_course(
    make_course(
        "py201",
        "Advanced Python",
        [("m1", "Deep dive", [("a1", "Decorators")])],
        prerequisites=["py101"],  # must be completed before enrolling
    )
)
lms.add_quiz(
    Quiz(
        id="q1",
        course_id="py101",
        title="Check",
        passing_score=70,
        max_attempts=3,
        questions=[
            Question("a", "2+2?", QuestionType.MULTIPLE_CHOICE, "4", choices=["3", "4"]),
            Question("b", "Python is typed?", QuestionType.TRUE_FALSE, True),
            Question("c", "Capital of France?", QuestionType.SHORT_ANSWER, ["Paris"]),
        ],
    )
)

lms.enroll("ada", "py101")  # waitlist=True to queue when full
lms.complete_lesson("ada", "py101", "l1")
lms.progress("ada", "py101")  # Progress(completed=1, total=2, percent=50.0, ...)
attempt = lms.submit_quiz("ada", "q1", {"a": "4", "b": True, "c": " paris! "})
attempt.score_percent, attempt.passed  # 100.0, True (short answers normalized)

lms.complete_lesson("ada", "py101", "l2")
cert = lms.issue_certificate("ada", "py101", student_name="Ada Lovelace")
cert.render_html()  # standalone HTML certificate
cert.render_json()  # JSON form
lms.verify_certificate(cert.verification_code)  # -> Certificate or None

store = SqliteLmsStore("lms.sqlite3")
store.save(lms)
restored = store.load()
```

- Structure: `Course` > ordered `Module`s > ordered `Lesson`s, built
  directly or via `make_course(id, title, [(module_id, title,
  [(lesson_id, title), ...]), ...], capacity=..., prerequisites=[...])`.
  Duplicate course/module/lesson ids raise `ValidationError`; prerequisite
  courses must already exist and cannot be the course itself.
- Enrollment: `enroll(student, course, waitlist=False)` enforces capacity
  (`CapacityFullError` when full) and prerequisites (`PrerequisiteError`
  until each prerequisite course is fully completed). Waitlisted students
  cannot complete lessons or take quizzes; `unenroll()` promotes the
  longest-waiting waitlisted student. `waitlist(course)` lists the queue.
- Progress: `complete_lesson()` is idempotent; `progress()` returns
  completed/total/percent/`is_complete` (an empty course is never
  complete). `has_completed(student, course)` is the prerequisite check.
- Quizzes: multiple-choice, true/false (bool or `"true"`/`"false"`), and
  short-answer questions graded after normalization (case, accents,
  punctuation and extra whitespace ignored; multiple accepted answers
  allowed). Questions carry `points` weights; `passing_score` is a
  percent; `max_attempts=None` means unlimited retakes, otherwise
  `AttemptsExhaustedError`. `attempts()`, `best_score()`, `has_passed()`.
- Certificates: issued only when all lessons are complete **and** every
  quiz in the course is passed; re-issuing returns the existing
  certificate. Each has a `verification_code` (salted SHA-256, see the
  `secret` constructor argument), `render_html()` (values HTML-escaped)
  and `render_json()`; `verify_certificate(code)` looks it up.
- Persistence: `Lms.to_dict()` / `Lms.from_dict()` and
  `SqliteLmsStore(path)` with `save` / `load` / `exists` / `delete` /
  `list_names` (named whole-state JSON snapshots). An injectable `clock`
  makes timestamps deterministic in tests.

Limits: single-process and in-memory by default; the SQLite store saves
whole-state snapshots (no per-row queries, no concurrent-writer locking
beyond SQLite's own); students are plain string ids (no user accounts or
auth); no lesson content hosting, video, payments, deadlines, or
discussion features; short-answer grading is exact after normalization
(no fuzzy/semantic matching); certificate codes verify by lookup in the
issuing `Lms`/store, not by offline cryptographic signature.
