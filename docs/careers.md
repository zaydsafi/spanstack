# Careers (`spanstack-careers`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Careers / applicant-tracking core for Spanstack: companies, job posts
(location or remote, salary range + currency, tags, draft/published/closed,
application deadline), candidate applications with resume-metadata
validation, a pipeline (applied → screening → interview → offer → hired,
or rejected) with transition rules and history, duplicate-application
prevention, job search/filter, and tag/location job alerts. Stdlib only;
no network, no persistence, resume file bytes never enter the package.

Global-first: no locale, timezone or currency defaults. Datetimes must be
timezone-aware, salaries name their currency explicitly (3-letter code)
and are never converted, and locations are free text.

```python
from datetime import UTC, datetime, timedelta
from spanstack_careers import Careers, Stage

board = Careers()  # inject clock=..., max_resume_bytes=... for tests/limits
acme = board.create_company("Acme", location="Berlin")
job = board.create_job(
    acme.id,
    "Backend Engineer",
    location="Berlin",
    remote=True,
    salary_min="60000",
    salary_max="80000",
    currency="EUR",
    tags=["python", "api"],
    deadline=datetime.now(UTC) + timedelta(days=30),
    publish=True,
)
board.search_jobs("engineer", tags=["python"], remote_only=True)
alert = board.create_alert("user-1", tags=["python"], remote_only=True)
board.matching_jobs(alert.id)  # open jobs matching the alert
board.alerts_matching_job(job.id)  # alerts this job would notify

app = board.apply(
    job.id,
    "candidate-1",
    "Ada",
    email="ada@example.com",
    resume=("ada-cv.pdf", 204_800, "application/pdf"),
    cover_note="I build APIs.",
)
board.move_application(app.id, Stage.SCREENING)
board.move_application(app.id, "interview", note="Strong portfolio")
board.pipeline_counts(job.id)
board.close_expired_jobs()  # sweep past-deadline postings
```

## Pieces

- `Careers(clock=, max_resume_bytes=10MiB, resume_types=...)`:
  `create_company`, `create_job(..., publish=False)` (non-remote jobs need
  a location; salary needs a currency and `min <= max`),
  `publish_job` (draft/closed → published, deadline must be future),
  `close_job`, `close_expired_jobs()`.
- `search_jobs(query, location=, remote_only=, tags=, match_all_tags=,
  company_id=, currency=, min_salary=, status=published,
  include_expired=False, sort=newest|oldest|salary_desc|deadline,
  limit=, offset=)`: text matches title/description/location/tags/company
  name; location is a case-insensitive substring; `min_salary` requires
  `currency` and keeps jobs whose range can reach it. Past-deadline
  published jobs are hidden unless `include_expired=True`;
  `status=None` searches all statuses.
- `apply(job_id, candidate_id, name, email=, resume=, cover_note=)`:
  only to open jobs. `resume` is a `ResumeMeta` or
  `(filename, size_bytes, content_type)` tuple — validated metadata only:
  allowed extension (pdf/doc/docx/odt/txt/rtf by default, configurable),
  non-empty and within the size limit, content type must match the
  extension, no paths in the filename. One *live* application per
  candidate per job (matched by candidate id or normalized email);
  re-applying after rejection or withdrawal is allowed.
- Pipeline: `move_application` advances exactly one stage
  (applied → screening → interview → offer → hired) or rejects from any
  live stage; skipping, going backwards, and moving hired/rejected/
  withdrawn applications raise `InvalidTransitionError`. Every move is
  appended to `application.history`. `reject_application`,
  `withdraw_application`, `applications_for_job(stage=, live_only=)`,
  `applications_for_candidate`, `pipeline_counts`.
- Alerts: `create_alert(user_id, tags=, location=, remote_only=, query=)`
  (at least one criterion); all given criteria must match (tags: any
  overlap). `matching_jobs(alert_id)`, `alerts_matching_job(job_id)`
  (empty unless the job is open), `alerts_for_user`, `delete_alert`.
  Matching is computed on demand — sending notifications is the host's job.

## Honest limits

- In-memory, single-process domain core: no database, no auth/permissions
  (company/candidate/user ids are opaque strings the host must
  authenticate), no email/notification delivery, no scheduling, no UI.
- Resume validation is metadata-only: extension/content-type/size checks
  cannot prove the bytes are a real, safe document — the host owns upload,
  virus scanning, storage and parsing. No candidate ranking or screening
  automation; the pipeline is explicit human-driven transitions.
- Search is a naive substring scan; locations are uninterpreted free text
  (no geocoding or radius search — pair with spanstack-listings/geo).
- No currency conversion (pair with spanstack-money); salary sorting
  across currencies is numeric only — filter by `currency=` first.
- IDs are process-local sequences (`job-1`, ...); hosts that persist must
  map or replace them.
