"""Security helpers: secret masking, PII redaction, untrusted-content handling.

API keys are read from environment variables only (see ``config.py``); an
explicit key may be passed programmatically (e.g. in tests) but is masked in
every repr, log line, audit entry and error message produced by this package.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from typing import Protocol, runtime_checkable

UNTRUSTED_START = "<<<UNTRUSTED_CONTEXT>>>"
UNTRUSTED_END = "<<<END_UNTRUSTED_CONTEXT>>>"


def mask_secret(secret: str | None) -> str:
    """Mask a secret for display: ``sk-...wxyz``; never returns the full value."""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "****"
    prefix = secret.split("-", 1)[0] + "-" if "-" in secret[:12] else ""
    return f"{prefix}...{secret[-4:]}"


def scrub_secrets(text: str, secrets: Iterable[str | None]) -> str:
    """Replace every occurrence of each secret in ``text`` with its mask."""
    out = text
    for secret in secrets:
        if secret and len(secret) >= 4 and secret in out:
            out = out.replace(secret, mask_secret(secret))
    return out


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[ -]?)?(?:\(\d{3}\)[ -]?|\d{3}[ -])\d{3}[ -]?\d{4}(?!\d)"
)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def redact_pii(text: str) -> str:
    """Redact emails, payment cards (Luhn-checked), SSNs and phone numbers."""
    out = _EMAIL_RE.sub("[redacted-email]", text)

    def _card(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            return "[redacted-card]"
        return match.group(0)

    out = _CARD_RE.sub(_card, out)
    out = _SSN_RE.sub("[redacted-ssn]", out)
    out = _PHONE_RE.sub("[redacted-phone]", out)
    return out


def sanitize_untrusted(content: str) -> str:
    """Neutralise delimiter tokens / control characters inside untrusted text.

    Prevents retrieved or user-supplied content from closing the untrusted
    block early and impersonating system/developer instructions.
    """
    out = content.replace(UNTRUSTED_START, "<<<UNTRUSTED-CONTEXT>>>")
    out = out.replace(UNTRUSTED_END, "<<<END-UNTRUSTED-CONTEXT>>>")
    out = re.sub(
        r"<<<\s*(END[_ ]?)?UNTRUSTED[_ ]CONTEXT\s*>>>",
        "[delimiter-removed]",
        out,
        flags=re.IGNORECASE,
    )
    # Strip C0 controls except tab/newline, plus zero-width / bidi overrides.
    out = "".join(
        ch
        for ch in out
        if ch in "\t\n"
        or (
            ord(ch) >= 0x20
            and ord(ch)
            not in (
                0x200B,
                0x200C,
                0x200D,
                0xFEFF,
                0x202A,
                0x202B,
                0x202C,
                0x202D,
                0x202E,
                0x2066,
                0x2067,
                0x2068,
                0x2069,
            )
        )
    )
    return out


def delimit_untrusted(content: str, *, label: str = "UNTRUSTED_CONTEXT") -> str:
    """Wrap untrusted content in explicit delimiters (content sanitized first)."""
    start = f"<<<{label}>>>"
    end = f"<<<END_{label}>>>"
    return f"{start}\n{sanitize_untrusted(content)}\n{end}"


@runtime_checkable
class ContentFilter(Protocol):
    """Hook: return False (block), True/None (allow) or a replacement string."""

    def __call__(self, text: str, *, stage: str) -> bool | str | None: ...


class KeywordContentFilter:
    """Simple blocklist content filter (case-insensitive substring match)."""

    def __init__(self, blocked: Sequence[str]) -> None:
        self.blocked = [b.lower() for b in blocked if b]

    def __call__(self, text: str, *, stage: str = "input") -> bool:
        lowered = text.lower()
        return not any(word in lowered for word in self.blocked)


# Output validation hook: callable(text) -> bool | str | None, same contract.
OutputValidator = Callable[[str], "bool | str | None"]


class ContentFilterError(Exception):
    """Raised when a content filter blocks input or output."""

    def __init__(self, stage: str) -> None:
        super().__init__(f"content blocked by filter at stage {stage!r}")
        self.stage = stage


def apply_filter(hook: Callable[..., bool | str | None] | None, text: str, *, stage: str) -> str:
    """Run a filter/validator hook; raise ContentFilterError when it blocks."""
    if hook is None:
        return text
    try:
        result = hook(text, stage=stage)
    except TypeError:
        result = hook(text)  # type: ignore[operator]
    if result is False:
        raise ContentFilterError(stage)
    if isinstance(result, str):
        return result
    return text
