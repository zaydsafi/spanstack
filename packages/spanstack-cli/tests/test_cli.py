import sys

import pytest
from spanstack_cli import __version__
from spanstack_cli.generator import create_project
from spanstack_cli.loader import load_app
from spanstack_cli.main import main
from spanstack_http import TestClient


def _load_project(root, monkeypatch):
    """Load a generated project's app, purging any previously loaded
    generated project (they all use the same app/routes module names)."""
    monkeypatch.chdir(root)
    for name in list(sys.modules):
        if (
            name == "app"
            or name.startswith("app.")
            or name == "routes"
            or name.startswith("routes.")
        ):
            del sys.modules[name]
    return load_app("app.main:app")


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_help_without_command(capsys):
    assert main([]) == 0
    assert "Build Anything" in capsys.readouterr().out


def test_new_generates_working_project(tmp_path, monkeypatch):
    # Default `spanstack new` is an MVC project.
    root = create_project("myproject", tmp_path)
    for expected in (
        "app/main.py",
        "app/models/__init__.py",
        "app/models/post.py",
        "app/views/layouts/app.spans",
        "app/views/welcome.spans",
        "app/views/posts/index.spans",
        "app/views/posts/show.spans",
        "app/views/auth/login.spans",
        "app/controllers/__init__.py",
        "app/controllers/home_controller.py",
        "app/controllers/post_controller.py",
        "app/routes/__init__.py",
        "routes/web.py",
        "public/css/app.css",
        "public/js/app.js",
        "config/settings.py",
        "database/migrations/0001_create_posts_table.py",
        "database/seeders.py",
        "tests/test_home.py",
        ".env.example",
        ".gitignore",
        "spanstack.toml",
        "pyproject.toml",
        "README.md",
    ):
        assert (root / expected).exists(), expected
    assert "spanstack-mvc" in (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "make:mvc" in (root / "README.md").read_text(encoding="utf-8")
    assert (root / "app/views/welcome.spans").read_text(encoding="utf-8").startswith("@view")

    client = TestClient(_load_project(root, monkeypatch))
    home = client.get("/")
    assert home.status_code == 200
    assert "Welcome" in home.text  # HTML welcome view, not JSON
    assert client.get("/users/7").json() == {"user_id": 7}
    hello = client.get("/hello/world")
    assert hello.status_code == 200
    assert "Hello world!" in hello.text
    assert client.get("/posts").status_code == 200
    assert "Posts" in client.get("/posts").text
    assert client.get("/posts/1").status_code == 200
    assert "Login" in client.get("/login").text
    assert client.post("/echo", json_data={"message": "hi"}).json() == {"echo": "hi"}
    assert client.post("/echo", json_data={}).status_code == 422


def test_new_api_keeps_legacy_structure(tmp_path, monkeypatch):
    root = create_project("apiproject", tmp_path, api=True)
    for expected in (
        "app/main.py",
        "app/models.py",
        "app/controllers/__init__.py",
        "app/routes/__init__.py",
        "app/services/__init__.py",
        "config/settings.py",
        "tests/test_home.py",
        "tests/test_database.py",
        "spanstack.toml",
        "pyproject.toml",
        "README.md",
    ):
        assert (root / expected).exists(), expected
    assert not (root / "app/views").exists()
    assert not (root / "routes/web.py").exists()

    client = TestClient(_load_project(root, monkeypatch))
    assert client.get("/").json()["message"] == "Welcome to Spanstack"
    assert client.get("/users/7").json() == {"user_id": 7}
    assert "Hello world!" in client.get("/hello/world").text
    assert client.post("/echo", json_data={"message": "hi"}).json() == {"echo": "hi"}


def test_new_cli_default_mvc_and_api_flag(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["new", "webapp"]) == 0
    assert "MVC" in capsys.readouterr().out
    assert (tmp_path / "webapp/app/views/welcome.spans").exists()
    assert (tmp_path / "webapp/routes/web.py").exists()

    assert main(["new", "apiapp", "--api"]) == 0
    assert "API" in capsys.readouterr().out
    assert (tmp_path / "apiapp/app/models.py").exists()
    assert not (tmp_path / "apiapp/app/views").exists()


def test_new_refuses_existing_and_invalid(tmp_path):
    create_project("demo", tmp_path)
    with pytest.raises(FileExistsError):
        create_project("demo", tmp_path)
    with pytest.raises(ValueError):
        create_project("9bad name!", tmp_path)


def test_routes_command(tmp_path, monkeypatch, capsys):
    root = create_project("routed", tmp_path)
    _load_project(root, monkeypatch)
    assert main(["routes", "--app", "app.main:app"]) == 0
    out = capsys.readouterr().out
    assert "/" in out and "/users/{id}" in out
    assert "/posts" in out and "/login" in out


def test_doctor_command(capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "python" in out and "native (Rust)" in out
    assert "spanstack_mvc" in out and "82" in out


def test_database_cli_flow(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    url = f"sqlite:///{tmp_path}/app.sqlite3"
    migrations = tmp_path / "database" / "migrations"

    assert main(["make:migration", "create_posts_table"]) == 0
    created = list(migrations.glob("*create_posts_table.py"))
    assert len(created) == 1
    created[0].write_text(
        '"""Create posts."""\n\n\n'
        "def up(schema):\n"
        "    schema.create_table('posts', lambda t: (t.id(), t.string('title')))\n\n\n"
        "def down(schema):\n"
        "    schema.drop_table('posts', if_exists=True)\n"
    )
    (tmp_path / "database" / "seeders.py").write_text(
        "from spanstack_database import Seeder\n\n\n"
        "class PostSeeder(Seeder):\n"
        "    def run(self, db):\n"
        "        db.table('posts').insert({'title': 'Seeded'})\n\n\n"
        "SEEDERS = [PostSeeder]\n"
    )

    assert main(["migrate", "--database", url]) == 0
    assert "Migrated:" in capsys.readouterr().out
    assert main(["migrate", "--database", url]) == 0
    assert "up to date" in capsys.readouterr().out
    assert main(["seed", "--database", url]) == 0
    assert main(["database", "--database", url]) == 0
    out = capsys.readouterr().out
    assert "posts" in out and "1 row(s)" in out and "1/1 applied" in out
    assert main(["migrate:status", "--database", url]) == 0
    assert "applied" in capsys.readouterr().out
    # fresh is guarded
    assert main(["migrate:fresh", "--database", url]) == 2
    assert main(["migrate:rollback", "--database", url]) == 0
    assert "Rolled back:" in capsys.readouterr().out
    assert main(["migrate:status", "--database", url]) == 0
    assert "pending" in capsys.readouterr().out
    assert main(["migrate:fresh", "--force", "--database", url]) == 0
