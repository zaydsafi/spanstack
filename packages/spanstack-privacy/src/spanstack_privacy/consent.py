"""Consent categories, records, audit history and cookie-state serialization.

Global-first: categories are configurable names, not one jurisdiction's
list. The one hard rule is that categories marked ``necessary`` are always
on and cannot be switched off. Everything else is opt-in: a subject with no
record has consented to nothing beyond the necessary categories. Time is an
injected ``clock() -> aware datetime``.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .errors import InvalidConsentError, InvalidCookieStateError, UnknownCategoryError

Clock = Callable[[], datetime]

COOKIE_FORMAT_VERSION = 1


def _utcnow() -> datetime:
    return datetime.now(UTC)


def require_aware(value: datetime, what: str = "clock()") -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise InvalidConsentError(f"{what} must be a timezone-aware datetime, got {value!r}")
    return value


@dataclass(frozen=True)
class ConsentCategory:
    """One consent category. ``necessary=True`` means always on."""

    name: str
    necessary: bool = False
    description: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidConsentError(f"category name must be non-empty, got {self.name!r}")
        object.__setattr__(self, "name", self.name.strip().lower())


def default_categories() -> tuple[ConsentCategory, ...]:
    """A common starting set; replace/extend freely for your context."""
    return (
        ConsentCategory("necessary", necessary=True, description="Strictly necessary"),
        ConsentCategory("preferences", description="Remembered settings"),
        ConsentCategory("analytics", description="Usage measurement"),
        ConsentCategory("marketing", description="Advertising and tracking"),
    )


@dataclass(frozen=True)
class ConsentEvent:
    """One audited change (only actual changes are recorded)."""

    subject_id: str
    category: str
    granted: bool
    previous: bool
    at: datetime
    source: str = ""
    policy_version: str = ""


@dataclass
class ConsentRecord:
    subject_id: str
    choices: dict[str, bool]
    updated_at: datetime
    policy_version: str = ""
    source: str = ""


@dataclass(frozen=True)
class ConsentState:
    """A subject's effective choices plus cookie (de)serialization."""

    subject_id: str
    choices: dict[str, bool]
    updated_at: datetime
    policy_version: str = ""

    def granted(self, category: str) -> bool:
        return bool(self.choices.get(category.strip().lower(), False))

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": COOKIE_FORMAT_VERSION,
            "subject": self.subject_id,
            "choices": dict(sorted(self.choices.items())),
            "updated_at": self.updated_at.isoformat(),
            "policy_version": self.policy_version,
        }

    def to_cookie(self) -> str:
        """URL-safe base64 JSON, suitable as a cookie value. Unsigned --
        treat it as a client claim, not proof (see README limits)."""
        raw = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ConsentState:
        try:
            if int(data["v"]) != COOKIE_FORMAT_VERSION:
                raise InvalidCookieStateError(f"unsupported cookie format version: {data['v']!r}")
            subject = data["subject"]
            choices_raw = data["choices"]
            updated = datetime.fromisoformat(str(data["updated_at"]))
        except InvalidCookieStateError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidCookieStateError(f"malformed consent state: {exc}") from None
        if not isinstance(subject, str) or not subject:
            raise InvalidCookieStateError("consent state subject must be a non-empty string")
        if not isinstance(choices_raw, Mapping) or not all(
            isinstance(k, str) and isinstance(v, bool) for k, v in choices_raw.items()
        ):
            raise InvalidCookieStateError("consent choices must map category names to booleans")
        if updated.tzinfo is None:
            raise InvalidCookieStateError("consent updated_at must be timezone-aware")
        return cls(
            subject_id=subject,
            choices={k.strip().lower(): v for k, v in choices_raw.items()},
            updated_at=updated,
            policy_version=str(data.get("policy_version", "")),
        )

    @classmethod
    def from_cookie(cls, value: str) -> ConsentState:
        if not isinstance(value, str) or not value.strip():
            raise InvalidCookieStateError("cookie value is missing or empty")
        padded = value.strip() + "=" * (-len(value.strip()) % 4)
        try:
            raw = base64.urlsafe_b64decode(padded.encode("ascii"))
            data = json.loads(raw.decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
            raise InvalidCookieStateError(f"unparseable cookie consent value: {exc}") from None
        if not isinstance(data, dict):
            raise InvalidCookieStateError("cookie consent value is not a JSON object")
        return cls.from_dict(data)


class ConsentManager:
    """In-memory consent records + append-only audit history, per subject."""

    def __init__(
        self,
        categories: Iterable[ConsentCategory] | None = None,
        *,
        clock: Clock | None = None,
        policy_version: str = "",
    ) -> None:
        self._clock = clock or _utcnow
        self.policy_version = policy_version
        self._categories: dict[str, ConsentCategory] = {}
        for category in categories if categories is not None else default_categories():
            self.register_category(category)
        if not any(c.necessary for c in self._categories.values()):
            raise InvalidConsentError("at least one necessary category is required")
        self._records: dict[str, ConsentRecord] = {}
        self._history: list[ConsentEvent] = []

    # -- categories ---------------------------------------------------------
    def register_category(self, category: ConsentCategory) -> ConsentCategory:
        if category.name in self._categories:
            raise InvalidConsentError(f"category already registered: {category.name!r}")
        self._categories[category.name] = category
        return category

    def categories(self) -> list[ConsentCategory]:
        return list(self._categories.values())

    def category(self, name: str) -> ConsentCategory:
        key = name.strip().lower() if isinstance(name, str) else name
        try:
            return self._categories[key]  # type: ignore[index]
        except KeyError:
            raise UnknownCategoryError(name) from None

    # -- reading ------------------------------------------------------------
    def _defaults(self) -> dict[str, bool]:
        return {name: cat.necessary for name, cat in self._categories.items()}

    def state(self, subject_id: str) -> ConsentState:
        """Effective choices; unknown subjects get opt-in defaults."""
        record = self._records.get(subject_id)
        if record is None:
            return ConsentState(
                subject_id=subject_id,
                choices=self._defaults(),
                updated_at=require_aware(self._clock()),
                policy_version=self.policy_version,
            )
        choices = self._defaults()
        choices.update(record.choices)
        for name, cat in self._categories.items():
            if cat.necessary:
                choices[name] = True
        return ConsentState(
            subject_id=subject_id,
            choices=choices,
            updated_at=record.updated_at,
            policy_version=record.policy_version,
        )

    def has_consent(self, subject_id: str, category: str) -> bool:
        self.category(category)  # unknown categories are an error, not False
        return self.state(subject_id).granted(category)

    def history(self, subject_id: str | None = None) -> list[ConsentEvent]:
        if subject_id is None:
            return list(self._history)
        return [e for e in self._history if e.subject_id == subject_id]

    # -- writing ------------------------------------------------------------
    def set_choices(
        self,
        subject_id: str,
        choices: Mapping[str, bool],
        *,
        source: str = "",
    ) -> ConsentState:
        """Apply choices; necessary categories cannot be turned off, unknown
        categories are refused, and only actual changes enter the audit log.
        Validation happens before anything is written."""
        if not isinstance(subject_id, str) or not subject_id:
            raise InvalidConsentError(f"subject_id must be a non-empty string, got {subject_id!r}")
        normalized: dict[str, bool] = {}
        for name, granted in choices.items():
            category = self.category(name)
            if not isinstance(granted, bool):
                raise InvalidConsentError(f"choice for {category.name!r} must be a bool")
            if category.necessary and not granted:
                raise InvalidConsentError(f"category {category.name!r} is necessary and always on")
            normalized[category.name] = granted
        now = require_aware(self._clock())
        before = self.state(subject_id).choices
        merged = dict(before)
        merged.update(normalized)
        for name, granted in normalized.items():
            if before.get(name) != granted:
                self._history.append(
                    ConsentEvent(
                        subject_id=subject_id,
                        category=name,
                        granted=granted,
                        previous=bool(before.get(name, False)),
                        at=now,
                        source=source,
                        policy_version=self.policy_version,
                    )
                )
        self._records[subject_id] = ConsentRecord(
            subject_id=subject_id,
            choices=merged,
            updated_at=now,
            policy_version=self.policy_version,
            source=source,
        )
        return self.state(subject_id)

    def grant(self, subject_id: str, categories: str | Iterable[str], *, source: str = ""):
        names = [categories] if isinstance(categories, str) else list(categories)
        return self.set_choices(subject_id, {name: True for name in names}, source=source)

    def withdraw(self, subject_id: str, categories: str | Iterable[str], *, source: str = ""):
        names = [categories] if isinstance(categories, str) else list(categories)
        return self.set_choices(subject_id, {name: False for name in names}, source=source)

    def grant_all(self, subject_id: str, *, source: str = "") -> ConsentState:
        return self.set_choices(
            subject_id, {name: True for name in self._categories}, source=source
        )

    def withdraw_all_optional(self, subject_id: str, *, source: str = "") -> ConsentState:
        return self.set_choices(
            subject_id,
            {name: cat.necessary for name, cat in self._categories.items()},
            source=source,
        )

    # -- cookie state ---------------------------------------------------------
    def cookie_value(self, subject_id: str) -> str:
        return self.state(subject_id).to_cookie()

    def apply_cookie(self, value: str, *, source: str = "cookie") -> ConsentState:
        """Parse a cookie value, validate it against the registered
        categories (unknown category or necessary-off is refused), and store
        it as the subject's record."""
        parsed = ConsentState.from_cookie(value)
        for name, granted in parsed.choices.items():
            category = self.category(name)
            if category.necessary and not granted:
                raise InvalidCookieStateError(
                    f"cookie turns off necessary category {category.name!r}"
                )
        return self.set_choices(parsed.subject_id, parsed.choices, source=source)
