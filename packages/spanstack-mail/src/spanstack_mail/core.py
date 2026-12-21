# Spanstack Mail core: Message/Mailable, mailers, queue hook.
#
# Design notes:
# - Stdlib-only. ``spanstack-templates`` is used opportunistically for
#   ``{{ var }}`` templates when importable; simple ``{var}`` substitution
#   always works. ``spanstack-queues`` is never imported: ``send_later``
#   duck-types ``dispatch(name, payload, ...)`` (spanstack-queues Queue),
#   ``enqueue(...)`` callables, and plain callables.
# - Interop with spanstack-auth: mailers accept its EmailMessage shape
#   (``to``/``subject``/``body`` attributes) via ``normalize_message``, so
#   an SMTPMailer/ArrayMailer can be passed as ``mount_auth(mailer=...)``.
# - Header-injection defence: CR/LF in subject, addresses or custom header
#   values raises instead of reaching the wire.
from __future__ import annotations

import base64
import html as html_module
import inspect
import logging
import mimetypes
import re
import smtplib
import ssl
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from email.message import EmailMessage as StdlibEmailMessage
from email.utils import formataddr, parseaddr
from typing import Any, Protocol, runtime_checkable


class MailError(Exception):
    """Base class for mail failures."""


class MailValidationError(MailError, ValueError):
    """Message is not sendable (missing recipient/subject/body, bad header)."""


class MailTemplateError(MailError):
    """Template rendering failed (e.g. missing variable)."""


class MailDeliveryError(MailError):
    """The transport (SMTP) failed to deliver the message."""


# ---------------------------------------------------------------------------
# Addresses / attachments / message
# ---------------------------------------------------------------------------

Address = str | tuple[str, str]  # "a@example.com" or ("Display Name", "a@example.com")


def _format_address(address: Address) -> str:
    if isinstance(address, tuple):
        name, email = address
        _reject_crlf(name, "address name")
        _reject_crlf(email, "address")
        return formataddr((name, email))
    _reject_crlf(address, "address")
    return address


def _address_email(address: Address) -> str:
    if isinstance(address, tuple):
        return address[1]
    _name, email = parseaddr(address)
    return email or address


def _reject_crlf(value: str, label: str) -> None:
    if "\r" in value or "\n" in value:
        raise MailValidationError(f"CR/LF not allowed in {label}")


def _as_address_list(value: Address | Sequence[Address] | None) -> list[Address]:
    if value is None:
        return []
    if isinstance(value, (str, tuple)):
        return [value]  # type: ignore[list-item]
    return list(value)


@dataclass(frozen=True)
class Attachment:
    filename: str
    content: bytes
    content_type: str | None = None  # guessed from filename when omitted
    disposition: str = "attachment"  # or "inline" (with content_id)
    content_id: str | None = None

    @property
    def resolved_content_type(self) -> str:
        if self.content_type:
            return self.content_type
        guessed, _encoding = mimetypes.guess_type(self.filename)
        return guessed or "application/octet-stream"

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "content_b64": base64.b64encode(self.content).decode("ascii"),
            "content_type": self.content_type,
            "disposition": self.disposition,
            "content_id": self.content_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Attachment:
        return cls(
            filename=str(data["filename"]),
            content=base64.b64decode(str(data["content_b64"])),
            content_type=data.get("content_type"),
            disposition=str(data.get("disposition") or "attachment"),
            content_id=data.get("content_id"),
        )


@dataclass
class Message:
    subject: str
    to: Address | Sequence[Address]
    text: str | None = None
    html: str | None = None
    cc: Address | Sequence[Address] | None = None
    bcc: Address | Sequence[Address] | None = None
    reply_to: Address | None = None
    from_address: Address | None = None
    attachments: Sequence[Attachment] = ()
    headers: Mapping[str, str] = field(default_factory=dict)
    # Free-form labels for app use (e.g. kind="password_reset"); not sent
    # unless also put in headers.
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.to = _as_address_list(self.to)
        self.cc = _as_address_list(self.cc)
        self.bcc = _as_address_list(self.bcc)
        self.attachments = list(self.attachments)
        self.headers = dict(self.headers)
        self.metadata = dict(self.metadata)

    # Fluent helpers (return self for chaining in Mailable.build).
    def subject_is(self, subject: str) -> Message:
        self.subject = subject
        return self

    def to_address(self, *addresses: Address) -> Message:
        assert isinstance(self.to, list)
        self.to.extend(addresses)
        return self

    def cc_address(self, *addresses: Address) -> Message:
        assert isinstance(self.cc, list)
        self.cc.extend(addresses)
        return self

    def bcc_address(self, *addresses: Address) -> Message:
        assert isinstance(self.bcc, list)
        self.bcc.extend(addresses)
        return self

    def attach(self, attachment: Attachment) -> Message:
        assert isinstance(self.attachments, list)
        self.attachments.append(attachment)
        return self

    @property
    def recipients(self) -> list[str]:
        """Envelope recipients (to + cc + bcc), bare email addresses."""
        addresses: list[Address] = []
        for group in (self.to, self.cc, self.bcc):
            assert isinstance(group, list)
            addresses.extend(group)
        return [_address_email(address) for address in addresses]

    def validate(self) -> None:
        _reject_crlf(self.subject, "subject")
        if not self.subject.strip():
            raise MailValidationError("message subject is required")
        if not self.to:
            raise MailValidationError("message needs at least one 'to' recipient")
        if not self.text and not self.html:
            raise MailValidationError("message needs a text and/or html body")
        for group in (self.to, self.cc, self.bcc):
            assert isinstance(group, list)
            for address in group:
                email = _address_email(address)
                _reject_crlf(email, "address")
                if "@" not in email:
                    raise MailValidationError(f"invalid email address: {email!r}")
        for name, value in self.headers.items():
            _reject_crlf(name, "header name")
            _reject_crlf(value, f"header {name!r}")

    def to_email_message(self, *, default_from: Address | None = None) -> StdlibEmailMessage:
        """Build the stdlib EmailMessage. Bcc stays off the headers."""
        self.validate()
        email = StdlibEmailMessage()
        sender = self.from_address or default_from
        if sender:
            email["From"] = _format_address(sender)
        email["To"] = ", ".join(_format_address(a) for a in self.to)  # type: ignore[union-attr]
        if self.cc:
            email["Cc"] = ", ".join(_format_address(a) for a in self.cc)  # type: ignore[union-attr]
        if self.reply_to:
            email["Reply-To"] = _format_address(self.reply_to)
        email["Subject"] = self.subject
        for name, value in self.headers.items():
            if name.lower() not in {"from", "to", "cc", "bcc", "subject", "reply-to"}:
                email[name] = value
        if self.text:
            email.set_content(self.text)
            if self.html:
                email.add_alternative(self.html, subtype="html")
        elif self.html:
            email.set_content(self.html, subtype="html")
        for attachment in self.attachments:
            maintype, _, subtype = attachment.resolved_content_type.partition("/")
            email.add_attachment(
                attachment.content,
                maintype=maintype or "application",
                subtype=subtype or "octet-stream",
                filename=attachment.filename,
                disposition=attachment.disposition,
                cid=f"<{attachment.content_id}>" if attachment.content_id else None,
            )
        return email

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe form (queue payloads). Attachments are base64."""

        def dump(value: Any) -> Any:
            return list(value) if isinstance(value, tuple) else value

        return {
            "subject": self.subject,
            "to": [dump(a) for a in self.to],  # type: ignore[union-attr]
            "cc": [dump(a) for a in self.cc],  # type: ignore[union-attr]
            "bcc": [dump(a) for a in self.bcc],  # type: ignore[union-attr]
            "reply_to": dump(self.reply_to),
            "from_address": dump(self.from_address),
            "text": self.text,
            "html": self.html,
            "headers": dict(self.headers),
            "metadata": dict(self.metadata),
            "attachments": [a.to_dict() for a in self.attachments],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Message:
        def load(value: Any) -> Any:
            return tuple(value) if isinstance(value, list) else value

        return cls(
            subject=str(data["subject"]),
            to=[load(a) for a in data.get("to") or []],
            cc=[load(a) for a in data.get("cc") or []],
            bcc=[load(a) for a in data.get("bcc") or []],
            reply_to=load(data.get("reply_to")),
            from_address=load(data.get("from_address")),
            text=data.get("text"),
            html=data.get("html"),
            headers=dict(data.get("headers") or {}),
            metadata=dict(data.get("metadata") or {}),
            attachments=[Attachment.from_dict(a) for a in data.get("attachments") or []],
        )


def normalize_message(message: Message | Any) -> Message:
    """Accept a Message, or a spanstack-auth EmailMessage-shaped object."""
    if isinstance(message, Message):
        return message
    to = getattr(message, "to", None)
    subject = getattr(message, "subject", None)
    body = getattr(message, "body", None)
    if to is not None and subject is not None and body is not None:
        metadata: dict[str, Any] = {}
        kind = getattr(message, "kind", None)
        if kind:
            metadata["kind"] = kind
        return Message(subject=str(subject), to=str(to), text=str(body), metadata=metadata)
    raise MailValidationError("expected spanstack_mail.Message (or an object with to/subject/body)")


# ---------------------------------------------------------------------------
# Template rendering
# ---------------------------------------------------------------------------

_SIMPLE_VAR = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\}")


def _lookup(context: Mapping[str, Any], dotted: str) -> Any:
    current: Any = context
    for part in dotted.split("."):
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        elif hasattr(current, part):
            current = getattr(current, part)
        else:
            raise MailTemplateError(f"missing template variable: {dotted}")
    return current


def render_template(
    template: str,
    context: Mapping[str, Any] | None = None,
    *,
    escape_html: bool = False,
) -> str:
    """Render ``{{ var }}`` via spanstack-templates when importable and the
    template uses that syntax; otherwise simple ``{var}`` / ``{user.name}``
    substitution. Missing variables raise :class:`MailTemplateError`.
    """
    values: dict[str, Any] = dict(context or {})
    if "{{" in template or "{%" in template:
        try:
            from spanstack_templates import Template
        except ImportError:
            raise MailTemplateError(
                "template uses {{ }} syntax but spanstack-templates is not installed; "
                "use {var} substitution or install spanstack-templates"
            ) from None
        try:
            return Template(template, autoescape=escape_html).render(values)
        except Exception as exc:
            raise MailTemplateError(str(exc)) from exc

    def substitute(match: re.Match[str]) -> str:
        rendered = str(_lookup(values, match.group(1)))
        return html_module.escape(rendered, quote=True) if escape_html else rendered

    return _SIMPLE_VAR.sub(substitute, template)


# ---------------------------------------------------------------------------
# Mailable
# ---------------------------------------------------------------------------


class Mailable:
    """Subclass and implement ``build()``, or use TemplateMailable."""

    def build(self) -> Message:
        raise NotImplementedError

    def send(self, mailer: Mailer) -> SendResult:
        return mailer.send(self.build())

    def send_later(self, queue: Any, **kwargs: Any) -> Any:
        return send_later(self.build(), queue, **kwargs)


@dataclass
class TemplateMailable(Mailable):
    subject: str
    to: Address | Sequence[Address]
    text_template: str | None = None
    html_template: str | None = None
    context: Mapping[str, Any] = field(default_factory=dict)
    cc: Address | Sequence[Address] | None = None
    bcc: Address | Sequence[Address] | None = None
    reply_to: Address | None = None
    from_address: Address | None = None
    attachments: Sequence[Attachment] = ()
    headers: Mapping[str, str] = field(default_factory=dict)

    def build(self) -> Message:
        return Message(
            subject=render_template(self.subject, self.context),
            to=self.to,
            text=(
                render_template(self.text_template, self.context) if self.text_template else None
            ),
            html=(
                render_template(self.html_template, self.context, escape_html=True)
                if self.html_template
                else None
            ),
            cc=self.cc,
            bcc=self.bcc,
            reply_to=self.reply_to,
            from_address=self.from_address,
            attachments=self.attachments,
            headers=self.headers,
        )


# ---------------------------------------------------------------------------
# Mailers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SendResult:
    recipients: tuple[str, ...]
    backend: str
    message_id: str | None = None


@runtime_checkable
class Mailer(Protocol):
    def send(self, message: Message | Any) -> SendResult: ...


class BaseMailer:
    """Shared conveniences; subclasses implement ``send``."""

    def __init__(self, *, default_from: Address | None = None) -> None:
        self.default_from = default_from

    def send(self, message: Message | Any) -> SendResult:  # pragma: no cover
        raise NotImplementedError

    def _prepare(self, message: Message | Any) -> Message:
        prepared = normalize_message(message)
        prepared.validate()
        if prepared.from_address is None and self.default_from is not None:
            prepared = replace(prepared, from_address=self.default_from)
        return prepared

    def send_mailable(self, mailable: Mailable) -> SendResult:
        return self.send(mailable.build())

    def send_later(self, message: Message | Mailable, queue: Any, **kwargs: Any) -> Any:
        built = message.build() if isinstance(message, Mailable) else message
        return send_later(built, queue, **kwargs)


class ArrayMailer(BaseMailer):
    """Collects messages in memory (tests, local inspection)."""

    def __init__(self, *, default_from: Address | None = None) -> None:
        super().__init__(default_from=default_from)
        self.messages: list[Message] = []

    def send(self, message: Message | Any) -> SendResult:
        prepared = self._prepare(message)
        self.messages.append(prepared)
        return SendResult(recipients=tuple(prepared.recipients), backend="array")

    def last(self, kind: str | None = None) -> Message | None:
        for message in reversed(self.messages):
            if kind is None or message.metadata.get("kind") == kind:
                return message
        return None

    def find(self, *, subject_contains: str | None = None, to: str | None = None) -> list[Message]:
        found = []
        for message in self.messages:
            if subject_contains and subject_contains not in message.subject:
                continue
            if to and to not in message.recipients:
                continue
            found.append(message)
        return found

    def clear(self) -> None:
        self.messages.clear()


class LogMailer(BaseMailer):
    """Logs instead of sending (development). Body excluded by default."""

    def __init__(
        self,
        logger: logging.Logger | None = None,
        *,
        default_from: Address | None = None,
        include_body: bool = False,
        level: int = logging.INFO,
    ) -> None:
        super().__init__(default_from=default_from)
        self.logger = logger or logging.getLogger("spanstack_mail")
        self.include_body = include_body
        self.level = level

    def send(self, message: Message | Any) -> SendResult:
        prepared = self._prepare(message)
        line = f"[spanstack-mail] to={','.join(prepared.recipients)} subject={prepared.subject!r}"
        if self.include_body:
            line += f"\n{prepared.text or prepared.html or ''}"
        self.logger.log(self.level, "%s", line)
        return SendResult(recipients=tuple(prepared.recipients), backend="log")


@dataclass(frozen=True)
class SMTPConfig:
    host: str
    port: int = 587
    username: str | None = None
    password: str | None = None
    use_tls: bool = True  # STARTTLS upgrade after connect
    use_ssl: bool = False  # implicit TLS from connect (usually port 465)
    timeout: float = 30.0
    local_hostname: str | None = None
    default_from: Address | None = None

    def __post_init__(self) -> None:
        if not self.host:
            raise ValueError("SMTPConfig.host is required")
        if self.use_tls and self.use_ssl:
            raise ValueError("use_tls (STARTTLS) and use_ssl (implicit TLS) are exclusive")
        if self.password and not self.username:
            raise ValueError("SMTPConfig.username is required when password is set")


# smtp_factory(host, port, timeout=..., local_hostname=...) -> SMTP-like
# object usable as a context manager with ehlo/starttls/login/send_message.
SmtpFactory = Callable[..., Any]


class SMTPMailer(BaseMailer):
    """Real delivery via smtplib. Tests inject ``smtp_factory`` (fake)."""

    def __init__(
        self,
        config: SMTPConfig | None = None,
        *,
        smtp_factory: SmtpFactory | None = None,
        ssl_context: ssl.SSLContext | None = None,
        **config_kwargs: Any,
    ) -> None:
        if config is None:
            config = SMTPConfig(**config_kwargs)
        elif config_kwargs:
            raise ValueError("pass either SMTPConfig or keyword config, not both")
        super().__init__(default_from=config.default_from)
        self.config = config
        self.smtp_factory = smtp_factory
        self.ssl_context = ssl_context

    def _connect(self) -> Any:
        cfg = self.config
        if self.smtp_factory is not None:
            return self.smtp_factory(
                cfg.host, cfg.port, timeout=cfg.timeout, local_hostname=cfg.local_hostname
            )
        if cfg.use_ssl:
            return smtplib.SMTP_SSL(
                cfg.host,
                cfg.port,
                timeout=cfg.timeout,
                local_hostname=cfg.local_hostname,
                context=self.ssl_context or ssl.create_default_context(),
            )
        return smtplib.SMTP(
            cfg.host, cfg.port, timeout=cfg.timeout, local_hostname=cfg.local_hostname
        )

    def send(self, message: Message | Any) -> SendResult:
        prepared = self._prepare(message)
        email = prepared.to_email_message()
        cfg = self.config
        try:
            with self._connect() as smtp:
                if cfg.use_tls:
                    smtp.ehlo()
                    smtp.starttls(context=self.ssl_context or ssl.create_default_context())
                    smtp.ehlo()
                if cfg.username:
                    smtp.login(cfg.username, cfg.password or "")
                refused = smtp.send_message(
                    email,
                    from_addr=_address_email(prepared.from_address)  # type: ignore[arg-type]
                    if prepared.from_address
                    else None,
                    to_addrs=prepared.recipients,
                )
        except (smtplib.SMTPException, OSError) as exc:
            # Deliberately no credentials/config in the error text.
            raise MailDeliveryError(
                f"SMTP delivery failed via {cfg.host}:{cfg.port}: {exc}"
            ) from exc
        if refused:
            raise MailDeliveryError(f"SMTP server refused recipients: {sorted(refused)}")
        return SendResult(
            recipients=tuple(prepared.recipients),
            backend="smtp",
            message_id=email.get("Message-ID"),
        )


# ---------------------------------------------------------------------------
# Queue hook
# ---------------------------------------------------------------------------

MAIL_JOB_NAME = "spanstack_mail.send"


def send_later(
    message: Message,
    queue: Any,
    *,
    queue_name: str = "mail",
    delay: float | None = None,
    job_name: str = MAIL_JOB_NAME,
) -> Any:
    """Enqueue ``message`` for a worker; returns whatever the queue returns.

    Duck-typing, in order:
    1. ``queue.dispatch(name, payload, queue=..., delay=...)``
       (spanstack-queues ``Queue``).
    2. ``queue.enqueue(...)`` — called as ``enqueue(job_name, payload)``
       when it accepts two positional args, else ``enqueue(payload)``.
    3. A plain callable ``queue(payload)``.
    Payload is ``{"message": <Message.to_dict()>}`` (JSON-safe).
    """
    message.validate()
    payload: dict[str, Any] = {"message": message.to_dict()}
    dispatch = getattr(queue, "dispatch", None)
    if callable(dispatch):
        kwargs: dict[str, Any] = {"queue": queue_name}
        if delay is not None:
            kwargs["delay"] = delay
        return dispatch(job_name, payload, **kwargs)
    enqueue = getattr(queue, "enqueue", None)
    if callable(enqueue):
        if _positional_arity(enqueue) >= 2:
            return enqueue(job_name, payload)
        return enqueue(payload)
    if callable(queue):
        return queue(payload)
    raise MailError(
        "queue must provide dispatch(...), enqueue(...), or be a callable enqueue function"
    )


def _positional_arity(func: Callable[..., Any]) -> int:
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return 1
    count = 0
    for parameter in signature.parameters.values():
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            return 99
        if parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            count += 1
    return count


def make_mail_handler(mailer: Mailer) -> Callable[[Mapping[str, Any]], SendResult]:
    """Worker handler for payloads produced by :func:`send_later`."""

    def handler(payload: Mapping[str, Any]) -> SendResult:
        data = payload.get("message")
        if not isinstance(data, Mapping):
            raise MailError("mail job payload has no 'message' object")
        return mailer.send(Message.from_dict(data))

    return handler


def register_mail_handler(queue: Any, mailer: Mailer, *, job_name: str = MAIL_JOB_NAME) -> Any:
    """Register the mail handler on a spanstack-queues Queue/registry.

    Supports ``queue.handler(name)`` decorator style (Queue) and
    ``registry.add(name, handler)`` (HandlerRegistry). Returns the handler.
    """
    handler = make_mail_handler(mailer)
    handler_decorator = getattr(queue, "handler", None)
    if callable(handler_decorator):
        handler_decorator(job_name)(handler)
        return handler
    add = getattr(queue, "add", None)
    if callable(add):
        add(job_name, handler)
        return handler
    raise MailError("queue must provide handler(name) or add(name, handler) to register mail jobs")
