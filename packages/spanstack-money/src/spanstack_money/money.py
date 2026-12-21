"""Immutable Decimal Money type.

Amounts are stored exactly as given (no silent rounding); call
:meth:`Money.quantize` to round to the currency's minor units.
Floats are rejected on purpose: binary floats cannot represent most
decimal amounts, so pass ``str``, ``int`` or ``Decimal``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from functools import total_ordering
from typing import Any

from .currency import Currency, get_currency
from .errors import CurrencyMismatchError, InvalidMoneyError

AmountLike = Decimal | int | str
Scalar = Decimal | int | str

_PARSE_RE = re.compile(r"^\s*(?:([A-Za-z]{3})\s*)?([+-]?\d+(?:\.\d+)?)\s*([A-Za-z]{3})?\s*$")


def _to_decimal(value: AmountLike, what: str = "amount") -> Decimal:
    if isinstance(value, (bool, float)):
        raise InvalidMoneyError(f"{what} must be Decimal/int/str, not {type(value).__name__}")
    try:
        result = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        raise InvalidMoneyError(f"invalid {what}: {value!r}") from None
    if not result.is_finite():
        raise InvalidMoneyError(f"{what} must be finite, got {value!r}")
    return result


@total_ordering
@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str  # ISO code, normalized to upper case

    def __init__(self, amount: AmountLike, currency: str | Currency = "USD") -> None:
        object.__setattr__(self, "amount", _to_decimal(amount))
        object.__setattr__(self, "currency", get_currency(currency).code)

    # -- constructors -----------------------------------------------------
    @classmethod
    def zero(cls, currency: str | Currency = "USD") -> Money:
        return cls(Decimal(0), currency)

    @classmethod
    def from_minor(cls, minor: int, currency: str | Currency = "USD") -> Money:
        """Build from integer minor units, e.g. 1234 USD -> 12.34 USD."""
        if isinstance(minor, bool) or not isinstance(minor, int):
            raise InvalidMoneyError("minor units must be an int")
        cur = get_currency(currency)
        return cls(Decimal(minor).scaleb(-cur.minor_units), cur.code)

    @classmethod
    def parse(cls, text: str, default_currency: str | Currency | None = None) -> Money:
        """Parse ``'USD 12.34'``, ``'12.34 USD'`` or (with a default) ``'12.34'``."""
        match = _PARSE_RE.match(text or "")
        if not match:
            raise InvalidMoneyError(f"cannot parse money: {text!r}")
        code = match.group(1) or match.group(3) or default_currency
        if code is None:
            raise InvalidMoneyError(f"no currency in {text!r} and no default given")
        if match.group(1) and match.group(3):
            raise InvalidMoneyError(f"currency given twice in {text!r}")
        return cls(match.group(2), code)

    # -- properties -------------------------------------------------------
    @property
    def currency_info(self) -> Currency:
        return get_currency(self.currency)

    @property
    def is_zero(self) -> bool:
        return self.amount == 0

    @property
    def is_positive(self) -> bool:
        return self.amount > 0

    @property
    def is_negative(self) -> bool:
        return self.amount < 0

    def quantize(self, rounding: str = ROUND_HALF_EVEN) -> Money:
        """Round to the currency's minor units using a decimal rounding mode."""
        quantum = Decimal(1).scaleb(-self.currency_info.minor_units)
        return Money(self.amount.quantize(quantum, rounding=rounding), self.currency)

    @property
    def minor_units(self) -> int:
        """Integer minor units after quantizing (banker's rounding)."""
        scaled = self.quantize().amount.scaleb(self.currency_info.minor_units)
        return int(scaled)

    def percentage(self, percent: Scalar, rounding: str = ROUND_HALF_EVEN) -> Money:
        """``Money('200','USD').percentage(15)`` -> 30.00 USD (quantized)."""
        pct = _to_decimal(percent, "percent")
        return Money(self.amount * pct / Decimal(100), self.currency).quantize(rounding)

    # -- allocation -------------------------------------------------------
    def allocate(self, ratios: list[int | Decimal | str]) -> list[Money]:
        """Split by ratios, distributing remainder minor units to early shares.

        The parts always sum exactly to the (quantized) total.
        """
        if not ratios:
            raise InvalidMoneyError("allocate needs at least one ratio")
        weights = [_to_decimal(r, "ratio") for r in ratios]
        if any(w < 0 for w in weights) or sum(weights) == 0:
            raise InvalidMoneyError("ratios must be non-negative and not all zero")
        total_minor = self.minor_units
        sign = -1 if total_minor < 0 else 1
        remaining = abs(total_minor)
        weight_sum = sum(weights)
        shares: list[int] = []
        for weight in weights:
            share = int(
                (Decimal(remaining) * weight / weight_sum).to_integral_value(rounding="ROUND_FLOOR")
            )
            shares.append(share)
        leftover = remaining - sum(shares)
        # Hand leftover minor units to the largest fractional remainders first.
        order = sorted(
            range(len(weights)),
            key=lambda i: (Decimal(remaining) * weights[i] / weight_sum) % 1,
            reverse=True,
        )
        for i in order[:leftover]:
            shares[i] += 1
        return [Money.from_minor(sign * s, self.currency) for s in shares]

    def split(self, parts: int) -> list[Money]:
        """Split into ``parts`` near-equal shares preserving the total."""
        if isinstance(parts, bool) or not isinstance(parts, int) or parts < 1:
            raise InvalidMoneyError("parts must be a positive int")
        return self.allocate([1] * parts)

    # -- arithmetic -------------------------------------------------------
    def _check(self, other: Money) -> None:
        if self.currency != other.currency:
            raise CurrencyMismatchError(
                f"cannot combine {self.currency} with {other.currency}; convert first"
            )

    def __add__(self, other: Any) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        self._check(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: Any) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        self._check(other)
        return Money(self.amount - other.amount, self.currency)

    def __mul__(self, scalar: Any) -> Money:
        if isinstance(scalar, Money):
            return NotImplemented
        return Money(self.amount * _to_decimal(scalar, "multiplier"), self.currency)

    __rmul__ = __mul__

    def __truediv__(self, other: Any) -> Money | Decimal:
        if isinstance(other, Money):
            self._check(other)
            if other.amount == 0:
                raise InvalidMoneyError("division by zero money")
            return self.amount / other.amount
        divisor = _to_decimal(other, "divisor")
        if divisor == 0:
            raise InvalidMoneyError("division by zero")
        return Money(self.amount / divisor, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.amount, self.currency)

    def __abs__(self) -> Money:
        return Money(abs(self.amount), self.currency)

    def __bool__(self) -> bool:
        return self.amount != 0

    # -- comparison -------------------------------------------------------
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        return self.currency == other.currency and self.amount == other.amount

    def __lt__(self, other: Any) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check(other)
        return self.amount < other.amount

    def __hash__(self) -> int:
        return hash((self.amount, self.currency))

    def __repr__(self) -> str:
        return f"Money({str(self.amount)!r}, {self.currency!r})"

    def __str__(self) -> str:
        return f"{self.quantize().amount} {self.currency}"

    # -- serialization ----------------------------------------------------
    def to_dict(self) -> dict[str, str]:
        return {"amount": str(self.amount), "currency": self.currency}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Money:
        try:
            return cls(data["amount"], data["currency"])
        except (KeyError, TypeError) as exc:
            raise InvalidMoneyError(f"invalid money dict: {data!r}") from exc

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_json(cls, text: str) -> Money:
        try:
            data = json.loads(text)
        except (ValueError, TypeError) as exc:
            raise InvalidMoneyError(f"invalid money JSON: {text!r}") from exc
        if not isinstance(data, dict):
            raise InvalidMoneyError(f"invalid money JSON: {text!r}")
        return cls.from_dict(data)
