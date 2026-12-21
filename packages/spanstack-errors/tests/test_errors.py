# spanstack-errors: capture, grouping, lifecycle, alerts, envelope, ASGI.
import asyncio
import json

import pytest

from spanstack_errors import (
    BreadcrumbBuffer,
    EnvelopeError,
    ErrorCaptureMiddleware,
    ErrorTracker,
    IssueNotFoundError,
    IssueStatus,
    SQLiteStore,
    fingerprint_for,
    ingest_envelope,
    normalize_message,
    normalize_path,
    parse_envelope,
)


def boom(msg="user 42 not found"):
    raise ValueError(msg)


def capture(tracker, msg="user 42 not found"):
    try:
        boom(msg)
    except ValueError as exc:
        return tracker.capture_exception(exc)


def test_capture_exception_frames_and_fields():
    tracker = ErrorTracker(release="1.0", environment="prod")
    event = capture(tracker)
    assert event.exception_type == "builtins.ValueError"
    assert event.message == "user 42 not found"
    assert event.release == "1.0" and event.environment == "prod"
    assert event.frames and event.frames[-1].function == "boom"
    assert event.frames[-1].lineno is not None
    assert event.issue_id is not None


def test_grouping_same_bug_different_ids():
    tracker = ErrorTracker()
    capture(tracker, "user 42 not found")
    capture(tracker, "user 99 not found")
    issues = tracker.list_issues()
    assert len(issues) == 1 and issues[0].count == 2


def test_grouping_different_type_splits():
    tracker = ErrorTracker()
    capture(tracker)
    try:
        raise KeyError("user 42 not found")
    except KeyError as exc:
        tracker.capture_exception(exc)
    assert len(tracker.list_issues()) == 2


def test_normalize_message_masks_volatile_parts():
    a = normalize_message("id 550e8400-e29b-41d4-a716-446655440000 for a@b.co at 10.0.0.1:80")
    b = normalize_message("id 123e4567-e89b-12d3-a456-426614174000 for x@y.io at 192.168.1.2:9")
    assert a == b
    assert normalize_message("open /srv/app/data/file.txt failed") == "open <path>/file.txt failed"
    assert normalize_message("key 'abc' missing 3 times") == "key <str> missing <num> times"


def test_normalize_path_basename():
    assert normalize_path("/srv/app/views.py") == "views.py"
    assert normalize_path("C:\\app\\views.py") == "views.py"
    assert normalize_path("") == "<unknown>"


def test_fingerprint_ignores_line_numbers_and_prefix():
    from spanstack_errors import Frame

    a = fingerprint_for("ValueError", "x 1", [Frame("/srv/app/a.py", "f", 10)])
    b = fingerprint_for("ValueError", "x 2", [Frame("/other/a.py", "f", 999)])
    assert a == b
    c = fingerprint_for("ValueError", "x 1", [Frame("/srv/app/a.py", "g", 10)])
    assert a != c


def test_custom_fingerprint_groups_unrelated():
    tracker = ErrorTracker()
    tracker.capture_message("one", fingerprint="same")
    tracker.capture_message("two", fingerprint="same")
    assert len(tracker.list_issues()) == 1
    assert tracker.list_issues()[0].count == 2


def test_breadcrumb_ring_buffer():
    buf = BreadcrumbBuffer(maxlen=3)
    for i in range(5):
        buf.add(f"crumb {i}")
    assert [b.message for b in buf.snapshot()] == ["crumb 2", "crumb 3", "crumb 4"]
    with pytest.raises(ValueError):
        BreadcrumbBuffer(maxlen=0)


def test_breadcrumbs_attached_to_event():
    tracker = ErrorTracker()
    tracker.add_breadcrumb("clicked pay", category="ui", data={"id": 7})
    event = capture(tracker)
    assert event.breadcrumbs[0].category == "ui"
    assert event.breadcrumbs[0].data == {"id": 7}


def test_scope_user_tags_context_and_overrides():
    tracker = ErrorTracker()
    tracker.set_user({"id": "1"})
    tracker.set_tag("route", "/pay")
    tracker.set_context("request", {"id": "r1"})
    event = capture(tracker)
    assert event.user == {"id": "1"} and event.tags["route"] == "/pay"
    event2 = tracker.capture_message("hi", user={"id": "2"}, tags={"route": "/x"})
    assert event2.user == {"id": "2"} and event2.tags["route"] == "/x"


def test_counts_first_last_seen_and_releases():
    times = iter([100.0, 200.0, 150.0])
    tracker = ErrorTracker(clock=lambda: next(times))
    tracker.capture_message("disk full 1", release="1.0")
    tracker.capture_message("disk full 2", release="1.1")
    tracker.capture_message("disk full 3", release="1.1")
    issue = tracker.list_issues()[0]
    assert issue.count == 3
    assert issue.first_seen == 100.0 and issue.last_seen == 200.0
    assert issue.releases == ["1.0", "1.1"]


def test_resolve_then_regression_reopens():
    alerts = []
    tracker = ErrorTracker(alert_hooks=[alerts.append], release="1.0")
    event = capture(tracker)
    issue = tracker.resolve_issue(event.issue_id)
    assert issue.status == IssueStatus.RESOLVED
    assert issue.resolved_in_release == "1.0" and issue.resolved_at is not None
    event2 = capture(tracker)
    reopened = tracker.get_issue(event.issue_id)
    assert reopened.status == IssueStatus.UNRESOLVED
    assert reopened.regression_count == 1 and event2.is_regression
    assert [a.kind for a in alerts] == ["new_issue", "regression"]


def test_ignore_counts_but_no_spike_and_filter():
    alerts = []
    tracker = ErrorTracker(alert_hooks=[alerts.append], spike_threshold=2)
    event = capture(tracker)
    tracker.ignore_issue(event.issue_id)
    capture(tracker)
    capture(tracker)
    assert tracker.list_issues()[0].count == 3
    assert [a.kind for a in alerts] == ["new_issue"]
    assert tracker.list_issues(IssueStatus.IGNORED)[0].issue_id == event.issue_id
    assert tracker.list_issues(IssueStatus.UNRESOLVED) == []


def test_reopen_and_unknown_issue():
    tracker = ErrorTracker()
    event = capture(tracker)
    tracker.ignore_issue(event.issue_id)
    assert tracker.reopen_issue(event.issue_id).status == IssueStatus.UNRESOLVED
    with pytest.raises(IssueNotFoundError):
        tracker.resolve_issue("nope")


def test_new_issue_and_spike_hooks_object_style():
    kinds = []

    class Hook:
        def on_new_issue(self, alert):
            kinds.append(("new", alert.issue.count))

        def on_spike(self, alert):
            kinds.append(("spike", alert.issue.count))

    tracker = ErrorTracker(alert_hooks=[Hook()], spike_threshold=3, spike_window_seconds=60)
    for _ in range(3):
        capture(tracker)
    assert kinds == [("new", 1), ("spike", 3)]
    for _ in range(3):  # fresh burst needed for the next spike
        capture(tracker)
    assert kinds[-1] == ("spike", 6)


def test_spike_window_expiry():
    now = [0.0]
    alerts = []
    tracker = ErrorTracker(
        alert_hooks=[alerts.append],
        spike_threshold=2,
        spike_window_seconds=10,
        clock=lambda: now[0],
    )
    tracker.capture_message("x")
    now[0] = 100.0
    tracker.capture_message("x")
    assert [a.kind for a in alerts] == ["new_issue"]


def test_hook_exception_swallowed():
    def bad(alert):
        raise RuntimeError("hook broke")

    tracker = ErrorTracker(alert_hooks=[bad])
    event = capture(tracker)  # must not raise
    assert event.issue_id is not None


def test_sqlite_store_roundtrip(tmp_path):
    path = tmp_path / "errors.db"
    tracker = ErrorTracker(SQLiteStore(path), release="2.0")
    event = capture(tracker)
    tracker.resolve_issue(event.issue_id)
    tracker.store.close()
    reopened = ErrorTracker(SQLiteStore(path))
    issue = reopened.list_issues()[0]
    assert issue.count == 1 and issue.status == IssueStatus.RESOLVED
    events = reopened.list_events(issue.issue_id)
    assert events[0].message == "user 42 not found"
    assert events[0].frames[-1].function == "boom"
    reopened.store.close()


def envelope(*items):
    out = [json.dumps({"event_id": "abc", "sent_at": "2026-12-21T00:00:00Z"})]
    for item_type, payload in items:
        body = json.dumps(payload).encode()
        out.append(json.dumps({"type": item_type, "length": len(body)}))
        out.append(body.decode())
    return ("\n".join(out) + "\n").encode()


SENTRY_EVENT = {
    "event_id": "550e8400e29b41d4a716446655440000",
    "timestamp": "2026-12-21T10:00:00Z",
    "level": "error",
    "release": "app@1.2.0",
    "environment": "prod",
    "exception": {
        "values": [
            {
                "type": "ValueError",
                "value": "user 42 not found",
                "stacktrace": {
                    "frames": [
                        {"filename": "app/views.py", "function": "pay", "lineno": 88},
                        {"filename": "app/core.py", "function": "boom", "lineno": 12},
                    ]
                },
            }
        ]
    },
    "tags": [["route", "/pay"]],
    "user": {"id": "42"},
    "contexts": {"runtime": {"name": "python"}},
    "breadcrumbs": {"values": [{"message": "clicked", "category": "ui"}]},
}


def test_envelope_ingest_event_and_skip_others():
    tracker = ErrorTracker()
    data = envelope(
        ("session", {"sid": "1"}),
        ("event", SENTRY_EVENT),
        ("transaction", {"transaction": "/pay"}),
    )
    events = ingest_envelope(tracker, data)
    assert len(events) == 1
    event = events[0]
    assert event.exception_type == "ValueError"
    assert event.release == "app@1.2.0" and event.tags == {"route": "/pay"}
    assert event.user == {"id": "42"} and event.breadcrumbs[0].message == "clicked"
    assert event.frames[-1].function == "boom"
    assert len(tracker.list_issues()) == 1


def test_envelope_message_event_and_grouping_with_local():
    tracker = ErrorTracker()
    capture(tracker)  # local ValueError "user 42 not found" via boom()
    msg_event = {"message": {"formatted": "user 7 not found"}, "level": "warning"}
    events = ingest_envelope(tracker, envelope(("event", msg_event)))
    assert events[0].exception_type == "Message" and events[0].level == "warning"
    assert len(tracker.list_issues()) == 2  # different type/stack: separate issue


def test_envelope_custom_fingerprint():
    tracker = ErrorTracker()
    e1 = dict(SENTRY_EVENT, fingerprint=["checkout", "pay"])
    e2 = dict(SENTRY_EVENT, fingerprint=["checkout", "pay"])
    ingest_envelope(tracker, envelope(("event", e1), ("event", e2)))
    assert tracker.list_issues()[0].count == 2


def test_envelope_malformed():
    with pytest.raises(EnvelopeError):
        parse_envelope(b"")
    with pytest.raises(EnvelopeError):
        parse_envelope(b"not json\n")
    with pytest.raises(EnvelopeError):
        parse_envelope(b'{"event_id":"x"}\n{"type":"event","length":999}\n{}')
    with pytest.raises(EnvelopeError):
        parse_envelope(b'{"event_id":"x"}\n{"nope":1}\n{}')


def test_asgi_middleware_captures_and_reraises():
    tracker = ErrorTracker()

    async def app(scope, receive, send):
        raise RuntimeError("kaboom 5")

    middleware = ErrorCaptureMiddleware(app, tracker)
    scope = {"type": "http", "method": "POST", "path": "/pay", "scheme": "https"}

    async def run():
        await middleware(scope, None, None)

    with pytest.raises(RuntimeError, match="kaboom"):
        asyncio.run(run())
    event = tracker.list_events()[0]
    assert event.context["asgi"]["path"] == "/pay"
    assert event.context["asgi"]["method"] == "POST"


def test_asgi_middleware_passthrough_ok_and_lifespan():
    tracker = ErrorTracker()
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["type"])

    middleware = ErrorCaptureMiddleware(app, tracker)
    asyncio.run(middleware({"type": "http", "path": "/"}, None, None))
    asyncio.run(middleware({"type": "lifespan"}, None, None))
    assert seen == ["http", "lifespan"]
    assert tracker.list_issues() == []


def test_capture_requires_exc():
    with pytest.raises(ValueError):
        ErrorTracker().capture_exception()


def test_event_dict_roundtrip():
    tracker = ErrorTracker(release="1.0")
    event = capture(tracker)
    from spanstack_errors import ErrorEvent

    clone = ErrorEvent.from_dict(event.to_dict())
    assert clone.fingerprint == event.fingerprint
    assert clone.frames[-1].function == "boom"
