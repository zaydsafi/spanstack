"""Markup (safe strings), HTML escaping and the built-in filter set."""

from __future__ import annotations

import html
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any
from urllib.parse import quote_plus
from urllib.parse import urlencode as _urlencode_mapping


class Markup(str):
    """A string known to be safe HTML; autoescaping leaves it untouched."""

    __slots__ = ()

    def __html__(self) -> str:
        return str(self)


def escape(value: Any) -> Markup:
    """HTML-escape ``value`` (``&<>"'``) and mark the result safe."""
    if isinstance(value, Markup):
        return value
    return Markup(html.escape("" if value is None else str(value), quote=True))


class _Undefined:
    """Sentinel for missing variables: renders empty, is falsy, len 0."""

    _instance: _Undefined | None = None

    def __new__(cls) -> _Undefined:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        return False

    def __str__(self) -> str:
        return ""

    def __repr__(self) -> str:
        return "Undefined"

    def __len__(self) -> int:
        return 0

    def __iter__(self):  # noqa: ANN204 - iterator of nothing
        return iter(())

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Undefined)

    def __hash__(self) -> int:
        return hash(_Undefined)


UNDEFINED = _Undefined()


def _text(value: Any) -> str:
    if value is UNDEFINED or value is None:
        return ""
    return str(value)


def _seq(value: Any) -> list[Any]:
    if value is UNDEFINED or value is None:
        return []
    if isinstance(value, Mapping):
        return list(value.keys())
    return list(value)


def _filter_default(value: Any, default_value: Any = "", boolean: bool = False) -> Any:
    if value is UNDEFINED or (boolean and not value):
        return default_value
    return value


def _filter_join(value: Any, separator: str = "") -> str:
    return str(separator).join(_text(item) for item in _seq(value))


def _filter_date(value: Any, fmt: str = "%Y-%m-%d") -> str:
    if value is UNDEFINED or value is None:
        return ""
    moment: date | datetime
    if isinstance(value, (date, datetime)):
        moment = value
    elif isinstance(value, str):
        text = value.strip()
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            try:
                moment = date.fromisoformat(text)
            except ValueError:
                raise ValueError(f"date filter: cannot parse {value!r}") from None
    else:
        raise ValueError(f"date filter: unsupported value {value!r}")
    return moment.strftime(fmt)


def _filter_first(value: Any) -> Any:
    items = _seq(value) if not isinstance(value, str) else list(value)
    return items[0] if items else UNDEFINED


def _filter_last(value: Any) -> Any:
    items = _seq(value) if not isinstance(value, str) else list(value)
    return items[-1] if items else UNDEFINED


def _filter_reverse(value: Any) -> Any:
    if isinstance(value, str):
        return value[::-1]
    return list(reversed(_seq(value)))


def _filter_round(value: Any, precision: int = 0) -> float:
    return round(float(value), int(precision))


def _filter_truncate(value: Any, length: int = 255, end: str = "...") -> str:
    text = _text(value)
    length = int(length)
    if len(text) <= length:
        return text
    return text[: max(0, length - len(end))] + end


def _filter_urlencode(value: Any) -> str:
    if isinstance(value, Mapping):
        return _urlencode_mapping({str(k): _text(v) for k, v in value.items()})
    return quote_plus(_text(value))


def _filter_length(value: Any) -> int:
    if value is UNDEFINED or value is None:
        return 0
    return len(value)


FILTERS: dict[str, Callable[..., Any]] = {
    "upper": lambda v: _text(v).upper(),
    "lower": lambda v: _text(v).lower(),
    "title": lambda v: _text(v).title(),
    "capitalize": lambda v: _text(v).capitalize(),
    "length": _filter_length,
    "count": _filter_length,
    "default": _filter_default,
    "d": _filter_default,
    "join": _filter_join,
    "escape": escape,
    "e": escape,
    "safe": lambda v: Markup(_text(v)),
    "trim": lambda v: _text(v).strip(),
    "strip": lambda v: _text(v).strip(),
    "replace": lambda v, old, new: _text(v).replace(str(old), str(new)),
    "date": _filter_date,
    "first": _filter_first,
    "last": _filter_last,
    "reverse": _filter_reverse,
    "sort": lambda v: sorted(_seq(v)),
    "round": _filter_round,
    "truncate": _filter_truncate,
    "urlencode": _filter_urlencode,
}
