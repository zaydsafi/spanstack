# __APP_TITLE__

A ready-made **online courses (LMS)** app built with the Spanstack
framework: public course catalog, enrollment, text lessons with
progress tracking, server-graded quizzes, and completion certificates
with public verification codes — all in one project with no build
step and no installs beyond Python 3.11+.

Domain logic (enrollment, lesson progress, quiz grading with attempt
limits, certificates) comes from the real `spanstack-lms` package
(vendored under `vendor/`). That package is in-memory with a JSON
snapshot API (`Lms.to_dict` / `Lms.from_dict`), so the backend loads
the snapshot from the SQLite document store on every request, runs the
operation, and writes it back after any mutation. Quiz answers exist
only in that server-side snapshot: the quiz endpoint strips them and
grading happens in `spanstack-lms`, never in the browser.

## Run it

```bash
python3 run.py                            # http://127.0.0.1:8000/
SPANSTACK_SEED_DEMO=1 python3 run.py      # with demo data + accounts
PORT=8892 python3 run.py                  # custom port (HOST works too)
```

Demo accounts (only when seeded with `SPANSTACK_SEED_DEMO=1` — local
demo only, change or delete them before any real deployment):

| Email | Password | Role |
| --- | --- | --- |
| `instructor@demo.local` | `demo-password-123` | instructor |
| `student@demo.local` | `demo-password-123` | student |

The seed creates one full course, **Spanstack Basics** (2 modules,
4 lessons — the first is a free preview — and a 4-question final quiz
with multiple-choice, true/false, and short-answer questions). The
demo student is enrolled with the first module already completed
(50% progress).

**Bootstrap rule:** the very first profile created in a fresh install
receives the `instructor` role, so register first if you skip the
demo seed; everyone after that is a `student`.

## Features

- Public catalog and course pages: modules/lesson titles for everyone,
  lesson text only for free-preview lessons or enrolled students.
- Enroll, read lessons, toggle completion, and watch progress percent
  in **My learning**.
- Quizzes: questions are served without answers; submissions are
  graded server-side with per-question results, score, pass/fail, and
  an attempts history (attempt limits supported per quiz).
- Certificates: issued automatically when every lesson is complete
  and every quiz is passed (or claimed from the course page), each
  with a verification code anyone can check on the public verify
  endpoint/page.
- Instructor: create courses with modules/lessons/quiz in one
  structured payload (the UI form covers one module + lessons + quiz),
  add modules/lessons/quizzes later, and see every student's progress,
  quiz results, and certificates.
- Isolation: progress, attempts, and certificates are per student;
  non-enrolled users get 403 for paid lessons and quizzes.
- Auth (register/login/refresh), in-app notifications, 4 starter UI
  locales (en/es/ar/fa shell strings; template copy is English).

## API summary

Envelope: `{ "success": true, "data": ... }` /
`{ "success": false, "error": { "status", "message" } }`.
Authenticated routes take `Authorization: Bearer <access_token>`.

| Method & path | Who | What |
| --- | --- | --- |
| `GET /api/health` | public | status |
| `GET /api/courses`, `GET /api/courses/{id}` | public | catalog / detail (preview content only) |
| `GET /api/certificates/verify/{code}` | public | verify a certificate |
| `POST /api/courses/{id}/enroll` | signed in | enroll (409 if already enrolled) |
| `GET /api/my-learning` | signed in | enrollments, progress, quiz results, certificates |
| `GET /api/courses/{id}/lessons/{lesson_id}` | enrolled/preview | lesson text (403 otherwise) |
| `POST /api/courses/{id}/lessons/{lesson_id}/complete` `{completed}` | enrolled | toggle completion |
| `GET /api/quizzes/{id}` | enrolled | questions **without answers** |
| `POST /api/quizzes/{id}/submit` `{answers: {question_id: value}}` | enrolled | graded attempt (+ certificate if earned) |
| `GET /api/quizzes/{id}/attempts`, `GET /api/courses/{id}/attempts` | enrolled | own attempts history |
| `POST /api/courses/{id}/certificate` | enrolled | claim certificate (422 until complete + passed) |
| `GET /api/certificates/mine` | signed in | own certificates |
| `POST /api/instructor/courses` | instructor | create course (+ modules/lessons/quiz) |
| `POST /api/instructor/courses/{id}/modules` | instructor | add module |
| `POST /api/instructor/courses/{id}/lessons` | instructor | add lesson (`module_id`, `free_preview`) |
| `POST /api/instructor/courses/{id}/quizzes` | instructor | add quiz |
| `GET /api/instructor/students?course_id=` | instructor | students + progress |
| `GET /api/instructor/overview` | instructor | counts + course summaries |
| `GET/PATCH /api/me`, `GET /api/notifications` | signed in | profile + notifications |
| `POST /api/auth/register|login|refresh|logout` | public | auth |

Create-course payload example:

```json
{
  "title": "Cooking Basics",
  "description": "Knife skills and heat.",
  "level": "Beginner",
  "category": "Food",
  "modules": [
    { "title": "Foundations",
      "lessons": [
        { "title": "Knives", "content": "Grip matters.", "free_preview": true },
        { "title": "Heat", "content": "Hot pan, cold oil." }
      ] }
  ],
  "quiz": {
    "title": "Kitchen Check",
    "passing_score": 50,
    "questions": [
      { "prompt": "A sharp knife is safer than a dull one.",
        "type": "true_false", "answer": true },
      { "prompt": "What do you heat first?", "type": "multiple_choice",
        "choices": ["The pan", "The oil"], "answer": "The pan" },
      { "prompt": "Name the database.", "type": "short_answer",
        "answer": ["SQLite", "sqlite3"] }
    ]
  }
}
```

Short answers are compared normalized (case/accents/punctuation
insensitive) by `spanstack-lms`; `answer` may list accepted variants.

## Tests

```bash
pip install pytest
python3 -m pytest tests -q
```

The suite covers health/home-view/SDK serving, the public catalog with
preview-only content, enrollment and progress toggling, non-enrolled
isolation (403s), quiz grading without answer leakage, attempts
history, the certificate flow with public verification, instructor
course creation end-to-end, role denial, the demo seed, and the
bootstrap-instructor rule.

## Customize

- **MVC layout:** `app/models/` (Profile/Notification records),
  `app/views/` (.spans layout + home), `app/controllers/main.py`
  (routes/logic), `app/support/common.py` (shared shell),
  `public/` (css/js assets); `routes.py` builds the app and
  `run.py` serves it.
- **Seed course:** the `seed()` function in `app/controllers/main.py`.
- **Course metadata** (level, category, instructor name, free-preview
  lesson ids) lives in the `course_meta` collection next to the LMS
  snapshot — the domain package models the learning state itself.
- **Look & copy:** `public/js/main.js` + `public/css/styles.css`; shell
  translations live in `public/js/shared.js` (`MESSAGES`).
- **Production:** set `SPANSTACK_AUTH_SECRET` (also salts certificate
  verification codes; issued certificates are stored, so verification
  keeps working), `DATABASE_URL` if the SQLite file should live
  elsewhere, and `SPANSTACK_ENV=production`. See `.env.example`.

## Honest limits

- **Single-process starter.** The whole LMS state is one JSON snapshot
  in SQLite, loaded/saved per request. Fine for one process and
  moderate catalogs — move to ORM models before scaling out.
- **Text lessons only.** No video hosting, file uploads, or SCORM;
  lesson content is plain text rendered as paragraphs.
- **No payments.** Enrollment is free and instant; course capacity
  and prerequisites exist in `spanstack-lms` but have no UI here.
- **Bootstrap instructor:** first registered user becomes instructor
  (above). There is no role-management UI; edit profiles in the
  database or add an admin endpoint when you need one.
- **Starter translations:** shell strings in en/es/ar/fa; course copy
  is English until you extend `MESSAGES`.
