# spanstack-mvc

MVC for Spanstack: validating models, `.spans` views, controllers with
view/redirect/validation helpers, and web resource routing. Depends on
`spanstack-http`, `spanstack-routing`, `spanstack-templates`,
`spanstack-orm` and `spanstack-validation`.

```python
from spanstack_core import Application
from spanstack_mvc import Controller, Model, Route, ViewEngine
from spanstack_orm import IntegerField, StringField, TextField


class Post(Model):
    table = "posts"
    fillable = ["title", "body"]
    rules = {"title": "required|min:3|max:120", "body": "required|min:10"}

    id = IntegerField(primary_key=True, auto_increment=True)
    title = StringField(max_length=120)
    body = TextField()


class PostController(Controller):
    middleware = {"store": [require_auth]}  # per-action middleware

    async def index(self):
        return self.view("posts/index", {"posts": Post.all()})

    async def show(self, id: int):
        return self.view("posts/show", {"post": Post.find_or_fail(id)})

    async def store(self):
        data = await self.validate(Post.rules)
        post = Post.create_validated(**data)
        return self.redirect("posts.show", id=post.id)


app = Application("blog")
views = ViewEngine("app/views")
route = Route(app.router, views=views)
route.resource("/posts", PostController, name="posts")
route.view("/about", "pages/about", {"title": "About"}, name="about")
# or: app.mvc_resource("/posts", PostController, views=views)
#     app.mvc("/admin", AdminController, views=views)  # @action methods
```

## Models

`Model` extends the ORM model (relationships, query builder, soft
deletes, events) and validates on save. `rules` maps field names to
string rules (`required`, `nullable`, `string`, `email`, `url`,
`integer`, `number`, `boolean`, `min:n`, `max:n`, `in:a,b`), to
`spanstack_validation` fields, or is a whole `Schema`. Helpers:
`all()`, `find_or_fail(id)`, `create_validated(**data)`,
`paginate(page, per_page)`, `errors()`, `to_dict()`/`from_dict()`,
`get_route_key()`. Mass assignment respects `fillable`/`guarded`;
`from_dict` is a trusted round-trip helper, not for request data.

## Views

A view is a `.spans` file starting with `@view`. Directives:
`@extends("layouts/app")`, `@section("content") … @endsection`,
`@yield("content")`, `@include("partials/nav")` /
`@include("x", a=1)`, `@component("alert", type="success") … @endcomponent`
(inner content is `{{ slot }}`), `@if/@elseif/@else/@endif`,
`@foreach(item in items)/@endforeach`, `@csrf`, `@method("PUT")`,
`@auth/@guest`, `{{ expr }}` (escaped), `{!! expr !!}` (raw),
`{{-- comment --}}`; legacy `{% %}` tags pass through. Helpers callable
from views: `url()`/`route()`, `asset()`, `csrf_token()`,
`csrf_field()`, `method_field()`, `old()` — nothing else is callable,
and attribute access never reaches private names.

`ViewEngine(views_dir)` resolves `posts/index`, `posts.index` and
`posts/index.spans`; includes fall back to `partials/` then
`components/`, components the other way round. In-memory `templates=`
win over files; the shipped pages (`welcome`, `errors/404`,
`errors/500`, `auth/login`, `auth/register`, layout, nav, alert) are
the last resort and render with no setup via `welcome_page()`,
`error_page(status)` and `auth_page("login")`. Compiled views are
cached (bounded, mtime-invalidated); `share(key, value)` and
`composer(name_or_*, fn)` provide shared data. Path traversal outside
the views directory is rejected.

## Controllers and routes

Helpers: `view()`, `json()`, `redirect()` (URL or route name),
`back()`, `abort(status)`, `validate(schema_or_rules)` /
`validate_data(...)`. Controllers are built through the DI container,
so constructor injection works; `self.request`/`router`/`views`/`app`
are injected per request. Per-action middleware comes from the class
`middleware` dict (`"*"` plus action names) and/or the
`@middleware(...)` decorator (alias the import if the class also
defines the `middleware` attribute above the decorated method).

Web resource routes register only the actions the controller defines:

```
GET        /posts            index    posts.index
GET        /posts/create     create   posts.create
POST       /posts            store    posts.store
GET        /posts/{id}       show     posts.show
GET        /posts/{id}/edit  edit     posts.edit
PUT|PATCH  /posts/{id}       update   posts.update
DELETE     /posts/{id}       destroy  posts.destroy
```

`router.resource(..., web=True)` is the same at router level; the API
resource (`index/store/show/update/destroy`) is unchanged.

## Packaging

Part of the Spanstack chain (`spanstack-http` ← `spanstack-routing` ←
`spanstack-core` / `spanstack-mvc` ← `spanstack-cli`); depends on
`spanstack-http`, `spanstack-routing`, `spanstack-templates`,
`spanstack-orm` and `spanstack-validation`. Most users install the root
meta-package instead: `spanstack` for the small chain, or
`spanstack[full]` for the complete 82-package ecosystem.

Alpha software (0.24.0-alpha); APIs may change. MIT licensed — see
`LICENSE`. Source: https://github.com/zaydsafi/spanstack
