# Admin generator (`spanstack-admin`)

Status: **TESTED** (0.17.0-alpha). Package README is the source; mirrored here.

Model-driven CRUD admin for Spanstack over dict-record repositories:
search/filter/sort/pagination, create/edit forms (spanstack-forms),
delete + bulk actions, per-resource permissions, audit log hooks and a
dashboard. Branded with the spanstack-ui CSS.

```python
from spanstack_core import Application
from spanstack_admin import (
    AdminField,
    AdminSite,
    InMemoryAuditStore,
    InMemoryRepository,
    SQLiteRepository,
    mount_admin,
)

app = Application("myproject")

site = AdminSite(
    title="My Admin",
    permission=lambda user, action, resource, record: bool(user and user.is_staff),
    audit_store=InMemoryAuditStore(),
    csrf_secret=SECRET,  # or use spanstack-http CSRFMiddleware
    user_provider=lambda request: request.state.get("user"),
)
site.register(
    "posts",
    SQLiteRepository("app.db", table="posts", columns=["title", "status", "views"]),
    fields=[
        AdminField("title", required=True),
        AdminField(
            "status", type="select", required=True, choices=["draft", "published", "archived"]
        ),
        AdminField("views", type="number"),
    ],
    list_display=["id", "title", "status", "views"],
    search_fields=["title"],
    filters=["status"],
    ordering=["-views"],
)
mount_admin(app, prefix="/admin", site=site)
# …or in one call: site = mount_admin(app, prefix="/admin", title="My Admin",
#                                    permission=..., csrf_secret=SECRET)
# …or standalone ASGI:  admin_app = site.asgi_app("/admin")
```

Routes under the prefix: `GET /` dashboard (counts, recent records, recent
audit), `GET /{resource}/` list (`?q=&filter_<field>=&ordering=-views&page=`),
`GET|POST /{resource}/new/`, `GET|POST /{resource}/{id}/` edit,
`GET|POST /{resource}/{id}/delete/`, `POST /{resource}/bulk/`
(`action` + repeated `selected`). Successful POSTs redirect (303) to the
list; validation errors re-render with 422; permission denials are 403.

Repositories implement a small protocol (`list/get/create/update/delete`
over dicts); `InMemoryRepository` and `SQLiteRepository` are included, so
an ORM adapter only needs those five methods. Fields may be names,
`AdminField`, or `spanstack_forms.FormField`; when omitted they are
inferred from the first record. `readonly_fields` are shown on the edit
page but never accepted from input.

Permissions: `permissions(user, action, resource, record) -> bool` per
resource, falling back to the site callback; `action` is one of
`view/add/change/delete` (bulk actions declare their own, default
`change`; built-in `delete_selected` requires `delete`).

Audit: every create/update/delete/bulk action (and permission denial)
emits an `AuditEntry` to `audit_store` and/or `audit_callback`.

## Limits

- **No auth built in.** With no permission callback every action is
  allowed (local-dev convenience) — supply one and/or mount behind your
  auth middleware. `user_provider` defaults to `request.state["user"]`,
  scope `user`, then session `user`.
- List search/filter/sort/pagination run in Python over `repository.list()`
  — fine for admin-scale data, not a query planner.
- SQLite repository columns have no type affinity (numbers round-trip;
  booleans store as 0/1, dates as ISO strings, dict/list as JSON text).
- Record ids `new` and `bulk` are reserved path segments.
- Permission/audit callbacks are synchronous.
