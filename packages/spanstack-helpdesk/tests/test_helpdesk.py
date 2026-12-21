# spanstack-helpdesk: tickets, SLA, assignment, templates, CSAT, store.
from datetime import UTC, datetime, timedelta

import pytest
from spanstack_helpdesk import (
    AssignmentError,
    Helpdesk,
    InvalidTransitionError,
    NotFoundError,
    Priority,
    SlaPolicy,
    SqliteHelpdeskStore,
    TemplateError,
    TicketStatus,
    ValidationError,
    Visibility,
)


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


def make_desk(**kwargs):
    clock = FakeClock()
    desk = Helpdesk(agents=["ada", "bob", "cid"], clock=clock, **kwargs)
    return desk, clock


def test_create_ticket_defaults_and_ids():
    desk, _ = make_desk()
    ticket = desk.create_ticket("sam", "Cannot log in", "help")
    assert ticket.id == "T-1"
    assert ticket.status is TicketStatus.NEW
    assert ticket.priority is Priority.NORMAL
    assert ticket.category == "general" and ticket.assignee is None
    assert desk.create_ticket("sam", "Second").id == "T-2"


def test_create_ticket_validation_and_categories():
    desk, _ = make_desk(categories=["billing", "tech"])
    with pytest.raises(ValidationError):
        desk.create_ticket("", "Subject")
    with pytest.raises(ValidationError):
        desk.create_ticket("sam", "Subject", category="nope")
    ticket = desk.create_ticket("sam", "Invoice", priority="high", category="billing")
    assert ticket.priority is Priority.HIGH
    with pytest.raises(ValueError):
        desk.create_ticket("sam", "X", priority="critical", category="billing")


def test_list_tickets_filters():
    desk, clock = make_desk()
    desk.create_ticket("sam", "A", priority="urgent", category="tech")
    clock.advance(minutes=1)
    desk.create_ticket("kim", "B", category="billing")
    assert len(desk.list_tickets()) == 2
    assert [t.subject for t in desk.list_tickets(priority="urgent")] == ["A"]
    assert [t.subject for t in desk.list_tickets(category="billing")] == ["B"]
    assert [t.subject for t in desk.list_tickets(requester="kim")] == ["B"]
    assert desk.list_tickets(status="closed") == []


def test_round_robin_assignment_cycles_agents():
    desk, _ = make_desk()
    assignees = []
    for i in range(4):
        ticket = desk.create_ticket("sam", f"S{i}", auto_assign=True)
        assignees.append(ticket.assignee)
    assert assignees == ["ada", "bob", "cid", "ada"]


def test_round_robin_without_agents_raises():
    desk = Helpdesk(clock=FakeClock())
    ticket = desk.create_ticket("sam", "A")
    with pytest.raises(AssignmentError):
        desk.assign_round_robin(ticket.id)


def test_manual_assignment_and_unknown_agent():
    desk, _ = make_desk()
    ticket = desk.create_ticket("sam", "A")
    assert desk.assign(ticket.id, "bob").assignee == "bob"
    with pytest.raises(NotFoundError):
        desk.assign(ticket.id, "ghost")
    with pytest.raises(NotFoundError):
        desk.assign("T-99", "ada")


def test_status_workflow_happy_path():
    desk, clock = make_desk()
    ticket = desk.create_ticket("sam", "A")
    desk.set_status(ticket.id, "open")
    desk.set_status(ticket.id, "pending")
    desk.set_status(ticket.id, "open")
    clock.advance(hours=2)
    desk.set_status(ticket.id, "resolved")
    assert ticket.resolved_at == clock.now
    desk.set_status(ticket.id, "closed")
    assert not ticket.is_open


def test_invalid_transitions_rejected():
    desk, _ = make_desk()
    ticket = desk.create_ticket("sam", "A")
    with pytest.raises(InvalidTransitionError):
        desk.set_status(ticket.id, "closed")  # new -> closed not allowed
    desk.set_status(ticket.id, "resolved")
    with pytest.raises(InvalidTransitionError):
        desk.set_status(ticket.id, "pending")
    desk.set_status(ticket.id, "closed")
    with pytest.raises(InvalidTransitionError):
        desk.set_status(ticket.id, "resolved")


def test_reopen_clears_resolution_and_counts():
    desk, clock = make_desk()
    ticket = desk.create_ticket("sam", "A")
    desk.set_status(ticket.id, "resolved")
    clock.advance(days=1)
    desk.reopen(ticket.id)
    assert ticket.status is TicketStatus.OPEN
    assert ticket.resolved_at is None and ticket.reopen_count == 1
    desk.set_status(ticket.id, "resolved")
    desk.set_status(ticket.id, "closed")
    desk.reopen(ticket.id)
    assert ticket.reopen_count == 2


def test_public_vs_internal_visibility():
    desk, _ = make_desk()
    ticket = desk.create_ticket("sam", "A")
    desk.add_public_reply(ticket.id, "ada", "Looking into it")
    desk.add_internal_note(ticket.id, "ada", "Probably the cache")
    desk.add_requester_reply(ticket.id, "Thanks")
    public = desk.list_messages(ticket.id, audience="public")
    assert [m.body for m in public] == ["Looking into it", "Thanks"]
    agent = desk.list_messages(ticket.id, audience="agent")
    assert len(agent) == 3
    assert agent[1].visibility is Visibility.INTERNAL
    with pytest.raises(ValidationError):
        desk.list_messages(ticket.id, audience="everyone")


def test_agent_reply_opens_new_ticket_and_sets_first_response():
    desk, clock = make_desk()
    ticket = desk.create_ticket("sam", "A")
    clock.advance(minutes=30)
    desk.add_internal_note(ticket.id, "ada", "note")
    assert ticket.first_response_at is None  # internal note does not count
    clock.advance(minutes=10)
    desk.add_public_reply(ticket.id, "ada", "Hi Sam")
    assert ticket.first_response_at == clock.now
    assert ticket.status is TicketStatus.OPEN
    clock.advance(hours=1)
    desk.add_public_reply(ticket.id, "ada", "Update")
    assert ticket.first_response_at != clock.now  # unchanged


def test_requester_reply_does_not_set_first_response():
    desk, _ = make_desk()
    ticket = desk.create_ticket("sam", "A")
    desk.add_requester_reply(ticket.id, "more info")
    assert ticket.first_response_at is None
    assert ticket.status is TicketStatus.NEW


def test_sla_deadlines_per_priority():
    desk, clock = make_desk()
    urgent = desk.create_ticket("sam", "U", priority="urgent")
    status = desk.sla_status(urgent.id)
    assert status.first_response_deadline == clock.now + timedelta(minutes=15)
    assert status.resolution_deadline == clock.now + timedelta(hours=4)
    assert not status.breached
    assert status.first_response_remaining == timedelta(minutes=15)


def test_sla_breach_detection_with_injected_clock():
    desk, clock = make_desk()
    ticket = desk.create_ticket("sam", "A", priority="normal")  # 4h / 24h
    clock.advance(hours=5)
    status = desk.sla_status(ticket.id)
    assert status.first_response_breached and not status.resolution_breached
    assert status.first_response_remaining < timedelta(0)
    assert [t.id for t in desk.breached_tickets()] == [ticket.id]
    clock.advance(hours=20)
    assert desk.sla_status(ticket.id).resolution_breached


def test_sla_met_in_time_never_breaches_later():
    desk, clock = make_desk()
    ticket = desk.create_ticket("sam", "A", priority="urgent")
    clock.advance(minutes=10)
    desk.add_public_reply(ticket.id, "ada", "On it")
    clock.advance(hours=2)
    desk.set_status(ticket.id, "resolved")
    clock.advance(days=30)
    status = desk.sla_status(ticket.id)
    assert not status.breached
    assert desk.breached_tickets() == []


def test_sla_late_response_stays_breached():
    desk, clock = make_desk()
    ticket = desk.create_ticket("sam", "A", priority="urgent")
    clock.advance(hours=1)  # past 15m first-response target
    desk.add_public_reply(ticket.id, "ada", "Sorry for the delay")
    assert desk.sla_status(ticket.id).first_response_breached


def test_custom_sla_policy():
    desk, clock = make_desk(sla={"low": SlaPolicy(timedelta(minutes=5), timedelta(minutes=30))})
    ticket = desk.create_ticket("sam", "A", priority="low")
    status = desk.sla_status(ticket.id)
    assert status.first_response_deadline == clock.now + timedelta(minutes=5)
    with pytest.raises(ValidationError):
        SlaPolicy(timedelta(0), timedelta(hours=1))


def test_canned_reply_rendering():
    desk, _ = make_desk()
    desk.add_template("greeting", "Hi {requester}, ticket {ticket_id} ({subject}) is with {agent}.")
    ticket = desk.create_ticket("sam", "Login broken")
    desk.assign(ticket.id, "ada")
    rendered = desk.render_template("greeting", ticket.id)
    assert rendered == "Hi sam, ticket T-1 (Login broken) is with ada."


def test_canned_reply_missing_placeholder_and_unknown_template():
    desk, _ = make_desk()
    desk.add_template("refund", "Refund of {amount} issued to {requester}.")
    ticket = desk.create_ticket("sam", "Refund")
    with pytest.raises(TemplateError):
        desk.render_template("refund", ticket.id)
    assert desk.render_template("refund", ticket.id, amount="$5") == ("Refund of $5 issued to sam.")
    with pytest.raises(NotFoundError):
        desk.render_template("nope", ticket.id)
    with pytest.raises(ValidationError):
        desk.add_template("refund", "dup")


def test_reply_with_template_posts_public_reply():
    desk, _ = make_desk()
    desk.add_template("ack", "Thanks {requester}, we are on {ticket_id}.")
    ticket = desk.create_ticket("sam", "A")
    message = desk.reply_with_template(ticket.id, "ack", author="ada")
    assert message.body == "Thanks sam, we are on T-1."
    assert desk.list_messages(ticket.id)[0].body == message.body
    assert ticket.first_response_at is not None


def test_csat_rating_rules():
    desk, _ = make_desk()
    ticket = desk.create_ticket("sam", "A")
    with pytest.raises(ValidationError):
        desk.rate(ticket.id, 5)  # not resolved yet
    desk.set_status(ticket.id, "resolved")
    with pytest.raises(ValidationError):
        desk.rate(ticket.id, 0)
    with pytest.raises(ValidationError):
        desk.rate(ticket.id, 6)
    desk.rate(ticket.id, 4, comment="good")
    assert ticket.rating == 4 and ticket.rating_comment == "good"
    desk.rate(ticket.id, 5)  # re-rating replaces
    assert ticket.rating == 5


def test_csat_summary_aggregate():
    desk, _ = make_desk()
    assert desk.csat_summary().count == 0
    assert desk.csat_summary().average is None
    for score in (5, 4, 1):
        ticket = desk.create_ticket("sam", f"S{score}")
        desk.set_status(ticket.id, "resolved")
        desk.rate(ticket.id, score)
    summary = desk.csat_summary()
    assert summary.count == 3
    assert summary.average == pytest.approx(3.33)
    assert summary.distribution == {1: 1, 2: 0, 3: 0, 4: 1, 5: 1}
    assert summary.satisfied_percent == pytest.approx(66.67)


def test_sqlite_store_round_trip(tmp_path):
    desk, clock = make_desk(categories=["tech"])
    desk.add_template("ack", "Thanks {requester}")
    ticket = desk.create_ticket("sam", "A", priority="high", category="tech", auto_assign=True)
    desk.add_internal_note(ticket.id, "ada", "secret note")
    desk.add_public_reply(ticket.id, "ada", "hello")
    desk.set_status(ticket.id, "resolved")
    desk.rate(ticket.id, 5)

    store = SqliteHelpdeskStore(tmp_path / "desk.sqlite3")
    assert store.load() is None
    store.save(desk)
    assert store.exists() and store.list_names() == ["default"]
    restored = store.load(clock=clock)
    loaded = restored.get_ticket(ticket.id)
    assert loaded.status is TicketStatus.RESOLVED and loaded.rating == 5
    assert loaded.assignee == "ada" and loaded.first_response_at is not None
    assert [m.body for m in restored.list_messages(ticket.id)] == ["hello"]
    assert len(restored.list_messages(ticket.id, audience="agent")) == 2
    assert restored.render_template("ack", ticket.id) == "Thanks sam"
    # Sequence and round-robin continue where they left off.
    nxt = restored.create_ticket("kim", "B", category="tech", auto_assign=True)
    assert nxt.id == "T-2" and nxt.assignee == "bob"
    assert store.delete() and not store.exists()
    store.close()


def test_duplicate_agent_rejected():
    desk, _ = make_desk()
    with pytest.raises(ValidationError):
        desk.add_agent("ada")
