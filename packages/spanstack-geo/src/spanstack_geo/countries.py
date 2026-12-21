"""Country / currency / language reference: a compact subset.

About 70 major countries with ISO 3166 alpha-2/alpha-3 codes, English
name, capital, ISO 4217 currency code, main language(s) as ISO 639-1
codes, and international calling code. This is a convenience subset,
not the full ISO tables:

- Unlisted countries raise :class:`UnknownCountryError` (or return
  ``None`` from :func:`find_country`) rather than guessing.
- ``capital`` is the commonly listed capital / seat of government;
  multi-capital countries are simplified (e.g. South Africa ->
  Pretoria, Switzerland -> Bern, Sri Lanka -> Colombo).
- ``languages`` lists the main official/widely used language(s) only,
  not every language spoken in the country.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import UnknownCountryError


@dataclass(frozen=True)
class Country:
    alpha2: str  # ISO 3166-1 alpha-2, e.g. "AF"
    alpha3: str  # ISO 3166-1 alpha-3, e.g. "AFG"
    name: str  # English name, e.g. "Afghanistan"
    capital: str
    currency: str  # ISO 4217 code, e.g. "AFN"
    languages: tuple[str, ...]  # ISO 639-1 codes, main language(s) first
    calling_code: str  # e.g. "+93"

    def __post_init__(self) -> None:
        object.__setattr__(self, "alpha2", self.alpha2.strip().upper())
        object.__setattr__(self, "alpha3", self.alpha3.strip().upper())
        object.__setattr__(self, "currency", self.currency.strip().upper())
        object.__setattr__(self, "languages", tuple(lang.lower() for lang in self.languages))


# alpha2, alpha3, name, capital, currency, languages, calling code.
_ROWS: tuple[tuple[str, str, str, str, str, tuple[str, ...], str], ...] = (
    ("AF", "AFG", "Afghanistan", "Kabul", "AFN", ("ps", "fa"), "+93"),
    ("US", "USA", "United States", "Washington", "USD", ("en",), "+1"),
    ("CA", "CAN", "Canada", "Ottawa", "CAD", ("en", "fr"), "+1"),
    ("MX", "MEX", "Mexico", "Mexico City", "MXN", ("es",), "+52"),
    ("BR", "BRA", "Brazil", "Brasília", "BRL", ("pt",), "+55"),
    ("AR", "ARG", "Argentina", "Buenos Aires", "ARS", ("es",), "+54"),
    ("CL", "CHL", "Chile", "Santiago", "CLP", ("es",), "+56"),
    ("CO", "COL", "Colombia", "Bogotá", "COP", ("es",), "+57"),
    ("PE", "PER", "Peru", "Lima", "PEN", ("es",), "+51"),
    ("GB", "GBR", "United Kingdom", "London", "GBP", ("en",), "+44"),
    ("IE", "IRL", "Ireland", "Dublin", "EUR", ("en", "ga"), "+353"),
    ("FR", "FRA", "France", "Paris", "EUR", ("fr",), "+33"),
    ("DE", "DEU", "Germany", "Berlin", "EUR", ("de",), "+49"),
    ("ES", "ESP", "Spain", "Madrid", "EUR", ("es",), "+34"),
    ("PT", "PRT", "Portugal", "Lisbon", "EUR", ("pt",), "+351"),
    ("IT", "ITA", "Italy", "Rome", "EUR", ("it",), "+39"),
    ("NL", "NLD", "Netherlands", "Amsterdam", "EUR", ("nl",), "+31"),
    ("BE", "BEL", "Belgium", "Brussels", "EUR", ("nl", "fr", "de"), "+32"),
    ("CH", "CHE", "Switzerland", "Bern", "CHF", ("de", "fr", "it", "rm"), "+41"),
    ("AT", "AUT", "Austria", "Vienna", "EUR", ("de",), "+43"),
    ("PL", "POL", "Poland", "Warsaw", "PLN", ("pl",), "+48"),
    ("CZ", "CZE", "Czechia", "Prague", "CZK", ("cs",), "+420"),
    ("SE", "SWE", "Sweden", "Stockholm", "SEK", ("sv",), "+46"),
    ("NO", "NOR", "Norway", "Oslo", "NOK", ("no",), "+47"),
    ("DK", "DNK", "Denmark", "Copenhagen", "DKK", ("da",), "+45"),
    ("FI", "FIN", "Finland", "Helsinki", "EUR", ("fi", "sv"), "+358"),
    ("GR", "GRC", "Greece", "Athens", "EUR", ("el",), "+30"),
    ("TR", "TUR", "Türkiye", "Ankara", "TRY", ("tr",), "+90"),
    ("RU", "RUS", "Russia", "Moscow", "RUB", ("ru",), "+7"),
    ("UA", "UKR", "Ukraine", "Kyiv", "UAH", ("uk",), "+380"),
    ("RO", "ROU", "Romania", "Bucharest", "RON", ("ro",), "+40"),
    ("HU", "HUN", "Hungary", "Budapest", "HUF", ("hu",), "+36"),
    ("EG", "EGY", "Egypt", "Cairo", "EGP", ("ar",), "+20"),
    ("NG", "NGA", "Nigeria", "Abuja", "NGN", ("en",), "+234"),
    ("KE", "KEN", "Kenya", "Nairobi", "KES", ("en", "sw"), "+254"),
    ("ZA", "ZAF", "South Africa", "Pretoria", "ZAR", ("en", "af", "zu", "xh"), "+27"),
    ("MA", "MAR", "Morocco", "Rabat", "MAD", ("ar",), "+212"),
    ("GH", "GHA", "Ghana", "Accra", "GHS", ("en",), "+233"),
    ("ET", "ETH", "Ethiopia", "Addis Ababa", "ETB", ("am",), "+251"),
    ("DZ", "DZA", "Algeria", "Algiers", "DZD", ("ar",), "+213"),
    ("SA", "SAU", "Saudi Arabia", "Riyadh", "SAR", ("ar",), "+966"),
    ("AE", "ARE", "United Arab Emirates", "Abu Dhabi", "AED", ("ar",), "+971"),
    ("QA", "QAT", "Qatar", "Doha", "QAR", ("ar",), "+974"),
    ("KW", "KWT", "Kuwait", "Kuwait City", "KWD", ("ar",), "+965"),
    ("IL", "ISR", "Israel", "Jerusalem", "ILS", ("he",), "+972"),
    ("IR", "IRN", "Iran", "Tehran", "IRR", ("fa",), "+98"),
    ("IQ", "IRQ", "Iraq", "Baghdad", "IQD", ("ar", "ku"), "+964"),
    ("PK", "PAK", "Pakistan", "Islamabad", "PKR", ("ur", "en"), "+92"),
    ("IN", "IND", "India", "New Delhi", "INR", ("hi", "en"), "+91"),
    ("BD", "BGD", "Bangladesh", "Dhaka", "BDT", ("bn",), "+880"),
    ("NP", "NPL", "Nepal", "Kathmandu", "NPR", ("ne",), "+977"),
    ("LK", "LKA", "Sri Lanka", "Colombo", "LKR", ("si", "ta"), "+94"),
    ("CN", "CHN", "China", "Beijing", "CNY", ("zh",), "+86"),
    ("JP", "JPN", "Japan", "Tokyo", "JPY", ("ja",), "+81"),
    ("KR", "KOR", "South Korea", "Seoul", "KRW", ("ko",), "+82"),
    ("TW", "TWN", "Taiwan", "Taipei", "TWD", ("zh",), "+886"),
    ("SG", "SGP", "Singapore", "Singapore", "SGD", ("en", "ms", "zh", "ta"), "+65"),
    ("MY", "MYS", "Malaysia", "Kuala Lumpur", "MYR", ("ms",), "+60"),
    ("ID", "IDN", "Indonesia", "Jakarta", "IDR", ("id",), "+62"),
    ("TH", "THA", "Thailand", "Bangkok", "THB", ("th",), "+66"),
    ("VN", "VNM", "Vietnam", "Hanoi", "VND", ("vi",), "+84"),
    ("PH", "PHL", "Philippines", "Manila", "PHP", ("en", "tl"), "+63"),
    ("AU", "AUS", "Australia", "Canberra", "AUD", ("en",), "+61"),
    ("NZ", "NZL", "New Zealand", "Wellington", "NZD", ("en", "mi"), "+64"),
    ("KZ", "KAZ", "Kazakhstan", "Astana", "KZT", ("kk", "ru"), "+7"),
    ("UZ", "UZB", "Uzbekistan", "Tashkent", "UZS", ("uz",), "+998"),
    ("TJ", "TJK", "Tajikistan", "Dushanbe", "TJS", ("tg",), "+992"),
    ("AZ", "AZE", "Azerbaijan", "Baku", "AZN", ("az",), "+994"),
    ("GE", "GEO", "Georgia", "Tbilisi", "GEL", ("ka",), "+995"),
    ("AM", "ARM", "Armenia", "Yerevan", "AMD", ("hy",), "+374"),
)

_COUNTRIES: tuple[Country, ...] = tuple(Country(*row) for row in _ROWS)
_BY_CODE: dict[str, Country] = {}
for _country in _COUNTRIES:
    _BY_CODE[_country.alpha2] = _country
    _BY_CODE[_country.alpha3] = _country
    _BY_CODE[_country.name.lower()] = _country


def find_country(code_or_name: str) -> Country | None:
    """Country by alpha-2/alpha-3 code or exact English name
    (case-insensitive), or ``None`` if not in the subset."""
    if not isinstance(code_or_name, str):
        return None
    key = code_or_name.strip()
    return _BY_CODE.get(key.upper()) or _BY_CODE.get(key.lower())


def get_country(code_or_name: str) -> Country:
    """Like :func:`find_country`, raising :class:`UnknownCountryError`."""
    country = find_country(code_or_name)
    if country is None:
        raise UnknownCountryError(f"unknown country (not in subset): {code_or_name!r}")
    return country


def is_known_country(code_or_name: str) -> bool:
    return find_country(code_or_name) is not None


def list_countries() -> list[Country]:
    """All countries in the subset, sorted by English name."""
    return sorted(_COUNTRIES, key=lambda country: country.name)


def countries_by_currency(currency: str) -> list[Country]:
    """Countries in the subset using an ISO 4217 currency code."""
    code = currency.strip().upper() if isinstance(currency, str) else ""
    return [c for c in list_countries() if c.currency == code]


def countries_by_language(language: str) -> list[Country]:
    """Countries in the subset listing an ISO 639-1 language code."""
    code = language.strip().lower() if isinstance(language, str) else ""
    return [c for c in list_countries() if code in c.languages]
