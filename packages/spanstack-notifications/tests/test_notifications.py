# spanstack-notifications: channels, inbox, preferences, queued delivery.
import pytest
from spanstack_notifications import (
    ArrayMailer,
    BroadcastChannel,
    InMemoryNotificationStore,
    MailChannel,
    MailMessage,
    MockPushSender,
    MockSmsSender,
    Notification,
    NotificationError,
    Notifier,
    QueueNotConfiguredError,
    SQLiteNotificationStore,
    list_notifications,
    make_realtime_hook,
    mark_all_read,
    mark_read,
    register_notification_type,
    unread_count,
)


class User:
    def __init__(
        self,
        id=1,
        email="ada@example.com",
        phone="+15551234567",
        push_token="device-token",
        prefs=None,
    ):
        self.id = id
        self.email = email
        self.phone = phone
        self.push_token = push_token
        self.notification_preferences = prefs or {}


class OrderShipped(Notification):
    def via(self, user):
        return ["database", "mail", "sms", "push", "broadcast"]

    def to_database(self, user):
        return {"order_id": self.data["order_id"], "title": "Order shipped"}

    def to_mail(self, user):
        return {"subject": "Your order shipped", "body": f"Order {self.data['order_id']}"}

    def to_sms(self, user):
        return f"Order {self.data['order_id']} shipped"

    def to_push(self, user):
        return {"title": "Shipped", "body": f"Order {self.data['order_id']}"}

    def to_broadcast(self, user):
        return {"data": {"order_id": self.data["order_id"]}}


def full_notifier(**kwargs):
    mailer, sms, push, broadcast = ArrayMailer(), MockSmsSender(), MockPushSender(), []
    notifier = Notifier(
        mail=mailer,
        sms=sms,
        push=push,
        broadcast=lambda channel, event, data: broadcast.append((channel, event, data)),
        **kwargs,
    )
    return notifier, mailer, sms, push, broadcast


def test_send_all_channels():
    notifier, mailer, sms, push, broadcast = full_notifier()
    user = User()
    result = notifier.send(user, OrderShipped(order_id=42))
    assert result.ok
    assert result.sent_channels == ["database", "mail", "sms", "push", "broadcast"]
    assert mailer.sent[0].to == "ada@example.com"
    assert mailer.sent[0].subject == "Your order shipped"
    assert sms.sent[0].to == "+15551234567"
    assert push.sent[0].tokens == ["device-token"]
    channel, event, data = broadcast[0]
    assert channel == "private-user.1"
    assert event == "notification.created"
    assert data["order_id"] == 42 and data["type"] == "OrderShipped"
    inbox = notifier.list_notifications(user)
    assert len(inbox) == 1
    assert inbox[0].type == "OrderShipped"
    assert inbox[0].data["title"] == "Order shipped"
    assert not inbox[0].is_read


def test_default_via_is_database_only():
    notifier = Notifier()
    result = notifier.send(User(), Notification(message="hi"))
    assert result.sent_channels == ["database"]
    assert notifier.unread_count(User()) == 1
    assert notifier.list_notifications(User())[0].data["message"] == "hi"


def test_via_string_and_channels_override():
    class OnlyMail(Notification):
        def via(self, user):
            return "mail"

        def to_mail(self, user):
            return "body text"

    mailer = ArrayMailer()
    notifier = Notifier(mail=mailer)
    result = notifier.send(User(), OnlyMail())
    assert result.sent_channels == ["mail"]
    assert mailer.sent[0].body == "body text"
    assert mailer.sent[0].subject == "OnlyMail"
    # Explicit channels= overrides via().
    result = notifier.send(User(), OnlyMail(), channels=["database"])
    assert result.sent_channels == ["database"]


def test_missing_payload_skips_channel():
    class Bare(Notification):
        def via(self, user):
            return ["database", "mail"]

    notifier = Notifier(mail=ArrayMailer())
    result = notifier.send(User(), Bare())
    assert result.channels["mail"].status == "skipped"
    assert result.ok


def test_unknown_channel_fails_without_stopping_others():
    class Weird(Notification):
        def via(self, user):
            return ["database", "carrier-pigeon"]

    notifier = Notifier()
    result = notifier.send(User(), Weird())
    assert not result.ok
    assert result.failed_channels == ["carrier-pigeon"]
    assert result.sent_channels == ["database"]
    with pytest.raises(NotificationError):
        Notifier(raise_on_error=True).send(User(), Weird())


def test_channel_failure_isolated_and_reported():
    def broken_mailer(message):
        raise RuntimeError("smtp down")

    notifier = Notifier(mail=broken_mailer)
    result = notifier.send(
        User(), OrderShipped(order_id=1), channels=["database", "mail", "broadcast"]
    )
    # broadcast not configured on this Notifier -> also failed, database fine.
    assert result.channels["database"].status == "sent"
    assert "smtp down" in result.channels["mail"].error
    assert result.channels["broadcast"].status == "failed"


def test_mail_requires_recipient():
    notifier = Notifier(mail=ArrayMailer())
    user = User(email=None)
    result = notifier.send(user, OrderShipped(order_id=1), channels=["mail"])
    assert result.channels["mail"].status == "failed"
    assert "no recipient" in result.channels["mail"].error


def test_sms_and_push_require_contact_info():
    notifier, _m, _s, _p, _b = full_notifier()
    user = User(phone=None, push_token=None)
    result = notifier.send(user, OrderShipped(order_id=1), channels=["sms", "push"])
    assert result.failed_channels == ["sms", "push"]


def test_mail_channel_adapter_forms():
    # Callable adapter and .send() object both work; dataclass payloads too.
    seen = []
    channel = MailChannel(lambda message: seen.append(message))
    user = User()

    class WithDataclass(Notification):
        def to_mail(self, user):
            return MailMessage(subject="S", body="B", html="<p>B</p>")

    message = channel.send(user, WithDataclass())
    assert seen == [message]
    assert message.to == "ada@example.com"


def test_broadcast_channel_records_without_callback():
    channel = BroadcastChannel()
    notifier = Notifier(broadcast=channel)
    notifier.send(User(9), OrderShipped(order_id=5), channels=["broadcast"])
    assert channel.sent[0].channel == "private-user.9"
    assert channel.sent[0].data["id"]


def test_make_realtime_hook_calls_broker_broadcast():
    calls = []

    class FakeBroker:
        def broadcast(self, event, data, channel=""):
            calls.append((event, data, channel))
            return 1

    notifier = Notifier(broadcast=make_realtime_hook(FakeBroker()))
    notifier.send(User(2), OrderShipped(order_id=3), channels=["broadcast"])
    assert calls[0][0] == "notification.created"
    assert calls[0][2] == "private-user.2"


# -- inbox ------------------------------------------------------------------
@pytest.mark.parametrize("store_factory", [InMemoryNotificationStore, SQLiteNotificationStore])
def test_inbox_lifecycle_both_stores(store_factory):
    store = store_factory()
    notifier = Notifier(database=store)
    ada, grace = User(1), User(2)
    for i in range(3):
        notifier.send(ada, Notification(n=i))
    notifier.send(grace, Notification(n=99))

    assert notifier.unread_count(ada) == 3
    assert unread_count(store, ada) == 3
    inbox = notifier.list_notifications(ada)
    assert [record.data["n"] for record in inbox] == [2, 1, 0]  # newest first
    assert len(notifier.list_notifications(ada, limit=2)) == 2
    assert len(list_notifications(store, ada, unread_only=True)) == 3

    # Ownership: Grace cannot mark Ada's notification read.
    assert notifier.mark_read(grace, inbox[0].id) is False
    assert notifier.mark_read(ada, inbox[0].id) is True
    assert notifier.mark_read(ada, inbox[0].id) is True  # idempotent
    assert notifier.unread_count(ada) == 2
    assert mark_read(store, ada, inbox[1].id) is True

    assert notifier.mark_all_read(ada) == 1
    assert notifier.unread_count(ada) == 0
    assert mark_all_read(store, ada) == 0
    assert notifier.unread_count(grace) == 1  # untouched
    assert notifier.mark_read(ada, "missing-id") is False


def test_sqlite_store_persists_to_file(tmp_path):
    path = str(tmp_path / "notifications.sqlite3")
    store = SQLiteNotificationStore(path)
    notifier = Notifier(database=store)
    notifier.send(User(1), Notification(message="durable"))
    store.close()
    reopened = SQLiteNotificationStore(path)
    assert unread_count(reopened, User(1)) == 1
    assert list_notifications(reopened, User(1))[0].data["message"] == "durable"
    reopened.close()


def test_send_many_factory_and_shared_instance():
    notifier = Notifier()
    users = [User(1), User(2)]
    results = notifier.send_many(users, lambda user: Notification(hello=user.id))
    assert all(result.ok for result in results)
    assert notifier.list_notifications(users[0])[0].data["hello"] == 1
    # Same instance to both users: per-recipient record ids, no clash.
    shared = Notification(message="all")
    notifier.send_many(users, shared)
    assert notifier.unread_count(users[0]) == 2
    ids = {r.id for r in notifier.list_notifications(users[0])}
    ids |= {r.id for r in notifier.list_notifications(users[1])}
    assert len(ids) == 4


# -- preferences --------------------------------------------------------------
def test_opt_out_per_channel():
    notifier, mailer, sms, _push, _b = full_notifier()
    user = User()
    notifier.opt_out(user, "sms")
    result = notifier.send(user, OrderShipped(order_id=1))
    assert result.channels["sms"].status == "skipped"
    assert result.channels["sms"].detail == "opted out"
    assert sms.sent == [] and len(mailer.sent) == 1
    notifier.opt_in(user, "sms")
    notifier.send(user, OrderShipped(order_id=2), channels=["sms"])
    assert len(sms.sent) == 1


def test_user_preference_dict_and_explicit_override():
    notifier, mailer, _s, _p, _b = full_notifier()
    user = User(prefs={"mail": False})
    result = notifier.send(user, OrderShipped(order_id=1), channels=["mail"])
    assert result.channels["mail"].status == "skipped"
    notifier.set_preference(user, "mail", True)  # explicit beats user dict
    result = notifier.send(user, OrderShipped(order_id=1), channels=["mail"])
    assert result.channels["mail"].status == "sent"


def test_should_send_veto():
    class Quiet(Notification):
        def via(self, user):
            return ["database", "mail"]

        def should_send(self, user, channel):
            return channel != "mail"

        def to_mail(self, user):  # pragma: no cover - vetoed
            return "never"

    notifier = Notifier(mail=ArrayMailer())
    result = notifier.send(User(), Quiet())
    assert result.channels["mail"].status == "skipped"
    assert result.channels["database"].status == "sent"


# -- queued delivery ------------------------------------------------------------
@register_notification_type
class InvoiceReady(Notification):
    queued = True

    def via(self, user):
        return ["database", "mail"]

    def to_mail(self, user):
        return {"subject": f"Invoice {self.data['invoice_id']}", "body": "ready"}


def test_queued_delivery_roundtrip():
    jobs = []
    mailer = ArrayMailer()
    notifier = Notifier(mail=mailer, enqueue=jobs.append)
    user = User()
    result = notifier.send(user, InvoiceReady(invoice_id=7))
    assert result.queued_channels == ["database", "mail"]
    assert mailer.sent == [] and notifier.unread_count(user) == 0
    job = jobs[0]
    assert job["notification_type"] == "InvoiceReady"
    assert job["data"] == {"invoice_id": 7}
    assert job["user_id"] == "1"

    delivered = notifier.process_queued(job, user)
    assert delivered.sent_channels == ["database", "mail"]
    assert mailer.sent[0].subject == "Invoice 7"
    assert delivered.notification_id == result.notification_id


def test_queued_without_enqueue_raises():
    notifier = Notifier(mail=ArrayMailer())
    with pytest.raises(QueueNotConfiguredError):
        notifier.send(User(), InvoiceReady(invoice_id=1))
    # queued=False forces inline delivery.
    result = notifier.send(User(), InvoiceReady(invoice_id=1), queued=False)
    assert result.sent_channels == ["database", "mail"]


def test_process_queued_unknown_type_and_instance_registry():
    notifier = Notifier(enqueue=lambda job: None)
    with pytest.raises(NotificationError):
        notifier.process_queued({"notification_type": "Nope", "data": {}}, User())

    class Local(Notification):
        pass

    notifier.register(Local)
    job = {"notification_type": "Local", "data": {"x": 1}, "channels": ["database"]}
    assert notifier.process_queued(job, User()).sent_channels == ["database"]


def test_queued_respects_preferences_at_delivery_time():
    jobs = []
    mailer = ArrayMailer()
    notifier = Notifier(mail=mailer, enqueue=jobs.append)
    user = User()
    notifier.send(user, InvoiceReady(invoice_id=1))
    notifier.opt_out(user, "mail")  # opted out after enqueue
    delivered = notifier.process_queued(jobs[0], user)
    assert delivered.channels["mail"].status == "skipped"
    assert mailer.sent == []


def test_dict_and_scalar_users():
    notifier = Notifier()
    result = notifier.send({"id": "u-1", "email": "x@y.z"}, Notification(message="hi"))
    assert result.user_id == "u-1"
    assert notifier.unread_count("u-1") == 1
    with pytest.raises(NotificationError):
        notifier.send(object(), Notification())
