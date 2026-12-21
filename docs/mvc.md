# MVC Architecture (0.23.0-alpha)

Spanstack applications are **MVC by default**: Models hold data and
validation, Views are `.spans` pages, Controllers handle requests.
API-only projects keep the previous style with `spanstack new --api`,
and the optional ready-made templates are unchanged.

```bash
spanstack new myapp            # MVC project (default)
spanstack new myapi --api      # previous API-style project
spanstack new shop --template store   # optional template (unchanged)
cd myapp && spanstack dev --app app.main:app
```

Generated MVC structure:

```
myapp/
  app/
    models/        Post.py ...        (spanstack_mvc.Model)
    views/         *.spans pages      (layouts/, partials/, components/)
    controllers/   *_controller.py    (spanstack_mvc.Controller)
    routes/        web.py             (Route facade registration)
    main.py        Application + ViewEngine wiring
  public/          css/app.css, js/app.js (their own extensions)
  database/        migrations/, seeders.py
  config/  tests/
```

Only framework pages use `.spans`. Python stays `.py`, CSS `.css`,
JavaScript/TypeScript `.js`/`.tsx` (Studio, frontend templates),
generated visual sites stay `.html` — see the audit in
[feature-status.md](feature-status.md).

## Models

```python
from spanstack_mvc import Model
from spanstack_orm import IntegerField, StringField, TextField


class Post(Model):
    table = "posts"
    fillable = ["title", "body"]
    rules = {"title": "required|min:3|max:120", "body": "required|min:10"}

    id = IntegerField(primary_key=True, auto_increment=True)
    title = StringField(max_length=120)
    body = TextField()
```

`spanstack_mvc.Model` extends the ORM model (relationships, query
builder, soft deletes, events) and validates on save. `rules` accepts
string rules (`required`, `min:n`, `max:n`, `email`, `url`, `integer`,
`number`, `boolean`, `in:a,b`) or `spanstack_validation` fields/schemas.
Helpers: `Post.all()`, `Post.find_or_fail(id)`,
`Post.create_validated(**data)`, `Post.paginate(page, per_page)`,
`post.errors()`.

## Views (`.spans` pages)

A view file starts with `@view`, which distinguishes it from a
`.spans` program (the language checker/formatter/linter skip views;
render them with `ViewEngine`).

```spans
@view
@extends("layouts/app")
@section("title")Posts@endsection
@section("content")
  <h1>Posts</h1>
  @foreach(post in posts)
    <article>
      <h2><a href="{{ url('posts.show', id=post.id) }}">{{ post.title }}</a></h2>
      <p>{{ post.body }}</p>
    </article>
  @endforeach
  @component("alert", type="success")Saved.  @endcomponent
  <form method="post" action="{{ url('posts.store') }}">
    @csrf
    <input name="title" value="{{ old('title') }}">
    <button>Publish</button>
  </form>
@endsection
```

Syntax:

| Syntax | Meaning |
|---|---|
| `@view` | first line; marks a view file |
| `@extends("layouts/app")` | layout inheritance |
| `@section("content") … @endsection` | named section |
| `@yield("content")` | layout placeholder |
| `@include("partials/nav")` / `@include("x", a=1)` | partial |
| `@component("alert", type="success") … @endcomponent` | component; inner content is `{{ slot }}` |
| `@if(expr)` `@elseif` `@else` `@endif` | conditionals |
| `@foreach(item in items)` `@endforeach` | loops (`loop.index` etc.) |
| `{{ expr }}` | escaped output (autoescape, XSS-safe) |
| `{!! expr !!}` | raw output (trusted HTML only) |
| `{{-- comment --}}` | comment |
| `@csrf` / `@method("PUT")` | hidden form fields |
| `{% if %}…{% endif %}` | legacy template tags still work |

Helpers: `url('posts.show', id=post.id)` / `route(...)` (named-route
URL generation), `asset('css/app.css')`, `csrf_token()`,
`csrf_field()`, `method_field('PUT')`, `old('title')`. Only these
registered helpers are callable from a view — arbitrary method calls
stay forbidden, and attribute access never reaches private names.

`ViewEngine(views_dir)` resolves `posts/index`, `posts.index` and
`posts/index.spans`; partials/components fall back to `partials/` and
`components/`. Compiled views are cached (mtime-invalidated, bounded);
`engine.share(key, value)` and `engine.composer(name, fn)` provide
shared data. Path traversal outside the views directory is rejected.

The framework ships `.spans` pages for welcome, errors
(`errors/404`, `errors/500`), auth (`auth/login`, `auth/register`),
a layout, nav partial and alert component:
`spanstack_mvc.welcome_page()`, `error_page(status)`,
`auth_page("login")`. The admin panel shell and the core debug error
page are also `.spans` views.

## Controllers

```python
from spanstack_mvc import Controller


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
```

Helpers: `view()`, `json()`, `redirect()` (URL or route name),
`back()`, `abort(status)`, `validate(schema_or_rules)`.
Controllers are built through the DI container, so constructor
injection works; action parameters get path params, the request and
injected services by annotation, as before.

## Routes

```python
from spanstack_mvc import Route, ViewEngine

views = ViewEngine("app/views")
route = Route(app.router, views=views)
route.resource("/posts", PostController, name="posts")
route.view("/about", "pages/about", {"title": "About"}, name="about")
```

Web resource routes (only actions the controller defines):

```
GET        /posts            index    posts.index
GET        /posts/create     create   posts.create
POST       /posts            store    posts.store
GET        /posts/{id}       show     posts.show
GET        /posts/{id}/edit  edit     posts.edit
PUT|PATCH  /posts/{id}       update   posts.update
DELETE     /posts/{id}       destroy  posts.destroy
```

`app.mvc(prefix, Controller, views=views)` registers `@action`
methods; `app.mvc_resource(...)` is the web resource above;
`router.resource(..., web=True)` is the same at router level. The
API resource (`index/store/show/update/destroy`) is unchanged.
Named routes + `app.url_for("posts.show", id=1)` work as before.

## Generators

```bash
spanstack make:model Post          # app/models/post.py (MVC project)
spanstack make:controller Post     # app/controllers/post_controller.py
spanstack make:view posts/index    # app/views/posts/index.spans
spanstack make:mvc Post            # model + controller + 4 views
```

`--path`, `--dry-run`, `--force` work as with the other generators.
In a non-MVC project `make:model` keeps the legacy `models/` location.

## Example

`examples/blog` is a full MVC app: models, web + API controllers,
`.spans` layout/partials/components, routes module — same endpoints
as before (`/`, `/posts/{id}`, `POST /posts`, `/api/posts`, comments,
`/health`).

## Honest limits

- Views are server-rendered pages, not a component framework; no
  client hydration. Raw `{!! !!}` output is the author's
  responsibility.
- Helper calls are limited to the registered set; expressions cannot
  call methods (by design, XSS/sandbox safety).
- String validation rules cover the common cases; use
  `spanstack_validation` fields for anything richer.
- Still alpha, not production-ready. See
  [known-limitations.md](known-limitations.md).


## MVC across projects (0.23)

Since 0.23 the MVC layout is used consistently across Spanstack's
own projects, not only `spanstack new`:

- **Optional templates** (`spanstack new --template <id>`) generate
  `app/models`, `app/controllers/main.py`,
  `app/views/layouts/app.spans` + `app/views/home.spans`,
  `app/support/common.py`, `routes.py`, `public/css|js`, with
  `spanstack-mvc` vendored. See [templates.md](templates.md).
- **Examples**: blog, hello-world, spanstack-crud-app (Tasks) and
  spanstack-cms use the same layout; advanced3/4/5 landing pages
  and the fullstack-vanilla / ai-chat shells are `.spans` views.
  API-only, CLI, React/Vue and generated-output examples keep
  their shape — see `examples/MVC-AUDIT.md` for the per-example
  audit and reasons.
