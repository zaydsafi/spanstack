import pytest
from spanstack_cli import __version__
from spanstack_cli.generator import create_project
from spanstack_cli.loader import load_app
from spanstack_cli.main import main
from spanstack_http import TestClient


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_help_without_command(capsys):
    assert main([]) == 0
    assert "Build Anything" in capsys.readouterr().out


def test_new_generates_working_project(tmp_path, monkeypatch):
    root = create_project("myproject", tmp_path)
    for expected in (
        "app/main.py",
        "app/controllers/__init__.py",
        "app/routes/__init__.py",
        "app/services/__init__.py",
        "config/settings.py",
        "tests/test_home.py",
        ".env.example",
        ".gitignore",
        "spanstack.toml",
        "pyproject.toml",
        "README.md",
    ):
        assert (root / expected).exists(), expected

    monkeypatch.chdir(root)
    app = load_app("app.main:app")
    client = TestClient(app)
    assert client.get("/").json()["message"] == "Welcome to Spanstack"
    assert client.get("/users/7").json() == {"user_id": 7}


def test_new_refuses_existing_and_invalid(tmp_path):
    create_project("demo", tmp_path)
    with pytest.raises(FileExistsError):
        create_project("demo", tmp_path)
    with pytest.raises(ValueError):
        create_project("9bad name!", tmp_path)


def test_routes_command(tmp_path, monkeypatch, capsys):
    root = create_project("routed", tmp_path)
    monkeypatch.chdir(root)
    assert main(["routes", "--app", "app.main:app"]) == 0
    out = capsys.readouterr().out
    assert "/" in out and "/users/{id}" in out


def test_doctor_command(capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "python" in out and "native (Rust)" in out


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
