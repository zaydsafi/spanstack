# Money (`spanstack-money`, 0.19.0-alpha)

Decimal money for Spanstack. Stdlib-only, no network.

```python
from decimal import Decimal
from spanstack_money import Money, StaticRateProvider, convert, format_money

price = Money("1234.50", "USD")
price + Money("100", "USD")  # same-currency arithmetic only
price.percentage(10)  # 123.45 USD (quantized)
Money("10.00", "USD").split(3)  # parts sum exactly to 10.00
format_money(price, locale="de")  # 1.234,50 $
format_money(Money("1234.5", "USD"))  # $1,234.50

fx = StaticRateProvider({("USD", "AFN"): "71.50"})
convert(Money("10", "USD"), "AFN", fx)  # 715.00 AFN (inverse derived)
price.to_json()  # {"amount": "1234.50", "currency": "AFN"}
```

- `Money` is immutable; amounts are `Decimal` (floats rejected on purpose).
- Currency registry (67 major world currencies) with ISO minor
  units and symbols; `register_currency` adds custom ones.
- Rounding via `quantize(rounding=...)` with any `decimal` rounding mode.
- `allocate(ratios)` / `split(n)` preserve the total to the minor unit.
- Formatting locales: 14 (`en es fr de pt ru ar ur hi zh ja tr fa ps`)
  — separators, symbol placement, digit shaping, Indian lakh grouping
  for hi/ur. Curated table, not full CLDR. See [global.md](global.md).
- FX: `ExchangeRateProvider` protocol; `StaticRateProvider` /
  `MockRateProvider` and `CallableRateProvider` included. Bring your own
  live-rate provider — this package makes no network calls.
