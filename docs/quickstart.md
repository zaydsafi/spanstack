# Quickstart

Build your first Spanstack MVC app in a few minutes.

> **Install status (honest):** Spanstack is **0.25.0-alpha** and is
> **not published to PyPI yet** — `pip install spanstack` does not
> install this framework today. The supported way to try it is
> **from source**, below. A future `pip install spanstack` (and
> `uv add spanstack`) is planned only after the launch gates in
> [release-checklist.md](release-checklist.md) — trademark, domain,
> package-namespace reservation, hosting, licence, security contact.
> Alpha APIs may break between minor versions; see
> [api-stability.md](api-stability.md).

## 1. Install from source

Requirements: Python 3.11+ (3.13 tested), [uv](https://docs.astral.sh/uv/).
Rust and Node are optional (native acceleration / JS SDKs); every
native function has a Python fallback.

```bash
git clone <repository-url> spanstack
cd spanstack
uv sync                      # workspace venv + all packages
uv run spanstack --version
uv run spanstack doctor      # environment/package check
```

## 2. Create an MVC project

The default project is MVC: Models, `.spans` Views, Controllers.

```bash
uv run spanstack new myapp
cd myapp
uv run spanstack dev --app app.main:app
# open http://127.0.0.1:8000/
```

Stop the server with Ctrl+C. (`spanstack new myapi --api` keeps the
previous API-only style; `spanstack templates` lists optional
ready-made full-stack apps — see [templates.md](templates.md).)

Generated layout:

```
myapp/
  app/
    models/        # spanstack_mvc.Model classes
    views/         # *.spans pages (layouts/, partials/, components/)
    controllers/   # *_controller.py (spanstack_mvc.Controller)
    routes/        # web.py — Route facade registration
    main.py        # Application + ViewEngine wiring
  public/          # css/app.css, js/app.js
  database/        # migrations/, seeders.py
  config/  tests/
```

## 3. Add a resource: model, controller, views, route

Scaffold a `Post` resource (model + controller + views), or write
the pieces by hand as below:

```bash
uv run spanstack make:mvc Post
```

### Model — `app/models/post.py`

Models hold data and validation rules; `spanstack_mvc.Model`
extends the ORM model (query builder, relationships, soft deletes).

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

### Controller — `app/controllers/post_controller.py`

Controllers handle requests and return views, JSON, or redirects.

```python
from spanstack_mvc import Controller

from app.models.post import Post


class PostController(Controller):
    async def index(self):
        return self.view("posts/index", {"posts": Post.all()})

    async def show(self, id: int):
        return self.view("posts/show", {"post": Post.find_or_fail(id)})

    async def store(self):
        data = await self.validate(Post.rules)
        post = Post.create_validated(**data)
        return self.redirect("posts.show", id=post.id)
```

### View — `app/views/posts/index.spans`

Views are `.spans` pages. `{{ }}` output is HTML-escaped by default.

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
@endsection
```

### Route — register the resource

Web resource routes map the conventional actions
(`index/create/store/show/edit/update/destroy`) and name them
(`posts.index`, `posts.show`, …) for `url(...)` in views:

```python
from spanstack_mvc import Route, ViewEngine

from app.controllers.post_controller import PostController

views = ViewEngine("app/views")
route = Route(app.router, views=views)
route.resource("/posts", PostController, name="posts")
```

In a generated project this registration lives in the routes module
wired up by `app/main.py`; add your resource there alongside the
existing routes. Full MVC reference: [mvc.md](mvc.md).

## 4. Run and test

```bash
uv run spanstack routes --app app.main:app   # list routes
uv run spanstack dev --app app.main:app      # http://127.0.0.1:8000/ and /posts
uv run spanstack test                        # project test suite
```

The bundled dev server is for local development only. For any shared
deployment use a real ASGI server, set a strong secret in the
environment (never commit it), and remember this alpha is not
production-ready — see [known-limitations.md](known-limitations.md)
and [deployment.md](deployment.md) (templates are STRUCTURAL).

## Where to go next

- MVC in depth: [mvc.md](mvc.md) · Architecture:
  [architecture.md](architecture.md) · Decisions:
  [architecture/decisions/](architecture/decisions/README.md)
- Database/ORM: [database.md](database.md) · Language:
  [language.md](language.md) · Frontend: [frontend.md](frontend.md)
- Optional ready-made templates: [templates.md](templates.md)
- Global/i18n/RTL: [global.md](global.md)
- Honest status: [feature-status.md](feature-status.md),
  [compatibility.md](compatibility.md),
  [support-policy.md](support-policy.md),
  [api-stability.md](api-stability.md)
- Help: [../SUPPORT.md](../SUPPORT.md) ·
  Contribute: [../CONTRIBUTING.md](../CONTRIBUTING.md)
