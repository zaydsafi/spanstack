# Mailer interface + development mailers.
#
# Production apps implement Mailer (SMTP/API provider of their choice)
# and pass it to mount_auth(mailer=...). The bundled ConsoleMailer and
# FileMailer are for development only — they print/write the reset and
# verification tokens so flows can be exercised locally.
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@dataclass
class EmailMessage:
    to: str
    subject: str
    body: str
    kind: str = "generic"  # password_reset | email_verification | generic
    token: str | None = None
    user_id: Any = None


@runtime_checkable
class Mailer(Protocol):
    def send(self, message: EmailMessage) -> None: ...


class BaseMailer:
    """Convenience senders built on a single ``send(message)``."""

    def send(self, message: EmailMessage) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def send_password_reset(self, user: Any, token: str) -> None:
        self.send(
            EmailMessage(
                to=str(user.email),
                subject="Reset your password",
                body=(
                    "A password reset was requested for your account.\n"
                    f"Reset token: {token}\n"
                    "Submit it to POST /api/auth/reset-password with a new password. "
                    "The token is single-use and expires soon. "
                    "If you did not request this, ignore this email."
                ),
                kind="password_reset",
                token=token,
                user_id=getattr(user, "id", None),
            )
        )

    def send_email_verification(self, user: Any, token: str) -> None:
        self.send(
            EmailMessage(
                to=str(user.email),
                subject="Verify your email address",
                body=(
                    "Welcome to Spanstack.\n"
                    f"Verification token: {token}\n"
                    "Submit it to POST /api/auth/verify-email. "
                    "The token is single-use and expires soon."
                ),
                kind="email_verification",
                token=token,
                user_id=getattr(user, "id", None),
            )
        )


class ConsoleMailer(BaseMailer):
    """Development mailer: prints messages (including tokens) to stdout."""

    def send(self, message: EmailMessage) -> None:
        print(
            f"[spanstack-auth mail] to={message.to} subject={message.subject!r}\n{message.body}",
            file=sys.stdout,
        )


class FileMailer(BaseMailer):
    """Development mailer: appends one JSON object per line to a file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def send(self, message: EmailMessage) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "to": message.to,
            "subject": message.subject,
            "body": message.body,
            "kind": message.kind,
            "token": message.token,
            "user_id": message.user_id,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")


@dataclass
class MemoryMailer(BaseMailer):
    """Collects messages in memory (tests, local inspection)."""

    messages: list[EmailMessage] = field(default_factory=list)

    def send(self, message: EmailMessage) -> None:
        self.messages.append(message)

    def last(self, kind: str | None = None) -> EmailMessage | None:
        for message in reversed(self.messages):
            if kind is None or message.kind == kind:
                return message
        return None
