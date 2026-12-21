# spanstack-money: Decimal Money, registry, formatting, FX, JSON.
import json
import operator
from dataclasses import FrozenInstanceError
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

import pytest

from spanstack_money import (
    Currency,
    CurrencyMismatchError,
    InvalidMoneyError,
    Money,
    RateNotFoundError,
    StaticRateProvider,
    UnknownCurrencyError,
    convert,
    format_money,
    get_currency,
    is_known_currency,
    list_currencies,
    register_currency,
    supported_locales,
)


def test_construct_and_normalize_currency():
    m = Money("12.34", "usd")
    assert m.amount == Decimal("12.34") and m.currency == "USD"
    assert Money(5, "AFN").amount == Decimal(5)
    assert Money(Decimal("1.5"), get_currency("EUR")).currency == "EUR"


def test_float_and_bool_rejected():
    with pytest.raises(InvalidMoneyError):
        Money(1.5, "USD")
    with pytest.raises(InvalidMoneyError):
        Money(True, "USD")
    with pytest.raises(InvalidMoneyError):
        Money("not-a-number", "USD")
    with pytest.raises(InvalidMoneyError):
        Money("NaN", "USD")


def test_immutable():
    m = Money("1", "USD")
    with pytest.raises(FrozenInstanceError):
        m.amount = Decimal(2)  # type: ignore[misc]


def test_unknown_currency():
    with pytest.raises(UnknownCurrencyError):
        Money("1", "XXX")
    assert not is_known_currency("XXX") and is_known_currency("afn")


def test_registry_contents():
    codes = {c.code for c in list_currencies()}
    assert {"AFN", "USD", "EUR", "GBP", "INR", "PKR", "AED"} <= codes
    assert get_currency("AFN").symbol == "؋"
    assert get_currency("JPY").minor_units == 0
    assert get_currency("KWD").minor_units == 3


def test_register_custom_currency():
    register_currency(Currency("XTS", "Test currency", 2, "T"))
    assert Money("1.23", "XTS").minor_units == 123
    with pytest.raises(InvalidMoneyError):
        register_currency(Currency("XTS", "Again", 2, "T"))


def test_add_sub_same_currency():
    assert Money("1.20", "USD") + Money("2.30", "USD") == Money("3.50", "USD")
    assert Money("5", "AFN") - Money("2", "AFN") == Money("3", "AFN")
    assert -Money("5", "USD") == Money("-5", "USD")
    assert abs(Money("-5", "USD")) == Money("5", "USD")


def test_mixed_currency_rejected():
    with pytest.raises(CurrencyMismatchError):
        Money("1", "USD") + Money("1", "EUR")
    with pytest.raises(CurrencyMismatchError):
        operator.lt(Money("1", "USD"), Money("1", "AFN"))
    assert Money("1", "USD") != Money("1", "EUR")


def test_scalar_mul_div_and_ratio():
    assert Money("10", "USD") * 3 == Money("30", "USD")
    assert 2 * Money("1.50", "USD") == Money("3.00", "USD")
    assert Money("10", "USD") / 4 == Money("2.5", "USD")
    assert Money("10", "USD") / Money("4", "USD") == Decimal("2.5")
    with pytest.raises(InvalidMoneyError):
        Money("10", "USD") / 0


def test_comparison_and_hash():
    assert Money("1", "USD") < Money("2", "USD") <= Money("2", "USD")
    assert Money("2", "USD") > Money("1", "USD")
    assert len({Money("1.0", "USD"), Money("1.00", "USD")}) == 1
    assert min([Money("3", "USD"), Money("1", "USD")]) == Money("1", "USD")
    assert not Money.zero("USD") and Money("0.01", "USD")


def test_quantize_rounding_modes():
    assert Money("1.005", "USD").quantize() == Money("1.00", "USD")  # half-even
    assert Money("1.005", "USD").quantize(ROUND_HALF_UP) == Money("1.01", "USD")
    assert Money("1.009", "USD").quantize(ROUND_DOWN) == Money("1.00", "USD")
    assert Money("123.6", "JPY").quantize() == Money("124", "JPY")
    assert Money("1.2345", "KWD").quantize(ROUND_HALF_UP) == Money("1.235", "KWD")


def test_minor_units_round_trip():
    assert Money("12.34", "USD").minor_units == 1234
    assert Money.from_minor(1234, "USD") == Money("12.34", "USD")
    assert Money.from_minor(-500, "AFN") == Money("-5.00", "AFN")
    assert Money.from_minor(500, "JPY") == Money("500", "JPY")
    with pytest.raises(InvalidMoneyError):
        Money.from_minor(1.5, "USD")  # type: ignore[arg-type]


def test_allocate_preserves_total():
    parts = Money("10.00", "USD").allocate([1, 1, 1])
    assert sum(p.amount for p in parts) == Decimal("10.00")
    assert [str(p.amount) for p in parts] == ["3.34", "3.33", "3.33"]
    parts = Money("100", "AFN").allocate([70, 30])
    assert parts == [Money("70", "AFN"), Money("30", "AFN")]
    parts = Money("0.05", "USD").allocate([1, 1])
    assert sum(p.minor_units for p in parts) == 5
    neg = Money("-10.00", "USD").allocate([1, 1, 1])
    assert sum(p.amount for p in neg) == Decimal("-10.00")


def test_allocate_invalid():
    with pytest.raises(InvalidMoneyError):
        Money("10", "USD").allocate([])
    with pytest.raises(InvalidMoneyError):
        Money("10", "USD").allocate([0, 0])
    with pytest.raises(InvalidMoneyError):
        Money("10", "USD").allocate([1, -1])


def test_split():
    parts = Money("10.00", "USD").split(3)
    assert len(parts) == 3 and sum(p.amount for p in parts) == Decimal("10.00")
    with pytest.raises(InvalidMoneyError):
        Money("10", "USD").split(0)


def test_percentage():
    assert Money("200", "USD").percentage(15) == Money("30.00", "USD")
    assert Money("99.99", "USD").percentage("8.5") == Money("8.50", "USD")
    assert Money("1000", "AFN").percentage(0) == Money("0", "AFN")


def test_parse():
    assert Money.parse("USD 12.34") == Money("12.34", "USD")
    assert Money.parse("12.34 afn") == Money("12.34", "AFN")
    assert Money.parse("-5", default_currency="EUR") == Money("-5", "EUR")
    with pytest.raises(InvalidMoneyError):
        Money.parse("12.34")
    with pytest.raises(InvalidMoneyError):
        Money.parse("hello")


def test_format_en():
    assert format_money(Money("1234.5", "USD")) == "$1,234.50"
    assert format_money(Money("-1234.5", "USD")) == "-$1,234.50"
    assert format_money(Money("1000000", "EUR")) == "€1,000,000.00"
    assert format_money(Money("500", "JPY")) == "¥500"
    assert format_money(Money("1234.5", "USD"), show_code=True) == "1,234.50 USD"
    assert format_money(Money("99", "PKR")) == "Rs 99.00"


def test_format_fa_ps_digit_shaping():
    fa = format_money(Money("1234.5", "AFN"), locale="fa")
    assert fa == "۱٬۲۳۴٫۵۰ ؋"
    ps = format_money(Money("1234.5", "AFN"), locale="ps")
    assert ps == "۱٬۲۳۴٫۵۰ ؋"
    assert format_money(Money("100", "USD"), locale="fa-AF") == "۱۰۰٫۰۰ $"
    assert format_money(Money("-5", "AFN"), locale="ps") == "-۵٫۰۰ ؋"


def test_format_bad_locale():
    with pytest.raises(InvalidMoneyError):
        format_money(Money("1", "USD"), locale="xx")


def test_static_provider_and_convert():
    fx = StaticRateProvider({("USD", "AFN"): "71.50", "EUR/USD": "1.10"})
    assert fx.get_rate("USD", "AFN") == Decimal("71.50")
    assert convert(Money("10", "USD"), "AFN", fx) == Money("715.00", "AFN")
    assert convert(Money("715", "AFN"), "USD", fx) == Money("10.00", "USD")  # inverse
    assert convert(Money("10", "EUR"), "USD", fx) == Money("11.00", "USD")
    assert convert(Money("10", "USD"), "USD", fx) == Money("10.00", "USD")


def test_convert_missing_rate_and_bad_rate():
    fx = StaticRateProvider()
    with pytest.raises(RateNotFoundError):
        convert(Money("10", "USD"), "AFN", fx)
    with pytest.raises(InvalidMoneyError):
        StaticRateProvider({("USD", "AFN"): "0"})
    fx.set_rate("USD", "AFN", "70")
    assert convert(Money("2", "USD"), "AFN", fx) == Money("140.00", "AFN")


def test_json_round_trip():
    m = Money("1234.56", "AFN")
    assert Money.from_json(m.to_json()) == m
    assert json.loads(m.to_json()) == {"amount": "1234.56", "currency": "AFN"}
    assert Money.from_dict(m.to_dict()) == m
    with pytest.raises(InvalidMoneyError):
        Money.from_json('{"amount": "1"}')
    with pytest.raises(InvalidMoneyError):
        Money.from_json("not json")


def test_str_repr():
    assert str(Money("12.3", "USD")) == "12.30 USD"
    assert repr(Money("12.30", "USD")) == "Money('12.30', 'USD')"


def test_registry_is_global_major_currencies():
    currencies = list_currencies()
    # 67 built-ins; >= because test_register_custom_currency adds XTS.
    assert len(currencies) >= 40
    codes = {c.code for c in currencies}
    assert {
        "AFN",
        "USD",
        "EUR",
        "GBP",
        "JPY",
        "CNY",
        "CHF",
        "CAD",
        "AUD",
        "NZD",
        "HKD",
        "SGD",
        "KRW",
        "INR",
        "BRL",
        "MXN",
        "ZAR",
        "NGN",
        "RUB",
        "PLN",
        "SEK",
        "TRY",
        "AED",
        "SAR",
        "THB",
        "IDR",
        "PHP",
    } <= codes
    # Every built-in has a symbol and ISO-style minor units.
    assert all(c.symbol and 0 <= c.minor_units <= 3 for c in currencies)


def test_currency_decimal_places():
    for code in ("JPY", "KRW", "VND", "CLP", "ISK", "IRR"):
        assert get_currency(code).minor_units == 0, code
    for code in ("KWD", "BHD", "OMR", "JOD", "IQD"):
        assert get_currency(code).minor_units == 3, code
    assert get_currency("AFN").minor_units == 2
    assert Money("12345.6", "KRW").quantize() == Money("12346", "KRW")
    assert Money.from_minor(1234567, "BHD") == Money("1234.567", "BHD")
    assert format_money(Money("1234.567", "KWD"), show_code=True) == "1,234.567 KWD"


def test_supported_locales_are_the_14():
    assert supported_locales() == [
        "ar",
        "de",
        "en",
        "es",
        "fa",
        "fr",
        "hi",
        "ja",
        "ps",
        "pt",
        "ru",
        "tr",
        "ur",
        "zh",
    ]


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en", "$1,234,567.89"),
        ("es", "1.234.567,89 $"),
        ("fr", "1\u202f234\u202f567,89 $"),
        ("de", "1.234.567,89 $"),
        ("pt", "$1.234.567,89"),
        ("ru", "1\u00a0234\u00a0567,89 $"),
        ("ar", "١٬٢٣٤٬٥٦٧٫٨٩ $"),
        ("ur", "۱۲٬۳۴٬۵۶۷٫۸۹ $"),  # lakh grouping
        ("hi", "$12,34,567.89"),  # lakh grouping, Latin digits
        ("zh", "$1,234,567.89"),
        ("ja", "$1,234,567.89"),
        ("tr", "$1.234.567,89"),
        ("fa", "۱٬۲۳۴٬۵۶۷٫۸۹ $"),
        ("ps", "۱٬۲۳۴٬۵۶۷٫۸۹ $"),
    ],
)
def test_format_all_locales(locale, expected):
    assert format_money(Money("1234567.89", "USD"), locale=locale) == expected


def test_format_locale_currency_pairs():
    assert format_money(Money("1234.5", "EUR"), locale="de") == "1.234,50 €"
    assert format_money(Money("1234.5", "EUR"), locale="es") == "1.234,50 €"
    assert format_money(Money("1234.5", "EUR"), locale="fr") == "1\u202f234,50 €"
    assert format_money(Money("1234.5", "BRL"), locale="pt") == "R$ 1.234,50"
    assert format_money(Money("1234.5", "TRY"), locale="tr") == "₺1.234,50"
    assert format_money(Money("1234567.89", "INR"), locale="hi") == "₹12,34,567.89"
    assert format_money(Money("12345", "JPY"), locale="ja") == "¥12,345"
    assert format_money(Money("1234.5", "CNY"), locale="zh") == "¥1,234.50"
    assert format_money(Money("1234.5", "AFN"), locale="ar") == "١٬٢٣٤٫٥٠ ؋"
    assert format_money(Money("-1234.5", "EUR"), locale="de") == "-1.234,50 €"
    # Region subtags fall back to the base language; show_code stays last.
    assert format_money(Money("1234.5", "EUR"), locale="de-DE") == "1.234,50 €"
    assert format_money(Money("1234.5", "EUR"), locale="de", show_code=True) == "1.234,50 EUR"
