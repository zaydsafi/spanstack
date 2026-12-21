# Mail tests: fake SMTP factory, no network, fake credentials only.
import logging
import smtplib
from types import SimpleNamespace

import pytest
from spanstack_mail import (
    ArrayMailer,
    Attachment,
    LogMailer,
    Mailable,
    MailDeliveryError,
    MailError,
    MailTemplateError,
    MailValidationError,
    Message,
    SMTPConfig,
    SMTPMailer,
    TemplateMailable,
    make_mail_handler,
    password_reset_email,
    register_mail_handler,
    render_template,
    send_later,
    verify_email,
)


def basic_message(**kwargs):
    defaults = dict(
        subject="Hello",
        to="user@example.com",
        text="Plain hello",
        from_address=("My App", "no-reply@example.com"),
    )
    defaults.update(kwargs)
    return Message(**defaults)


def test_message_recipients_and_bcc_not_in_headers():
    message = basic_message(
        to=[("User One", "one@example.com"), "two@example.com"],
        cc="cc@example.com",
        bcc="hidden@example.com",
        html="<p>Plain hello</p>",
        reply_to="support@example.com",
        headers={"X-Campaign": "welcome"},
    )
    assert message.recipients == [
        "one@example.com",
        "two@example.com",
        "cc@example.com",
        "hidden@example.com",
    ]
    email = message.to_email_message()
    assert email["To"] == "User One <one@example.com>, two@example.com"
    assert email["Cc"] == "cc@example.com"
    assert email["Bcc"] is None
    assert email["Reply-To"] == "support@example.com"
    assert email["X-Campaign"] == "welcome"
    assert email.is_multipart()
    types = [part.get_content_type() for part in email.walk()]
    assert "text/plain" in types and "text/html" in types


def test_message_validation_and_header_injection():
    with pytest.raises(MailValidationError):
        Message(subject="", to="a@example.com", text="x").validate()
    with pytest.raises(MailValidationError):
        Message(subject="Hi", to=[], text="x").validate()
    with pytest.raises(MailValidationError):
        Message(subject="Hi", to="a@example.com").validate()  # no body
    with pytest.raises(MailValidationError):
        Message(subject="Hi\r\nBcc: evil@example.com", to="a@example.com", text="x").validate()
    with pytest.raises(MailValidationError):
        Message(subject="Hi", to="not-an-email", text="x").validate()
    with pytest.raises(MailValidationError):
        basic_message(headers={"X-Test": "ok\nInjected: 1"}).validate()


def test_attachment_round_trip_through_email_and_dict():
    attachment = Attachment("report.pdf", b"%PDF-fake", content_type="application/pdf")
    message = basic_message(attachments=[attachment])
    email = message.to_email_message()
    parts = [p for p in email.walk() if p.get_content_disposition() == "attachment"]
    assert len(parts) == 1
    assert parts[0].get_filename() == "report.pdf"
    assert parts[0].get_payload(decode=True) == b"%PDF-fake"

    restored = Message.from_dict(message.to_dict())
    assert restored.attachments[0].content == b"%PDF-fake"
    assert restored.to == ["user@example.com"]
    assert restored.from_address == ("My App", "no-reply@example.com")


def test_simple_template_rendering_and_escaping():
    assert (
        render_template("Hi {user.name}, code {code}", {"user": {"name": "Sara"}, "code": 42})
        == "Hi Sara, code 42"
    )
    assert (
        render_template("<p>{name}</p>", {"name": "<b>x</b>"}, escape_html=True)
        == "<p>&lt;b&gt;x&lt;/b&gt;</p>"
    )
    with pytest.raises(MailTemplateError):
        render_template("Hi {missing}", {})


def test_spanstack_templates_syntax_when_available():
    pytest.importorskip("spanstack_templates")
    rendered = render_template("Hi {{ name }}", {"name": "<Sara>"}, escape_html=True)
    assert rendered == "Hi &lt;Sara&gt;"
    rendered_text = render_template("Hi {{ name }}", {"name": "<Sara>"})
    assert rendered_text == "Hi <Sara>"


def test_template_mailable_builds_message():
    mailable = TemplateMailable(
        subject="Welcome {name}",
        to="user@example.com",
        text_template="Hi {name}, welcome to {app}.",
        html_template="<p>Hi {name}</p>",
        context={"name": "Sara <script>", "app": "My App"},
    )
    message = mailable.build()
    assert message.subject == "Welcome Sara <script>"
    assert message.text == "Hi Sara <script>, welcome to My App."
    assert "Sara &lt;script&gt;" in message.html


class WelcomeMail(Mailable):
    def __init__(self, user):
        self.user = user

    def build(self):
        return Message(subject="Welcome", to=self.user, text="Welcome aboard")


def test_mailable_send_and_array_mailer():
    mailer = ArrayMailer(default_from="no-reply@example.com")
    result = WelcomeMail("user@example.com").send(mailer)
    assert result.backend == "array"
    assert result.recipients == ("user@example.com",)
    assert mailer.last().subject == "Welcome"
    assert mailer.last().from_address == "no-reply@example.com"
    assert mailer.find(subject_contains="Wel", to="user@example.com")
    mailer.clear()
    assert mailer.messages == []


def test_auth_email_message_shape_accepted():
    # spanstack-auth EmailMessage shape: to/subject/body/kind.
    auth_message = SimpleNamespace(
        to="user@example.com",
        subject="Reset your password",
        body="Reset token: fake",
        kind="password_reset",
    )
    mailer = ArrayMailer()
    mailer.send(auth_message)
    stored = mailer.last(kind="password_reset")
    assert stored is not None
    assert stored.text == "Reset token: fake"


def test_log_mailer(caplog):
    mailer = LogMailer()
    with caplog.at_level(logging.INFO, logger="spanstack_mail"):
        mailer.send(basic_message())
    assert "user@example.com" in caplog.text
    assert "Plain hello" not in caplog.text  # body excluded by default


class FakeSMTP:
    def __init__(self, host, port, timeout=None, local_hostname=None, fail=None):
        self.host, self.port = host, port
        self.calls = []
        self.fail = fail

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append("quit")
        return False

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        self.calls.append(("starttls", context is not None))

    def login(self, username, password):
        self.calls.append(("login", username))

    def send_message(self, email, from_addr=None, to_addrs=None):
        self.calls.append(("send_message", from_addr, list(to_addrs or [])))
        self.email = email
        if self.fail == "refused":
            return {"user@example.com": (550, b"mailbox unavailable")}
        if self.fail == "smtp":
            raise smtplib.SMTPException("fake failure")
        return {}


def smtp_mailer(fake_holder, **config):
    fail = config.pop("fail", None)

    def factory(host, port, timeout=None, local_hostname=None):
        fake = FakeSMTP(host, port, timeout=timeout, local_hostname=local_hostname, fail=fail)
        fake_holder.append(fake)
        return fake

    config.setdefault("host", "smtp.example.com")
    return SMTPMailer(smtp_factory=factory, **config)


def test_smtp_starttls_auth_and_envelope():
    holder = []
    mailer = smtp_mailer(
        holder,
        port=587,
        username="fake-user",
        password="fake-password",
        default_from=("My App", "no-reply@example.com"),
    )
    message = basic_message(from_address=None, bcc="hidden@example.com")
    result = mailer.send(message)
    fake = holder[0]
    assert (fake.host, fake.port) == ("smtp.example.com", 587)
    assert fake.calls[0] == "ehlo"
    assert fake.calls[1] == ("starttls", True)
    assert fake.calls[2] == "ehlo"
    assert fake.calls[3] == ("login", "fake-user")
    assert fake.calls[4] == (
        "send_message",
        "no-reply@example.com",
        ["user@example.com", "hidden@example.com"],
    )
    assert result.backend == "smtp"


def test_smtp_no_tls_no_auth_and_config_validation():
    holder = []
    mailer = smtp_mailer(holder, port=25, use_tls=False)
    mailer.send(basic_message())
    assert [c for c in holder[0].calls if c != "quit"][0][0] == "send_message"
    with pytest.raises(ValueError):
        SMTPConfig(host="smtp.example.com", use_tls=True, use_ssl=True)
    with pytest.raises(ValueError):
        SMTPConfig(host="smtp.example.com", password="fake")


def test_smtp_failures_raise_delivery_error_without_password():
    holder = []
    mailer = smtp_mailer(holder, username="u", password="fake-password", fail="smtp")
    with pytest.raises(MailDeliveryError) as excinfo:
        mailer.send(basic_message())
    assert "fake-password" not in str(excinfo.value)

    holder2 = []
    mailer2 = smtp_mailer(holder2, fail="refused")
    with pytest.raises(MailDeliveryError):
        mailer2.send(basic_message())


class FakeDispatchQueue:
    """spanstack-queues Queue shape."""

    def __init__(self):
        self.dispatched = []
        self.handlers = {}

    def dispatch(self, name, payload, queue=None, delay=None):
        self.dispatched.append((name, payload, queue, delay))
        return SimpleNamespace(id="job-1", name=name)

    def handler(self, name=None):
        def decorator(func):
            self.handlers[name or func.__name__] = func
            return func

        return decorator


def test_send_later_dispatch_queue_and_handler_round_trip():
    queue = FakeDispatchQueue()
    mailer = ArrayMailer()
    register_mail_handler(queue, mailer)
    message = basic_message(attachments=[Attachment("a.txt", b"hello")])
    job = send_later(message, queue, delay=30)
    assert job.id == "job-1"
    name, payload, queue_name, delay = queue.dispatched[0]
    assert (name, queue_name, delay) == ("spanstack_mail.send", "mail", 30)
    # Worker side: handler reconstructs and sends.
    queue.handlers["spanstack_mail.send"](payload)
    assert mailer.last().attachments[0].content == b"hello"


def test_send_later_enqueue_and_callable_forms():
    seen = []

    class TwoArg:
        def enqueue(self, job_name, payload):
            seen.append(("two", job_name))
            return "ok-two"

    class OneArg:
        def enqueue(self, payload):
            seen.append(("one", payload["message"]["subject"]))
            return "ok-one"

    assert send_later(basic_message(), TwoArg()) == "ok-two"
    assert send_later(basic_message(), OneArg()) == "ok-one"
    assert send_later(basic_message(), lambda payload: payload["message"]["to"]) == [
        "user@example.com"
    ]
    assert seen == [("two", "spanstack_mail.send"), ("one", "Hello")]
    with pytest.raises(MailError):
        send_later(basic_message(), object())


def test_make_mail_handler_rejects_bad_payload():
    handler = make_mail_handler(ArrayMailer())
    with pytest.raises(MailError):
        handler({"nope": {}})


def test_password_reset_and_verify_email_builders():
    user = SimpleNamespace(email="user@example.com", name="Sara <b>")
    reset = password_reset_email(
        user,
        "fake-token+with/specials",
        "https://app.example.com/",
        app_name="My App",
        expires_minutes=30,
    )
    assert reset.subject == "Reset your My App password"
    assert reset.metadata["kind"] == "password_reset"
    assert "https://app.example.com/reset-password?token=" in reset.text
    assert "token=fake-token%2Bwith%2Fspecials" in reset.text
    assert "expires in 30 minutes" in reset.text
    assert "Sara &lt;b&gt;" in reset.html  # name escaped in HTML part
    assert 'href="https://app.example.com/reset-password?token=' in reset.html

    verify = verify_email("user@example.com", "fake-token", "https://app.example.com")
    assert verify.subject == "Verify your Spanstack email address"
    assert "/verify-email?token=fake-token" in verify.text
    assert verify.metadata["kind"] == "email_verification"

    with pytest.raises(ValueError):
        password_reset_email("user@example.com", "", "https://app.example.com")


def test_real_spanstack_queues_integration_when_available():
    queues = pytest.importorskip("spanstack_queues")
    queue = queues.Queue(queues.MemoryBackend())
    mailer = ArrayMailer()
    register_mail_handler(queue, mailer)
    job = send_later(basic_message(), queue)
    assert job.name == "spanstack_mail.send"
    assert job.queue == "mail"
    handler = queue.registry.get("spanstack_mail.send")
    handler(job.payload)
    assert mailer.last().subject == "Hello"
