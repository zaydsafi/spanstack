# Error tracking (`spanstack-errors`)

Status: **SUBSET (Sentry ingest)** (0.17.0-alpha). Package README is the source; mirrored here.

Exception capture and issue grouping for Spanstack. Stdlib-only, no network.

```python
from spanstack_errors import ErrorTracker, SQLiteStore, ErrorCaptureMiddleware

tracker = ErrorTracker(
    SQLiteStore("errors.db"),
    release="1.2.0",
    spike_threshold=10,
    spike_window_seconds=300,
    alert_hooks=[lambda alert: print(alert.kind, alert.issue.title)],
)
tracker.set_user({"id": "42"})
tracker.add_breadcrumb("checkout started", category="ui")
try:
    ...
except Exception as exc:
    tracker.capture_exception(exc, tags={"route": "/pay"})
    raise

tracker.list_issues()  # grouped, counts, first/last seen
tracker.resolve_issue(issue_id)  # a later event reopens it (regression)
tracker.ignore_issue(issue_id)  # still counted, no spike alerts
app = ErrorCaptureMiddleware(app, tracker)  # ASGI: capture + re-raise
```

- **Grouping**: fingerprint = hash of exception type + normalized message
  (numbers/UUIDs/hex/emails/IPs/paths/quoted strings masked) + stack frames as
  `basename:function` (line numbers and deploy prefixes dropped), so the same
  bug groups across users, hosts and line shifts. `fingerprint=` overrides.
- **Lifecycle**: unresolved → resolved/ignored; a new event after resolve
  reopens the issue, bumps `regression_count`, flags the event and fires
  `on_regression`. Hooks: `on_new_issue`, `on_spike` (N events in a window),
  `on_regression`; callables receive an `Alert`. Hook errors are swallowed.
- **Stores**: `InMemoryStore`, `SQLiteStore` (durable, thread-safe in-process).
- **Sentry envelope ingest (subset)**: `ingest_envelope(tracker, bytes)` parses
  the envelope header + `event` items (other item types skipped by length) and
  maps exception/frames/message/tags/user/contexts/breadcrumbs/release/
  fingerprint. Not a Sentry server: no attachments, transactions, profiles,
  source maps, or chained exceptions beyond the first value. See
  `spanstack_errors/sentry.py` for the exact subset.
- Breadcrumbs are a bounded ring buffer (default 100) snapshotted per event.
  Release/environment tag every event; issues track all releases seen.
