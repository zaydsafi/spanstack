"""In-memory CRM domain core: contacts, companies, deals, activities, notes.

Global-first: no locale, timezone, currency or phone-country defaults. Every
datetime must be timezone-aware, every deal names its currency explicitly,
and phone numbers are only digit-normalized (no country is assumed).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from .errors import (
    CrmError,
    DuplicateError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")


def normalize_email(email: str | None) -> str | None:
    """Lower-case/strip an email; ``None``/blank -> ``None``; invalid raises."""
    if email is None or not str(email).strip():
        return None
    value = str(email).strip().lower()
    if not _EMAIL_RE.match(value):
        raise ValidationError(f"invalid email: {email!r}")
    return value


def normalize_phone(phone: str | None) -> str | None:
    """Keep digits and a leading ``+`` only; no country code is assumed."""
    if phone is None or not str(phone).strip():
        return None
    raw = str(phone).strip()
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 5:
        raise ValidationError(f"invalid phone: {phone!r}")
    return ("+" if raw.startswith("+") else "") + digits


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _money(value: Decimal | int | str, currency: str) -> tuple[Decimal, str]:
    if isinstance(value, (float, bool)):
        raise ValidationError("deal value must be Decimal/int/str, not float")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid deal value: {value!r}") from exc
    if amount < 0:
        raise ValidationError("deal value must not be negative")
    if not currency or not _CURRENCY_RE.match(str(currency).strip()):
        raise ValidationError("currency must be an explicit 3-letter code")
    return amount, str(currency).strip().upper()


def _clean_tags(tags: Iterable[str] | None) -> set[str]:
    return {str(t).strip().lower() for t in (tags or ()) if str(t).strip()}


class DealStatus(StrEnum):
    OPEN = "open"
    WON = "won"
    LOST = "lost"


@dataclass
class Company:
    id: str
    name: str
    domain: str | None = None
    tags: set[str] = field(default_factory=set)
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class Contact:
    id: str
    name: str
    email: str | None = None
    phone: str | None = None
    company_id: str | None = None
    tags: set[str] = field(default_factory=set)
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class DealEvent:
    at: datetime
    kind: str  # created | moved | won | lost | reopened
    from_stage: str | None
    to_stage: str | None


@dataclass
class Deal:
    id: str
    title: str
    value: Decimal
    currency: str
    stage: str
    contact_id: str | None = None
    company_id: str | None = None
    status: DealStatus = DealStatus.OPEN
    created_at: datetime | None = None
    closed_at: datetime | None = None
    lost_reason: str | None = None
    tags: set[str] = field(default_factory=set)
    history: list[DealEvent] = field(default_factory=list)


@dataclass
class Activity:
    id: str
    title: str
    due_at: datetime
    kind: str = "task"
    contact_id: str | None = None
    deal_id: str | None = None
    assignee: str | None = None
    completed_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.completed_at is None


@dataclass
class Note:
    id: str
    body: str
    author: str | None = None
    contact_id: str | None = None
    company_id: str | None = None
    deal_id: str | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------- lead scoring
@dataclass(frozen=True)
class ScoringRule:
    """One explainable rule: ``field`` (or email/phone/name/tags/company) test.

    Operators: ``exists``, ``eq``, ``contains``, ``in``, ``gte``, ``lte``.
    ``points`` may be negative (e.g. a disqualifying signal).
    """

    name: str
    field: str
    operator: str = "exists"
    value: Any = None
    points: int = 0

    def __post_init__(self) -> None:
        if self.operator not in {"exists", "eq", "contains", "in", "gte", "lte"}:
            raise ValidationError(f"unknown scoring operator: {self.operator!r}")


@dataclass(frozen=True)
class ScoreContribution:
    rule: str
    points: int
    matched: bool
    detail: str


@dataclass(frozen=True)
class ScoreResult:
    total: int
    breakdown: tuple[ScoreContribution, ...]

    def explain(self) -> str:
        lines = [f"total={self.total}"]
        lines += [
            f"{'+' if c.points >= 0 else ''}{c.points} {c.rule}: {c.detail}"
            for c in self.breakdown
            if c.matched
        ]
        return "\n".join(lines)


class LeadScorer:
    """Rule-based, fully explainable lead scoring (no ML, no hidden weights)."""

    def __init__(self, rules: Iterable[ScoringRule]) -> None:
        self.rules = list(rules)

    @classmethod
    def default(cls) -> LeadScorer:
        return cls(
            [
                ScoringRule("has email", "email", points=10),
                ScoringRule("has phone", "phone", points=10),
                ScoringRule("has company", "company_id", points=15),
                ScoringRule("decision maker", "title", "contains", "chief", 20),
                ScoringRule("manager title", "title", "contains", "manager", 10),
                ScoringRule("large team", "employees", "gte", 50, 15),
                ScoringRule("budget known", "budget", "exists", None, 15),
                ScoringRule("engaged tag", "tags", "contains", "engaged", 10),
            ]
        )

    def score(self, contact: Contact) -> ScoreResult:
        breakdown = []
        for rule in self.rules:
            actual = self._value(contact, rule.field)
            matched = self._match(rule, actual)
            breakdown.append(
                ScoreContribution(
                    rule=rule.name,
                    points=rule.points if matched else 0,
                    matched=matched,
                    detail=f"{rule.field}={actual!r} {rule.operator} {rule.value!r}",
                )
            )
        return ScoreResult(total=sum(c.points for c in breakdown), breakdown=tuple(breakdown))

    @staticmethod
    def _value(contact: Contact, name: str) -> Any:
        if name in {"email", "phone", "name", "company_id", "tags"}:
            return getattr(contact, name)
        return contact.fields.get(name)

    @staticmethod
    def _match(rule: ScoringRule, actual: Any) -> bool:
        if rule.operator == "exists":
            return actual is not None and actual != "" and actual != set()
        if actual is None:
            return False
        if rule.operator == "eq":
            return actual == rule.value
        if rule.operator == "contains":
            if isinstance(actual, (set, list, tuple)):
                return rule.value in actual
            return str(rule.value).lower() in str(actual).lower()
        if rule.operator == "in":
            return actual in (rule.value or ())
        try:
            if rule.operator == "gte":
                return actual >= rule.value
            return actual <= rule.value
        except TypeError:
            return False


# --------------------------------------------------------------------- import
class ImportStrategy(StrEnum):
    SKIP = "skip"
    MERGE = "merge"


@dataclass
class ImportReport:
    created: int = 0
    merged: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    created_ids: list[str] = field(default_factory=list)
    duplicate_ids: list[str] = field(default_factory=list)

    @property
    def duplicates(self) -> int:
        return self.merged + self.skipped


# ------------------------------------------------------------------------ CRM
DEFAULT_STAGES = ("lead", "qualified", "proposal", "negotiation")


class CRM:
    """Single-process, in-memory CRM. The host owns persistence and auth."""

    def __init__(
        self,
        stages: Iterable[str] | None = None,
        *,
        strict_order: bool = False,
        clock: Callable[[], datetime] | None = None,
        scorer: LeadScorer | None = None,
    ) -> None:
        source = DEFAULT_STAGES if stages is None else stages
        chosen = [str(s).strip() for s in source if str(s).strip()]
        if not chosen or len(set(chosen)) != len(chosen):
            raise ValidationError("stages must be non-empty and unique")
        self.stages: list[str] = chosen
        self.strict_order = strict_order
        self._clock = clock or (lambda: datetime.now(UTC))
        self.scorer = scorer or LeadScorer.default()
        self.companies: dict[str, Company] = {}
        self.contacts: dict[str, Contact] = {}
        self.deals: dict[str, Deal] = {}
        self.activities: dict[str, Activity] = {}
        self.notes: dict[str, Note] = {}
        self._seq = 0

    def _id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    def _now(self, now: datetime | None) -> datetime:
        return _require_aware(now or self._clock(), "now")

    # companies / contacts -------------------------------------------------
    def add_company(
        self, name: str, *, domain: str | None = None, tags=None, fields=None
    ) -> Company:
        if not str(name).strip():
            raise ValidationError("company name is required")
        company = Company(
            id=self._id("company"),
            name=str(name).strip(),
            domain=str(domain).strip().lower() if domain else None,
            tags=_clean_tags(tags),
            fields=dict(fields or {}),
        )
        self.companies[company.id] = company
        return company

    def get_company(self, company_id: str) -> Company:
        try:
            return self.companies[company_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown company: {company_id}") from exc

    def add_contact(
        self,
        name: str,
        *,
        email: str | None = None,
        phone: str | None = None,
        company_id: str | None = None,
        tags=None,
        fields=None,
        allow_duplicate: bool = False,
    ) -> Contact:
        if not str(name).strip():
            raise ValidationError("contact name is required")
        if company_id is not None:
            self.get_company(company_id)
        contact = Contact(
            id=self._id("contact"),
            name=str(name).strip(),
            email=normalize_email(email),
            phone=normalize_phone(phone),
            company_id=company_id,
            tags=_clean_tags(tags),
            fields=dict(fields or {}),
        )
        if not allow_duplicate:
            clash = self._find_duplicate(contact.email, contact.phone)
            if clash is not None:
                raise DuplicateError(f"contact already exists: {clash.id}")
        self.contacts[contact.id] = contact
        return contact

    def get_contact(self, contact_id: str) -> Contact:
        try:
            return self.contacts[contact_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown contact: {contact_id}") from exc

    def _find_duplicate(self, email: str | None, phone: str | None) -> Contact | None:
        for contact in self.contacts.values():
            if email and contact.email == email:
                return contact
            if phone and contact.phone == phone:
                return contact
        return None

    def search_contacts(
        self,
        query: str = "",
        *,
        tag: str | None = None,
        company_id: str | None = None,
    ) -> list[Contact]:
        needle = str(query).strip().lower()
        out = []
        for contact in self.contacts.values():
            if tag and tag.strip().lower() not in contact.tags:
                continue
            if company_id and contact.company_id != company_id:
                continue
            if needle:
                company = self.companies.get(contact.company_id or "")
                haystack = " ".join(
                    filter(
                        None,
                        [
                            contact.name,
                            contact.email,
                            contact.phone,
                            company.name if company else None,
                        ],
                    )
                ).lower()
                if needle not in haystack:
                    continue
            out.append(contact)
        return sorted(out, key=lambda c: c.name.lower())

    # tags ------------------------------------------------------------------
    def _tagged(self, kind: str, entity_id: str) -> Contact | Company | Deal:
        store: dict[str, Mapping[str, Contact | Company | Deal]] = {
            "contact": self.contacts,
            "company": self.companies,
            "deal": self.deals,
        }
        if kind not in store:
            raise ValidationError(f"unknown taggable kind: {kind!r}")
        try:
            return store[kind][entity_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown {kind}: {entity_id}") from exc

    def add_tag(self, kind: str, entity_id: str, tag: str) -> None:
        cleaned = _clean_tags([tag])
        if not cleaned:
            raise ValidationError("tag is required")
        self._tagged(kind, entity_id).tags |= cleaned

    def remove_tag(self, kind: str, entity_id: str, tag: str) -> None:
        self._tagged(kind, entity_id).tags.discard(str(tag).strip().lower())

    def tag_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        entities: list[Contact | Company | Deal] = [
            *self.contacts.values(),
            *self.companies.values(),
            *self.deals.values(),
        ]
        for entity in entities:
            for tag in entity.tags:
                counts[tag] = counts.get(tag, 0) + 1
        return dict(sorted(counts.items()))

    # deals -----------------------------------------------------------------
    def add_deal(
        self,
        title: str,
        value: Decimal | int | str,
        currency: str,
        *,
        stage: str | None = None,
        contact_id: str | None = None,
        company_id: str | None = None,
        tags=None,
        now: datetime | None = None,
    ) -> Deal:
        if not str(title).strip():
            raise ValidationError("deal title is required")
        amount, code = _money(value, currency)
        chosen_stage = stage or self.stages[0]
        if chosen_stage not in self.stages:
            raise ValidationError(f"unknown stage: {chosen_stage!r}")
        if contact_id is not None:
            self.get_contact(contact_id)
        if company_id is not None:
            self.get_company(company_id)
        at = self._now(now)
        deal = Deal(
            id=self._id("deal"),
            title=str(title).strip(),
            value=amount,
            currency=code,
            stage=chosen_stage,
            contact_id=contact_id,
            company_id=company_id,
            created_at=at,
            tags=_clean_tags(tags),
            history=[DealEvent(at, "created", None, chosen_stage)],
        )
        self.deals[deal.id] = deal
        return deal

    def get_deal(self, deal_id: str) -> Deal:
        try:
            return self.deals[deal_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown deal: {deal_id}") from exc

    def move_deal(self, deal_id: str, stage: str, *, now: datetime | None = None) -> Deal:
        deal = self.get_deal(deal_id)
        if stage not in self.stages:
            raise ValidationError(f"unknown stage: {stage!r}")
        if deal.status is not DealStatus.OPEN:
            raise InvalidTransitionError(f"cannot move a {deal.status} deal")
        if stage == deal.stage:
            raise InvalidTransitionError("deal is already in that stage")
        if self.strict_order and self.stages.index(stage) != self.stages.index(deal.stage) + 1:
            raise InvalidTransitionError("strict pipeline: only the next stage is allowed")
        at = self._now(now)
        deal.history.append(DealEvent(at, "moved", deal.stage, stage))
        deal.stage = stage
        return deal

    def _close_deal(self, deal_id, status, reason, now) -> Deal:
        deal = self.get_deal(deal_id)
        if deal.status is not DealStatus.OPEN:
            raise InvalidTransitionError(f"deal is already {deal.status}")
        at = self._now(now)
        deal.status = status
        deal.closed_at = at
        deal.lost_reason = reason if status is DealStatus.LOST else None
        deal.history.append(DealEvent(at, status.value, deal.stage, deal.stage))
        return deal

    def win_deal(self, deal_id: str, *, now: datetime | None = None) -> Deal:
        return self._close_deal(deal_id, DealStatus.WON, None, now)

    def lose_deal(
        self, deal_id: str, *, reason: str | None = None, now: datetime | None = None
    ) -> Deal:
        return self._close_deal(deal_id, DealStatus.LOST, reason, now)

    def reopen_deal(self, deal_id: str, *, now: datetime | None = None) -> Deal:
        deal = self.get_deal(deal_id)
        if deal.status is DealStatus.OPEN:
            raise InvalidTransitionError("deal is already open")
        at = self._now(now)
        deal.status = DealStatus.OPEN
        deal.closed_at = None
        deal.lost_reason = None
        deal.history.append(DealEvent(at, "reopened", deal.stage, deal.stage))
        return deal

    def search_deals(
        self,
        query: str = "",
        *,
        stage: str | None = None,
        status: DealStatus | str | None = None,
        min_value: Decimal | int | str | None = None,
        tag: str | None = None,
    ) -> list[Deal]:
        needle = str(query).strip().lower()
        wanted = DealStatus(status) if status is not None else None
        floor = Decimal(str(min_value)) if min_value is not None else None
        out = []
        for deal in self.deals.values():
            if stage and deal.stage != stage:
                continue
            if wanted and deal.status is not wanted:
                continue
            if floor is not None and deal.value < floor:
                continue
            if tag and tag.strip().lower() not in deal.tags:
                continue
            if needle and needle not in deal.title.lower():
                continue
            out.append(deal)
        return out

    def pipeline_totals(self) -> dict[str, dict[str, Decimal]]:
        """Open-deal value per stage, grouped by currency (never summed across)."""
        totals: dict[str, dict[str, Decimal]] = {stage: {} for stage in self.stages}
        for deal in self.deals.values():
            if deal.status is DealStatus.OPEN:
                bucket = totals[deal.stage]
                bucket[deal.currency] = bucket.get(deal.currency, Decimal(0)) + deal.value
        return totals

    def pipeline_summary(self) -> dict[str, dict[str, Any]]:
        totals = self.pipeline_totals()
        return {
            stage: {
                "count": sum(
                    1
                    for d in self.deals.values()
                    if d.stage == stage and d.status is DealStatus.OPEN
                ),
                "totals": totals[stage],
            }
            for stage in self.stages
        }

    def conversion_stats(self) -> dict[str, Any]:
        deals = list(self.deals.values())
        won = [d for d in deals if d.status is DealStatus.WON]
        lost = [d for d in deals if d.status is DealStatus.LOST]
        closed = len(won) + len(lost)
        won_totals: dict[str, Decimal] = {}
        for deal in won:
            won_totals[deal.currency] = won_totals.get(deal.currency, Decimal(0)) + deal.value
        return {
            "total": len(deals),
            "open": sum(1 for d in deals if d.status is DealStatus.OPEN),
            "won": len(won),
            "lost": len(lost),
            "win_rate": (len(won) / closed) if closed else 0.0,
            "conversion_rate": (len(won) / len(deals)) if deals else 0.0,
            "won_totals": won_totals,
        }

    # activities / notes ------------------------------------------------------
    def add_activity(
        self,
        title: str,
        due_at: datetime,
        *,
        kind: str = "task",
        contact_id: str | None = None,
        deal_id: str | None = None,
        assignee: str | None = None,
    ) -> Activity:
        if not str(title).strip():
            raise ValidationError("activity title is required")
        _require_aware(due_at, "due_at")
        if contact_id is not None:
            self.get_contact(contact_id)
        if deal_id is not None:
            self.get_deal(deal_id)
        activity = Activity(
            id=self._id("activity"),
            title=str(title).strip(),
            due_at=due_at,
            kind=str(kind).strip() or "task",
            contact_id=contact_id,
            deal_id=deal_id,
            assignee=assignee,
        )
        self.activities[activity.id] = activity
        return activity

    def complete_activity(self, activity_id: str, *, now: datetime | None = None) -> Activity:
        try:
            activity = self.activities[activity_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown activity: {activity_id}") from exc
        if activity.completed_at is not None:
            raise InvalidTransitionError("activity is already completed")
        activity.completed_at = self._now(now)
        return activity

    def overdue_activities(self, now: datetime | None = None) -> list[Activity]:
        at = self._now(now)
        return sorted(
            (a for a in self.activities.values() if a.is_open and a.due_at < at),
            key=lambda a: a.due_at,
        )

    def due_activities(
        self, start: datetime, end: datetime, *, assignee: str | None = None
    ) -> list[Activity]:
        _require_aware(start, "start")
        _require_aware(end, "end")
        return sorted(
            (
                a
                for a in self.activities.values()
                if a.is_open
                and start <= a.due_at <= end
                and (assignee is None or a.assignee == assignee)
            ),
            key=lambda a: a.due_at,
        )

    def add_note(
        self,
        body: str,
        *,
        author: str | None = None,
        contact_id: str | None = None,
        company_id: str | None = None,
        deal_id: str | None = None,
        now: datetime | None = None,
    ) -> Note:
        if not str(body).strip():
            raise ValidationError("note body is required")
        if contact_id is None and company_id is None and deal_id is None:
            raise ValidationError("a note must attach to a contact, company or deal")
        if contact_id is not None:
            self.get_contact(contact_id)
        if company_id is not None:
            self.get_company(company_id)
        if deal_id is not None:
            self.get_deal(deal_id)
        note = Note(
            id=self._id("note"),
            body=str(body).strip(),
            author=author,
            contact_id=contact_id,
            company_id=company_id,
            deal_id=deal_id,
            created_at=self._now(now),
        )
        self.notes[note.id] = note
        return note

    def notes_for(
        self,
        *,
        contact_id: str | None = None,
        company_id: str | None = None,
        deal_id: str | None = None,
    ) -> list[Note]:
        return [
            n
            for n in self.notes.values()
            if (contact_id is None or n.contact_id == contact_id)
            and (company_id is None or n.company_id == company_id)
            and (deal_id is None or n.deal_id == deal_id)
        ]

    # scoring / import ---------------------------------------------------------
    def score_lead(self, contact_id: str) -> ScoreResult:
        return self.scorer.score(self.get_contact(contact_id))

    def import_contacts(
        self,
        records: Iterable[Mapping[str, Any]],
        *,
        strategy: ImportStrategy | str = ImportStrategy.SKIP,
    ) -> ImportReport:
        """Import contact dicts, deduping on normalized email, then phone.

        ``skip`` leaves an existing contact untouched; ``merge`` fills only
        blank fields, unions tags and adds missing custom fields (it never
        overwrites a non-empty value). Bad rows are reported, not fatal.
        """
        chosen = ImportStrategy(strategy)
        report = ImportReport()
        for index, record in enumerate(records):
            try:
                email = normalize_email(record.get("email"))
                phone = normalize_phone(record.get("phone"))
                existing = self._find_duplicate(email, phone)
                if existing is None:
                    contact = self.add_contact(
                        str(record.get("name") or ""),
                        email=email,
                        phone=phone,
                        company_id=record.get("company_id"),
                        tags=record.get("tags"),
                        fields=record.get("fields"),
                    )
                    report.created += 1
                    report.created_ids.append(contact.id)
                    continue
                report.duplicate_ids.append(existing.id)
                if chosen is ImportStrategy.SKIP:
                    report.skipped += 1
                else:
                    if not existing.email:
                        existing.email = email
                    if not existing.phone:
                        existing.phone = phone
                    if not existing.company_id:
                        existing.company_id = record.get("company_id")
                    existing.tags |= _clean_tags(record.get("tags"))
                    for key, value in dict(record.get("fields") or {}).items():
                        existing.fields.setdefault(key, value)
                    report.merged += 1
            except (CrmError, TypeError, ValueError) as exc:
                report.errors.append(f"row {index}: {exc}")
        return report
