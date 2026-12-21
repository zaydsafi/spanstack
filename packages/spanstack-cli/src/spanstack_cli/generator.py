# Project generator for `spanstack new`.
#
# The default project is an MVC web app (app/models, app/views with
# .spans views, app/controllers, routes/web.py).  ``--api`` keeps the
# previous API-style structure (brief section 28.8) exactly.
from __future__ import annotations

import re
from pathlib import Path

_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]*$")


def _files_api(name: str) -> dict[str, str]:
    return {
        "app/__init__.py": "",
        "app/main.py": f'''# {name} — built with Spanstack. Build Anything. Connect Everything.
from spanstack_core import Application
from spanstack_validation import Schema, String

app = Application(
    "{name}",
    templates={{"hello.html": "<h1>Hello {{{{ name }}}}!</h1>"}},
)

echo_schema = Schema({{"message": String(required=True, min_length=1)}})


@app.get("/")
async def home():
    return {{"message": "Welcome to Spanstack", "app": "{name}"}}


@app.get("/users/{{id}}")
async def show_user(id: int):
    return {{"user_id": id}}


@app.get("/hello/{{name}}")
async def hello(name: str):
    return app.render_template("hello.html", {{"name": name}})


@app.post("/echo")
async def echo(request):
    data = await app.validate(request, echo_schema)
    return {{"echo": data["message"]}}
''',
        "app/controllers/__init__.py": "# Controllers live here.\n",
        "app/routes/__init__.py": "# Route modules live here.\n",
        "app/services/__init__.py": "# Service classes live here.\n",
        "config/__init__.py": "",
        "config/settings.py": f'''# {name} settings. SPANSTACK_ env vars override these.
SETTINGS = {{
    "APP_NAME": "{name}",
    "DEBUG": False,
    "HOST": "127.0.0.1",
    "PORT": 8000,
}}
''',
        "tests/__init__.py": "",
        "tests/test_home.py": """from spanstack_http import TestClient

from app.main import app

client = TestClient(app)


def test_home_route():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["message"] == "Welcome to Spanstack"


def test_user_route():
    response = client.get("/users/42")
    assert response.status_code == 200
    assert response.json() == {"user_id": 42}


def test_hello_template_route():
    response = client.get("/hello/world")
    assert response.status_code == 200
    assert "Hello world!" in response.text


def test_echo_validation():
    assert client.post("/echo", json_data={"message": "hi"}).json() == {"echo": "hi"}
    assert client.post("/echo", json_data={}).status_code == 422
""",
        ".env.example": "SPANSTACK_DEBUG=false\nSPANSTACK_HOST=127.0.0.1\nSPANSTACK_PORT=8000\nDATABASE_URL=sqlite:///database.sqlite3\n",
        ".gitignore": ".venv/\n__pycache__/\n.env\n.pytest_cache/\n*.sqlite3\n",
        "spanstack.toml": f'''# Spanstack project configuration
[project]
name = "{name}"
version = "0.1.0"

[server]
host = "127.0.0.1"
port = 8000
app = "app.main:app"

[database]
url = "sqlite:///database.sqlite3"
migrations = "database/migrations"
''',
        "pyproject.toml": f'''[project]
name = "{name}"
version = "0.1.0"
description = "A Spanstack application"
requires-python = ">=3.11"
# Spanstack is not published to PyPI yet. Install it from the
# framework repository, e.g. `uv pip install -e ../spanstack/packages/spanstack-core`
# or add the framework as a uv workspace/path dependency.
dependencies = [
    "spanstack-core", "spanstack-cli", "spanstack-validation",
    "spanstack-templates", "spanstack-database", "spanstack-orm", "spanstack-language",
]

[dependency-groups]
dev = ["pytest>=8"]

[tool.pytest.ini_options]
testpaths = ["tests"]
''',
        "README.md": f"""# {name}

Built with **Spanstack** — *Build Anything. Connect Everything.*

## Run

```bash
spanstack dev --app app.main:app
```

Then open http://127.0.0.1:8000/ — try `/users/42` and `/hello/world` too.

## Test

```bash
spanstack test
```

## Routes

```bash
spanstack routes --app app.main:app
```

## Database (SQLite by default)

```bash
spanstack migrate            # run database/migrations
spanstack seed               # run database/seeders.py
spanstack database           # tables, row counts, migration status
spanstack migrate:status
spanstack make:migration create_comments_table
```

Set `DATABASE_URL` (see `.env.example`) or `[database] url` in
`spanstack.toml` to use PostgreSQL/MySQL instead of SQLite.

## Spanstack language

```bash
spanstack run app/hello.spans     # run a .spans program
spanstack check app/hello.spans   # syntax + semantic + type check
spanstack repl                     # interactive REPL
```
""",
        "app/models.py": """# Example ORM model (Milestone 3). See docs/database.md in the
# framework repository for relationships, scopes and events.
import os

from spanstack_database import Database
from spanstack_orm import IntegerField, Model, StringField, TextField

db = Database(os.environ.get("DATABASE_URL", "sqlite:///database.sqlite3"))
Model.set_database(db)


class Post(Model):
    table = "posts"
    fillable = ["title", "body"]

    id = IntegerField(primary_key=True, auto_increment=True)
    title = StringField(max_length=120)
    body = TextField()
""",
        "database/migrations/0001_create_posts_table.py": '''"""Create the posts table."""


def up(schema):
    def build(table):
        table.id()
        table.string("title", 120)
        table.text("body")
        table.timestamps()

    schema.create_table("posts", build)


def down(schema):
    schema.drop_table("posts", if_exists=True)
''',
        "database/seeders.py": """# Seeders run with `spanstack seed` (after `spanstack migrate`).
from spanstack_database import Seeder


class PostSeeder(Seeder):
    def run(self, db):
        if db.table("posts").count() == 0:
            db.table("posts").insert(
                {"title": "Welcome to Spanstack", "body": "Build Anything. Connect Everything."}
            )


SEEDERS = [PostSeeder]
""",
        "app/hello.spans": """// A first Spanstack language program (Milestone 4).
module app.hello

function greet(name: String) -> String {
    return "Hello, {name}! Build Anything. Connect Everything."
}

function main() {
    print(greet("Spanstack"))
    let squares = []
    for x in 1..4 {
        squares.append(x * x)
    }
    print("squares: {squares}")
}
""",
        "tests/test_language.py": """from pathlib import Path

from spanstack_language import check_source, load_module


def test_hello_spanstack_checks_and_runs():
    path = Path(__file__).parent.parent / "app" / "hello.spans"
    assert check_source(path.read_text(encoding="utf-8"), filename=str(path)) == []
    module = load_module(path)
    assert module.greet("World").startswith("Hello, World!")
""",
        "tests/test_database.py": """from spanstack_database import Database
from spanstack_orm import Model

from app.models import Post


def test_post_model_crud():
    Model.set_database(Database("sqlite:///:memory:"))
    Post.create_table()
    post = Post.create(title="Hello", body="First post")
    assert post.id is not None
    assert Post.find(post.id).title == "Hello"
    assert Post.query().where("title", "Hello").count() == 1
""",
    }


def _files_mvc(name: str) -> dict[str, str]:
    return {
        "app/__init__.py": "",
        "app/main.py": f'''# {name} — built with Spanstack. Build Anything. Connect Everything.
#
# MVC wiring: the ViewEngine renders app/views/*.spans, controllers in
# app/controllers handle requests, and routes/web.py registers the
# web routes (including the /posts resource).
from pathlib import Path

from spanstack_core import Application
from spanstack_mvc import ViewEngine
from spanstack_validation import Schema, String

from routes.web import register as register_web_routes

app = Application("{name}")
app.set_views(ViewEngine(Path(__file__).parent / "views"))
register_web_routes(app)

echo_schema = Schema({{"message": String(required=True, min_length=1)}})


@app.get("/users/{{id}}")
async def show_user(id: int):
    return {{"user_id": id}}


@app.post("/echo")
async def echo(request):
    data = await app.validate(request, echo_schema)
    return {{"echo": data["message"]}}
''',
        "app/models/__init__.py": """from app.models.post import Post

__all__ = ["Post"]
""",
        "app/models/post.py": '''# Post model — an MVC model (spanstack_mvc.Model).
from __future__ import annotations

from typing import ClassVar

from spanstack_mvc import Model
from spanstack_orm import IntegerField, StringField, TextField


class Post(Model):
    """A blog post. Add fields (and fillable/rules entries) as it grows."""

    table: ClassVar[str] = "posts"
    fillable: ClassVar[list[str]] = ["title", "body"]
    rules: ClassVar[dict[str, str]] = {"title": "required|min:1|max:120"}

    id = IntegerField(primary_key=True, auto_increment=True)
    title = StringField(max_length=120)
    body = TextField()
''',
        "app/controllers/__init__.py": """from app.controllers.home_controller import HomeController
from app.controllers.post_controller import PostController

__all__ = ["HomeController", "PostController"]
""",
        "app/controllers/home_controller.py": f'''# HomeController — the welcome/hello/login pages.
from __future__ import annotations

from typing import Any

from spanstack_mvc import Controller


class HomeController(Controller):
    async def index(self, request: Any) -> Any:
        return self.view(
            "welcome", {{"title": "Welcome to Spanstack", "app_name": "{name}"}}
        )

    async def hello(self, request: Any, name: str) -> Any:
        return self.view("hello", {{"title": f"Hello {{name}}!", "name": name}})

    async def login(self, request: Any) -> Any:
        return self.view("auth/login", {{"title": "Login"}})
''',
        "app/controllers/post_controller.py": """\
# PostController — web resource controller for posts.
from __future__ import annotations

from typing import Any

from spanstack_mvc import Controller

from app.models.post import Post


class PostController(Controller):
    async def index(self, request: Any) -> Any:
        posts = [
            Post.from_dict(
                {"id": 1, "title": "Welcome to Spanstack", "body": "Your first post."}
            )
        ]
        return self.view("posts/index", {"title": "Posts", "posts": posts})

    async def create(self, request: Any) -> Any:
        return self.view("posts/create", {"title": "Create Post"})

    async def store(self, request: Any) -> Any:
        data = await self.validate(Post.rules)
        # TODO: persist Post(**data) once the database is wired up.
        _ = data
        return self.redirect("/posts")

    async def show(self, request: Any, id: int) -> Any:
        post = Post.from_dict({"id": id, "title": f"Post {id}", "body": ""})
        return self.view("posts/show", {"title": post.title, "post": post})

    async def edit(self, request: Any, id: int) -> Any:
        post = Post.from_dict({"id": id, "title": f"Post {id}", "body": ""})
        return self.view("posts/edit", {"title": "Edit Post", "post": post})

    async def update(self, request: Any, id: int) -> Any:
        data = await self.validate(Post.rules)
        # TODO: update post `id` from `data`.
        _ = data
        return self.redirect(f"/posts/{id}")

    async def destroy(self, request: Any, id: int) -> Any:
        # TODO: delete post `id`.
        return self.redirect("/posts")
""",
        "app/views/layouts/app.spans": """@view
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{{ title }}</title>
    <link rel="stylesheet" href="/css/app.css">
</head>
<body>
    <header>
        <nav>
            <a href="/">Home</a>
            <a href="/posts">Posts</a>
            <a href="/login">Login</a>
        </nav>
    </header>
    <main>
@yield("content")
    </main>
    <script src="/js/app.js"></script>
</body>
</html>
""",
        "app/views/welcome.spans": """@view
@extends("layouts/app")

@section("content")
    <h1>Welcome to Spanstack</h1>
    <p>{{ app_name }} — Build Anything. Connect Everything.</p>
    <p><a href="/posts">Browse posts</a> or say <a href="/hello/world">hello</a>.</p>
@endsection
""",
        "app/views/hello.spans": """@view
@extends("layouts/app")

@section("content")
    <h1>Hello {{ name }}!</h1>
@endsection
""",
        "app/views/posts/index.spans": """@view
@extends("layouts/app")

@section("content")
    <h1>{{ title }}</h1>
    <ul>
    @foreach(post in posts)
        <li><a href="/posts/{{ post.id }}">{{ post.title }}</a></li>
    @endforeach
    </ul>
    <p><a href="/posts/create">Create Post</a></p>
@endsection
""",
        "app/views/posts/show.spans": """@view
@extends("layouts/app")

@section("content")
    <h1>{{ title }}</h1>
    <p><a href="/posts">Back to posts</a></p>
@endsection
""",
        "app/views/posts/create.spans": """@view
@extends("layouts/app")

@section("content")
    <h1>{{ title }}</h1>
    <form method="post" action="/posts">
        @csrf
        <label>Title <input name="title" maxlength="120" required></label>
        <label>Body <textarea name="body"></textarea></label>
        <button type="submit">Create</button>
    </form>
@endsection
""",
        "app/views/posts/edit.spans": """@view
@extends("layouts/app")

@section("content")
    <h1>{{ title }}</h1>
    <form method="post" action="/posts/{{ post.id }}">
        @csrf
        @method("PUT")
        <label>Title <input name="title" maxlength="120" required></label>
        <label>Body <textarea name="body"></textarea></label>
        <button type="submit">Save</button>
    </form>
@endsection
""",
        "app/views/auth/login.spans": """@view
@extends("layouts/app")

@section("content")
    <h1>{{ title }}</h1>
    <form method="post" action="/login">
        @csrf
        <label>Email <input type="email" name="email" required></label>
        <label>Password <input type="password" name="password" required></label>
        <button type="submit">Login</button>
    </form>
@endsection
""",
        "app/routes/__init__.py": "# Route modules live here; web routes are in routes/web.py.\n",
        "routes/__init__.py": "",
        "routes/web.py": """# Web routes — registered on the application by app/main.py.
#
# The Route facade registers single pages against controller actions
# and the posts resource (index/create/store/show/edit/update/destroy).
from __future__ import annotations

from typing import Any

from spanstack_mvc import Route

from app.controllers.home_controller import HomeController
from app.controllers.post_controller import PostController


def register(app: Any) -> None:
    route = Route(app.router, views=app.views)
    route.get("/", HomeController.index, name="home", controller=HomeController)
    route.get(
        "/hello/{name}", HomeController.hello, name="hello", controller=HomeController
    )
    route.get("/login", HomeController.login, name="login", controller=HomeController)
    route.resource("/posts", PostController)
""",
        "public/css/app.css": """/* Application stylesheet (served from public/). */
body {
    font-family: system-ui, sans-serif;
    margin: 2rem auto;
    max-width: 48rem;
    padding: 0 1rem;
    line-height: 1.5;
}

nav a {
    margin-right: 1rem;
}
""",
        "public/js/app.js": """// Application JavaScript (served from public/).
document.addEventListener("DOMContentLoaded", () => {
  console.log("Spanstack app ready");
});
""",
        "config/__init__.py": "",
        "config/settings.py": f'''# {name} settings. SPANSTACK_ env vars override these.
SETTINGS = {{
    "APP_NAME": "{name}",
    "DEBUG": False,
    "HOST": "127.0.0.1",
    "PORT": 8000,
    "VIEWS_DIR": "app/views",
}}
''',
        "database/migrations/0001_create_posts_table.py": '''"""Create the posts table."""


def up(schema):
    def build(table):
        table.id()
        table.string("title", 120)
        table.text("body")
        table.timestamps()

    schema.create_table("posts", build)


def down(schema):
    schema.drop_table("posts", if_exists=True)
''',
        "database/seeders.py": """# Seeders run with `spanstack seed` (after `spanstack migrate`).
from spanstack_database import Seeder


class PostSeeder(Seeder):
    def run(self, db):
        if db.table("posts").count() == 0:
            db.table("posts").insert(
                {"title": "Welcome to Spanstack", "body": "Build Anything. Connect Everything."}
            )


SEEDERS = [PostSeeder]
""",
        "app/hello.spans": """// A first Spanstack language program (Milestone 4).
module app.hello

function greet(name: String) -> String {
    return "Hello, {name}! Build Anything. Connect Everything."
}

function main() {
    print(greet("Spanstack"))
    let squares = []
    for x in 1..4 {
        squares.append(x * x)
    }
    print("squares: {squares}")
}
""",
        "tests/__init__.py": "",
        "tests/test_home.py": """from spanstack_http import TestClient

from app.main import app

client = TestClient(app)


def test_home_route():
    response = client.get("/")
    assert response.status_code == 200
    assert "Welcome to Spanstack" in response.text


def test_user_route():
    response = client.get("/users/42")
    assert response.status_code == 200
    assert response.json() == {"user_id": 42}


def test_hello_template_route():
    response = client.get("/hello/world")
    assert response.status_code == 200
    assert "Hello world!" in response.text


def test_posts_and_login_pages():
    assert client.get("/posts").status_code == 200
    assert "Posts" in client.get("/posts").text
    assert client.get("/posts/1").status_code == 200
    assert "Login" in client.get("/login").text


def test_echo_validation():
    assert client.post("/echo", json_data={"message": "hi"}).json() == {"echo": "hi"}
    assert client.post("/echo", json_data={}).status_code == 422
""",
        "tests/test_models.py": """from app.models.post import Post


def test_post_model_roundtrip():
    post = Post.from_dict({"id": 1, "title": "Hello", "body": "First post"})
    assert post.title == "Hello"
    assert post.to_dict()["title"] == "Hello"
    assert Post.table == "posts"
""",
        "tests/test_language.py": """from pathlib import Path

from spanstack_language import check_source, load_module


def test_hello_spanstack_checks_and_runs():
    path = Path(__file__).parent.parent / "app" / "hello.spans"
    assert check_source(path.read_text(encoding="utf-8"), filename=str(path)) == []
    module = load_module(path)
    assert module.greet("World").startswith("Hello, World!")
""",
        ".env.example": "SPANSTACK_DEBUG=false\nSPANSTACK_HOST=127.0.0.1\nSPANSTACK_PORT=8000\nDATABASE_URL=sqlite:///database.sqlite3\n",
        ".gitignore": ".venv/\n__pycache__/\n.env\n.pytest_cache/\n*.sqlite3\n",
        "spanstack.toml": f'''# Spanstack project configuration
[project]
name = "{name}"
version = "0.1.0"

[server]
host = "127.0.0.1"
port = 8000
app = "app.main:app"

[mvc]
views = "app/views"

[database]
url = "sqlite:///database.sqlite3"
migrations = "database/migrations"
''',
        "pyproject.toml": f'''[project]
name = "{name}"
version = "0.1.0"
description = "A Spanstack MVC application"
requires-python = ">=3.11"
# Spanstack is not published to PyPI yet. Install it from the
# framework repository, e.g. `uv pip install -e ../spanstack/packages/spanstack-core`
# or add the framework as a uv workspace/path dependency.
dependencies = [
    "spanstack-core", "spanstack-cli", "spanstack-mvc", "spanstack-routing",
    "spanstack-http", "spanstack-validation",
    "spanstack-templates", "spanstack-database", "spanstack-orm", "spanstack-language",
]

[dependency-groups]
dev = ["pytest>=8"]

[tool.pytest.ini_options]
testpaths = ["tests"]
''',
        "README.md": f"""# {name}

Built with **Spanstack** — *Build Anything. Connect Everything.*

This is an **MVC** project (the `spanstack new` default; use
`spanstack new {name} --api` for the API-style structure instead):

```
app/
  main.py            Application + ViewEngine wiring
  models/            MVC models (spanstack_mvc.Model), e.g. post.py
  views/             .spans views (layouts/app.spans, welcome.spans,
                     posts/index.spans, posts/show.spans, auth/login.spans)
  controllers/       MVC controllers (spanstack_mvc.Controller)
  routes/            route modules
routes/
  web.py             web routes (register(app), Route facade)
public/
  css/app.css        stylesheet
  js/app.js          JavaScript
config/              settings
database/
  migrations/        schema migrations
  seeders.py         database seeders
tests/               pytest tests
```

## Run

```bash
spanstack dev --app app.main:app
```

Then open http://127.0.0.1:8000/ — try `/posts`, `/login`,
`/users/42` and `/hello/world` too.

## Generate MVC code

```bash
spanstack make:mvc Comment          # model + controller + views + routes
spanstack make:model Comment        # app/models/comment.py
spanstack make:controller Comment   # app/controllers/comment_controller.py
spanstack make:view comments/index  # app/views/comments/index.spans
```

## Test

```bash
spanstack test
```

## Routes

```bash
spanstack routes --app app.main:app
```

## Database (SQLite by default)

```bash
spanstack migrate            # run database/migrations
spanstack seed               # run database/seeders.py
spanstack database           # tables, row counts, migration status
spanstack migrate:status
spanstack make:migration create_comments_table
```

Set `DATABASE_URL` (see `.env.example`) or `[database] url` in
`spanstack.toml` to use PostgreSQL/MySQL instead of SQLite.

## Spanstack language

```bash
spanstack run app/hello.spans     # run a .spans program
spanstack check app/hello.spans   # syntax + semantic + type check
spanstack repl                     # interactive REPL
```
""",
    }


def create_project(name: str, destination: Path | None = None, api: bool = False) -> Path:
    """Create a new Spanstack project. Refuses to overwrite a non-empty folder.

    The default is the MVC structure; ``api=True`` keeps the previous
    API-style structure exactly.
    """
    if not _NAME_RE.match(name):
        raise ValueError(
            f"Invalid project name {name!r}: letters, digits, '-', '_' only; "
            "must start with a letter."
        )
    root = (destination or Path.cwd()) / name
    if root.exists() and any(root.iterdir()):
        raise FileExistsError(f"Directory {root} already exists and is not empty.")
    files = _files_api(name) if api else _files_mvc(name)
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root
