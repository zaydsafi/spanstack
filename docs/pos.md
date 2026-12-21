# POS (`spanstack-pos`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Point-of-sale domain core for Spanstack: registers, cashier shifts with
opening float and counted-cash variance, a priced/taxed product catalog,
sales with line and sale-level discounts, split cash/card/other payments
with change, full/partial refunds with optional restock, plain-text
receipts, and a daily Z report. Stdlib only; no network, no persistence.

Global-first: no locale, timezone or currency is assumed. Registers and
products name their currency explicitly (3-letter code) and a sale only
accepts products priced in the register's currency. Money is Decimal,
quantized to `minor_units` places (default 2, `ROUND_HALF_UP`; pass
`minor_units=0` for zero-decimal currencies). Tax rates are explicit
fractions per product (`"0.10"` = 10%) — there is no built-in tax table.
Datetimes must be timezone-aware.

```python
from datetime import UTC, date, datetime
from spanstack_pos import POS

pos = POS()
register = pos.add_register("Front", "USD")
shift = pos.open_shift(register.id, "Ada", opening_float="100")
pos.add_product("COFFEE", "Coffee", "4.50", "USD", tax_rate="0.10", stock=20)
pos.add_product("MUG", "Mug", "12.00", "USD", tax_rate="0.10")

sale = pos.record_sale(
    register.id,
    [("COFFEE", 2), ("MUG", 1)],
    [("card", "10.00"), ("cash", "20.00")],  # split payment
    discount_percent="10",
)
sale.totals.total  # (9 + 12) * 0.9 * 1.1 = Decimal("20.79")
sale.change  # Decimal("9.21")

pos.refund(sale.id, [("COFFEE", 1)], restock=True)
print(pos.render_receipt(sale.id, store_name="Hasas Store"))
pos.z_report(register.id, date(2026, 1, 5))  # totals by method, tax, expected cash
pos.close_shift(shift.id, counted_cash="105.40")  # variance vs expected
```

## Pieces

- `POS(clock=..., minor_units=2, allow_negative_stock=False)`: injected
  clock; every `at=` must be timezone-aware.
- Shifts: one open shift per register; sales require an open shift and are
  tied to it. `close_shift(counted_cash)` computes expected cash
  (float + cash applied − cash refunds on that shift) and variance
  (counted − expected); closing with open sales raises.
  `shift_summary` gives the same numbers while the shift is still open.
- Catalog: unique SKU (case-insensitive lookup), price updates,
  deactivation, optional tracked stock (`stock=None` = untracked).
  Tracked stock is checked and decremented at checkout, not when a line
  is added — an open sale does not reserve stock.
- Sales: `start_sale`/`add_line`/`apply_discount`/`checkout`, or one-shot
  `record_sale`. Line discounts are percent or amount; the sale-level
  discount is allocated across lines pro-rata (rounding remainder to the
  last line) so per-line tax is exact and allocations sum to the cent.
  Tax is computed per line on the discounted amount. Open sales can be
  voided; completed sales cannot (refund instead).
- Payments: split across cash/card/other as tuples, mappings or `Payment`
  objects. Only cash may overpay — the excess is `sale.change`, and each
  payment records its `applied` portion (cash applied excludes change).
  Card/other overpayment and underpayment raise
  `InsufficientPaymentError` and leave the sale open.
- Refunds: full or per-line quantities, pro-rata to checked-out line
  totals; refunding the last remaining units returns the exact remainder
  so partial refunds sum to the line total. Over-refunding raises.
  `restock=True` returns tracked stock. A cash refund made while a shift
  is open reduces that shift's expected cash.
- `render_receipt(sale_id, store_name=..., width=40)`: plain-text receipt
  with lines, discounts, tax, total, tendered payments, change, and any
  refunds recorded so far.
- `z_report(register_id, day)`: sales count on completion day, refunds on
  creation day (timestamp's own timezone); subtotal/discounts/tax/total,
  refunds, net, applied totals by payment method, opening floats, and
  expected cash (floats + cash applied − cash refunds that day).

## Honest limits

- In-memory, single-process domain core: no database, no card processing
  or payment gateway (card/other are recorded amounts only), no auth or
  cashier permissions, no fiscal-printer/tax-authority integration, no
  UI. The host owns persistence, identity, authorization and backups.
- No currency conversion (pair with spanstack-money), no weighed/measured
  quantities (integer units only), no tips, gift cards, loyalty, or
  buy-one-get-one promotions beyond percent/amount discounts.
- A shift spanning midnight splits across two Z-report days; expected
  cash per shift (`shift_summary`/`close_shift`) is the exact figure.
- IDs are process-local sequences (`sale-1`, ...); hosts that persist
  must map or replace them.
