# Web example: routes served by a controller written in the Spanstack
# language (app.spans, the brief section 3.2 pattern), wired into the
# framework Application from Python (interoperability both ways).
#
# Run:  spanstack dev --app examples/language/web/main.py:app
# Then: GET /users  and  GET /users/1
from __future__ import annotations

from pathlib import Path

from spanstack_core import Application
from spanstack_language import load_module

_spanstack_app = load_module(Path(__file__).parent / "app.spans")
controller = _spanstack_app.UserController()

app = Application("spanstack-language-web")


@app.get("/users")
async def index():
    return await controller.index()


@app.get("/users/{id}")
async def show(id: int):
    return await controller.show(id)
