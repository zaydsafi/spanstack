# E-commerce (`spanstack-commerce`)

Status: **TESTED (exact Money totals; in-memory, no payments)** (0.18.0-alpha). Package README is the source; mirrored here.

Commerce primitives for Spanstack: products/variants/SKU, inventory with
reservations, cart, coupons, tax/shipping calculators, checkout totals and
an order lifecycle. Money is `spanstack_money.Money` (Decimal, floats
rejected); no network, no persistence.

```python
from spanstack_money import Money
from spanstack_commerce import (
    Cart,
    Coupon,
    Inventory,
    Product,
    ShippingMethod,
    TaxCalculator,
    Variant,
    Catalog,
    checkout,
    place_order,
)

catalog = Catalog()
catalog.add_product(
    Product(
        name="Shirt",
        variants=(Variant(sku="SHIRT-M", price=Money("19.99", "USD"), weight_grams=300),),
    )
)
inventory = Inventory({"SHIRT-M": 5})

cart = Cart("USD")
cart.add(catalog.get_variant("SHIRT-M"), 2)

totals = checkout(
    cart,
    coupon=Coupon.percent("SAVE10", 10),
    tax=TaxCalculator(rate_percent=10),
    shipping=ShippingMethod(
        name="Standard", flat=Money("5.00", "USD"), free_over=Money("50.00", "USD")
    ),
)
# subtotal 39.98, discount 4.00, shipping 5.00, tax 3.60, total 44.58

order = place_order(
    cart, coupon=Coupon.percent("SAVE10", 10), inventory=inventory
)  # reserves+commits stock, redeems coupon
order.pay()
order.fulfill()
order.ship()
order.deliver()
order.events  # append-only log: created + every status change
```

## Checkout order of operations

1. Subtotal = sum of line totals (each line quantized half-up).
2. Discount on the subtotal (percent quantized half-up; fixed capped at
   subtotal) — applied **before** tax.
3. Shipping; the free-shipping threshold compares against the
   *discounted* subtotal. Optional per-kg surcharge (ceil kilos).
4. Tax = rate % of discounted subtotal (+ shipping if
   `applies_to_shipping`), quantized half-up.
5. Total = subtotal − discount + shipping + tax. Components always sum
   exactly to the total.

## Pieces

- `Catalog` / `Product` / `Variant`: SKU-indexed, duplicate SKUs refused,
  one currency per product, prices stored quantized half-up.
- `Inventory`: `reserve` / `release` / `commit`; `available = on_hand −
  reserved`; reserving past available raises instead of overselling.
  Lock-guarded within one process.
- `Cart`: add (merges by SKU, keeps first price snapshot) / update
  (0 removes) / remove; single currency.
- `Coupon.percent` / `Coupon.fixed`: min subtotal, validity window
  (timezone-aware), total + per-customer usage limits. Computing a
  discount does not burn a use; `redeem()` (called by `place_order`) does.
- `Order`: `pending → paid → fulfilled → shipped → delivered`;
  `cancelled` from pending/paid/fulfilled; `refunded` from
  paid/fulfilled/shipped/delivered; cancelled/refunded are terminal.
  Illegal transitions raise and change nothing.

## Honest limits

- In-memory only: no database, no multi-process stock coordination, no
  payment processing (pair with spanstack-payments), no refunds-to-card.
- One coupon per checkout; no stacking, no per-line/category discounts,
  no gift cards, no multi-currency carts (convert with spanstack-money FX
  first).
- Single flat tax rate; no jurisdiction tables or tax-inclusive pricing.
- Shipping is flat / free-over / per-kg only — no carrier rates, zones or
  dimensional weight.
- `place_order` commits stock immediately (no hold-until-paid expiry);
  cancelling an order does not restock or un-redeem a coupon.
