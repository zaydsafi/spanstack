"""spanstack-mvc: models, .spans views, controllers, web routing."""

import os

import pytest
from spanstack_core import Application
from spanstack_database import Database
from spanstack_http import HTTPException, Request, TestClient
from spanstack_mvc import (
    VIEW_DIRECTIVE,
    WEB_RESOURCE_ACTIONS,
    Controller,
    Model,
    Route,
    ViewEngine,
    ViewNotFound,
    attach_views,
    auth_page,
    default_engine,
    error_page,
    is_view_source,
    parse_rules,
    register_mvc,
    register_resource,
    welcome_page,
)
from spanstack_mvc import middleware as middleware_decorator
from spanstack_orm import (
    IntegerField,
    MassAssignmentError,
    ModelNotFoundError,
    StringField,
    TextField,
)
from spanstack_routing import Router, action
from spanstack_templates import TemplateSyntaxError
from spanstack_validation import Email, Schema, String, ValidationError


@pytest.fixture()
def db():
    database = Database("sqlite:///:memory:")
    Model.set_database(database)
    yield database
    Model.set_database(None)
    Database.set_default(None)
    database.close()


def make_post():
    class Post(Model):
        table = "posts"
        fillable = ["title", "body", "views"]
        rules = {
            "title": "required|min:3|max:120",
            "body": "required|min:5",
            "views": "integer|min:0",
        }

        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField(max_length=120)
        body = TextField()
        views = IntegerField(default=0)

    Post.create_table()
    return Post


def fake_request(state=None, headers=None, path="/"):
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "state": dict(state or {}),
    }
    return Request(scope)


# ---------------------------------------------------------------------------
# Model: string rules and validation
# ---------------------------------------------------------------------------


def test_model_string_rules_validate_and_clean(db):
    Post = make_post()
    post = Post(title="  Hello world  ", body="A fine body", views="7")
    assert post.validate() is True
    assert post.title == "Hello world"  # stripped by validation write-back
    assert post.views == 7
    assert post.errors() == {}


def test_model_required_min_max_errors(db):
    Post = make_post()
    post = Post(title="hi", body="")
    assert post.is_valid() is False
    errors = post.errors()
    assert "title" in errors and "body" in errors
    with pytest.raises(ValidationError):
        post.validate()
    post.title = "Long enough"
    post.body = "Long enough body"
    assert post.is_valid() is True
    assert post.errors() == {}


def test_parse_rules_all_string_rule_types():
    schema = parse_rules(
        {
            "email": "required|email",
            "site": "url",
            "age": "required|integer|min:18|max:99",
            "price": "number|min:0.5",
            "active": "boolean",
            "role": "in:admin,editor,viewer",
            "level": "integer|in:1,2,3",
        }
    )
    cleaned = schema.validate(
        {
            "email": "a@example.com",
            "site": "https://example.com",
            "age": "36",
            "price": "2.5",
            "active": "yes",
            "role": "editor",
            "level": "2",
        }
    )
    assert cleaned == {
        "email": "a@example.com",
        "site": "https://example.com",
        "age": 36,
        "price": 2.5,
        "active": True,
        "role": "editor",
        "level": 2,
    }
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"email": "nope", "age": 12, "role": "root"})
    assert {"email", "age", "role"} <= set(excinfo.value.errors)


def test_parse_rules_rejects_unknown_and_conflicting_rules():
    with pytest.raises(ValueError, match="unknown validation rule"):
        parse_rules({"title": "required|banana"})
    with pytest.raises(ValueError, match="conflicting type rules"):
        parse_rules({"title": "email|integer"})
    with pytest.raises(ValueError, match="must be numbers"):
        parse_rules({"level": "integer|in:a,b"})
    with pytest.raises(TypeError):
        parse_rules({"title": 42})


def test_model_field_and_schema_rules(db):
    class Author(Model):
        table = "authors"
        fillable = ["name", "email"]
        rules = {"name": String(min_length=2), "email": Email()}

        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        email = StringField()

    Author.create_table()
    assert Author(name="Ada", email="ada@example.com").is_valid()
    assert not Author(name="A", email="nope").is_valid()

    class Editor(Model):
        table = "editors"
        fillable = ["name"]
        rules = Schema({"name": String(min_length=2)})

        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()

    Editor.create_table()
    assert Editor(name="Grace").is_valid()
    assert Editor.validation_schema() is Editor.rules


def test_rules_schema_is_cached(db):
    Post = make_post()
    assert Post.validation_schema() is Post.validation_schema()
    assert parse_rules({"title": "required|min:3"}) is parse_rules({"title": "required|min:3"})


def test_optional_and_nullable_fields_accept_none(db):
    class Note(Model):
        table = "notes"
        fillable = ["title", "subtitle"]
        rules = {"title": "required", "subtitle": "nullable|min:2"}

        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()
        subtitle = StringField(nullable=True)

    Note.create_table()
    assert Note(title="Hi").is_valid()
    assert not Note(title=None).is_valid()


def test_validate_on_save_blocks_invalid_create(db):
    Post = make_post()
    with pytest.raises(ValidationError):
        Post.create(title="hi", body="body text")
    assert Post.count() == 0
    post = Post.create(title="Valid title", body="body text")
    assert post.id == 1


def test_validate_on_save_can_be_disabled(db):
    class Draft(Model):
        table = "drafts"
        fillable = ["title"]
        rules = {"title": "required|min:10"}
        validate_on_save = False

        id = IntegerField(primary_key=True, auto_increment=True)
        title = StringField()

    Draft.create_table()
    assert Draft.create(title="hi").id == 1
    assert not Draft(title="hi").is_valid()


# ---------------------------------------------------------------------------
# Model: CRUD helpers, mass assignment, serialization
# ---------------------------------------------------------------------------


def test_create_validated_persists_and_rejects(db):
    Post = make_post()
    post = Post.create_validated(title="Hello", body="body text")
    assert post.id == 1 and Post.count() == 1
    with pytest.raises(ValidationError):
        Post.create_validated({"title": "hi", "body": "body text"})
    assert Post.count() == 1


def test_fillable_and_guarded_respected(db):
    Post = make_post()
    with pytest.raises(MassAssignmentError):
        Post.create_validated(title="Hello", body="body text", is_admin=True)

    class Account(Model):
        table = "accounts"
        guarded = ["secret"]
        rules = {"name": "required"}

        id = IntegerField(primary_key=True, auto_increment=True)
        name = StringField()
        secret = StringField(nullable=True)

    Account.create_table()
    assert Account.create_validated(name="Ada").id == 1
    with pytest.raises(MassAssignmentError):
        Account.create_validated(name="Ada", secret="x")


def test_all_find_or_fail_paginate(db):
    Post = make_post()
    for index in range(1, 6):
        Post.create_validated(title=f"Post {index}", body="body text")
    assert [post.title for post in Post.all()] == [f"Post {i}" for i in range(1, 6)]
    assert Post.find_or_fail(3).title == "Post 3"
    with pytest.raises(ModelNotFoundError):
        Post.find_or_fail(99)
    page = Post.paginate(page=2, per_page=2)
    assert page["total"] == 5 and page["pages"] == 3
    assert [post.title for post in page["data"]] == ["Post 3", "Post 4"]
    assert page["has_next"] and page["has_previous"]
    assert Post.paginate(page=0, per_page=0)["page"] == 1


def test_to_dict_from_dict_roundtrip(db):
    Post = make_post()
    post = Post.create_validated(title="Hello", body="body text", views=3)
    data = post.to_dict()
    clone = Post.from_dict({**data, "unknown_key": "ignored"})
    assert clone.id == post.id
    assert clone.title == "Hello" and clone.views == 3
    assert clone.exists is True
    clone.title = "Updated"
    clone.save()
    assert Post.count() == 1
    assert Post.find_or_fail(post.id).title == "Updated"


def test_route_key(db):
    class Page(Model):
        table = "pages"
        fillable = ["slug", "title"]
        rules = {"slug": "required", "title": "required"}
        route_key_name = "slug"

        id = IntegerField(primary_key=True, auto_increment=True)
        slug = StringField()
        title = StringField()

    Page.create_table()
    page = Page.create_validated(slug="about-us", title="About")
    assert page.get_route_key() == "about-us"
    assert page.get_route_key_name() == "slug"
    assert Model.route_key_name == "id"


# ---------------------------------------------------------------------------
# Views: resolution, layout, partials, components
# ---------------------------------------------------------------------------


def test_view_name_resolution_dict():
    engine = ViewEngine(templates={"posts/index": "@view\nPosts"})
    assert engine.render("posts/index") == "Posts"
    assert engine.render("posts.index") == "Posts"
    assert engine.render("posts/index.spans") == "Posts"
    assert engine.exists("posts.index")
    assert not engine.exists("posts/missing")


def test_view_name_resolution_directory_and_fallbacks(tmp_path):
    (tmp_path / "posts").mkdir()
    (tmp_path / "partials").mkdir()
    (tmp_path / "components").mkdir()
    (tmp_path / "posts" / "index.spans").write_text(
        '@view\n@include("nav")|@component("badge", type="info")New@endcomponent'
    )
    (tmp_path / "partials" / "nav.spans").write_text("@view\nNAV")
    (tmp_path / "components" / "badge.spans").write_text("@view\n[{{ type }}]{{ slot }}")
    engine = ViewEngine(tmp_path)
    assert engine.render("posts.index") == "NAV|[info]New"
    assert engine.render("nav") == "NAV"  # partials fallback for plain names too


def test_dict_templates_win_over_directory_and_shipped(tmp_path):
    (tmp_path / "welcome.spans").write_text("@view\nFrom directory")
    engine = ViewEngine(tmp_path, templates={"welcome": "@view\nFrom dict"})
    assert engine.render("welcome") == "From dict"
    assert ViewEngine(tmp_path).render("welcome") == "From directory"


def test_layout_sections_and_yield_default():
    engine = ViewEngine(
        templates={
            "layouts/app": '@view\n<title>@yield("title", "Default")</title>'
            '<body>@yield("content")</body>',
            "page": '@view\n@extends("layouts/app")\n@section("title")Hi@endsection'
            '@section("content")Body {{ name }}@endsection',
            "plain": '@view\n@extends("layouts/app")@section("content")Only@endsection',
        }
    )
    assert engine.render("page", {"name": "Ada"}) == "<title>Hi</title><body>Body Ada</body>"
    assert engine.render("plain") == "<title>Default</title><body>Only</body>"


def test_inline_section():
    engine = ViewEngine(
        templates={
            "layouts/app": '@view\n<title>@yield("title")</title>',
            "page": '@view\n@extends("layouts/app")@section("title", "Inline")',
        }
    )
    assert engine.render("page") == "<title>Inline</title>"


def test_include_with_kwargs_does_not_leak():
    engine = ViewEngine(
        templates={
            "bit": "@view\n{{ label }}-{{ suffix }}",
            "page": '@view\n@include("bit", label="in", suffix="!")|{{ label }}',
        }
    )
    assert engine.render("page", {"label": "out"}) == "in-!|out"


def test_component_props_and_slot_escaping():
    engine = ViewEngine(
        templates={
            "components/alert": '@view\n<div class="alert-{{ type }}">{{ slot }}</div>',
            "page": '@view\n@component("alert", type="success")Saved {{ name }}@endcomponent',
        }
    )
    assert engine.render("page", {"name": "<b>"}) == (
        '<div class="alert-success">Saved &lt;b&gt;</div>'
    )


def test_shipped_component_and_partial_fallback():
    engine = ViewEngine(templates={"page": '@view\n@component("alert")Hi@endcomponent'})
    assert "alert-info" in engine.render("page")
    assert "<nav" in engine.render("partials/nav")


# ---------------------------------------------------------------------------
# Views: syntax and helpers
# ---------------------------------------------------------------------------


def test_if_elseif_else_and_foreach():
    engine = ViewEngine(
        templates={
            "page": (
                "@view\n@if(n > 2)big@elseif(n == 2)two@else small@endif:"
                "@foreach(x in xs){{ loop.index }}={{ x }};@endforeach"
            )
        }
    )
    assert engine.render("page", {"n": 2, "xs": ["a", "b"]}) == "two:1=a;2=b;"
    assert engine.render("page", {"n": 5, "xs": []}) == "big:"
    assert engine.render("page", {"n": 1, "xs": []}) == " small:"


def test_for_loop_and_legacy_tags():
    engine = ViewEngine(
        templates={
            "page": "@view\n@for(x in xs){{ x }}@endfor|{% if ok %}yes{% endif %}",
        }
    )
    assert engine.render("page", {"xs": [1, 2], "ok": True}) == "12|yes"


def test_escaping_raw_and_comments():
    engine = ViewEngine(
        templates={"page": "@view\n{{ html }}|{!! html !!}{{-- hidden {{ html }} --}}"}
    )
    assert engine.render("page", {"html": "<b>x</b>"}) == "&lt;b&gt;x&lt;/b&gt;|<b>x</b>"


def test_autoescape_can_be_disabled():
    engine = ViewEngine(templates={"page": "@view\n{{ html }}"}, autoescape=False)
    assert engine.render("page", {"html": "<b>"}) == "<b>"


def test_url_asset_helpers_with_router():
    router = Router()

    async def show(id):
        return {}

    router.add_route("/posts/{id:int}", show, name="posts.show")
    engine = ViewEngine(
        templates={
            "page": "@view\n{{ url('posts.show', id=3) }}|{{ route('posts.show', id=4) }}"
            "|{{ url('missing') }}|{{ asset('css/app.css') }}|{{ asset('/js/app.js') }}"
        },
        router=router,
        static_url="/assets",
    )
    assert (
        engine.render("page") == "/posts/3|/posts/4|/missing|/assets/css/app.css|/assets/js/app.js"
    )


def test_csrf_method_old_helpers_from_request():
    engine = ViewEngine(
        templates={
            "page": '@view\n@csrf|@method("PUT")|{{ csrf_token }}|{{ csrf_token() }}'
            "|{{ old('title') }}|{{ old('nope', 'fallback') }}"
        }
    )
    request = fake_request(state={"csrf_token": "tok<en", "old_input": {"title": "Draft"}})
    html = engine.render("page", request=request)
    assert '<input type="hidden" name="_csrf" value="tok&lt;en">' in html
    assert '<input type="hidden" name="_method" value="PUT">' in html
    assert "|tok&lt;en|tok&lt;en|Draft|fallback" in html


def test_request_user_errors_and_auth_directives():
    engine = ViewEngine(
        templates={
            "page": "@view\n@auth Hello {{ user.name }} @endauth@guest Guest @endguest"
            "{{ errors.title|first }}"
        }
    )
    request = fake_request(state={"user": {"name": "Ada"}, "errors": {"title": ["Required"]}})
    assert engine.render("page", request=request) == " Hello Ada Required"
    assert "Guest" in engine.render("page")


def test_only_registered_helpers_are_callable():
    engine = ViewEngine(templates={"bad": "@view\n{{ evil() }}"})
    with pytest.raises(TemplateSyntaxError):
        engine.render("bad")
    engine = ViewEngine(templates={"bad": "@view\n{{ user.delete() }}"})
    with pytest.raises(TemplateSyntaxError):
        engine.render("bad", {"user": object()})


def test_at_escape_and_prose_directives():
    engine = ViewEngine(templates={"page": "@view\n@@if literal, mail me@example.com @if you can"})
    assert engine.render("page") == "@if literal, mail me@example.com @if you can"


def test_is_view_source_and_directive_stripping():
    assert VIEW_DIRECTIVE == "@view"
    assert is_view_source("@view\n<h1>Hi</h1>")
    assert is_view_source("\n\n  @view\n<h1>Hi</h1>")
    assert not is_view_source("@viewx\n<h1>Hi</h1>")
    assert not is_view_source("<h1>Hi</h1>\n@view")
    assert not is_view_source("")
    engine = ViewEngine(templates={"page": "\n\n@view\nHello"})
    assert engine.render("page").strip() == "Hello"


def test_transform_source():
    engine = ViewEngine(templates={"bit": "@view\nbit", "components/alert": "@view\n{{ slot }}"})
    transformed = engine.transform_source(
        '@view\n@extends("layouts/app")@section("content")'
        '@include("bit", a=1)@component("alert", type="x")Hi@endcomponent@endsection'
    )
    assert '{% extends "layouts/app.spans" %}' in transformed
    assert "{% block content %}" in transformed
    assert '{% include "bit.spans" with a=1 %}' in transformed
    assert '{% component "components/alert.spans" type="x" %}' in transformed
    assert "{% endcomponent %}{% endblock %}" in transformed


# ---------------------------------------------------------------------------
# Views: shared data, composers, cache, traversal
# ---------------------------------------------------------------------------


def test_shared_data_and_composers():
    engine = ViewEngine(
        templates={
            "posts/index": "@view\n{{ app_name }}:{{ extra }}:{{ who }}",
            "other": "@view\n{{ app_name }}:{{ extra }}",
        }
    )
    engine.share("app_name", "Blog")
    engine.composer("posts/*", lambda context, request: {"extra": "posts!"})
    engine.composer("*", lambda context, request: {"who": "composer"})
    # Explicit context wins over composer and shared data.
    assert engine.render("posts/index", {"who": "explicit"}) == "Blog:posts!:explicit"
    assert engine.render("other") == "Blog:"


def test_composer_decorator_and_dotted_glob():
    engine = ViewEngine(templates={"posts/index": "@view\n{{ extra }}"})

    @engine.composer("posts.*")
    def add_extra(context):
        return {"extra": "yes"}

    assert engine.render("posts/index") == "yes"


def test_cache_hit_mtime_invalidation_and_clear(tmp_path):
    view = tmp_path / "page.spans"
    view.write_text("@view\nOne")
    engine = ViewEngine(tmp_path)
    assert engine.render("page") == "One"
    assert engine.render("page") == "One"
    info = engine.cache_info()
    assert info["enabled"] and info["size"] == 1 and info["hits"] == 1
    view.write_text("@view\nTwo")
    stat = view.stat()
    os.utime(view, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    assert engine.render("page") == "Two"
    engine.clear_cache()
    assert engine.cache_info()["size"] == 0
    assert engine.render("page") == "Two"


def test_cache_is_bounded_and_can_be_disabled():
    engine = ViewEngine(
        templates={name: f"@view\n{name}" for name in ("a", "b", "c")}, cache_size=2
    )
    for name in ("a", "b", "c"):
        engine.render(name)
    info = engine.cache_info()
    assert info["size"] == 2 and info["templates"] == ["b.spans", "c.spans"]

    uncached = ViewEngine(templates={"a": "@view\nA"}, cache=False)
    assert uncached.render("a") == "A"
    assert uncached.cache_info()["size"] == 0


def test_path_traversal_rejected(tmp_path):
    (tmp_path / "views").mkdir()
    (tmp_path / "secret.spans").write_text("@view\nsecret")
    engine = ViewEngine(tmp_path / "views")
    assert not engine.exists("../secret")
    assert not engine.exists("/etc/passwd")
    assert not engine.exists("..\\secret")
    with pytest.raises(ViewNotFound):
        engine.render("../secret")
    with pytest.raises(ViewNotFound):
        engine.render("missing/view")


def test_render_response_status_and_headers():
    engine = ViewEngine(templates={"page": "@view\nHi"})
    response = engine.render_response("page", status=201, headers={"x-test": "1"})
    assert response.status_code == 201
    assert response.body == b"Hi"
    assert response.headers["x-test"] == "1"
    assert engine.view_response("page").status_code == 200


# ---------------------------------------------------------------------------
# Controllers
# ---------------------------------------------------------------------------


def test_controller_view_json_redirect_abort():
    router = Router()

    async def show(id):
        return {}

    router.add_route("/posts/{id:int}", show, name="posts.show")
    engine = ViewEngine(templates={"hello": "@view\nHello {{ name }}"}, router=router)

    class HelloController(Controller):
        pass

    controller = HelloController()
    controller.views = engine
    controller.router = router
    controller.request = fake_request(
        headers={"host": "example.com", "referer": "http://example.com/posts"}
    )
    assert controller.view("hello", {"name": "Ada"}).body == b"Hello Ada"
    assert controller.view("hello", {"name": "Ada"}, status=201).status_code == 201
    response = controller.json({"ok": True}, status=202)
    assert response.status_code == 202 and b'"ok":true' in response.body
    redirect = controller.redirect("posts.show", id=5)
    assert redirect.status_code == 302 and redirect.headers["location"] == "/posts/5"
    assert controller.redirect("/plain").headers["location"] == "/plain"
    assert (
        controller.redirect("https://example.com/x").headers["location"] == "https://example.com/x"
    )
    assert controller.back().headers["location"] == "/posts"
    controller.request = fake_request(
        headers={"host": "example.com", "referer": "http://evil.example/phish"}
    )
    assert controller.back("/home").headers["location"] == "/home"
    with pytest.raises(HTTPException) as excinfo:
        controller.abort(404)
    assert excinfo.value.status_code == 404


def test_controller_json_serializes_models(db):
    Post = make_post()
    post = Post.create_validated(title="Hello", body="body text")
    controller = Controller()
    response = controller.json({"post": post, "posts": [post]})
    assert b'"title":"Hello"' in response.body


def test_controller_validate_data_string_and_field_rules():
    controller = Controller()
    cleaned = controller.validate_data({"title": "required|min:3"}, {"title": " Hello "})
    assert cleaned == {"title": "Hello"}
    assert controller.validate_data({"email": Email()}, {"email": "a@example.com"}) == {
        "email": "a@example.com"
    }
    with pytest.raises(ValidationError):
        controller.validate_data({"title": "required|min:3"}, {"title": "hi"})


@pytest.mark.asyncio
async def test_controller_validate_explicit_data_async():
    controller = Controller()
    assert await controller.validate({"n": "integer"}, {"n": "4"}) == {"n": 4}


def _order_middleware(order, tag):
    async def middleware(request, nxt):
        order.append(tag)
        return await nxt(request)

    return middleware


def test_per_action_middleware_class_dict_and_decorator():
    order = []

    class GuardedController(Controller):
        middleware = {
            "*": [_order_middleware(order, "class-*")],
            "index": [_order_middleware(order, "class-index")],
        }

        @middleware_decorator(_order_middleware(order, "decorator"))
        async def index(self):
            order.append("handler")
            return self.json({"ok": True})

        async def show(self, id):
            order.append("show")
            return self.json({"id": id})

    app = Application("middleware-test")
    route = Route(app.router, views=ViewEngine())
    route.resource(
        "/guarded",
        GuardedController,
        name="guarded",
        middleware=[_order_middleware(order, "registration")],
    )
    client = TestClient(app)
    assert client.get("/guarded").status_code == 200
    assert order == ["registration", "class-*", "class-index", "decorator", "handler"]
    order.clear()
    assert client.get("/guarded/9").json() == {"id": 9}
    assert order == ["registration", "class-*", "show"]


# ---------------------------------------------------------------------------
# Routing facade and web resources
# ---------------------------------------------------------------------------


def make_web_controller():
    class PostController(Controller):
        async def index(self):
            return self.json({"action": "index"})

        async def create(self):
            return self.json({"action": "create"})

        async def store(self):
            return self.json({"action": "store"}, status=201)

        async def show(self, id):
            return self.json({"action": "show", "id": id})

        async def edit(self, id):
            return self.json({"action": "edit", "id": id})

        async def update(self, id):
            return self.json({"action": "update", "id": id})

        async def destroy(self, id):
            return self.json({"action": "destroy", "id": id})

    return PostController


def test_web_resource_routes_names_and_dispatch():
    assert WEB_RESOURCE_ACTIONS == ("index", "create", "store", "show", "edit", "update", "destroy")
    app = Application("web-resource")
    route = Route(app.router, views=ViewEngine())
    routes = route.resource("/posts", make_web_controller(), name="posts")
    assert [(r.methods, r.path, r.name) for r in routes] == [
        (("GET", "HEAD"), "/posts", "posts.index"),
        (("GET", "HEAD"), "/posts/create", "posts.create"),
        (("POST",), "/posts", "posts.store"),
        (("GET", "HEAD"), "/posts/{id:int}", "posts.show"),
        (("GET", "HEAD"), "/posts/{id:int}/edit", "posts.edit"),
        (("PUT", "PATCH"), "/posts/{id:int}", "posts.update"),
        (("DELETE",), "/posts/{id:int}", "posts.destroy"),
    ]
    assert route.url("posts.show", id=7) == "/posts/7"
    assert app.url_for("posts.edit", id=7) == "/posts/7/edit"
    client = TestClient(app)
    assert client.get("/posts").json() == {"action": "index"}
    assert client.get("/posts/create").json() == {"action": "create"}
    assert client.post("/posts").status_code == 201
    assert client.get("/posts/3").json() == {"action": "show", "id": 3}
    assert client.get("/posts/3/edit").json() == {"action": "edit", "id": 3}
    assert client.put("/posts/3").json()["action"] == "update"
    assert client.patch("/posts/3").json()["action"] == "update"
    assert client.delete("/posts/3").json()["action"] == "destroy"


def test_web_resource_only_defined_actions_and_filters():
    class PartialController(Controller):
        async def index(self):
            return self.json({"action": "index"})

        async def show(self, id):
            return self.json({"action": "show", "id": id})

    router = Router()
    routes = register_resource(router, "/things", PartialController, name="things")
    assert [r.name for r in routes] == ["things.index", "things.show"]

    router = Router()
    routes = register_resource(
        router, "/posts", make_web_controller(), name="posts", only=("index", "show")
    )
    assert [r.name for r in routes] == ["posts.index", "posts.show"]

    router = Router()
    routes = register_resource(
        router, "/posts", make_web_controller(), name="posts", except_=("destroy", "edit")
    )
    assert "posts.destroy" not in [r.name for r in routes]
    assert "posts.create" in [r.name for r in routes]


def test_api_resource_unchanged():
    router = Router()
    route = Route(router)
    routes = route.resource("/posts", make_web_controller(), name="posts", api=True)
    assert [r.name for r in routes] == [
        "posts.index",
        "posts.store",
        "posts.show",
        "posts.update",
        "posts.destroy",
    ]


def test_route_facade_verbs_and_view_route():
    app = Application("facade")
    engine = ViewEngine(templates={"pages/about": "@view\nAbout {{ title }}"})
    route = Route(app.router, views=engine)

    @route.get("/health", name="health")
    async def health():
        return {"ok": True}

    async def ping():
        return {"ping": True}

    route.post("/ping", ping, name="ping")
    route.view("/about", "pages/about", {"title": "Us"}, name="about")
    route.view("/dynamic", "pages/about", lambda request: {"title": request.path})

    client = TestClient(app)
    assert client.get("/health").json() == {"ok": True}
    assert client.post("/ping").json() == {"ping": True}
    assert client.get("/about").text == "About Us"
    assert client.get("/dynamic").text == "About /dynamic"
    assert route.url("health") == "/health"
    assert app.router.views is engine
    assert engine.router is app.router


def test_route_facade_controller_action_handler():
    class HomeController(Controller):
        async def hello(self, request, name: str):
            return self.view("hello", {"name": name, "path": request.path})

    app = Application("facade-controller")
    route = Route(
        app.router, views=ViewEngine(templates={"hello": "@view\nHi {{ name }} {{ path }}"})
    )
    route.get("/hello/{name}", HomeController.hello, name="hello", controller=HomeController)
    assert TestClient(app).get("/hello/ada").text == "Hi ada /hello/ada"
    assert route.url("hello", name="ada") == "/hello/ada"


def test_register_mvc_and_attach_views():
    class HomeController(Controller):
        @action(("GET",), "/", name="home")
        async def index(self):
            return self.view("home")

    router = Router()
    engine = ViewEngine(templates={"home": "@view\nHome"})
    assert attach_views(router, engine) is engine
    assert router.views is engine and engine.router is router
    routes = register_mvc(router, "", HomeController, views=engine, name_prefix="")
    assert [r.name for r in routes] == ["home"]


def test_router_mvc_injects_views_router_app():
    seen = {}

    class HomeController(Controller):
        @action(("GET",), "/")
        async def index(self):
            seen["views"] = self.views
            seen["router"] = self.router
            seen["app"] = self.app
            seen["request_path"] = self.request.path
            return self.view("home")

    app = Application("mvc-injection")
    engine = ViewEngine(templates={"home": "@view\nHome page"})
    app.mvc("", HomeController, views=engine)
    response = TestClient(app).get("/")
    assert response.text == "Home page"
    assert seen["views"] is engine
    assert seen["router"] is app.router
    assert seen["app"] is app
    assert seen["request_path"] == "/"
    assert app.views is engine and app.router.app is app


# ---------------------------------------------------------------------------
# Application integration: DI, model + controller + view end to end
# ---------------------------------------------------------------------------


def test_application_container_di_and_mvc_resource(db):
    Post = make_post()
    Post.create_validated(title="First post", body="body text")

    class Greeter:
        def greeting(self):
            return "Welcome"

    class PostController(Controller):
        def __init__(self, greeter: Greeter):
            self.greeter = greeter

        async def index(self):
            return self.view(
                "posts/index", {"posts": Post.all(), "greeting": self.greeter.greeting()}
            )

        async def show(self, id: int):
            return self.view("posts/show", {"post": Post.find_or_fail(id)})

        async def store(self):
            data = await self.validate(Post.rules)
            post = Post.create_validated(**data)
            return self.redirect("posts.show", id=post.id)

    app = Application("blog")
    engine = ViewEngine(
        templates={
            "posts/index": "@view\n<h1>{{ greeting }}</h1>"
            "@foreach(post in posts)<a href=\"{{ url('posts.show', id=post.id) }}\">"
            "{{ post.title }}</a>@endforeach",
            "posts/show": "@view\n<h1>{{ post.title }}</h1><p>{{ post.body }}</p>",
        }
    )
    app.mvc_resource("/posts", PostController, views=engine, name="posts")
    client = TestClient(app)

    index = client.get("/posts")
    assert index.status_code == 200
    assert "<h1>Welcome</h1>" in index.text
    assert '<a href="/posts/1">First post</a>' in index.text
    assert "<h1>First post</h1>" in client.get("/posts/1").text

    created = client.post("/posts", data={"title": "Second post", "body": "more body text"})
    assert created.status_code == 302
    assert created.headers.get("location") == "/posts/2"
    assert Post.count() == 2

    invalid = client.post("/posts", data={"title": "hi", "body": "x"})
    assert invalid.status_code == 422
    assert "title" in invalid.json()["errors"]
    assert Post.count() == 2


def test_redirect_with_model_route_key(db):
    Post = make_post()
    post = Post.create_validated(title="Hello", body="body text")
    router = Router()

    async def show(id):
        return {}

    router.add_route("/posts/{id:int}", show, name="posts.show")
    controller = Controller()
    controller.router = router
    assert controller.redirect("posts.show", id=post).headers["location"] == f"/posts/{post.id}"


# ---------------------------------------------------------------------------
# Shipped pages
# ---------------------------------------------------------------------------


def test_shipped_welcome_page():
    response = welcome_page("My Blog")
    assert response.status_code == 200
    body = response.body.decode()
    assert "My Blog" in body
    assert "Build Anything. Connect Everything." in body
    assert "#6366F1" in body  # brand indigo from the layout
    assert 'href="/login"' in body


def test_shipped_error_pages():
    not_found = error_page(404)
    assert not_found.status_code == 404
    assert "404" in not_found.body.decode()
    server_error = error_page(500, message="<script>boom</script>")
    assert server_error.status_code == 500
    body = server_error.body.decode()
    assert "&lt;script&gt;boom&lt;/script&gt;" in body
    assert "<script>boom</script>" not in body
    forbidden = error_page(403)
    assert forbidden.status_code == 403
    assert "403" in forbidden.body.decode()


def test_shipped_auth_pages():
    login = auth_page("login")
    assert login.status_code == 200
    body = login.body.decode()
    assert 'action="/login"' in body
    assert 'name="_csrf"' in body
    assert 'name="email"' in body and 'name="password"' in body

    register = auth_page("register", error="Email taken")
    body = register.body.decode()
    assert 'action="/register"' in body
    assert 'name="password_confirmation"' in body
    assert "Email taken" in body

    with pytest.raises(ValueError):
        auth_page("forgot")


def test_default_engine_renders_shipped_views():
    engine = default_engine()
    for name in (
        "welcome",
        "errors/404",
        "errors/500",
        "auth/login",
        "auth/register",
        "layouts/app",
        "partials/nav",
        "components/alert",
    ):
        assert engine.exists(name), name
    assert "alert-success" in engine.render("components/alert", {"type": "success", "slot": "Done"})
