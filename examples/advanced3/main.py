# Spanstack advanced example 3 (0.17.0-alpha): analytics + form builder +
# model-driven admin.
# Run: spanstack dev --app examples/advanced3/main.py:app
#   GET  /                 tracked landing page (pageview recorded)
#   GET  /stats            analytics dashboard aggregates (JSON)
#   GET  /signup           declarative form (HTML)
#   POST /signup           validate + store submission
#   GET  /admin           admin dashboard (posts resource)
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from spanstack_admin import AdminField, AdminSite, InMemoryRepository, mount_admin
from spanstack_analytics import Analytics
from spanstack_core import Application
from spanstack_forms import Form, FormField, InMemorySubmissionStore
from spanstack_http import HTMLResponse, Request
from spanstack_mvc import ViewEngine

app = Application("advanced3-example")
# The landing page is a .spans view; /signup and /admin stay
# package-rendered (spanstack-forms / spanstack-admin demos).
views = ViewEngine(Path(__file__).parent / "app" / "views")
app.set_views(views)
analytics = Analytics()
submissions = InMemorySubmissionStore()
signup_form = Form(
    "signup",
    [
        FormField("name", label="Name", required=True),
        FormField("email", type="email", label="Email", required=True),
        FormField("plan", type="select", label="Plan", choices=["free", "pro"], required=True),
    ],
)

posts = InMemoryRepository(
    [
        {"id": 1, "title": "Hello Spanstack", "status": "published"},
        {"id": 2, "title": "Draft notes", "status": "draft"},
    ]
)
site = AdminSite(title="Advanced3 Admin")
site.register(
    "posts",
    posts,
    fields=[
        AdminField("title", required=True),
        AdminField("status", type="select", choices=["draft", "published"], required=True),
    ],
    list_display=["id", "title", "status"],
    search_fields=["title"],
    filters=["status"],
)
mount_admin(app, prefix="/admin", site=site)


@app.get("/")
async def index(request: Request) -> HTMLResponse:
    analytics.track_pageview("/", visitor_id="demo-visitor")
    return views.render_response("home", {"title": "Spanstack advanced3"}, request=request)


@app.get("/stats")
async def stats(request: Request) -> dict[str, Any]:
    return asdict(analytics.dashboard())


@app.get("/signup")
async def signup_page(request: Request) -> HTMLResponse:
    return HTMLResponse(signup_form.render(action="/signup", include_style=True))


@app.post("/signup")
async def signup_submit(request: Request) -> Any:
    data = await request.form()
    result = signup_form.validate(dict(data))
    if not result.is_valid:
        return HTMLResponse(
            signup_form.bind(dict(data)).render(action="/signup", include_style=True),
            status_code=422,
        )
    submission = submissions.save("signup", result.cleaned_data)
    analytics.track(
        "signup", visitor_id="demo-visitor", properties={"plan": result.cleaned_data["plan"]}
    )
    return {"ok": True, "submission_id": submission.id}
