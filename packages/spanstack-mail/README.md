# spanstack-mail

Mail for Spanstack: `Message`/`Mailable`, SMTP/array/log mailers, queued
sending, auth email builders. Stdlib-only. **Status: TESTED-MOCK** — SMTP
is tested through an injected fake `smtp_factory`; no live send has been
made.

- `Message(subject, to, text=, html=, cc=, bcc=, reply_to=, from_address=,
  attachments=, headers=)`; addresses are strings or `(name, email)`.
  Bcc is envelope-only. CR/LF header injection is rejected.
- `TemplateMailable` renders `{var}` / `{user.name}` always, and
  `{{ var }}` via spanstack-templates when importable (HTML escaped).
- Mailers: `SMTPMailer` (STARTTLS/implicit-SSL/auth, injectable
  `smtp_factory`), `ArrayMailer` (tests), `LogMailer` (dev).
  `mailer.send()` also accepts spanstack-auth `EmailMessage`-shaped
  objects, so it can be passed to `mount_auth(mailer=...)`.
- Queue hook: `send_later(message, queue)` duck-types spanstack-queues
  `Queue.dispatch(name, payload, queue=, delay=)`, `enqueue(...)`
  callables, and plain callables. Payload is JSON-safe (attachments
  base64). `register_mail_handler(queue, mailer)` wires the worker side.
- Auth builders: `password_reset_email(user_or_email, token, base_url)`
  and `verify_email(...)` produce text+HTML messages with token links.

```python
from spanstack_mail import SMTPMailer, password_reset_email, send_later

mailer = SMTPMailer(
    host="smtp.example.com",
    username=...,
    password=...,
    default_from=("My App", "no-reply@example.com"),
)
message = password_reset_email(user, token, "https://app.example.com", app_name="My App")
mailer.send(message)  # or: send_later(message, queue)
```

## Limits

- No provider APIs (SES/SendGrid/...), no DKIM signing, no bounce/
  webhook handling, no retry policy of its own (use spanstack-queues
  retries via `send_later`).
- Attachments are held in memory; very large files should be links.
