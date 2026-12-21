"""Model fields: declaration, casting to/from database values, ULIDs.

Casting rules (python <-> database):
    bool stays bool (SQLite/MySQL dialects adapt it to 0/1; PostgreSQL
    needs a real boolean), Decimal <-> str, date/datetime <-> ISO-8601 str,
    dict/list <-> JSON str, UUID <-> str, ULID <-> 26-char str.

Fields are descriptors: ``instance.name`` reads the stored value and
``instance.name = x`` casts ``x`` before storing it.  Class access
(``Author.name``) returns the field itself.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
import uuid as _uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from spanstack_orm.errors import OrmError

__all__ = [
    "MISSING",
    "BigIntegerField",
    "BinaryField",
    "BooleanField",
    "DateField",
    "DateTimeField",
    "DecimalField",
    "Field",
    "FloatField",
    "IntegerField",
    "JsonField",
    "StringField",
    "TextField",
    "UlidField",
    "UuidField",
    "ulid",
]


class _Missing:
    _instance: _Missing | None = None

    def __new__(cls) -> _Missing:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()

# ---------------------------------------------------------------------------
# ULID (26-char Crockford base32, 48-bit ms timestamp + 80-bit randomness)
# ---------------------------------------------------------------------------

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ulid_lock = threading.Lock()
_ulid_last_ms = 0
_ulid_last_rand = 0


def ulid() -> str:
    """Return a new ULID string.  Monotonic within the same millisecond."""
    global _ulid_last_ms, _ulid_last_rand
    with _ulid_lock:
        ms = int(time.time() * 1000)
        if ms == _ulid_last_ms:
            rand = _ulid_last_rand + 1
            if rand >= 1 << 80:  # pragma: no cover - practically unreachable
                ms += 1
                rand = secrets.randbits(80)
        else:
            rand = secrets.randbits(80)
        _ulid_last_ms, _ulid_last_rand = ms, rand
    value = (ms << 80) | rand
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


# ---------------------------------------------------------------------------
# Fields
# ---------------------------------------------------------------------------


class Field:
    """Base field.  Keyword arguments shared by every concrete field.

    ``nullable`` defaults to ``False`` (primary keys included; an
    auto-increment key is simply omitted from INSERTs while unset).
    ``default`` may be a value or a zero-argument callable.
    ``references`` is an optional ``(table, column)`` foreign-key target
    used by ``Model.create_table()``.
    """

    #: Blueprint method name on spanstack-database's TableBlueprint.
    blueprint_method = "string"
    #: SQL type family used by Model.create_table()'s own DDL.
    sql_kind = "text"

    def __init__(
        self,
        *,
        primary_key: bool = False,
        auto_increment: bool = False,
        nullable: bool = False,
        default: Any = MISSING,
        unique: bool = False,
        index: bool = False,
        choices: Any = None,
        column: str | None = None,
        references: tuple[str, str] | None = None,
        on_delete: str | None = None,
    ) -> None:
        self.primary_key = primary_key
        self.auto_increment = auto_increment
        self.nullable = nullable
        self.default = default
        self.unique = unique
        self.index = index
        self.choices = list(choices) if choices is not None else None
        self.column = column  # filled from attribute name by the metaclass
        self.name: str | None = None
        self.references = references
        self.on_delete = on_delete

    # -- descriptor protocol ---------------------------------------------
    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        return obj._values.get(self.name)

    def __set__(self, obj: Any, value: Any) -> None:
        obj._values[self.name] = self.cast(value)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name!r}>"

    # -- defaults ---------------------------------------------------------
    def default_value(self) -> Any:
        if self.default is MISSING:
            return None
        value = self.default() if callable(self.default) else self.default
        return self.cast(value)

    # -- casting ----------------------------------------------------------
    def cast(self, value: Any) -> Any:
        """Normalize a python-side value (assignment / mass assignment)."""
        if value is None:
            return None
        value = self._cast(value)
        if self.choices is not None and value not in self.choices:
            raise OrmError(
                f"{value!r} is not a valid choice for {self.name or 'field'} "
                f"(choices: {self.choices!r})"
            )
        return value

    def _cast(self, value: Any) -> Any:
        return value

    def to_db(self, value: Any) -> Any:
        if value is None:
            return None
        return self._to_db(self.cast(value))

    def _to_db(self, value: Any) -> Any:
        return value

    def from_db(self, value: Any) -> Any:
        if value is None:
            return None
        return self._from_db(value)

    def _from_db(self, value: Any) -> Any:
        return self._cast(value)


class IntegerField(Field):
    blueprint_method = "integer"
    sql_kind = "integer"

    def _cast(self, value: Any) -> int:
        if isinstance(value, bool):
            return int(value)
        return int(value)


class BigIntegerField(IntegerField):
    blueprint_method = "bigint"
    sql_kind = "bigint"


class StringField(Field):
    blueprint_method = "string"
    sql_kind = "varchar"

    def __init__(self, max_length: int = 255, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.max_length = max_length

    def _cast(self, value: Any) -> str:
        return value if isinstance(value, str) else str(value)


class TextField(StringField):
    blueprint_method = "text"
    sql_kind = "text"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.pop("max_length", None)
        super().__init__(**kwargs)


class BooleanField(Field):
    blueprint_method = "boolean"
    sql_kind = "boolean"

    def _cast(self, value: Any) -> bool:
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)

    def _to_db(self, value: bool) -> bool:
        # PostgreSQL BOOLEAN rejects smallint params; SQLite/MySQL dialect
        # adapt_value converts bool -> 0/1 at bind time.
        return bool(value)


class FloatField(Field):
    blueprint_method = "float_"
    sql_kind = "float"

    def _cast(self, value: Any) -> float:
        return float(value)


class DecimalField(Field):
    blueprint_method = "decimal"
    sql_kind = "decimal"

    def __init__(self, max_digits: int = 10, decimal_places: int = 2, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.max_digits = max_digits
        self.decimal_places = decimal_places

    def _cast(self, value: Any) -> Decimal:
        return value if isinstance(value, Decimal) else Decimal(str(value))

    def _to_db(self, value: Decimal) -> str:
        return str(value)


class DateField(Field):
    blueprint_method = "date"
    sql_kind = "date"

    def _cast(self, value: Any) -> date:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value)[:10])

    def _to_db(self, value: date) -> str:
        return value.isoformat()


class DateTimeField(Field):
    blueprint_method = "datetime"
    sql_kind = "datetime"

    def _cast(self, value: Any) -> datetime:
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day)
        text = str(value).strip().replace("Z", "+00:00")
        return datetime.fromisoformat(text)

    def _to_db(self, value: datetime) -> str:
        return value.isoformat(sep=" ")


class JsonField(Field):
    blueprint_method = "json_"
    sql_kind = "json"

    def _cast(self, value: Any) -> Any:
        if isinstance(value, str):
            try:
                return json.loads(value)
            except ValueError:
                return value
        return value

    def _to_db(self, value: Any) -> str:
        return json.dumps(value)


class UuidField(Field):
    blueprint_method = "uuid"
    sql_kind = "uuid"

    def __init__(self, **kwargs: Any) -> None:
        if kwargs.get("primary_key") and "default" not in kwargs:
            kwargs["default"] = _uuid.uuid4
        super().__init__(**kwargs)

    def _cast(self, value: Any) -> _uuid.UUID:
        return value if isinstance(value, _uuid.UUID) else _uuid.UUID(str(value))

    def _to_db(self, value: _uuid.UUID) -> str:
        return str(value)


class UlidField(StringField):
    blueprint_method = "string"
    sql_kind = "varchar"

    def __init__(self, **kwargs: Any) -> None:
        if kwargs.get("primary_key") and "default" not in kwargs:
            kwargs["default"] = ulid
        super().__init__(max_length=26, **kwargs)

    def _cast(self, value: Any) -> str:
        text = str(value).upper()
        if len(text) != 26 or any(c not in _CROCKFORD for c in text):
            raise OrmError(f"{value!r} is not a valid ULID")
        return text


class BinaryField(Field):
    blueprint_method = "binary"
    sql_kind = "binary"

    def _cast(self, value: Any) -> bytes:
        if isinstance(value, bytes):
            return value
        if isinstance(value, (bytearray, memoryview)):
            return bytes(value)
        return str(value).encode()
