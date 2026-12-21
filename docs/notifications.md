# Notifications (`spanstack-notifications`, 0.16.0-alpha)

Multi-channel notifications for Spanstack: database inbox, mail, SMS,
push and realtime broadcast from one `Notification` class. Stdlib-only;
`spanstack-mail`, `spanstack-queues` and `spanstack-realtime` plug in
duck-typed.

```python
from spanstack_notifications import Notification, Notifier, make_realtime_hook
from spanstack_notifications import SQLiteNotificationStore


class OrderShipped(Notification):
    queued = True  # deliver through the enqueue hook (worker below)

    def via(self, user):
        return ["database", "mail", "broadcast"]

    def to_database(self, user):
        return {"order_id": self.data["order_id"], "title": "Order shipped"}

    def to_mail(self, user):
        return {"subject": "Your order shipped", "body": "..."}  # to=user.email


notifier = Notifier(
    database=SQLiteNotificationStore("app.sqlite3"),
    mail=lambda m: mailer.send(Message(subject=m.subject, to=m.to, text=m.body)),
    broadcast=make_realtime_hook(broker),  # -> private-user.{id}
    enqueue=lambda job: queue.dispatch("notification", job),
)
notifier.register(OrderShipped)  # for queued delivery by type
result = notifier.send(user, OrderShipped(order_id=42))
# worker: notifier.process_queued(job, load_user(job["user_id"]))

notifier.unread_count(user)
notifier.list_notifications(user, unread_only=True)
notifier.mark_read(user, notification_id)  # ownership enforced
notifier.mark_all_read(user)
notifier.opt_out(user, "mail")  # per-user channel preference
```

- Hooks: `via(user)`, `to_database/to_mail/to_sms/to_push/to_broadcast`
  (dict, dataclass, string or `None` to skip), `should_send(user,
  channel)` veto. Constructor kwargs are `self.data` and the default
  database payload.
- Channels: `database` (in-memory or SQLite store, always available),
  `mail` (adapter callable or `.send()` object; default recording
  `ArrayMailer`), `sms`/`push` (sender callables; default recording
  mocks — plug in a real provider), `broadcast` (callback
  `(channel, event, data)`; default records, `make_realtime_hook`
  wires a realtime broker). Recipients default from
  `user.email`/`user.phone`/`user.push_token(s)`.
- Preferences: explicit `set_preference/opt_out/opt_in` beats the
  user's `notification_preferences` dict; unset means enabled.
  Checked at delivery time, including for queued jobs.
- `send()` returns a `DeliveryResult` with per-channel
  sent/skipped/failed/queued status; one channel failing never stops
  the others (`raise_on_error=True` to change that). `send_many`
  takes an instance or a per-user factory.
- Queued jobs are JSON-able dicts (`notification_type`, `user_id`,
  `channels`, `data`); the worker resolves the user and calls
  `process_queued`. Keep `data` JSON-serializable when queueing.

Limits: SMS/push are mocks until a provider sender is supplied; no
retry/backoff of its own (the queue's job); preferences and the
in-memory store are process-local (SQLite store persists the inbox);
broadcast callback is synchronous.
