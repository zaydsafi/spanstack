# Spanstack advanced example 6 (0.24.0-alpha): invoicing + events, MVC page.
# Run: spanstack dev --app examples/advanced6/main.py:app
#   GET  /            summary (.spans MVC view)
#   GET  /invoice     demo invoice totals (JSON)
#   POST /pay         pay the demo invoice balance (JSON)
#   GET  /event       demo event capacity/revenue (JSON)
#   POST /check-in    check in the first attendee (JSON)
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from spanstack_core import Application
from spanstack_events import EventManager
from spanstack_http import HTMLResponse, Request
from spanstack_invoicing import InvoiceService
from spanstack_mvc import ViewEngine

app = Application("advanced6-example")
views = ViewEngine(Path(__file__).parent / "app" / "views")
app.set_views(views)

invoicing = InvoiceService()
customer = invoicing.add_customer("Acme", email="ap@acme.example")
invoice = invoicing.create_invoice(
    customer.id,
    "USD",
    [
        {
            "description": "Consulting",
            "quantity": "2",
            "unit_price": "50.00",
            "tax_rate": "0.20",
            "discount_rate": "0.10",
        }
    ],
    due_terms_days=30,
)
invoicing.send_invoice(invoice.id)
invoicing.record_payment(invoice.id, "50")

events = EventManager()
venue = events.add_venue("Hall", city="Kabul", country="AF", capacity=100)
start = datetime.now(UTC) + timedelta(days=30)
event = events.add_event(
    "Spanstack Conf", venue.id, start, start + timedelta(hours=8), "Asia/Kabul"
)
events.publish_event(event.id)
ga = events.add_ticket_type(event.id, "General", "25.00", "USD", 80)
order = events.reserve(event.id, "Ada", {ga.id: 2}, buyer_email="ada@x.example")
events.confirm_order(order.id, attendee_names=["Ada", "Ben"])


@app.get("/")
async def index(request: Request) -> HTMLResponse:
    return views.render_response("home", {"title": "Spanstack advanced6"}, request=request)


@app.get("/invoice")
async def invoice_view(request: Request) -> dict[str, Any]:
    return {
        "number": invoice.number,
        "status": invoice.effective_status(date.today()).value,
        "total": str(invoice.total),
        "balance_due": str(invoice.balance_due),
        "currency": invoice.currency,
    }


@app.post("/pay")
async def pay(request: Request) -> dict[str, Any]:
    if invoice.balance_due > 0:
        invoicing.record_payment(invoice.id, invoice.balance_due)
    return {"number": invoice.number, "status": invoice.effective_status(date.today()).value}


@app.get("/event")
async def event_view(request: Request) -> dict[str, Any]:
    revenue = events.revenue_summary(event.id)
    return {
        "title": event.title,
        "sold": events.sold_count(ga.id),
        "remaining": events.remaining_capacity(ga.id),
        "revenue": {cur: str(summary.gross) for cur, summary in revenue.items()},
    }


@app.post("/check-in")
async def check_in(request: Request) -> dict[str, Any]:
    pending = events.attendees(event.id, checked_in=False)
    if not pending:
        return {"checked_in": 0}
    events.check_in(pending[0].check_in_code)
    return {"checked_in": len(events.attendees(event.id, checked_in=True))}
