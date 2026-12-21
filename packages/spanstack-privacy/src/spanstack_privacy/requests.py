"""Data-subject workflows: export, deletion (with grace period), retention.

Providers and erasers are registered callables -- this module knows nothing
about your database. An export provider returns JSON-serializable data for
a subject; an eraser deletes a subject's data in one system and may return
how many records it removed. Time is an injected clock; nothing runs in the
background, so a scheduler/your admin action drives each transition.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any

from .consent import Clock, ConsentManager, _utcnow, require_aware
from .errors import (
    ExportNotReadyError,
    InvalidRequestStateError,
    InvalidRetentionError,
    UnknownCategoryError,
    UnknownRequestError,
)

ExportProvider = Callable[[str], Any]
Eraser = Callable[[str], Any]


class ExportStatus(Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    EXPIRED = "expired"
    FAILED = "failed"


@dataclass
class ExportRequest:
    id: str
    subject_id: str
    requested_at: datetime
    status: ExportStatus = ExportStatus.PENDING
    ready_at: datetime | None = None
    expires_at: datetime | None = None
    data: dict[str, Any] | None = None
    error: str | None = None


class DeletionStatus(Enum):
    PENDING = "pending"  # awaiting approval
    APPROVED = "approved"  # in (or past) the grace period
    COMPLETED = "completed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"  # withdrawn during the grace period


@dataclass
class DeletionRequest:
    id: str
    subject_id: str
    requested_at: datetime
    status: DeletionStatus = DeletionStatus.PENDING
    approved_at: datetime | None = None
    execute_after: datetime | None = None
    completed_at: datetime | None = None
    reason: str = ""  # rejection / cancellation reason
    results: dict[str, Any] = field(default_factory=dict)  # eraser -> count/result
    error: str | None = None


@dataclass(frozen=True)
class RetentionPolicy:
    """Keep records of ``category`` for ``days``; older means expired."""

    category: str
    days: int

    def __post_init__(self) -> None:
        if not isinstance(self.category, str) or not self.category.strip():
            raise InvalidRetentionError(f"category must be non-empty, got {self.category!r}")
        object.__setattr__(self, "category", self.category.strip().lower())
        if isinstance(self.days, bool) or not isinstance(self.days, int) or self.days < 0:
            raise InvalidRetentionError(f"days must be an int >= 0, got {self.days!r}")


class PrivacyCenter:
    """Facade: consent + export/deletion workflows + retention + summary.

    ``export_ttl_days``: how long a ready export stays downloadable.
    ``deletion_grace_days``: delay between approval and execution, during
    which the subject can cancel. Both are yours to set per your context;
    the defaults are starting points, not legal advice.
    """

    def __init__(
        self,
        consent: ConsentManager | None = None,
        *,
        clock: Clock | None = None,
        export_ttl_days: int = 7,
        deletion_grace_days: int = 30,
    ) -> None:
        if export_ttl_days < 0 or deletion_grace_days < 0:
            raise InvalidRequestStateError("export_ttl_days/deletion_grace_days must be >= 0")
        self._clock = clock or _utcnow
        self.consent = consent or ConsentManager(clock=self._clock)
        self.export_ttl_days = export_ttl_days
        self.deletion_grace_days = deletion_grace_days
        self._providers: dict[str, ExportProvider] = {}
        self._erasers: dict[str, Eraser] = {}
        self._exports: dict[str, ExportRequest] = {}
        self._deletions: dict[str, DeletionRequest] = {}
        self._retention: dict[str, RetentionPolicy] = {}

    def _now(self) -> datetime:
        return require_aware(self._clock())

    # -- registration ---------------------------------------------------------
    def register_export_provider(self, name: str, provider: ExportProvider) -> None:
        if not name or not callable(provider):
            raise InvalidRequestStateError("provider needs a name and a callable")
        if name in self._providers:
            raise InvalidRequestStateError(f"export provider already registered: {name!r}")
        self._providers[name] = provider

    def register_eraser(self, name: str, eraser: Eraser) -> None:
        if not name or not callable(eraser):
            raise InvalidRequestStateError("eraser needs a name and a callable")
        if name in self._erasers:
            raise InvalidRequestStateError(f"eraser already registered: {name!r}")
        self._erasers[name] = eraser

    # -- export workflow --------------------------------------------------------
    def request_export(self, subject_id: str) -> ExportRequest:
        request = ExportRequest(
            id=uuid.uuid4().hex, subject_id=subject_id, requested_at=self._now()
        )
        self._exports[request.id] = request
        return request

    def get_export(self, request_id: str) -> ExportRequest:
        try:
            request = self._exports[request_id]
        except KeyError:
            raise UnknownRequestError(request_id) from None
        if (
            request.status is ExportStatus.READY
            and request.expires_at is not None
            and self._now() > request.expires_at
        ):
            request.status = ExportStatus.EXPIRED
            request.data = None  # expired exports drop their payload
        return request

    def process_export(self, request_id: str) -> ExportRequest:
        """pending/failed -> processing -> ready, assembling every provider.
        A provider raising (or returning non-JSON data) marks it failed with
        the error recorded; it can be processed again."""
        request = self.get_export(request_id)
        if request.status not in (ExportStatus.PENDING, ExportStatus.FAILED):
            raise InvalidRequestStateError(
                f"cannot process an export in status {request.status.value}"
            )
        request.status = ExportStatus.PROCESSING
        request.error = None
        try:
            sections = {name: fn(request.subject_id) for name, fn in self._providers.items()}
            json.dumps(sections)  # must be serializable to hand to the subject
        except Exception as exc:  # noqa: BLE001 - provider failure marks export failed
            request.status = ExportStatus.FAILED
            request.error = f"{type(exc).__name__}: {exc}"
            return request
        now = self._now()
        request.data = {
            "subject": request.subject_id,
            "generated_at": now.isoformat(),
            "consent": self.consent.state(request.subject_id).to_dict(),
            "sections": sections,
        }
        request.ready_at = now
        request.expires_at = now + timedelta(days=self.export_ttl_days)
        request.status = ExportStatus.READY
        return request

    def export_data(self, request_id: str) -> dict[str, Any]:
        request = self.get_export(request_id)
        if request.status is not ExportStatus.READY or request.data is None:
            raise ExportNotReadyError(f"export is {request.status.value}, not ready")
        return request.data

    def exports_for(self, subject_id: str) -> list[ExportRequest]:
        return [r for r in self._exports.values() if r.subject_id == subject_id]

    # -- deletion workflow --------------------------------------------------------
    def request_deletion(self, subject_id: str) -> DeletionRequest:
        request = DeletionRequest(
            id=uuid.uuid4().hex, subject_id=subject_id, requested_at=self._now()
        )
        self._deletions[request.id] = request
        return request

    def get_deletion(self, request_id: str) -> DeletionRequest:
        try:
            return self._deletions[request_id]
        except KeyError:
            raise UnknownRequestError(request_id) from None

    def approve_deletion(
        self, request_id: str, *, grace_days: int | None = None
    ) -> DeletionRequest:
        request = self.get_deletion(request_id)
        if request.status is not DeletionStatus.PENDING:
            raise InvalidRequestStateError(
                f"cannot approve a deletion in status {request.status.value}"
            )
        grace = self.deletion_grace_days if grace_days is None else grace_days
        if grace < 0:
            raise InvalidRequestStateError("grace_days must be >= 0")
        now = self._now()
        request.status = DeletionStatus.APPROVED
        request.approved_at = now
        request.execute_after = now + timedelta(days=grace)
        return request

    def reject_deletion(self, request_id: str, reason: str = "") -> DeletionRequest:
        request = self.get_deletion(request_id)
        if request.status is not DeletionStatus.PENDING:
            raise InvalidRequestStateError(
                f"cannot reject a deletion in status {request.status.value}"
            )
        request.status = DeletionStatus.REJECTED
        request.reason = reason
        return request

    def cancel_deletion(self, request_id: str, reason: str = "") -> DeletionRequest:
        """Withdraw a pending/approved deletion (e.g. during the grace period)."""
        request = self.get_deletion(request_id)
        if request.status not in (DeletionStatus.PENDING, DeletionStatus.APPROVED):
            raise InvalidRequestStateError(
                f"cannot cancel a deletion in status {request.status.value}"
            )
        request.status = DeletionStatus.CANCELLED
        request.reason = reason
        return request

    def execute_deletion(self, request_id: str, *, force: bool = False) -> DeletionRequest:
        """Run every registered eraser. Refused before ``execute_after``
        unless ``force=True`` (your call, e.g. a verified urgent request).
        If an eraser raises, the request stays approved with the error
        recorded and already-finished erasers are skipped on retry."""
        request = self.get_deletion(request_id)
        if request.status is not DeletionStatus.APPROVED:
            raise InvalidRequestStateError(
                f"cannot execute a deletion in status {request.status.value}"
            )
        now = self._now()
        if not force and request.execute_after is not None and now < request.execute_after:
            raise InvalidRequestStateError(
                f"deletion is in its grace period until {request.execute_after.isoformat()}"
            )
        request.error = None
        for name, eraser in self._erasers.items():
            if name in request.results:
                continue
            try:
                result = eraser(request.subject_id)
            except Exception as exc:  # noqa: BLE001 - eraser failure keeps request approved
                request.error = f"{name}: {type(exc).__name__}: {exc}"
                return request  # stays approved; retry resumes where it stopped
            request.results[name] = result
        request.status = DeletionStatus.COMPLETED
        request.completed_at = self._now()
        return request

    def deletions_for(self, subject_id: str) -> list[DeletionRequest]:
        return [r for r in self._deletions.values() if r.subject_id == subject_id]

    def due_deletions(self) -> list[DeletionRequest]:
        """Approved deletions whose grace period has elapsed."""
        now = self._now()
        return [
            r
            for r in self._deletions.values()
            if r.status is DeletionStatus.APPROVED
            and r.execute_after is not None
            and now >= r.execute_after
        ]

    # -- retention --------------------------------------------------------------
    def set_retention(self, category: str, days: int) -> RetentionPolicy:
        policy = RetentionPolicy(category=category, days=days)
        self._retention[policy.category] = policy
        return policy

    def retention_policies(self) -> list[RetentionPolicy]:
        return list(self._retention.values())

    def retention_cutoff(self, category: str, now: datetime | None = None) -> datetime:
        key = category.strip().lower() if isinstance(category, str) else category
        try:
            policy = self._retention[key]  # type: ignore[index]
        except KeyError:
            raise UnknownCategoryError(category) from None
        moment = require_aware(now, "now") if now is not None else self._now()
        return moment - timedelta(days=policy.days)

    def find_expired(
        self,
        records: Iterable[Any],
        *,
        category_key: str = "category",
        created_key: str = "created_at",
        now: datetime | None = None,
    ) -> list[Any]:
        """Records older than their category's retention. Records are
        mappings or objects with ``category``/``created_at`` (rename via the
        ``*_key`` args). Records whose category has no policy are kept
        (skipped), never silently expired."""
        moment = require_aware(now, "now") if now is not None else self._now()
        expired = []
        for record in records:
            if isinstance(record, Mapping):
                category, created = record.get(category_key), record.get(created_key)
            else:
                category = getattr(record, category_key, None)
                created = getattr(record, created_key, None)
            if not isinstance(category, str) or not isinstance(created, datetime):
                raise InvalidRetentionError(
                    f"record needs a category string and created_at datetime: {record!r}"
                )
            require_aware(created, "record created_at")
            policy = self._retention.get(category.strip().lower())
            if policy is None:
                continue
            if created < moment - timedelta(days=policy.days):
                expired.append(record)
        return expired

    # -- subject rights summary ---------------------------------------------------
    def rights_summary(self, subject_id: str) -> dict[str, Any]:
        """Everything this center knows about one subject, in one dict:
        consent state + audit count, export/deletion requests, retention
        policies. A data summary for your UI/support flow -- not legal advice
        and not a statement of which rights apply in any jurisdiction."""
        state = self.consent.state(subject_id)
        return {
            "subject": subject_id,
            "consent": state.to_dict(),
            "consent_history_events": len(self.consent.history(subject_id)),
            "categories": [
                {"name": c.name, "necessary": c.necessary, "granted": state.granted(c.name)}
                for c in self.consent.categories()
            ],
            "export_requests": [
                {"id": r.id, "status": self.get_export(r.id).status.value}
                for r in self.exports_for(subject_id)
            ],
            "deletion_requests": [
                {"id": r.id, "status": r.status.value} for r in self.deletions_for(subject_id)
            ],
            "retention_policies": [
                {"category": p.category, "days": p.days} for p in self.retention_policies()
            ],
            "actions_available": [
                "grant_or_withdraw_consent",
                "request_data_export",
                "request_deletion",
            ],
        }
