# Helpdesk (`spanstack-helpdesk`)

Status: **TESTED (wall-clock SLA, pull-based breach detection)** (0.18.0-alpha). Package README is the source; mirrored here.

Helpdesk for Spanstack: tickets, SLA timers, assignment, canned replies
and CSAT. Stdlib-only (SQLite for the store).

```python
from spanstack_helpdesk import Helpdesk, SqliteHelpdeskStore

desk = Helpdesk(agents=["ada", "bob"], categories=["billing", "tech"])
desk.add_template("ack", "Hi {requester}, ticket {ticket_id} is with {agent}.")

ticket = desk.create_ticket(
    "sam", "Cannot log in", priority="urgent", category="tech", auto_assign=True
)  # round-robin -> ada
desk.add_internal_note(ticket.id, "ada", "Probably the cache")  # agents only
desk.reply_with_template(ticket.id, "ack", author="ada")  # public reply
desk.list_messages(ticket.id)  # requester view: no internal notes
desk.list_messages(ticket.id, audience="agent")  # everything

desk.sla_status(ticket.id)  # deadlines, breached flags, remaining time
desk.breached_tickets()  # tickets breaching either SLA target now
desk.set_status(ticket.id, "resolved")
desk.rate(ticket.id, 5, comment="fast")
desk.csat_summary()  # count, average, distribution, % satisfied (4-5)

store = SqliteHelpdeskStore("helpdesk.sqlite3")
store.save(desk)
restored = store.load()
```

- Tickets: `create_ticket(requester, subject, body, priority=...,
  category=..., assignee=..., auto_assign=...)` with priorities
  `low`/`normal`/`high`/`urgent`. If `categories` are configured, unknown
  categories are rejected; otherwise categories are free-form.
  `list_tickets(status=, priority=, assignee=, category=, requester=)`
  filters. Ids are sequential (`T-1`, `T-2`, ...).
- Status workflow: `new -> open/pending/resolved`, `open <-> pending`,
  `open/pending -> resolved -> closed`; `resolved`/`closed -> open` is a
  reopen (increments `reopen_count`, clears `resolved_at`). Anything else
  raises `InvalidTransitionError`. The first agent message moves a `new`
  ticket to `open`.
- Assignment: `assign(ticket, agent)` (manual, validated against the
  agent list when one is configured) and `assign_round_robin(ticket)`,
  also via `auto_assign=True` on creation.
- Messages: `add_public_reply`, `add_internal_note`,
  `add_requester_reply`. Visibility is enforced in `list_messages`:
  `audience="public"` (default) never returns internal notes;
  `audience="agent"` returns all.
- SLA: per-priority first-response + resolution targets (`DEFAULT_SLA`:
  urgent 15m/4h, high 1h/8h, normal 4h/24h, low 8h/72h), overridable via
  `sla={priority: SlaPolicy(...)}`. The first-response clock stops at the
  first **public agent** reply (internal notes and requester replies do
  not count); the resolution clock stops at `resolved`. A target met in
  time never breaches later; a late response stays breached.
  `sla_status(ticket, now=...)` and `breached_tickets(now=...)` evaluate
  against the injected `clock` (or an explicit `now`).
- Canned replies: `add_template(name, body)` with `{requester}`,
  `{ticket_id}`, `{subject}`, `{category}`, `{priority}`, `{agent}`
  placeholders plus caller-supplied extras; missing values raise
  `TemplateError`. `render_template()` and `reply_with_template()`.
- CSAT: `rate(ticket, 1..5, comment=...)` on resolved/closed tickets
  only; re-rating replaces the score. `csat_summary()` aggregates count,
  average, 1-5 distribution and satisfied (4-5) percent.
- Persistence: `Helpdesk.to_dict()` / `from_dict()` and
  `SqliteHelpdeskStore(path)` with `save` / `load` / `exists` / `delete`
  / `list_names` (named whole-state JSON snapshots; ticket sequence and
  round-robin position survive a restore).

Limits: single-process and in-memory by default; the SQLite store saves
whole-state snapshots (no per-row queries or concurrent-writer locking
beyond SQLite's own); SLA targets are wall-clock elapsed time (no
business-hours calendars, holidays, or pause-while-pending); no email
ingestion, notifications, attachments, or user accounts/auth (requesters
and agents are plain string ids); breach detection is pull-based
(`sla_status`/`breached_tickets`), with no background timers or alerts.
