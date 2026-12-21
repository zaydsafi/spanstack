"""Spanstack Helpdesk: tickets, SLA timers, assignment, CSAT.

In-memory service (:class:`Helpdesk`) with a status workflow, per-priority
SLA targets evaluated against an injectable clock, round-robin/manual
assignment, canned replies, internal notes vs public replies, and
satisfaction (CSAT) ratings.
"""

from __future__ import annotations

import string
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

__all__ = [
    "DEFAULT_SLA",
    "AssignmentError",
    "CannedReply",
    "CsatSummary",
    "Helpdesk",
    "HelpdeskError",
    "InvalidTransitionError",
    "Message",
    "NotFoundError",
    "Priority",
    "SlaPolicy",
    "SlaStatus",
    "TemplateError",
    "Ticket",
    "TicketStatus",
    "ValidationError",
    "Visibility",
]


class HelpdeskError(Exception):
    """Base error for the helpdesk package."""


class NotFoundError(HelpdeskError):
    """A ticket, agent, category or template does not exist."""


class ValidationError(HelpdeskError):
    """Invalid input (bad priority, rating out of range, ...)."""


class InvalidTransitionError(HelpdeskError):
    """Status change not allowed by the ticket workflow."""


class AssignmentError(HelpdeskError):
    """Assignment failed (e.g. round-robin with no agents)."""


class TemplateError(HelpdeskError):
    """Canned-reply rendering failed (missing placeholder value, ...)."""


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class TicketStatus(StrEnum):
    NEW = "new"
    OPEN = "open"
    PENDING = "pending"
    RESOLVED = "resolved"
    CLOSED = "closed"


class Visibility(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"


# Allowed transitions; resolved/closed -> open is a reopen.
_TRANSITIONS: dict[TicketStatus, set[TicketStatus]] = {
    TicketStatus.NEW: {TicketStatus.OPEN, TicketStatus.PENDING, TicketStatus.RESOLVED},
    TicketStatus.OPEN: {TicketStatus.PENDING, TicketStatus.RESOLVED},
    TicketStatus.PENDING: {TicketStatus.OPEN, TicketStatus.RESOLVED},
    TicketStatus.RESOLVED: {TicketStatus.CLOSED, TicketStatus.OPEN},
    TicketStatus.CLOSED: {TicketStatus.OPEN},
}


@dataclass(frozen=True)
class SlaPolicy:
    """First-response and resolution targets for one priority."""

    first_response: timedelta
    resolution: timedelta

    def __post_init__(self) -> None:
        if self.first_response <= timedelta(0) or self.resolution <= timedelta(0):
            raise ValidationError("SLA targets must be positive")


DEFAULT_SLA: dict[Priority, SlaPolicy] = {
    Priority.URGENT: SlaPolicy(timedelta(minutes=15), timedelta(hours=4)),
    Priority.HIGH: SlaPolicy(timedelta(hours=1), timedelta(hours=8)),
    Priority.NORMAL: SlaPolicy(timedelta(hours=4), timedelta(hours=24)),
    Priority.LOW: SlaPolicy(timedelta(hours=8), timedelta(hours=72)),
}


@dataclass
class Message:
    id: str
    author: str
    body: str
    visibility: Visibility
    created_at: datetime
    is_agent: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "author": self.author,
            "body": self.body,
            "visibility": self.visibility.value,
            "created_at": self.created_at.isoformat(),
            "is_agent": self.is_agent,
        }


@dataclass
class Ticket:
    id: str
    requester: str
    subject: str
    body: str
    priority: Priority
    category: str
    status: TicketStatus
    created_at: datetime
    updated_at: datetime
    assignee: str | None = None
    first_response_at: datetime | None = None
    resolved_at: datetime | None = None
    reopen_count: int = 0
    rating: int | None = None
    rating_comment: str = ""
    messages: list[Message] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return self.status not in (TicketStatus.RESOLVED, TicketStatus.CLOSED)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "requester": self.requester,
            "subject": self.subject,
            "body": self.body,
            "priority": self.priority.value,
            "category": self.category,
            "status": self.status.value,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "assignee": self.assignee,
            "first_response_at": _iso(self.first_response_at),
            "resolved_at": _iso(self.resolved_at),
            "reopen_count": self.reopen_count,
            "rating": self.rating,
            "rating_comment": self.rating_comment,
            "messages": [m.to_dict() for m in self.messages],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Ticket:
        ticket = cls(
            id=data["id"],
            requester=data["requester"],
            subject=data["subject"],
            body=data["body"],
            priority=Priority(data["priority"]),
            category=data["category"],
            status=TicketStatus(data["status"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            assignee=data.get("assignee"),
            first_response_at=_parse(data.get("first_response_at")),
            resolved_at=_parse(data.get("resolved_at")),
            reopen_count=data.get("reopen_count", 0),
            rating=data.get("rating"),
            rating_comment=data.get("rating_comment", ""),
        )
        for m in data.get("messages", []):
            ticket.messages.append(
                Message(
                    id=m["id"],
                    author=m["author"],
                    body=m["body"],
                    visibility=Visibility(m["visibility"]),
                    created_at=datetime.fromisoformat(m["created_at"]),
                    is_agent=m.get("is_agent", True),
                )
            )
        return ticket


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@dataclass(frozen=True)
class SlaStatus:
    ticket_id: str
    first_response_deadline: datetime
    resolution_deadline: datetime
    first_response_breached: bool
    resolution_breached: bool
    first_response_remaining: timedelta  # negative once breached/overdue
    resolution_remaining: timedelta

    @property
    def breached(self) -> bool:
        return self.first_response_breached or self.resolution_breached


@dataclass(frozen=True)
class CsatSummary:
    count: int
    average: float | None  # None when no ratings yet
    distribution: dict[int, int]  # score 1-5 -> count
    satisfied_percent: float | None  # share of 4-5 ratings


@dataclass
class CannedReply:
    name: str
    body: str  # may contain {requester}, {ticket_id}, {subject}, {agent}, ...


def _now() -> datetime:
    return datetime.now(UTC)


class Helpdesk:
    """In-memory helpdesk service. ``clock`` is injectable for SLA tests."""

    def __init__(
        self,
        *,
        agents: Iterable[str] = (),
        categories: Iterable[str] = (),
        sla: dict[Priority | str, SlaPolicy] | None = None,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self._clock = clock
        self.agents: list[str] = []
        for agent in agents:
            self.add_agent(agent)
        # Empty category set = free-form categories allowed.
        self.categories: set[str] = set(categories)
        self.sla: dict[Priority, SlaPolicy] = dict(DEFAULT_SLA)
        for priority, policy in (sla or {}).items():
            self.sla[Priority(priority)] = policy
        self.tickets: dict[str, Ticket] = {}
        self.templates: dict[str, CannedReply] = {}
        self._round_robin = 0
        self._sequence = 0

    # -- setup -----------------------------------------------------------
    def add_agent(self, agent: str) -> str:
        if not agent:
            raise ValidationError("agent name is required")
        if agent in self.agents:
            raise ValidationError(f"duplicate agent {agent!r}")
        self.agents.append(agent)
        return agent

    def add_category(self, category: str) -> str:
        self.categories.add(category)
        return category

    def add_template(self, name: str, body: str) -> CannedReply:
        if name in self.templates:
            raise ValidationError(f"duplicate template {name!r}")
        template = CannedReply(name=name, body=body)
        self.templates[name] = template
        return template

    # -- tickets ---------------------------------------------------------
    def create_ticket(
        self,
        requester: str,
        subject: str,
        body: str = "",
        *,
        priority: Priority | str = Priority.NORMAL,
        category: str = "general",
        assignee: str | None = None,
        auto_assign: bool = False,
    ) -> Ticket:
        if not requester or not subject:
            raise ValidationError("requester and subject are required")
        if self.categories and category not in self.categories:
            raise ValidationError(
                f"unknown category {category!r}; known: {sorted(self.categories)}"
            )
        if assignee is not None and self.agents and assignee not in self.agents:
            raise NotFoundError(f"unknown agent {assignee!r}")
        now = self._clock()
        self._sequence += 1
        ticket = Ticket(
            id=f"T-{self._sequence}",
            requester=requester,
            subject=subject,
            body=body,
            priority=Priority(priority),
            category=category,
            status=TicketStatus.NEW,
            created_at=now,
            updated_at=now,
            assignee=assignee,
        )
        self.tickets[ticket.id] = ticket
        if auto_assign and assignee is None:
            self.assign_round_robin(ticket.id)
        return ticket

    def get_ticket(self, ticket_id: str) -> Ticket:
        try:
            return self.tickets[ticket_id]
        except KeyError:
            raise NotFoundError(f"unknown ticket {ticket_id!r}") from None

    def list_tickets(
        self,
        *,
        status: TicketStatus | str | None = None,
        priority: Priority | str | None = None,
        assignee: str | None = None,
        category: str | None = None,
        requester: str | None = None,
    ) -> list[Ticket]:
        tickets = list(self.tickets.values())
        if status is not None:
            tickets = [t for t in tickets if t.status is TicketStatus(status)]
        if priority is not None:
            tickets = [t for t in tickets if t.priority is Priority(priority)]
        if assignee is not None:
            tickets = [t for t in tickets if t.assignee == assignee]
        if category is not None:
            tickets = [t for t in tickets if t.category == category]
        if requester is not None:
            tickets = [t for t in tickets if t.requester == requester]
        return sorted(tickets, key=lambda t: t.created_at)

    # -- assignment ------------------------------------------------------
    def assign(self, ticket_id: str, agent: str) -> Ticket:
        """Manual assignment."""
        ticket = self.get_ticket(ticket_id)
        if self.agents and agent not in self.agents:
            raise NotFoundError(f"unknown agent {agent!r}")
        ticket.assignee = agent
        ticket.updated_at = self._clock()
        return ticket

    def assign_round_robin(self, ticket_id: str) -> Ticket:
        """Assign to the next agent in rotation."""
        ticket = self.get_ticket(ticket_id)
        if not self.agents:
            raise AssignmentError("round-robin assignment needs at least one agent")
        agent = self.agents[self._round_robin % len(self.agents)]
        self._round_robin += 1
        ticket.assignee = agent
        ticket.updated_at = self._clock()
        return ticket

    # -- status workflow ---------------------------------------------------
    def set_status(self, ticket_id: str, status: TicketStatus | str) -> Ticket:
        ticket = self.get_ticket(ticket_id)
        target = TicketStatus(status)
        if target is ticket.status:
            return ticket
        if target not in _TRANSITIONS[ticket.status]:
            raise InvalidTransitionError(
                f"ticket {ticket_id}: {ticket.status} -> {target} is not allowed"
            )
        now = self._clock()
        if target is TicketStatus.OPEN and ticket.status in (
            TicketStatus.RESOLVED,
            TicketStatus.CLOSED,
        ):
            ticket.reopen_count += 1
            ticket.resolved_at = None
        if target is TicketStatus.RESOLVED:
            ticket.resolved_at = now
        ticket.status = target
        ticket.updated_at = now
        return ticket

    def reopen(self, ticket_id: str) -> Ticket:
        return self.set_status(ticket_id, TicketStatus.OPEN)

    # -- messages ----------------------------------------------------------
    def _add_message(
        self, ticket_id: str, author: str, body: str, visibility: Visibility, is_agent: bool
    ) -> Message:
        ticket = self.get_ticket(ticket_id)
        if not body:
            raise ValidationError("message body is required")
        now = self._clock()
        message = Message(
            id=uuid.uuid4().hex[:12],
            author=author,
            body=body,
            visibility=visibility,
            created_at=now,
            is_agent=is_agent,
        )
        ticket.messages.append(message)
        ticket.updated_at = now
        # First public agent reply stops the first-response SLA clock;
        # internal notes and requester replies do not.
        if is_agent and visibility is Visibility.PUBLIC and ticket.first_response_at is None:
            ticket.first_response_at = now
        if ticket.status is TicketStatus.NEW and is_agent:
            ticket.status = TicketStatus.OPEN
        return message

    def add_public_reply(self, ticket_id: str, author: str, body: str) -> Message:
        return self._add_message(ticket_id, author, body, Visibility.PUBLIC, is_agent=True)

    def add_internal_note(self, ticket_id: str, author: str, body: str) -> Message:
        return self._add_message(ticket_id, author, body, Visibility.INTERNAL, is_agent=True)

    def add_requester_reply(self, ticket_id: str, body: str) -> Message:
        ticket = self.get_ticket(ticket_id)
        return self._add_message(
            ticket_id, ticket.requester, body, Visibility.PUBLIC, is_agent=False
        )

    def list_messages(self, ticket_id: str, *, audience: str = "public") -> list[Message]:
        """Messages visible to ``audience``.

        ``"public"`` (the requester view) never includes internal notes;
        ``"agent"`` includes everything.
        """
        ticket = self.get_ticket(ticket_id)
        if audience == "agent":
            return list(ticket.messages)
        if audience == "public":
            return [m for m in ticket.messages if m.visibility is Visibility.PUBLIC]
        raise ValidationError(f"unknown audience {audience!r}; use 'public' or 'agent'")

    # -- canned replies ----------------------------------------------------
    def render_template(self, name: str, ticket_id: str, *, agent: str = "", **extra: Any) -> str:
        """Render a canned reply for a ticket.

        Built-in placeholders: ``{requester}``, ``{ticket_id}``,
        ``{subject}``, ``{category}``, ``{priority}``, ``{agent}``.
        Extra values may be passed as keywords; a missing value raises
        :class:`TemplateError` instead of leaking a raw placeholder.
        """
        template = self.templates.get(name)
        if template is None:
            raise NotFoundError(f"unknown template {name!r}")
        ticket = self.get_ticket(ticket_id)
        values: dict[str, Any] = {
            "requester": ticket.requester,
            "ticket_id": ticket.id,
            "subject": ticket.subject,
            "category": ticket.category,
            "priority": ticket.priority.value,
            "agent": agent or ticket.assignee or "",
        }
        values.update(extra)
        required = {
            field_name
            for _, field_name, _, _ in string.Formatter().parse(template.body)
            if field_name
        }
        missing = sorted(required - set(values))
        if missing:
            raise TemplateError(f"template {name!r} missing values for {missing}")
        try:
            return template.body.format(**values)
        except (KeyError, IndexError, ValueError) as exc:
            raise TemplateError(f"template {name!r} could not render: {exc}") from exc

    def reply_with_template(
        self, ticket_id: str, name: str, *, author: str, **extra: Any
    ) -> Message:
        body = self.render_template(name, ticket_id, agent=author, **extra)
        return self.add_public_reply(ticket_id, author, body)

    # -- SLA ---------------------------------------------------------------
    def sla_status(self, ticket_id: str, *, now: datetime | None = None) -> SlaStatus:
        ticket = self.get_ticket(ticket_id)
        policy = self.sla[ticket.priority]
        moment = now or self._clock()
        first_deadline = ticket.created_at + policy.first_response
        resolution_deadline = ticket.created_at + policy.resolution
        first_done = ticket.first_response_at
        resolved = ticket.resolved_at
        return SlaStatus(
            ticket_id=ticket.id,
            first_response_deadline=first_deadline,
            resolution_deadline=resolution_deadline,
            first_response_breached=(first_done or moment) > first_deadline,
            resolution_breached=(resolved or moment) > resolution_deadline,
            first_response_remaining=first_deadline - (first_done or moment),
            resolution_remaining=resolution_deadline - (resolved or moment),
        )

    def breached_tickets(self, *, now: datetime | None = None) -> list[Ticket]:
        """Tickets currently breaching either SLA target."""
        return [
            ticket
            for ticket in self.tickets.values()
            if self.sla_status(ticket.id, now=now).breached
        ]

    # -- CSAT ----------------------------------------------------------------
    def rate(self, ticket_id: str, score: int, *, comment: str = "") -> Ticket:
        """Record a 1-5 satisfaction rating (resolved/closed tickets only).

        Re-rating replaces the previous score.
        """
        ticket = self.get_ticket(ticket_id)
        if not isinstance(score, int) or isinstance(score, bool) or not 1 <= score <= 5:
            raise ValidationError("rating must be an integer between 1 and 5")
        if ticket.status not in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
            raise ValidationError("only resolved or closed tickets can be rated")
        ticket.rating = score
        ticket.rating_comment = comment
        ticket.updated_at = self._clock()
        return ticket

    def csat_summary(self) -> CsatSummary:
        ratings = [t.rating for t in self.tickets.values() if t.rating is not None]
        distribution = {score: ratings.count(score) for score in range(1, 6)}
        if not ratings:
            return CsatSummary(
                count=0, average=None, distribution=distribution, satisfied_percent=None
            )
        satisfied = sum(1 for r in ratings if r >= 4)
        return CsatSummary(
            count=len(ratings),
            average=round(sum(ratings) / len(ratings), 2),
            distribution=distribution,
            satisfied_percent=round(satisfied * 100.0 / len(ratings), 2),
        )

    # -- serialization (used by the SQLite store) ---------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "agents": list(self.agents),
            "categories": sorted(self.categories),
            "sla": {
                priority.value: {
                    "first_response_seconds": policy.first_response.total_seconds(),
                    "resolution_seconds": policy.resolution.total_seconds(),
                }
                for priority, policy in self.sla.items()
            },
            "templates": [{"name": t.name, "body": t.body} for t in self.templates.values()],
            "tickets": [t.to_dict() for t in self.tickets.values()],
            "round_robin": self._round_robin,
            "sequence": self._sequence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, clock: Callable[[], datetime] = _now) -> Helpdesk:
        sla: dict[Priority | str, SlaPolicy] = {
            Priority(name): SlaPolicy(
                timedelta(seconds=policy["first_response_seconds"]),
                timedelta(seconds=policy["resolution_seconds"]),
            )
            for name, policy in data.get("sla", {}).items()
        }
        desk = cls(
            agents=data.get("agents", []),
            categories=data.get("categories", []),
            sla=sla,
            clock=clock,
        )
        for template in data.get("templates", []):
            desk.add_template(template["name"], template["body"])
        for ticket_data in data.get("tickets", []):
            ticket = Ticket.from_dict(ticket_data)
            desk.tickets[ticket.id] = ticket
        desk._round_robin = data.get("round_robin", 0)
        desk._sequence = data.get("sequence", len(desk.tickets))
        return desk
