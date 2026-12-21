# Spanstack advanced example 4 (0.18.0-alpha): e-commerce + booking.
# Run: spanstack dev --app examples/advanced4/main.py:app
#   GET  /              shop + booking summary (HTML)
#   POST /checkout      place an order for 2 shirts with SAVE10 (JSON totals)
#   GET  /slots         bookable slots for room-1 on 2026-12-21 (Monday)
#   POST /book          book the first slot (JSON appointment)
from __future__ import annotations

from datetime import date, time, timedelta
from pathlib import Path
from typing import Any

from spanstack_booking import Availability, BookingService, Resource, TimeWindow
from spanstack_commerce import (
    Cart,
    Catalog,
    Coupon,
    Inventory,
    Product,
    ShippingMethod,
    TaxCalculator,
    Variant,
    checkout,
    place_order,
)
from spanstack_core import Application
from spanstack_http import HTMLResponse, Request
from spanstack_money import Money
from spanstack_mvc import ViewEngine

app = Application("advanced4-example")
# The summary page is a .spans view; the rest is a JSON API.
views = ViewEngine(Path(__file__).parent / "app" / "views")
app.set_views(views)

catalog = Catalog()
catalog.add_product(
    Product(
        name="Shirt",
        variants=(Variant(sku="SHIRT-M", price=Money("19.99", "USD"), weight_grams=300),),
    )
)
inventory = Inventory({"SHIRT-M": 5})

booking = BookingService()
booking.add_resource(
    Resource(id="room-1", name="Room 1", timezone="Asia/Kabul", buffer_after=timedelta(minutes=15)),
    Availability(resource_id="room-1", weekly={0: [TimeWindow(time(9), time(17))]}),
)
DEMO_DAY = date(2026, 12, 21)  # a Monday


@app.get("/")
async def index(request: Request) -> HTMLResponse:
    return views.render_response("home", {"title": "Spanstack advanced4"}, request=request)


@app.post("/checkout")
async def do_checkout(request: Request) -> dict[str, Any]:
    cart = Cart("USD")
    cart.add(catalog.get_variant("SHIRT-M"), 2)
    coupon = Coupon.percent("SAVE10", 10)
    totals = checkout(
        cart,
        coupon=coupon,
        tax=TaxCalculator(rate_percent=10),
        shipping=ShippingMethod(
            name="Standard", flat=Money("5.00", "USD"), free_over=Money("50.00", "USD")
        ),
    )
    order = place_order(cart, coupon=coupon, inventory=inventory)
    order.pay()
    return {
        "order_id": order.id,
        "status": str(order.status),
        "subtotal": str(totals.subtotal.amount),
        "discount": str(totals.discount.amount),
        "shipping": str(totals.shipping.amount),
        "tax": str(totals.tax.amount),
        "total": str(totals.total.amount),
        "currency": totals.total.currency,
    }


@app.get("/slots")
async def slots(request: Request) -> dict[str, Any]:
    found = booking.generate_slots("room-1", DEMO_DAY, timedelta(hours=1))
    return {"slots": [{"start": s.start.isoformat(), "end": s.end.isoformat()} for s in found]}


@app.post("/book")
async def book(request: Request) -> dict[str, Any]:
    found = booking.generate_slots("room-1", DEMO_DAY, timedelta(hours=1))
    if not found:
        return {"ok": False, "error": "no slots left"}
    appt = booking.book("room-1", "Amina", found[0].start, found[0].end)
    return {
        "ok": True,
        "appointment_id": appt.id,
        "customer": appt.customer,
        "start": appt.start.isoformat(),
        "end": appt.end.isoformat(),
    }
