# Auth email builders: password-reset and email-verification messages
# with token links, ready for any spanstack_mail mailer (or send_later).
#
# The token itself is minted/verified by the app (spanstack-auth issues
# single-use hashed action tokens); these builders only format the email.
# Links carry ``?token=...&email=...`` so the landing page can prefill.
from __future__ import annotations

import html as html_module
import urllib.parse
from typing import Any

from spanstack_mail.core import Address, Message


def _recipient(user_or_email: Any) -> tuple[Address, str | None]:
    """Accept an email string or a user object with email/name attrs."""
    if isinstance(user_or_email, str):
        return user_or_email, None
    email = getattr(user_or_email, "email", None)
    if not email:
        raise ValueError("expected an email address or an object with an 'email' attribute")
    name = getattr(user_or_email, "name", None)
    return str(email), str(name) if name else None


def _token_link(base_url: str, path: str, token: str, email: str) -> str:
    base = base_url.rstrip("/")
    suffix = path if path.startswith("/") else f"/{path}"
    query = urllib.parse.urlencode({"token": token, "email": email})
    return f"{base}{suffix}?{query}"


def _build(
    *,
    user_or_email: Any,
    token: str,
    base_url: str,
    path: str,
    app_name: str,
    expires_minutes: int | None,
    name: str | None,
    subject: str,
    intro: str,
    action_label: str,
    ignore_note: str,
    kind: str,
    from_address: Address | None,
) -> Message:
    if not token:
        raise ValueError("token is required")
    if not base_url:
        raise ValueError("base_url is required (e.g. 'https://app.example.com')")
    to, user_name = _recipient(user_or_email)
    display_name = name or user_name
    email = to if isinstance(to, str) else to[1]
    link = _token_link(base_url, path, token, email)
    greeting = f"Hi {display_name}," if display_name else "Hi,"
    expiry = (
        f"This link expires in {expires_minutes} minutes and can be used once."
        if expires_minutes
        else "This link can be used once."
    )
    text = (
        f"{greeting}\n\n{intro}\n\n{action_label}: {link}\n\n{expiry}\n{ignore_note}\n\n"
        f"— {app_name}"
    )
    esc = html_module.escape
    html = (
        f"<p>{esc(greeting)}</p>"
        f"<p>{esc(intro)}</p>"
        f'<p><a href="{esc(link, quote=True)}">{esc(action_label)}</a></p>'
        f"<p>{esc(expiry)}</p>"
        f"<p>{esc(ignore_note)}</p>"
        f"<p>— {esc(app_name)}</p>"
    )
    return Message(
        subject=subject,
        to=to,
        text=text,
        html=html,
        from_address=from_address,
        metadata={"kind": kind},
    )


def password_reset_email(
    user_or_email: Any,
    token: str,
    base_url: str,
    *,
    app_name: str = "Spanstack",
    path: str = "/reset-password",
    expires_minutes: int | None = 60,
    name: str | None = None,
    from_address: Address | None = None,
) -> Message:
    return _build(
        user_or_email=user_or_email,
        token=token,
        base_url=base_url,
        path=path,
        app_name=app_name,
        expires_minutes=expires_minutes,
        name=name,
        subject=f"Reset your {app_name} password",
        intro=f"A password reset was requested for your {app_name} account.",
        action_label="Reset your password",
        ignore_note="If you did not request this, ignore this email — your password is unchanged.",
        kind="password_reset",
        from_address=from_address,
    )


def verify_email(
    user_or_email: Any,
    token: str,
    base_url: str,
    *,
    app_name: str = "Spanstack",
    path: str = "/verify-email",
    expires_minutes: int | None = 24 * 60,
    name: str | None = None,
    from_address: Address | None = None,
) -> Message:
    return _build(
        user_or_email=user_or_email,
        token=token,
        base_url=base_url,
        path=path,
        app_name=app_name,
        expires_minutes=expires_minutes,
        name=name,
        subject=f"Verify your {app_name} email address",
        intro=f"Welcome to {app_name}. Please verify your email address to finish signing up.",
        action_label="Verify your email",
        ignore_note="If you did not create this account, ignore this email.",
        kind="email_verification",
        from_address=from_address,
    )
