# Spanstack advanced example (0.16.0-alpha): GraphQL + full-text search +
# i18n negotiation + API idempotency/request-id middleware + health probes.
# Run: spanstack dev --app examples/advanced/main.py:app
#   POST /graphql {"query":"{ hello(name:\"Salahuddin\") }"}
#   GET  /search?q=spanstack   GET /greet (Accept-Language: fa)
#   GET  /health/live          POST /notes (Idempotency-Key: abc)
from __future__ import annotations

from typing import Any

from spanstack_api import IdempotencyMiddleware, RequestIdMiddleware, mount_health
from spanstack_core import Application
from spanstack_graphql import Argument, Field, List, ObjectType, Schema, String, mount_graphql
from spanstack_http import Request
from spanstack_i18n import default_translator, negotiate
from spanstack_search import create_search_engine

app = Application("advanced-example")
translator = default_translator()
engine = create_search_engine(":memory:")
engine.index("1", {"title": "Spanstack Framework", "body": "Build anything, connect everything"})
engine.index(
    "2", {"title": "GraphQL guide", "body": "Queries, mutations and fragments in Spanstack"}
)
notes: list[dict[str, Any]] = []


def resolve_hello(parent: Any, info: Any, name: str = "world") -> str:
    return f"Hello, {name}!"


def resolve_search(parent: Any, info: Any, q: str = "") -> list[str]:
    return [hit.fields.get("title", hit.id) for hit in engine.search(q).hits]


def resolve_add_note(parent: Any, info: Any, text: str) -> str:
    notes.append({"text": text})
    return f"note #{len(notes)} saved"


Query = ObjectType(
    "Query",
    {
        "hello": Field(
            String, args={"name": Argument(String, default="world")}, resolver=resolve_hello
        ),
        "search": Field(
            List(String), args={"q": Argument(String, default="")}, resolver=resolve_search
        ),
    },
)
Mutation = ObjectType(
    "Mutation",
    {"addNote": Field(String, args={"text": Argument(String)}, resolver=resolve_add_note)},
)
mount_graphql(app, Schema(Query, Mutation))


@app.get("/search")
async def search(request: Request) -> dict[str, Any]:
    result = engine.search(request.query_params.get("q", ""))
    return {
        "total": result.total,
        "hits": [
            {"id": h.id, "title": h.fields.get("title"), "score": h.score} for h in result.hits
        ],
    }


@app.get("/greet")
async def greet(request: Request) -> dict[str, Any]:
    locale = negotiate(request.headers.get("accept-language"), ["en", "fa", "ps"], default="en")
    return {"locale": locale, "message": translator.t("welcome", locale=locale, name="Salahuddin")}


@app.post("/notes")
async def create_note(request: Request) -> dict[str, Any]:
    body = await request.json()
    notes.append({"text": body.get("text", "")})
    return {"count": len(notes), "text": notes[-1]["text"]}


app.add_middleware(IdempotencyMiddleware)
app.add_middleware(RequestIdMiddleware)
# Health probes wrap the ASGI app; expose as `application` for servers,
# while `app` stays the Spanstack Application for the dev server/tests.
application = mount_health(app)
