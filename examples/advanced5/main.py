# Spanstack advanced example 5 (0.21.0-alpha): CRM pipeline + kanban board.
# Run: spanstack dev --app examples/advanced5/main.py:app
#   GET  /            summary (HTML)
#   GET  /pipeline    CRM pipeline totals per stage/currency (JSON)
#   POST /advance     move the demo deal to the next stage (JSON)
#   GET  /board       kanban lists/cards in drag order (JSON)
#   POST /move        drag the first To-do card into Doing (JSON)
from __future__ import annotations

from pathlib import Path
from typing import Any

from spanstack_core import Application
from spanstack_crm import CRM
from spanstack_http import HTMLResponse, Request
from spanstack_kanban import Board
from spanstack_mvc import ViewEngine

app = Application("advanced5-example")
# The summary page is a .spans view; the rest is a JSON API.
views = ViewEngine(Path(__file__).parent / "app" / "views")
app.set_views(views)

crm = CRM()
company = crm.add_company("Acme GmbH", domain="acme.example")
contact = crm.add_contact("Ada Lovelace", email="ada@acme.example", company_id=company.id)
deal = crm.add_deal(
    "Platform rollout", "12000", "EUR", contact_id=contact.id, company_id=company.id
)
crm.add_deal("Support retainer", "3000", "EUR", stage="qualified", company_id=company.id)

board = Board("Delivery")
todo = board.create_list("To do")
doing = board.create_list("Doing", wip_limit=3)
done = board.create_list("Done")
card = board.add_card(todo.id, "Kickoff call", assignees=["ada"])
board.add_card(todo.id, "Draft proposal")
board.add_card(done.id, "Discovery notes")


@app.get("/")
async def index(request: Request) -> HTMLResponse:
    return views.render_response("home", {"title": "Spanstack advanced5"}, request=request)


@app.get("/pipeline")
async def pipeline(request: Request) -> dict[str, Any]:
    return {
        stage: {currency: str(amount) for currency, amount in totals.items()}
        for stage, totals in crm.pipeline_totals().items()
    }


@app.post("/advance")
async def advance(request: Request) -> dict[str, Any]:
    stages = crm.stages
    nxt = stages[min(stages.index(deal.stage) + 1, len(stages) - 1)]
    if nxt != deal.stage:
        crm.move_deal(deal.id, nxt)
    return {"deal_id": deal.id, "stage": deal.stage}


@app.get("/board")
async def board_view(request: Request) -> dict[str, Any]:
    return {
        "lists": [
            {"name": lst.name, "cards": [c.title for c in board.cards(lst.id)]}
            for lst in board.lists()
        ],
        "active_cards": board.stats().active_cards,
    }


@app.post("/move")
async def move(request: Request) -> dict[str, Any]:
    moved = board.move_card(card.id, doing.id)
    return {"card_id": moved.id, "list": board.get_list(moved.list_id).name}
