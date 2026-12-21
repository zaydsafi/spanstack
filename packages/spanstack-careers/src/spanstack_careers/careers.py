"""In-memory careers domain core: companies, jobs, applications, alerts.

Global-first: no locale, timezone or currency defaults. Every datetime must
be timezone-aware, salaries name their currency explicitly (3-letter code)
and are never converted, and locations are free text the host interprets.
Resume handling is metadata only — file bytes never enter this package.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from .errors import (
    DuplicateError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)

_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Extension -> acceptable content types (metadata cross-check only).
DEFAULT_RESUME_TYPES: dict[str, frozenset[str]] = {
    ".pdf": frozenset({"application/pdf"}),
    ".doc": frozenset({"application/msword"}),
    ".docx": frozenset({"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}),
    ".odt": frozenset({"application/vnd.oasis.opendocument.text"}),
    ".txt": frozenset({"text/plain"}),
    ".rtf": frozenset({"application/rtf", "text/rtf"}),
}
DEFAULT_MAX_RESUME_BYTES = 10 * 1024 * 1024


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{name} must be a non-empty string")
    return value.strip()


def _optional_text(value: Any) -> str | None:
    if value is None or not str(value).strip():
        return None
    return str(value).strip()


def _clean_tags(tags: Iterable[str] | None) -> set[str]:
    return {str(t).strip().lower() for t in (tags or ()) if str(t).strip()}


def _salary(
    low: Decimal | int | str | None,
    high: Decimal | int | str | None,
    currency: str | None,
) -> tuple[Decimal | None, Decimal | None, str | None]:
    if low is None and high is None:
        if currency:
            raise ValidationError("currency given without a salary range")
        return None, None, None
    if not currency or not _CURRENCY_RE.match(str(currency).strip()):
        raise ValidationError("salary requires an explicit 3-letter currency code")

    def amount(value: Decimal | int | str | None, name: str) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, (float, bool)):
            raise ValidationError(f"{name} must be Decimal/int/str, not float")
        try:
            result = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValidationError(f"invalid {name}: {value!r}") from exc
        if not result.is_finite() or result < 0:
            raise ValidationError(f"{name} must be finite and not negative")
        return result

    low_amount, high_amount = amount(low, "salary_min"), amount(high, "salary_max")
    if low_amount is not None and high_amount is not None and low_amount > high_amount:
        raise ValidationError("salary_min must not exceed salary_max")
    return low_amount, high_amount, str(currency).strip().upper()


class JobStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CLOSED = "closed"


class Stage(StrEnum):
    APPLIED = "applied"
    SCREENING = "screening"
    INTERVIEW = "interview"
    OFFER = "offer"
    HIRED = "hired"
    REJECTED = "rejected"


PIPELINE: tuple[Stage, ...] = (
    Stage.APPLIED,
    Stage.SCREENING,
    Stage.INTERVIEW,
    Stage.OFFER,
    Stage.HIRED,
)
TERMINAL_STAGES = frozenset({Stage.HIRED, Stage.REJECTED})


@dataclass
class Company:
    id: str
    name: str
    website: str | None = None
    location: str | None = None
    description: str = ""
    created_at: datetime | None = None


@dataclass
class Job:
    id: str
    company_id: str
    title: str
    description: str = ""
    location: str | None = None
    remote: bool = False
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    currency: str | None = None
    tags: set[str] = field(default_factory=set)
    status: JobStatus = JobStatus.DRAFT
    deadline: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    published_at: datetime | None = None
    closed_at: datetime | None = None

    def is_open(self, now: datetime) -> bool:
        _require_aware(now, "now")
        return self.status is JobStatus.PUBLISHED and (self.deadline is None or self.deadline > now)


@dataclass(frozen=True)
class ResumeMeta:
    filename: str
    size_bytes: int
    content_type: str


@dataclass
class StageEvent:
    at: datetime
    from_stage: Stage | None
    to_stage: Stage
    note: str | None = None


@dataclass
class Application:
    id: str
    job_id: str
    candidate_id: str
    candidate_name: str
    email: str | None = None
    resume: ResumeMeta | None = None
    cover_note: str = ""
    stage: Stage = Stage.APPLIED
    applied_at: datetime | None = None
    updated_at: datetime | None = None
    withdrawn_at: datetime | None = None
    history: list[StageEvent] = field(default_factory=list)

    @property
    def is_live(self) -> bool:
        """Still in play: not withdrawn, hired or rejected."""
        return self.withdrawn_at is None and self.stage not in TERMINAL_STAGES


@dataclass
class JobAlert:
    id: str
    user_id: str
    tags: set[str] = field(default_factory=set)
    location: str | None = None
    remote_only: bool = False
    query: str | None = None
    created_at: datetime | None = None


class Careers:
    """Careers board: companies/jobs, application pipeline, job alerts."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        max_resume_bytes: int = DEFAULT_MAX_RESUME_BYTES,
        resume_types: dict[str, Iterable[str]] | None = None,
    ) -> None:
        if not isinstance(max_resume_bytes, int) or max_resume_bytes <= 0:
            raise ValidationError("max_resume_bytes must be a positive integer")
        self._clock = clock or (lambda: datetime.now(UTC))
        self.max_resume_bytes = max_resume_bytes
        source = resume_types if resume_types is not None else DEFAULT_RESUME_TYPES
        self._resume_types = {
            str(ext).lower(): frozenset(str(t).strip().lower() for t in types)
            for ext, types in source.items()
        }
        self._companies: dict[str, Company] = {}
        self._jobs: dict[str, Job] = {}
        self._applications: dict[str, Application] = {}
        self._alerts: dict[str, JobAlert] = {}
        self._seq = 0

    def _now(self, now: datetime | None = None) -> datetime:
        return _require_aware(now if now is not None else self._clock(), "now")

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    # ------------------------------------------------------------- companies
    def create_company(
        self,
        name: str,
        *,
        website: str | None = None,
        location: str | None = None,
        description: str = "",
    ) -> Company:
        company = Company(
            id=self._next_id("company"),
            name=_text(name, "name"),
            website=_optional_text(website),
            location=_optional_text(location),
            description=str(description or "").strip(),
            created_at=self._now(),
        )
        self._companies[company.id] = company
        return company

    def get_company(self, company_id: str) -> Company:
        try:
            return self._companies[company_id]
        except KeyError:
            raise NotFoundError(f"unknown company: {company_id!r}") from None

    def companies(self) -> list[Company]:
        return sorted(self._companies.values(), key=lambda c: c.name.casefold())

    # ------------------------------------------------------------------ jobs
    def create_job(
        self,
        company_id: str,
        title: str,
        *,
        description: str = "",
        location: str | None = None,
        remote: bool = False,
        salary_min: Decimal | int | str | None = None,
        salary_max: Decimal | int | str | None = None,
        currency: str | None = None,
        tags: Iterable[str] | None = None,
        deadline: datetime | None = None,
        publish: bool = False,
    ) -> Job:
        self.get_company(company_id)
        place = _optional_text(location)
        if not remote and place is None:
            raise ValidationError("a non-remote job requires a location")
        low, high, code = _salary(salary_min, salary_max, currency)
        if deadline is not None:
            _require_aware(deadline, "deadline")
        now = self._now()
        job = Job(
            id=self._next_id("job"),
            company_id=company_id,
            title=_text(title, "title"),
            description=str(description or "").strip(),
            location=place,
            remote=bool(remote),
            salary_min=low,
            salary_max=high,
            currency=code,
            tags=_clean_tags(tags),
            deadline=deadline,
            created_at=now,
            updated_at=now,
        )
        self._jobs[job.id] = job
        if publish:
            self.publish_job(job.id)
        return job

    def get_job(self, job_id: str) -> Job:
        try:
            return self._jobs[job_id]
        except KeyError:
            raise NotFoundError(f"unknown job: {job_id!r}") from None

    def publish_job(self, job_id: str, *, deadline: datetime | None = None) -> Job:
        job = self.get_job(job_id)
        if job.status is JobStatus.PUBLISHED:
            raise InvalidTransitionError("job is already published")
        if deadline is not None:
            job.deadline = _require_aware(deadline, "deadline")
        now = self._now()
        if job.deadline is not None and job.deadline <= now:
            raise ValidationError("deadline must be in the future to publish")
        job.status = JobStatus.PUBLISHED
        job.published_at = now
        job.closed_at = None
        job.updated_at = now
        return job

    def close_job(self, job_id: str) -> Job:
        job = self.get_job(job_id)
        if job.status is JobStatus.CLOSED:
            raise InvalidTransitionError("job is already closed")
        job.status = JobStatus.CLOSED
        job.closed_at = job.updated_at = self._now()
        return job

    def close_expired_jobs(self, *, now: datetime | None = None) -> tuple[str, ...]:
        """Close published jobs whose deadline has passed; returns their ids."""
        moment = self._now(now)
        closed = []
        for job in self._jobs.values():
            if (
                job.status is JobStatus.PUBLISHED
                and job.deadline is not None
                and job.deadline <= moment
            ):
                job.status = JobStatus.CLOSED
                job.closed_at = job.updated_at = moment
                closed.append(job.id)
        return tuple(closed)

    def search_jobs(
        self,
        query: str | None = None,
        *,
        location: str | None = None,
        remote_only: bool = False,
        tags: Iterable[str] | None = None,
        match_all_tags: bool = False,
        company_id: str | None = None,
        currency: str | None = None,
        min_salary: Decimal | int | str | None = None,
        status: JobStatus | str | None = JobStatus.PUBLISHED,
        include_expired: bool = False,
        sort: str = "newest",
        limit: int | None = None,
        offset: int = 0,
        now: datetime | None = None,
    ) -> list[Job]:
        """Filter + sort jobs. Default: published and not past deadline.

        ``min_salary`` keeps jobs whose range can reach it (``salary_max``
        or, absent that, ``salary_min``) and requires ``currency`` — no
        cross-currency comparison. ``status=None`` searches every status.
        Sorts: ``newest``, ``oldest``, ``salary_desc``, ``deadline``.
        """
        moment = self._now(now)
        if sort not in {"newest", "oldest", "salary_desc", "deadline"}:
            raise ValidationError(f"unknown sort order: {sort!r}")
        wanted_status: JobStatus | None = None
        if status is not None:
            try:
                wanted_status = JobStatus(status)
            except ValueError:
                raise ValidationError(f"unknown status: {status!r}") from None
        if min_salary is not None and not currency:
            raise ValidationError("min_salary requires an explicit currency")
        floor, _, code = (
            _salary(min_salary, None, currency)
            if min_salary is not None
            else (
                None,
                None,
                _salary(None, None, None)[2],
            )
        )
        if currency and min_salary is None:
            if not _CURRENCY_RE.match(str(currency).strip()):
                raise ValidationError("currency must be an explicit 3-letter code")
            code = str(currency).strip().upper()
        if limit is not None and (not isinstance(limit, int) or limit < 0):
            raise ValidationError("limit must be a non-negative integer")
        if not isinstance(offset, int) or offset < 0:
            raise ValidationError("offset must be a non-negative integer")
        needle = str(query).strip().casefold() if query else None
        place = str(location).strip().casefold() if location else None
        wanted_tags = _clean_tags(tags)

        results: list[Job] = []
        for job in self._jobs.values():
            if wanted_status is not None and job.status is not wanted_status:
                continue
            if (
                not include_expired
                and job.status is JobStatus.PUBLISHED
                and job.deadline is not None
                and job.deadline <= moment
            ):
                continue
            if company_id and job.company_id != company_id:
                continue
            if remote_only and not job.remote:
                continue
            if place and not (job.location and place in job.location.casefold()):
                continue
            if wanted_tags:
                if match_all_tags:
                    if not wanted_tags <= job.tags:
                        continue
                elif not wanted_tags & job.tags:
                    continue
            if code and job.currency != code:
                continue
            if floor is not None:
                ceiling = job.salary_max if job.salary_max is not None else job.salary_min
                if ceiling is None or ceiling < floor:
                    continue
            if needle:
                company = self._companies.get(job.company_id)
                haystack = " ".join(
                    [job.title, job.description, job.location or ""]
                    + sorted(job.tags)
                    + [company.name if company else ""]
                ).casefold()
                if needle not in haystack:
                    continue
            results.append(job)

        epoch = datetime.min.replace(tzinfo=UTC)
        far = datetime.max.replace(tzinfo=UTC)
        if sort == "newest":
            results.sort(key=lambda j: j.created_at or epoch, reverse=True)
        elif sort == "oldest":
            results.sort(key=lambda j: j.created_at or epoch)
        elif sort == "salary_desc":
            results.sort(
                key=lambda j: (
                    j.salary_max if j.salary_max is not None else j.salary_min or Decimal(-1),
                    j.created_at or epoch,
                ),
                reverse=True,
            )
        elif sort == "deadline":
            results.sort(key=lambda j: (j.deadline or far, j.created_at or epoch))
        return results[offset : offset + limit if limit is not None else None]

    def jobs_for_company(
        self, company_id: str, *, status: JobStatus | str | None = None
    ) -> list[Job]:
        self.get_company(company_id)
        return self.search_jobs(company_id=company_id, status=status, include_expired=True)

    # ----------------------------------------------------------- applications
    def validate_resume(self, filename: str, size_bytes: int, content_type: str) -> ResumeMeta:
        """Validate resume *metadata*: name/extension, size, content type."""
        name = _text(filename, "filename")
        if "/" in name or "\\" in name:
            raise ValidationError("filename must not contain a path")
        dot = name.rfind(".")
        extension = name[dot:].lower() if dot > 0 else ""
        if extension not in self._resume_types:
            allowed = ", ".join(sorted(self._resume_types))
            raise ValidationError(f"resume extension must be one of: {allowed}")
        if isinstance(size_bytes, bool) or not isinstance(size_bytes, int):
            raise ValidationError("size_bytes must be an integer")
        if size_bytes <= 0:
            raise ValidationError("resume must not be empty")
        if size_bytes > self.max_resume_bytes:
            raise ValidationError(f"resume exceeds the {self.max_resume_bytes}-byte limit")
        kind = _text(content_type, "content_type").lower().split(";")[0].strip()
        if kind not in self._resume_types[extension]:
            raise ValidationError(f"content_type {kind!r} does not match extension {extension!r}")
        return ResumeMeta(filename=name, size_bytes=size_bytes, content_type=kind)

    def apply(
        self,
        job_id: str,
        candidate_id: str,
        candidate_name: str,
        *,
        email: str | None = None,
        resume: ResumeMeta | tuple[str, int, str] | None = None,
        cover_note: str = "",
    ) -> Application:
        """Apply to an open job. One live application per candidate per job.

        ``resume`` is a :class:`ResumeMeta` or a
        ``(filename, size_bytes, content_type)`` tuple, validated as
        metadata only. Re-applying is allowed after rejection/withdrawal.
        """
        job = self.get_job(job_id)
        now = self._now()
        if not job.is_open(now):
            raise InvalidTransitionError(f"job is not open for applications ({job.status})")
        candidate = _text(candidate_id, "candidate_id")
        mail = _optional_text(email)
        if mail is not None:
            mail = mail.lower()
            if not _EMAIL_RE.match(mail):
                raise ValidationError(f"invalid email: {email!r}")
        meta: ResumeMeta | None = None
        if isinstance(resume, ResumeMeta):
            meta = self.validate_resume(resume.filename, resume.size_bytes, resume.content_type)
        elif resume is not None:
            meta = self.validate_resume(*resume)
        for existing in self._applications.values():
            if existing.job_id != job.id or not existing.is_live:
                continue
            if existing.candidate_id == candidate or (mail is not None and existing.email == mail):
                raise DuplicateError("candidate already has a live application for this job")
        application = Application(
            id=self._next_id("application"),
            job_id=job.id,
            candidate_id=candidate,
            candidate_name=_text(candidate_name, "candidate_name"),
            email=mail,
            resume=meta,
            cover_note=str(cover_note or "").strip(),
            stage=Stage.APPLIED,
            applied_at=now,
            updated_at=now,
            history=[StageEvent(now, None, Stage.APPLIED)],
        )
        self._applications[application.id] = application
        return application

    def get_application(self, application_id: str) -> Application:
        try:
            return self._applications[application_id]
        except KeyError:
            raise NotFoundError(f"unknown application: {application_id!r}") from None

    def move_application(
        self, application_id: str, stage: Stage | str, *, note: str | None = None
    ) -> Application:
        """Advance one pipeline step, or reject from any live stage.

        Skipping/backwards moves and moves out of hired/rejected/withdrawn
        raise :class:`InvalidTransitionError`.
        """
        application = self.get_application(application_id)
        try:
            target = Stage(stage)
        except ValueError:
            raise ValidationError(f"unknown stage: {stage!r}") from None
        if application.withdrawn_at is not None:
            raise InvalidTransitionError("a withdrawn application cannot move")
        current = application.stage
        if current in TERMINAL_STAGES:
            raise InvalidTransitionError(f"a {current} application cannot move")
        if target is current:
            raise InvalidTransitionError(f"application is already {current}")
        if target is not Stage.REJECTED and PIPELINE.index(target) != (PIPELINE.index(current) + 1):
            raise InvalidTransitionError(
                f"cannot move from {current} to {target}; advance one stage at a time"
            )
        now = self._now()
        application.stage = target
        application.updated_at = now
        application.history.append(StageEvent(now, current, target, _optional_text(note)))
        return application

    def reject_application(self, application_id: str, *, note: str | None = None) -> Application:
        return self.move_application(application_id, Stage.REJECTED, note=note)

    def withdraw_application(self, application_id: str) -> Application:
        application = self.get_application(application_id)
        if application.withdrawn_at is not None:
            raise InvalidTransitionError("application is already withdrawn")
        if application.stage in TERMINAL_STAGES:
            raise InvalidTransitionError(f"a {application.stage} application cannot withdraw")
        application.withdrawn_at = application.updated_at = self._now()
        return application

    def applications_for_job(
        self, job_id: str, *, stage: Stage | str | None = None, live_only: bool = False
    ) -> list[Application]:
        self.get_job(job_id)
        wanted: Stage | None = None
        if stage is not None:
            try:
                wanted = Stage(stage)
            except ValueError:
                raise ValidationError(f"unknown stage: {stage!r}") from None
        return [
            a
            for a in self._applications.values()
            if a.job_id == job_id
            and (wanted is None or a.stage is wanted)
            and not (live_only and not a.is_live)
        ]

    def applications_for_candidate(self, candidate_id: str) -> list[Application]:
        candidate = str(candidate_id).strip()
        return [a for a in self._applications.values() if a.candidate_id == candidate]

    def pipeline_counts(self, job_id: str) -> dict[str, int]:
        counts = {stage.value: 0 for stage in Stage}
        counts["withdrawn"] = 0
        for application in self.applications_for_job(job_id):
            if application.withdrawn_at is not None:
                counts["withdrawn"] += 1
            else:
                counts[application.stage.value] += 1
        counts["total"] = sum(counts.values())
        return counts

    # ---------------------------------------------------------------- alerts
    def create_alert(
        self,
        user_id: str,
        *,
        tags: Iterable[str] | None = None,
        location: str | None = None,
        remote_only: bool = False,
        query: str | None = None,
    ) -> JobAlert:
        cleaned = _clean_tags(tags)
        place, needle = _optional_text(location), _optional_text(query)
        if not cleaned and not place and not needle and not remote_only:
            raise ValidationError("an alert needs tags, a location, a query or remote_only")
        alert = JobAlert(
            id=self._next_id("alert"),
            user_id=_text(user_id, "user_id"),
            tags=cleaned,
            location=place,
            remote_only=bool(remote_only),
            query=needle,
            created_at=self._now(),
        )
        self._alerts[alert.id] = alert
        return alert

    def get_alert(self, alert_id: str) -> JobAlert:
        try:
            return self._alerts[alert_id]
        except KeyError:
            raise NotFoundError(f"unknown alert: {alert_id!r}") from None

    def delete_alert(self, alert_id: str) -> bool:
        return self._alerts.pop(alert_id, None) is not None

    def alerts_for_user(self, user_id: str) -> list[JobAlert]:
        user = str(user_id).strip()
        return [a for a in self._alerts.values() if a.user_id == user]

    @staticmethod
    def _alert_matches(alert: JobAlert, job: Job) -> bool:
        if alert.tags and not alert.tags & job.tags:
            return False
        if alert.remote_only and not job.remote:
            return False
        if alert.location:
            place = alert.location.casefold()
            if not (job.location and place in job.location.casefold()):
                return False
        if alert.query:
            haystack = " ".join([job.title, job.description] + sorted(job.tags)).casefold()
            if alert.query.casefold() not in haystack:
                return False
        return True

    def matching_jobs(self, alert_id: str, *, now: datetime | None = None) -> list[Job]:
        """Open (published, in-deadline) jobs matching an alert, newest first."""
        alert = self.get_alert(alert_id)
        moment = self._now(now)
        return [
            job
            for job in self.search_jobs(status=JobStatus.PUBLISHED, now=moment)
            if self._alert_matches(alert, job)
        ]

    def alerts_matching_job(self, job_id: str) -> list[JobAlert]:
        """Alerts a job would notify (job must be open)."""
        job = self.get_job(job_id)
        if not job.is_open(self._now()):
            return []
        return [a for a in self._alerts.values() if self._alert_matches(a, job)]

    def stats(self) -> dict[str, int]:
        counts = {status.value: 0 for status in JobStatus}
        for job in self._jobs.values():
            counts[job.status.value] += 1
        return {
            "companies": len(self._companies),
            "jobs": len(self._jobs),
            **counts,
            "applications": len(self._applications),
            "alerts": len(self._alerts),
        }


__all__ = [
    "DEFAULT_MAX_RESUME_BYTES",
    "DEFAULT_RESUME_TYPES",
    "PIPELINE",
    "TERMINAL_STAGES",
    "Application",
    "Careers",
    "Company",
    "Job",
    "JobAlert",
    "JobStatus",
    "ResumeMeta",
    "Stage",
    "StageEvent",
]
