# Project generator for `spanstack new` (brief section 28.8 structure).
from __future__ import annotations

import re
from pathlib import Path

_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]*$")


def _files(name: str) -> dict[str, str]:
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


def create_project(name: str, destination: Path | None = None) -> Path:
    """Create a new Spanstack project. Refuses to overwrite a non-empty folder."""
    if not _NAME_RE.match(name):
        raise ValueError(
            f"Invalid project name {name!r}: letters, digits, '-', '_' only; "
            "must start with a letter."
        )
    root = (destination or Path.cwd()) / name
    if root.exists() and any(root.iterdir()):
        raise FileExistsError(f"Directory {root} already exists and is not empty.")
    for relative, content in _files(name).items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root
