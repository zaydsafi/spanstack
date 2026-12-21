# Integration with spanstack-mail + spanstack-realtime (duck-typed).
import asyncio

import pytest

pytest.importorskip("spanstack_mail")
pytest.importorskip("spanstack_realtime")

from spanstack_mail import ArrayMailer as SpanMailer  # noqa: E402
from spanstack_mail import Message  # noqa: E402
from spanstack_notifications import Notification, Notifier, make_realtime_hook  # noqa: E402
from spanstack_realtime import InMemoryBroker  # noqa: E402


class Welcome(Notification):
    def via(self, user):
        return ["database", "mail", "broadcast"]

    def to_mail(self, user):
        return {"subject": "Welcome", "body": "Hello!"}


def test_spanstack_mail_adapter_and_realtime_broadcast():
    async def scenario():
        mailer = SpanMailer()
        broker = InMemoryBroker(authorize=lambda channel, user: True)
        subscription = await broker.subscribe(
            "private-user.1", user={"id": 1, "email": "ada@example.com"}
        )
        notifier = Notifier(
            mail=lambda m: mailer.send(
                Message(subject=m.subject, to=m.to, text=m.body, html=m.html)
            ),
            broadcast=make_realtime_hook(broker),
        )
        user = {"id": 1, "email": "ada@example.com"}
        result = notifier.send(user, Welcome())
        assert result.ok
        assert len(mailer.messages) == 1
        assert mailer.messages[0].subject == "Welcome"
        assert mailer.messages[0].recipients == ["ada@example.com"]
        message = await subscription.get(timeout=1)
        assert message.event == "notification.created"
        assert message.data["type"] == "Welcome"
        subscription.unsubscribe()

    asyncio.run(scenario())
