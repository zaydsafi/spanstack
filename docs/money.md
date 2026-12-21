# Money (`spanstack-money`, 0.16.0-alpha)

Decimal money for Spanstack. Stdlib-only, no network.

```python
from decimal import Decimal
from spanstack_money import Money, StaticRateProvider, convert, format_money

price = Money("1234.50", "AFN")
price + Money("100", "AFN")  # same-currency arithmetic only
price.percentage(10)  # 123.45 AFN (quantized)
Money("10.00", "USD").split(3)  # parts sum exactly to 10.00
format_money(price, locale="ps")  # ۱٬۲۳۴٫۵۰ ؋
format_money(Money("1234.5", "USD"))  # $1,234.50

fx = StaticRateProvider({("USD", "AFN"): "71.50"})
convert(Money("10", "USD"), "AFN", fx)  # 715.00 AFN (inverse derived)
price.to_json()  # {"amount": "1234.50", "currency": "AFN"}
```

- `Money` is immutable; amounts are `Decimal` (floats rejected on purpose).
- Currency registry (AFN/USD/EUR/GBP/INR/PKR/AED + more) with ISO minor
  units and symbols; `register_currency` adds custom ones.
- Rounding via `quantize(rounding=...)` with any `decimal` rounding mode.
- `allocate(ratios)` / `split(n)` preserve the total to the minor unit.
- Formatting locales: `en`, `fa`, `ps` (Eastern Arabic digit shaping,
  ٬/٫ separators). Small built-in table, not full CLDR.
- FX: `ExchangeRateProvider` protocol; `StaticRateProvider` /
  `MockRateProvider` and `CallableRateProvider` included. Bring your own
  live-rate provider — this package makes no network calls.
