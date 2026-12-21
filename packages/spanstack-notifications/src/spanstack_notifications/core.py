# Spanstack Notifications: one Notification, many delivery channels.
#
#   class OrderShipped(Notification):
#       def via(self, user):
#           return ["database", "mail", "broadcast"]
#       def to_database(self, user):
#           return {"order_id": self.data["order_id"], "title": "Shipped!"}
#       def to_mail(self, user):
#           return {"subject": "Your order shipped", "body": "..."}
#
#   notifier = Notifier(mail=mailer, broadcast=make_realtime_hook(broker))
#   result = notifier.send(user, OrderShipped(order_id=42))
#   notifier.unread_count(user); notifier.mark_all_read(user)
#
# Stdlib-only. spanstack-mail mailers, spanstack-queues and the
# spanstack-realtime broker plug in duck-typed (see MailChannel /
# Notifier(enqueue=...) / make_realtime_hook). SMS and push ship as
# recording mocks — real providers implement the same sender callable.
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Protocol

__all__ = [
    "ArrayMailer",
    "BroadcastChannel",
    "BroadcastMessage",
    "ChannelResult",
    "DatabaseChannel",
    "DeliveryResult",
    "InMemoryNotificationStore",
    "InMemoryPreferences",
    "MailChannel",
    "MailMessage",
    "MockPushSender",
    "MockSmsSender",
    "Notification",
    "NotificationChannel",
    "NotificationError",
    "NotificationRecord",
    "NotificationStore",
    "Notifier",
    "PushChannel",
    "PushMessage",
    "QueueNotConfiguredError",
    "SQLiteNotificationStore",
    "SmsChannel",
    "SmsMessage",
    "UnknownChannelError",
    "list_notifications",
    "make_realtime_hook",
    "mark_all_read",
    "mark_read",
    "register_notification_type",
    "unread_count",
    "user_id_of",
]

CHANNELS = ("database", "mail", "sms", "push", "broadcast")


class NotificationError(Exception):
    """Base error for notification misuse / undeliverable payloads."""


class UnknownChannelError(NotificationError):
    """via() named a channel the Notifier does not have configured."""


class QueueNotConfiguredError(NotificationError):
    """Queued delivery was requested but no enqueue callable is set."""


def _field(user: Any, name: str) -> Any:
    if isinstance(user, Mapping):
        return user.get(name)
    return getattr(user, name, None)


def user_id_of(user: Any) -> str:
    """Stable string id for a user object/dict/int/str."""
    if isinstance(user, (str, int)):
        return str(user)
    value = _field(user, "id")
    if value is None:
        raise NotificationError(f"user {user!r} has no id")
    return str(value)


# ----------------------------------------------------------------------
# Payloads (what to_mail / to_sms / to_push / to_broadcast may return;
# plain dicts with the same keys are coerced, None means "skip").
# ----------------------------------------------------------------------
@dataclass
class MailMessage:
    to: str | None = None  # defaults to user.email
    subject: str = ""
    body: str = ""
    html: str | None = None
    from_address: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class SmsMessage:
    to: str | None = None  # defaults to user.phone
    text: str = ""


@dataclass
class PushMessage:
    title: str = ""
    body: str = ""
    tokens: list[str] = field(default_factory=list)  # default user.push_token(s)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class BroadcastMessage:
    channel: str = ""  # default f"private-user.{user_id}"
    event: str = "notification.created"
    data: dict[str, Any] = field(default_factory=dict)


class Notification:
    """Base class. Subclasses override via() and the to_* hooks.

    Constructor kwargs land in ``self.data`` and are the default
    database payload, which is also what queued delivery serializes —
    keep them JSON-serializable if you queue.
    """

    notification_type: ClassVar[str | None] = None  # default: class name
    queued: ClassVar[bool] = False  # deliver via the enqueue hook

    def __init__(self, **data: Any) -> None:
        self.data: dict[str, Any] = dict(data)
        self.id: str = uuid.uuid4().hex
        self.created_at: float = time.time()

    @property
    def type(self) -> str:
        return self.notification_type or type(self).__name__

    def via(self, user: Any) -> Iterable[str] | str:
        return ["database"]

    def should_send(self, user: Any, channel: str) -> bool:
        """Per-channel veto hook, checked after user preferences."""
        return True

    def to_database(self, user: Any) -> dict[str, Any]:
        return dict(self.data)

    def to_mail(self, user: Any) -> MailMessage | Mapping[str, Any] | str | None:
        return None

    def to_sms(self, user: Any) -> SmsMessage | Mapping[str, Any] | str | None:
        return None

    def to_push(self, user: Any) -> PushMessage | Mapping[str, Any] | str | None:
        return None

    def to_broadcast(self, user: Any) -> BroadcastMessage | Mapping[str, Any] | None:
        return None

    @classmethod
    def from_payload(cls, data: Mapping[str, Any]) -> Notification:
        return cls(**dict(data))


# ----------------------------------------------------------------------
# Database store + inbox
# ----------------------------------------------------------------------
@dataclass
class NotificationRecord:
    id: str
    user_id: str
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    read_at: float | None = None
    created_at: float = field(default_factory=time.time)

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "type": self.type,
            "data": self.data,
            "read_at": self.read_at,
            "created_at": self.created_at,
            "is_read": self.is_read,
        }


class NotificationStore(Protocol):
    def add(self, record: NotificationRecord) -> NotificationRecord: ...

    def list(
        self, user_id: str, *, unread_only: bool = False, limit: int = 50, offset: int = 0
    ) -> list[NotificationRecord]: ...

    def unread_count(self, user_id: str) -> int: ...

    def mark_read(self, notification_id: str, user_id: str | None = None) -> bool: ...

    def mark_all_read(self, user_id: str) -> int: ...


class InMemoryNotificationStore:
    """Dict-backed store; newest first. Process-local, for tests/dev."""

    def __init__(self) -> None:
        self._records: dict[str, NotificationRecord] = {}
        self._lock = threading.Lock()

    def add(self, record: NotificationRecord) -> NotificationRecord:
        with self._lock:
            self._records[record.id] = record
        return record

    def get(self, notification_id: str) -> NotificationRecord | None:
        return self._records.get(notification_id)

    def list(
        self, user_id: str, *, unread_only: bool = False, limit: int = 50, offset: int = 0
    ) -> list[NotificationRecord]:
        records = [r for r in self._records.values() if r.user_id == user_id]
        if unread_only:
            records = [r for r in records if not r.is_read]
        records.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        return records[offset : offset + limit]

    def unread_count(self, user_id: str) -> int:
        return sum(1 for r in self._records.values() if r.user_id == user_id and not r.is_read)

    def mark_read(self, notification_id: str, user_id: str | None = None) -> bool:
        with self._lock:
            record = self._records.get(notification_id)
            if record is None or (user_id is not None and record.user_id != user_id):
                return False
            if record.read_at is None:
                record.read_at = time.time()
            return True

    def mark_all_read(self, user_id: str) -> int:
        now = time.time()
        changed = 0
        with self._lock:
            for record in self._records.values():
                if record.user_id == user_id and record.read_at is None:
                    record.read_at = now
                    changed += 1
        return changed

    def delete(self, notification_id: str) -> bool:
        with self._lock:
            return self._records.pop(notification_id, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


class SQLiteNotificationStore:
    """SQLite-backed store (stdlib sqlite3). ``path`` may be a file
    path or ``":memory:"``. Safe to share across threads in-process."""

    def __init__(self, path: str = ":memory:") -> None:
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notifications (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    type TEXT NOT NULL,
                    data TEXT NOT NULL,
                    read_at REAL,
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_notifications_user "
                "ON notifications (user_id, created_at DESC)"
            )

    @staticmethod
    def _to_record(row: sqlite3.Row) -> NotificationRecord:
        return NotificationRecord(
            id=row["id"],
            user_id=row["user_id"],
            type=row["type"],
            data=json.loads(row["data"]),
            read_at=row["read_at"],
            created_at=row["created_at"],
        )

    def add(self, record: NotificationRecord) -> NotificationRecord:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO notifications (id, user_id, type, data, read_at, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    record.id,
                    record.user_id,
                    record.type,
                    json.dumps(record.data, default=str),
                    record.read_at,
                    record.created_at,
                ),
            )
        return record

    def get(self, notification_id: str) -> NotificationRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM notifications WHERE id = ?", (notification_id,)
            ).fetchone()
        return self._to_record(row) if row else None

    def list(
        self, user_id: str, *, unread_only: bool = False, limit: int = 50, offset: int = 0
    ) -> list[NotificationRecord]:
        sql = "SELECT * FROM notifications WHERE user_id = ?"
        if unread_only:
            sql += " AND read_at IS NULL"
        sql += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        with self._lock:
            rows = self._conn.execute(sql, (user_id, limit, offset)).fetchall()
        return [self._to_record(row) for row in rows]

    def unread_count(self, user_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM notifications WHERE user_id = ? AND read_at IS NULL",
                (user_id,),
            ).fetchone()
        return int(row["n"])

    def mark_read(self, notification_id: str, user_id: str | None = None) -> bool:
        sql = "UPDATE notifications SET read_at = ? WHERE id = ? AND read_at IS NULL"
        params: list[Any] = [time.time(), notification_id]
        if user_id is not None:
            sql += " AND user_id = ?"
            params.append(user_id)
        with self._lock, self._conn:
            cursor = self._conn.execute(sql, params)
            if cursor.rowcount:
                return True
            # Already read (but exists and belongs to the user) is success.
            row = self._conn.execute(
                "SELECT user_id FROM notifications WHERE id = ?", (notification_id,)
            ).fetchone()
        return bool(row) and (user_id is None or row["user_id"] == user_id)

    def mark_all_read(self, user_id: str) -> int:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL",
                (time.time(), user_id),
            )
        return int(cursor.rowcount)

    def delete(self, notification_id: str) -> bool:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM notifications WHERE id = ?", (notification_id,)
            )
        return bool(cursor.rowcount)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# Per-user inbox API (store-first; Notifier mirrors these user-first).
def list_notifications(
    store: NotificationStore,
    user: Any,
    *,
    unread_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[NotificationRecord]:
    return store.list(user_id_of(user), unread_only=unread_only, limit=limit, offset=offset)


def unread_count(store: NotificationStore, user: Any) -> int:
    return store.unread_count(user_id_of(user))


def mark_read(store: NotificationStore, user: Any, notification_id: str) -> bool:
    """Mark one of ``user``'s notifications read (ownership enforced)."""
    return store.mark_read(notification_id, user_id_of(user))


def mark_all_read(store: NotificationStore, user: Any) -> int:
    return store.mark_all_read(user_id_of(user))


# ----------------------------------------------------------------------
# Preferences / opt-out
# ----------------------------------------------------------------------
class InMemoryPreferences:
    """Per-user, per-channel opt-outs. Unset means "use the default"
    (the user's ``notification_preferences`` dict, else enabled)."""

    def __init__(self) -> None:
        self._prefs: dict[str, dict[str, bool]] = {}

    def set(self, user: Any, channel: str, enabled: bool) -> None:
        self._prefs.setdefault(user_id_of(user), {})[channel] = bool(enabled)

    def get(self, user: Any, channel: str) -> bool | None:
        return self._prefs.get(user_id_of(user), {}).get(channel)

    def all(self, user: Any) -> dict[str, bool]:
        return dict(self._prefs.get(user_id_of(user), {}))


# ----------------------------------------------------------------------
# Channels
# ----------------------------------------------------------------------
class NotificationChannel(Protocol):
    name: str

    def send(self, user: Any, notification: Notification) -> Any:
        """Deliver; return the payload/record, or None to skip."""
        ...


class DatabaseChannel:
    name = "database"

    def __init__(self, store: NotificationStore | None = None) -> None:
        self.store: NotificationStore = store or InMemoryNotificationStore()

    def send(self, user: Any, notification: Notification) -> NotificationRecord:
        data = dict(notification.to_database(user) or {})
        data.setdefault("notification_id", notification.id)
        record = NotificationRecord(
            id=uuid.uuid4().hex,  # per-recipient id; safe for send_many
            user_id=user_id_of(user),
            type=notification.type,
            data=data,
            created_at=notification.created_at,
        )
        return self.store.add(record)


class ArrayMailer:
    """Recording mailer (tests/dev). ``sent`` holds MailMessages."""

    def __init__(self) -> None:
        self.sent: list[MailMessage] = []

    def send(self, message: MailMessage) -> MailMessage:
        self.sent.append(message)
        return message


class MailChannel:
    """Mail via an adapter: a callable ``send(MailMessage)`` or an
    object with ``.send(MailMessage)``. Default: :class:`ArrayMailer`.

    spanstack-mail integration is a one-line adapter, e.g.::

        from spanstack_mail import ArrayMailer as SpanMailer, Message
        mailer = SpanMailer()
        channel = MailChannel(lambda m: mailer.send(
            Message(subject=m.subject, to=m.to, text=m.body, html=m.html)))
    """

    name = "mail"

    def __init__(self, mailer: Any = None) -> None:
        self.mailer: Any = mailer if mailer is not None else ArrayMailer()

    def send(self, user: Any, notification: Notification) -> MailMessage | None:
        payload = notification.to_mail(user)
        if payload is None:
            return None
        if isinstance(payload, str):
            message = MailMessage(subject=notification.type, body=payload)
        elif isinstance(payload, Mapping):
            message = MailMessage(**dict(payload))
        else:
            message = payload
        if not message.to:
            message.to = _field(user, "email")
        if not message.to:
            raise NotificationError(f"mail for user {user_id_of(user)} has no recipient")
        if not message.subject:
            message.subject = notification.type
        if callable(self.mailer):
            self.mailer(message)
        else:
            self.mailer.send(message)
        return message


class MockSmsSender:
    """Recording SMS sender; swap in a provider callable in production."""

    def __init__(self) -> None:
        self.sent: list[SmsMessage] = []

    def __call__(self, message: SmsMessage) -> SmsMessage:
        self.sent.append(message)
        return message


class SmsChannel:
    name = "sms"

    def __init__(self, sender: Callable[[SmsMessage], Any] | None = None) -> None:
        self.sender: Callable[[SmsMessage], Any] = sender or MockSmsSender()

    def send(self, user: Any, notification: Notification) -> SmsMessage | None:
        payload = notification.to_sms(user)
        if payload is None:
            return None
        if isinstance(payload, str):
            message = SmsMessage(text=payload)
        elif isinstance(payload, Mapping):
            message = SmsMessage(**dict(payload))
        else:
            message = payload
        if not message.to:
            message.to = _field(user, "phone")
        if not message.to:
            raise NotificationError(f"sms for user {user_id_of(user)} has no phone number")
        if not message.text:
            raise NotificationError("sms payload has empty text")
        self.sender(message)
        return message


class MockPushSender:
    """Recording push sender; swap in FCM/APNs callable in production."""

    def __init__(self) -> None:
        self.sent: list[PushMessage] = []

    def __call__(self, message: PushMessage) -> PushMessage:
        self.sent.append(message)
        return message


class PushChannel:
    name = "push"

    def __init__(self, sender: Callable[[PushMessage], Any] | None = None) -> None:
        self.sender: Callable[[PushMessage], Any] = sender or MockPushSender()

    def send(self, user: Any, notification: Notification) -> PushMessage | None:
        payload = notification.to_push(user)
        if payload is None:
            return None
        if isinstance(payload, str):
            message = PushMessage(title=notification.type, body=payload)
        elif isinstance(payload, Mapping):
            message = PushMessage(**dict(payload))
        else:
            message = payload
        if not message.tokens:
            tokens = _field(user, "push_tokens") or _field(user, "push_token")
            if isinstance(tokens, str):
                tokens = [tokens]
            message.tokens = list(tokens or [])
        if not message.tokens:
            raise NotificationError(f"push for user {user_id_of(user)} has no device tokens")
        self.sender(message)
        return message


class BroadcastChannel:
    """Realtime broadcast via ``callback(channel, event, data)``.

    With no callback it records into ``self.sent`` (tests/dev). For
    spanstack-realtime use :func:`make_realtime_hook`. The callback is
    synchronous; schedule async work inside it if you must.
    """

    name = "broadcast"

    def __init__(self, callback: Callable[[str, str, Any], Any] | None = None) -> None:
        self.callback = callback
        self.sent: list[BroadcastMessage] = []

    def send(self, user: Any, notification: Notification) -> BroadcastMessage:
        payload = notification.to_broadcast(user)
        if payload is None:
            message = BroadcastMessage(data=dict(notification.to_database(user) or {}))
        elif isinstance(payload, Mapping):
            message = BroadcastMessage(**dict(payload))
        else:
            message = payload
        if not message.channel:
            message.channel = f"private-user.{user_id_of(user)}"
        message.data = {
            **message.data,
            "id": notification.id,
            "type": notification.type,
        }
        if self.callback is not None:
            self.callback(message.channel, message.event, message.data)
        else:
            self.sent.append(message)
        return message


def make_realtime_hook(broker: Any) -> Callable[[str, str, Any], Any]:
    """Broadcast callback wired to a spanstack-realtime broker.

    Duck-typed: anything with ``broadcast(event, data, channel=...)``
    works. Channel naming lives in BroadcastChannel (default
    ``private-user.{user_id}``, matching realtime private channels).
    """

    def hook(channel: str, event: str, data: Any) -> Any:
        return broker.broadcast(event, data, channel=channel)

    return hook


# ----------------------------------------------------------------------
# Notifier
# ----------------------------------------------------------------------
@dataclass
class ChannelResult:
    channel: str
    status: str  # "sent" | "skipped" | "failed" | "queued"
    detail: Any = None
    error: str | None = None


@dataclass
class DeliveryResult:
    notification_id: str
    type: str
    user_id: str
    channels: dict[str, ChannelResult] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not any(result.status == "failed" for result in self.channels.values())

    def _by_status(self, status: str) -> list[str]:
        return [name for name, r in self.channels.items() if r.status == status]

    @property
    def sent_channels(self) -> list[str]:
        return self._by_status("sent")

    @property
    def skipped_channels(self) -> list[str]:
        return self._by_status("skipped")

    @property
    def failed_channels(self) -> list[str]:
        return self._by_status("failed")

    @property
    def queued_channels(self) -> list[str]:
        return self._by_status("queued")


_REGISTRY: dict[str, type[Notification]] = {}


def register_notification_type(cls: type[Notification]) -> type[Notification]:
    """Register a Notification subclass for queued delivery by type name.

    Usable as a decorator. Queued jobs carry only the type name + data,
    so the worker process must have the class registered (importing the
    module that defines it is enough if registration happens at import).
    """
    _REGISTRY[cls.notification_type or cls.__name__] = cls
    return cls


def _as_channel(name: str, value: Any) -> NotificationChannel:
    """Accept a ready channel or the raw dependency for that channel."""
    if value is None:
        factories: dict[str, Callable[[], NotificationChannel]] = {
            "database": DatabaseChannel,
            "mail": MailChannel,
            "sms": SmsChannel,
            "push": PushChannel,
            "broadcast": BroadcastChannel,
        }
        return factories[name]()
    if hasattr(value, "send") and getattr(value, "name", None) == name:
        return value  # type: ignore[no-any-return]
    if name == "database":
        return DatabaseChannel(value)
    if name == "mail":
        return MailChannel(value)
    if name == "sms":
        return SmsChannel(value)
    if name == "push":
        return PushChannel(value)
    return BroadcastChannel(value)


class Notifier:
    """Sends notifications through configured channels.

        notifier = Notifier(
            database=SQLiteNotificationStore("app.sqlite3"),
            mail=mailer,                       # adapter, see MailChannel
            broadcast=make_realtime_hook(broker),
            enqueue=lambda job: queue.dispatch("notification", job),
        )

    Only channels named here (plus ``database``, always present with an
    in-memory store by default) are available to ``via()``. One
    channel failing does not stop the others; inspect the returned
    :class:`DeliveryResult` (or pass ``raise_on_error=True``).
    """

    def __init__(
        self,
        channels: Mapping[str, NotificationChannel] | None = None,
        *,
        database: Any = None,
        mail: Any = None,
        sms: Any = None,
        push: Any = None,
        broadcast: Any = None,
        preferences: InMemoryPreferences | None = None,
        enqueue: Callable[[dict[str, Any]], Any] | None = None,
        raise_on_error: bool = False,
    ) -> None:
        self.channels: dict[str, NotificationChannel] = {}
        raw = {"database": database, "mail": mail, "sms": sms, "push": push, "broadcast": broadcast}
        for name, value in raw.items():
            if value is not None or name == "database":
                self.channels[name] = _as_channel(name, value)
        for name, channel in (channels or {}).items():
            self.channels[name] = channel
        self.preferences = preferences or InMemoryPreferences()
        self.enqueue = enqueue
        self.raise_on_error = raise_on_error
        self._registry: dict[str, type[Notification]] = {}

    # -- configuration --------------------------------------------------
    def register(self, cls: type[Notification]) -> type[Notification]:
        """Register a type for queued delivery on this Notifier."""
        self._registry[cls.notification_type or cls.__name__] = cls
        return cls

    @property
    def store(self) -> NotificationStore:
        channel = self.channels.get("database")
        if not isinstance(channel, DatabaseChannel):
            raise NotificationError("no database channel configured")
        return channel.store

    # -- preferences ------------------------------------------------------
    def set_preference(self, user: Any, channel: str, enabled: bool) -> None:
        self.preferences.set(user, channel, enabled)

    def opt_out(self, user: Any, channel: str) -> None:
        self.set_preference(user, channel, False)

    def opt_in(self, user: Any, channel: str) -> None:
        self.set_preference(user, channel, True)

    def is_enabled(self, user: Any, channel: str) -> bool:
        explicit = self.preferences.get(user, channel)
        if explicit is not None:
            return explicit
        user_prefs = _field(user, "notification_preferences")
        if isinstance(user_prefs, Mapping) and channel in user_prefs:
            return bool(user_prefs[channel])
        return True

    # -- inbox --------------------------------------------------------------
    def list_notifications(
        self, user: Any, *, unread_only: bool = False, limit: int = 50, offset: int = 0
    ) -> list[NotificationRecord]:
        return list_notifications(
            self.store, user, unread_only=unread_only, limit=limit, offset=offset
        )

    def unread_count(self, user: Any) -> int:
        return unread_count(self.store, user)

    def mark_read(self, user: Any, notification_id: str) -> bool:
        return mark_read(self.store, user, notification_id)

    def mark_all_read(self, user: Any) -> int:
        return mark_all_read(self.store, user)

    # -- sending --------------------------------------------------------------
    def _resolve_channels(
        self, user: Any, notification: Notification, channels: Iterable[str] | None
    ) -> list[str]:
        names = channels if channels is not None else notification.via(user)
        if isinstance(names, str):
            names = [names]
        return list(dict.fromkeys(names))  # de-dupe, keep order

    def send(
        self,
        user: Any,
        notification: Notification,
        *,
        channels: Iterable[str] | None = None,
        queued: bool | None = None,
    ) -> DeliveryResult:
        """Deliver now, or hand a JSON-able job to the enqueue hook.

        Queued when ``queued=True`` or the notification class sets
        ``queued = True``. Preferences/should_send are evaluated at
        delivery time (in :meth:`process_queued`), not enqueue time.
        """
        names = self._resolve_channels(user, notification, channels)
        result = DeliveryResult(
            notification_id=notification.id, type=notification.type, user_id=user_id_of(user)
        )
        if notification.queued if queued is None else queued:
            if self.enqueue is None:
                raise QueueNotConfiguredError(
                    f"{notification.type} is queued but Notifier has no enqueue callable"
                )
            job = {
                "job": "notification",
                "notification_id": notification.id,
                "notification_type": notification.type,
                "user_id": result.user_id,
                "channels": names,
                "data": dict(notification.data),
            }
            self.enqueue(job)
            for name in names:
                result.channels[name] = ChannelResult(name, "queued", detail=job)
            return result
        for name in names:
            result.channels[name] = self._deliver(user, notification, name)
        return result

    def _deliver(self, user: Any, notification: Notification, name: str) -> ChannelResult:
        channel = self.channels.get(name)
        if channel is None:
            error = UnknownChannelError(f"channel {name!r} is not configured on this Notifier")
            if self.raise_on_error:
                raise error
            return ChannelResult(name, "failed", error=str(error))
        if not self.is_enabled(user, name):
            return ChannelResult(name, "skipped", detail="opted out")
        if not notification.should_send(user, name):
            return ChannelResult(name, "skipped", detail="should_send returned False")
        try:
            detail = channel.send(user, notification)
        except Exception as exc:  # noqa: BLE001 - isolate channel failures
            if self.raise_on_error:
                raise
            return ChannelResult(name, "failed", error=f"{type(exc).__name__}: {exc}")
        if detail is None:
            return ChannelResult(name, "skipped", detail="no payload for channel")
        return ChannelResult(name, "sent", detail=detail)

    def send_many(
        self,
        users: Iterable[Any],
        notification: Notification | Callable[[Any], Notification],
        *,
        channels: Iterable[str] | None = None,
        queued: bool | None = None,
    ) -> list[DeliveryResult]:
        """Send to many users; pass a factory for per-user payloads."""
        results = []
        for user in users:
            instance = notification(user) if callable(notification) else notification
            results.append(self.send(user, instance, channels=channels, queued=queued))
        return results

    def process_queued(self, job: Mapping[str, Any], user: Any) -> DeliveryResult:
        """Worker side: rebuild the notification from a queued job.

        ``user`` is resolved by the caller from ``job["user_id"]`` —
        this package does not own user storage. The type must be
        registered (``notifier.register`` / ``@register_notification_type``).
        """
        type_name = str(job.get("notification_type") or "")
        cls = self._registry.get(type_name) or _REGISTRY.get(type_name)
        if cls is None:
            raise NotificationError(f"unregistered notification type: {type_name!r}")
        notification = cls.from_payload(job.get("data") or {})
        if job.get("notification_id"):
            notification.id = str(job["notification_id"])
        return self.send(user, notification, channels=job.get("channels"), queued=False)
