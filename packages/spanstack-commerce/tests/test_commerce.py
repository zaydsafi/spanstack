# spanstack-commerce: catalog, inventory, cart, coupons, checkout math, orders.
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from spanstack_money import CurrencyMismatchError, Money

from spanstack_commerce import (
    Cart,
    Catalog,
    Coupon,
    CouponError,
    CouponExpiredError,
    CouponMinimumError,
    CouponUsageError,
    DuplicateSKUError,
    InsufficientStockError,
    InvalidCartError,
    InvalidOrderTransitionError,
    InvalidProductError,
    InvalidReservationError,
    Inventory,
    OrderStatus,
    Product,
    ReservationStatus,
    ShippingMethod,
    TaxCalculator,
    UnknownSKUError,
    Variant,
    checkout,
    money,
    place_order,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def shirt(price="19.99", sku="SHIRT-M", **kwargs):
    return Variant(sku=sku, price=Money(price, "USD"), name="Shirt M", **kwargs)


def cart_with(*items):
    cart = Cart("USD")
    for variant, qty in items:
        cart.add(variant, qty)
    return cart


# -- catalog -----------------------------------------------------------------


def test_variant_price_quantized_half_up():
    assert Variant(sku="A", price=Money("10.005", "USD")).price == Money("10.01", "USD")
    assert money("2.675") == Money("2.68", "USD")  # half-up, not banker's


def test_variant_validation():
    with pytest.raises(InvalidProductError):
        Variant(sku=" ", price=Money("1", "USD"))
    with pytest.raises(InvalidProductError):
        Variant(sku="A", price=Money("-1", "USD"))
    with pytest.raises(InvalidProductError):
        Variant(sku="A", price="9.99")  # type: ignore[arg-type]


def test_product_and_catalog_lookup():
    product = Product(
        name="Shirt",
        variants=(shirt(), shirt("21.99", sku="SHIRT-L")),
    )
    catalog = Catalog()
    catalog.add_product(product)
    assert catalog.get_variant("SHIRT-L").price == Money("21.99", "USD")
    assert catalog.product_for_sku("SHIRT-M") is product
    assert "SHIRT-M" in catalog and len(catalog) == 1
    with pytest.raises(UnknownSKUError):
        catalog.get_variant("NOPE")


def test_duplicate_sku_rejected():
    catalog = Catalog()
    catalog.add_product(Product(name="A", variants=(shirt(),)))
    with pytest.raises(DuplicateSKUError):
        catalog.add_product(Product(name="B", variants=(shirt(),)))
    with pytest.raises(DuplicateSKUError):
        Product(name="C", variants=(shirt(), shirt()))


def test_product_mixed_currency_rejected():
    with pytest.raises(InvalidProductError):
        Product(
            name="X",
            variants=(shirt(), Variant(sku="Y", price=Money("1", "EUR"))),
        )


# -- inventory -----------------------------------------------------------------


def test_reserve_release_commit_flow():
    inv = Inventory({"SHIRT-M": 5})
    reservation = inv.reserve("SHIRT-M", 2)
    assert (inv.on_hand("SHIRT-M"), inv.reserved("SHIRT-M"), inv.available("SHIRT-M")) == (5, 2, 3)
    inv.release(reservation.id)
    assert inv.available("SHIRT-M") == 5
    reservation = inv.reserve("SHIRT-M", 2)
    finished = inv.commit(reservation.id)
    assert finished.status is ReservationStatus.COMMITTED
    assert (inv.on_hand("SHIRT-M"), inv.available("SHIRT-M")) == (3, 3)


def test_no_oversell():
    inv = Inventory({"A": 3})
    inv.reserve("A", 3)
    with pytest.raises(InsufficientStockError):
        inv.reserve("A", 1)
    assert inv.available("A") == 0


def test_reservation_state_guards():
    inv = Inventory({"A": 1})
    reservation = inv.reserve("A", 1)
    inv.release(reservation.id)
    with pytest.raises(InvalidReservationError):
        inv.commit(reservation.id)
    with pytest.raises(InvalidReservationError):
        inv.release("missing")
    with pytest.raises(UnknownSKUError):
        inv.reserve("UNKNOWN", 1)
    with pytest.raises(InvalidReservationError):
        inv.set_stock("A", -1)


def test_set_stock_cannot_drop_below_reserved():
    inv = Inventory({"A": 5})
    inv.reserve("A", 4)
    with pytest.raises(InvalidReservationError):
        inv.set_stock("A", 3)
    inv.set_stock("A", 4)
    assert inv.available("A") == 0


# -- cart ------------------------------------------------------------------------


def test_cart_add_merge_update_remove():
    cart = cart_with((shirt(), 2))
    cart.add(shirt(), 1)  # merges
    assert cart.line("SHIRT-M").quantity == 3
    assert cart.subtotal == Money("59.97", "USD")
    assert cart.item_count == 3 and len(cart) == 1
    cart.update("SHIRT-M", 1)
    assert cart.subtotal == Money("19.99", "USD")
    cart.update("SHIRT-M", 0)  # removes
    assert cart.is_empty
    with pytest.raises(InvalidCartError):
        cart.remove("SHIRT-M")


def test_cart_line_total_and_weight():
    heavy = Variant(sku="H", price=Money("10.00", "USD"), weight_grams=600)
    cart = cart_with((heavy, 3))
    assert cart.lines()[0].line_total == Money("30.00", "USD")
    assert cart.total_weight_grams == 1800


def test_cart_currency_mismatch_and_inactive():
    cart = Cart("USD")
    with pytest.raises(CurrencyMismatchError):
        cart.add(Variant(sku="E", price=Money("1", "EUR")))
    with pytest.raises(InvalidCartError):
        cart.add(shirt(active=False))
    with pytest.raises(InvalidCartError):
        cart.add(shirt(), 0)


def test_cart_price_snapshot_kept_on_merge():
    cart = cart_with((shirt("10.00"), 1))
    cart.add(shirt("99.00"), 1)  # same SKU, catalog price moved
    assert cart.subtotal == Money("20.00", "USD")


# -- coupons -----------------------------------------------------------------------


def test_percent_coupon_half_up():
    coupon = Coupon.percent("SAVE10", 10)
    # 10% of 10.05 = 1.005 -> 1.01 half-up (banker's would give 1.00)
    assert coupon.discount_for(Money("10.05", "USD")) == Money("1.01", "USD")
    assert coupon.code == "SAVE10"


def test_fixed_coupon_capped_at_subtotal():
    coupon = Coupon.fixed("FIVE", Money("5.00", "USD"))
    assert coupon.discount_for(Money("3.50", "USD")) == Money("3.50", "USD")
    assert coupon.discount_for(Money("20.00", "USD")) == Money("5.00", "USD")


def test_coupon_min_subtotal():
    coupon = Coupon.percent("BIG", 20, min_subtotal=Money("50.00", "USD"))
    with pytest.raises(CouponMinimumError):
        coupon.discount_for(Money("49.99", "USD"))
    assert coupon.discount_for(Money("50.00", "USD")) == Money("10.00", "USD")


def test_coupon_expiry_window():
    coupon = Coupon.percent(
        "X", 10, starts_at=NOW - timedelta(days=1), expires_at=NOW + timedelta(days=1)
    )
    assert coupon.is_valid(Money("10", "USD"), now=NOW)
    with pytest.raises(CouponExpiredError):
        coupon.discount_for(Money("10", "USD"), now=NOW + timedelta(days=1))  # at expiry: dead
    with pytest.raises(CouponExpiredError):
        coupon.discount_for(Money("10", "USD"), now=NOW - timedelta(days=2))


def test_coupon_usage_limits():
    coupon = Coupon.percent("ONCE", 10, max_uses=1, max_uses_per_customer=1)
    coupon.discount_for(Money("10", "USD"), customer_id="u1")  # computing does not burn a use
    assert coupon.used_count == 0
    coupon.redeem("u1")
    with pytest.raises(CouponUsageError):
        coupon.discount_for(Money("10", "USD"), customer_id="u2")
    with pytest.raises(CouponUsageError):
        coupon.redeem("u2")


def test_coupon_per_customer_limit_only():
    coupon = Coupon.percent("PER", 10, max_uses_per_customer=1)
    coupon.redeem("u1")
    with pytest.raises(CouponUsageError):
        coupon.discount_for(Money("10", "USD"), customer_id="u1")
    assert coupon.discount_for(Money("10", "USD"), customer_id="u2") == Money("1.00", "USD")
    assert coupon.uses_by("u1") == 1


def test_coupon_validation_errors():
    with pytest.raises(CouponError):
        Coupon.percent("BAD", 0)
    with pytest.raises(CouponError):
        Coupon.percent("BAD", 101)
    with pytest.raises(CouponError):
        Coupon.fixed("BAD", Money("0", "USD"))


# -- checkout totals -----------------------------------------------------------------


def test_checkout_exact_totals_discount_before_tax():
    # 2 x 19.99 = 39.98; 10% coupon -> 4.00 (3.998 half-up); discounted 35.98
    # shipping flat 5.00 (free over 50 not reached); tax 10% of 35.98 = 3.60
    # total = 35.98 + 5.00 + 3.60 = 44.58
    cart = cart_with((shirt(), 2))
    totals = checkout(
        cart,
        coupon=Coupon.percent("SAVE10", 10),
        tax=TaxCalculator(rate_percent=Decimal(10)),
        shipping=ShippingMethod(
            name="Standard", flat=Money("5.00", "USD"), free_over=Money("50.00", "USD")
        ),
        now=NOW,
    )
    assert totals.subtotal == Money("39.98", "USD")
    assert totals.discount == Money("4.00", "USD")
    assert totals.discounted_subtotal == Money("35.98", "USD")
    assert totals.shipping == Money("5.00", "USD")
    assert totals.tax == Money("3.60", "USD")
    assert totals.total == Money("44.58", "USD")
    assert totals.coupon_code == "SAVE10"


def test_checkout_no_extras_total_is_subtotal():
    totals = checkout(cart_with((shirt("12.34"), 3)))
    assert totals.total == totals.subtotal == Money("37.02", "USD")
    assert totals.discount == totals.shipping == totals.tax == Money("0.00", "USD")


def test_free_shipping_threshold_uses_discounted_subtotal():
    # Subtotal 55.00 would clear free-over-50, but after 10% off it is 49.50.
    cart = cart_with((shirt("55.00"), 1))
    shipping = ShippingMethod(
        name="Std", flat=Money("5.00", "USD"), free_over=Money("50.00", "USD")
    )
    assert checkout(cart, shipping=shipping).shipping == Money("0.00", "USD")
    totals = checkout(cart, coupon=Coupon.percent("S", 10), shipping=shipping, now=NOW)
    assert totals.discounted_subtotal == Money("49.50", "USD")
    assert totals.shipping == Money("5.00", "USD")
    assert totals.total == Money("54.50", "USD")


def test_tax_applies_to_shipping_flag():
    cart = cart_with((shirt("100.00"), 1))
    shipping = ShippingMethod(name="Std", flat=Money("10.00", "USD"))
    plain = checkout(cart, tax=TaxCalculator(rate_percent=10), shipping=shipping)
    assert plain.tax == Money("10.00", "USD") and plain.total == Money("120.00", "USD")
    taxed = checkout(
        cart,
        tax=TaxCalculator(rate_percent=10, applies_to_shipping=True),
        shipping=shipping,
    )
    assert taxed.tax == Money("11.00", "USD") and taxed.total == Money("121.00", "USD")


def test_shipping_per_kg_ceiling():
    heavy = Variant(sku="H", price=Money("10.00", "USD"), weight_grams=600)
    shipping = ShippingMethod(name="Std", flat=Money("3.00", "USD"), per_kg=Money("2.00", "USD"))
    # 3 x 600g = 1800g -> ceil 2 kg -> 3.00 + 2*2.00 = 7.00
    totals = checkout(cart_with((heavy, 3)), shipping=shipping)
    assert totals.shipping == Money("7.00", "USD")
    assert totals.total == Money("37.00", "USD")


def test_checkout_empty_cart_and_components_sum():
    with pytest.raises(InvalidCartError):
        checkout(Cart("USD"))
    totals = checkout(
        cart_with((shirt("33.33"), 3)),
        coupon=Coupon.percent("S", "12.5"),
        tax=TaxCalculator(rate_percent=Decimal("8.25")),
        shipping=ShippingMethod(name="Std", flat=Money("4.99", "USD")),
        now=NOW,
    )
    # subtotal 99.99; discount 12.5% = 12.49875 -> 12.50; discounted 87.49
    # tax 8.25% of 87.49 = 7.217925 -> 7.22; total 87.49+4.99+7.22 = 99.70
    assert totals.subtotal == Money("99.99", "USD")
    assert totals.discount == Money("12.50", "USD")
    assert totals.tax == Money("7.22", "USD")
    assert totals.total == Money("99.70", "USD")
    assert totals.total == totals.subtotal - totals.discount + totals.shipping + totals.tax


def test_checkout_does_not_redeem_coupon():
    coupon = Coupon.percent("S", 10, max_uses=1)
    checkout(cart_with((shirt(), 1)), coupon=coupon, now=NOW)
    assert coupon.used_count == 0


# -- orders ----------------------------------------------------------------------------


def test_place_order_commits_inventory_and_redeems_coupon():
    inv = Inventory({"SHIRT-M": 5})
    coupon = Coupon.percent("S", 10, max_uses=1)
    order = place_order(cart_with((shirt(), 2)), coupon=coupon, inventory=inv, now=NOW)
    assert order.status is OrderStatus.PENDING
    assert order.total == Money("35.98", "USD")  # 39.98 - 4.00
    assert inv.on_hand("SHIRT-M") == 3 and inv.available("SHIRT-M") == 3
    assert coupon.used_count == 1
    assert order.lines[0].line_total == Money("39.98", "USD")
    assert [e.kind for e in order.events] == ["created"]


def test_place_order_insufficient_stock_is_atomic():
    inv = Inventory({"SHIRT-M": 5, "SHIRT-L": 1})
    cart = cart_with((shirt(), 2), (shirt("21.99", sku="SHIRT-L"), 2))
    coupon = Coupon.percent("S", 10)
    with pytest.raises(InsufficientStockError):
        place_order(cart, coupon=coupon, inventory=inv, now=NOW)
    # First line's reservation was released; nothing committed or redeemed.
    assert inv.available("SHIRT-M") == 5 and inv.on_hand("SHIRT-M") == 5
    assert coupon.used_count == 0


def test_order_happy_path_lifecycle_and_events():
    order = place_order(cart_with((shirt(), 1)), now=NOW)
    order.pay(at=NOW)
    order.fulfill(at=NOW)
    order.ship(at=NOW, note="tracking 123")
    order.deliver(at=NOW)
    assert order.status is OrderStatus.DELIVERED
    assert [e.to_status for e in order.events] == [
        OrderStatus.PENDING,
        OrderStatus.PAID,
        OrderStatus.FULFILLED,
        OrderStatus.SHIPPED,
        OrderStatus.DELIVERED,
    ]
    assert order.events[-2].note == "tracking 123"


def test_order_illegal_transitions():
    order = place_order(cart_with((shirt(), 1)), now=NOW)
    with pytest.raises(InvalidOrderTransitionError):
        order.ship()  # pending cannot ship
    with pytest.raises(InvalidOrderTransitionError):
        order.refund()  # nothing paid yet
    assert order.status is OrderStatus.PENDING  # unchanged
    assert len(order.events) == 1
    order.pay()
    order.fulfill()
    order.ship()
    with pytest.raises(InvalidOrderTransitionError):
        order.cancel()  # too late once shipped
    order.deliver()
    order.refund()  # delivered can still refund
    assert order.is_terminal
    with pytest.raises(InvalidOrderTransitionError):
        order.pay()


def test_order_cancel_paths():
    pending = place_order(cart_with((shirt(), 1)), now=NOW)
    pending.cancel(note="changed mind")
    assert pending.status is OrderStatus.CANCELLED and pending.is_terminal
    paid = place_order(cart_with((shirt(), 1)), now=NOW)
    paid.pay()
    paid.cancel()
    assert paid.status is OrderStatus.CANCELLED
    with pytest.raises(InvalidOrderTransitionError):
        paid.refund()  # cancelled is terminal


def test_order_can_transition_and_string_status():
    order = place_order(cart_with((shirt(), 1)), now=NOW)
    assert order.can_transition(OrderStatus.PAID)
    assert not order.can_transition(OrderStatus.DELIVERED)
    order.transition("paid", at=NOW)
    assert order.status is OrderStatus.PAID
    with pytest.raises(InvalidOrderTransitionError):
        order.transition("bogus")
