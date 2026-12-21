import importlib.util
import re
import sys

import pytest
from spanstack_cli.generators import GENERATOR_KINDS, generate, generate_mvc, render
from spanstack_cli.main import main

EXPECTED_PATHS = {
    "controller": "app/controllers/user_controller.py",
    "model": "models/user.py",
    "resource": "app/resources/user_resource.py",
    "policy": "app/policies/user_policy.py",
    "job": "app/jobs/user_job.py",
    "mail": "app/mail/user_mail.py",
    "notification": "app/notifications/user_notification.py",
    "test": "tests/test_user.py",
}


@pytest.mark.parametrize("kind,relative", sorted(EXPECTED_PATHS.items()))
def test_generate_each_kind_compiles(tmp_path, kind, relative):
    result = generate(kind, "User", base_path=tmp_path)
    assert result.written is True
    assert result.path == tmp_path / relative
    compile(result.path.read_text(encoding="utf-8"), str(result.path), "exec")


def test_generate_migration_timestamped_and_compiles(tmp_path):
    result = generate("migration", "create_users_table", base_path=tmp_path)
    assert result.path.parent == tmp_path / "database" / "migrations"
    assert re.fullmatch(r"\d{4}_\d{2}_\d{2}_\d{6}_create_users_table\.py", result.path.name)
    source = result.path.read_text(encoding="utf-8")
    compile(source, str(result.path), "exec")
    assert "def up(schema):" in source
    assert "def down(schema):" in source
    assert 'schema.create_table("users", build)' in source
    # A second migration the same day gets the next sequence number.
    second = generate("migration", "create_posts_table", base_path=tmp_path)
    assert second.path.name > result.path.name


def test_all_kinds_render_compilable_scaffolds():
    for kind in GENERATOR_KINDS:
        if kind == "view":
            continue  # .spans source, not Python
        compile(render(kind, "BlogPost"), f"<{kind}>", "exec")
    assert "class BlogPostController(Controller)" in render("controller", "BlogPost")
    assert "class BlogPostController(Controller)" in render("controller", "blog_post_controller")
    assert "class BlogPost(Model):" in render("model", "blog-post")
    assert "def handle(self)" in render("job", "SendEmail")
    assert "class SendEmailJob" in render("job", "SendEmail")
    # render("mvc") is the compilable routes snippet.
    assert "app.mvc_resource" in render("mvc", "BlogPost")
    assert '"/blog_posts"' in render("mvc", "BlogPost")


def test_render_view_and_mvc_scaffolds():
    view = render("view", "posts/index")
    assert view.startswith("@view")
    assert '@extends("layouts/app")' in view
    assert '@section("content")' in view
    assert "{{ title }}" in view

    controller = render("controller", "Post")
    assert "from spanstack_mvc import Controller" in controller
    for action in ("index", "create", "store", "show", "edit", "update", "destroy"):
        assert f"async def {action}(" in controller
    assert 'self.view("posts/index"' in controller
    assert '"posts/show"' in controller
    assert '"posts/create"' in controller
    assert '"posts/edit"' in controller
    assert "self.validate(" in controller
    assert 'self.redirect("/posts")' in controller

    model = render("model", "Post")
    assert "from spanstack_mvc import Model" in model
    assert 'table: ClassVar[str] = "posts"' in model
    assert 'fillable: ClassVar[list[str]] = ["name"]' in model
    assert '"name": "required|min:1|max:120"' in model


def test_generated_model_imports_and_roundtrips(tmp_path):
    result = generate("model", "BlogPost", base_path=tmp_path)
    spec = importlib.util.spec_from_file_location("generated_blog_post", result.path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        post = module.BlogPost.from_dict({"id": 1, "name": "x", "extra": 2})
        data = post.to_dict()
        assert data["id"] == 1 and data["name"] == "x"
        assert "extra" not in data  # unknown keys are ignored by Model
        assert module.BlogPost.table == "blog_posts"
    finally:
        del sys.modules[spec.name]


def test_dry_run_writes_nothing(tmp_path):
    result = generate("controller", "User", base_path=tmp_path, dry_run=True)
    assert result.written is False
    assert not result.path.exists()
    assert list(tmp_path.iterdir()) == []  # no directories created either


def test_existing_file_refused_unless_force(tmp_path):
    generate("model", "User", base_path=tmp_path)
    with pytest.raises(FileExistsError):
        generate("model", "User", base_path=tmp_path)
    result = generate("model", "User", base_path=tmp_path, force=True)
    assert result.written is True


def test_path_override_and_name_validation(tmp_path):
    custom = tmp_path / "custom" / "dir"
    result = generate("policy", "PostPolicy", base_path=tmp_path, path=custom)
    assert result.path == custom / "post_policy.py"
    assert "class PostPolicy" in result.content
    for bad in ("../evil", "9lives", "has space", "class", ""):
        with pytest.raises(ValueError):
            generate("model", bad, base_path=tmp_path)
    with pytest.raises(ValueError):
        generate("widget", "User", base_path=tmp_path)


def test_cli_make_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["make:controller", "User"]) == 0
    assert (tmp_path / "app/controllers/user_controller.py").exists()
    assert "Created controller" in capsys.readouterr().out

    assert main(["make:model", "Post", "--dry-run"]) == 0
    assert not (tmp_path / "models/post.py").exists()
    assert "dry run" in capsys.readouterr().out

    assert main(["make:controller", "User"]) == 1  # exists, no --force
    assert "already exists" in capsys.readouterr().err
    assert main(["make:controller", "User", "--force"]) == 0

    assert main(["make:test", "Checkout", "--path", "specs"]) == 0
    assert (tmp_path / "specs/test_checkout.py").exists()
    compile((tmp_path / "specs/test_checkout.py").read_text(), "spec", "exec")


def test_cli_make_migration_compat_and_new_flags(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    # Legacy invocation (no new flags) keeps the old location/naming.
    assert main(["make:migration", "create_posts_table"]) == 0
    created = list((tmp_path / "database/migrations").glob("*create_posts_table.py"))
    assert len(created) == 1
    assert "Created migration" in capsys.readouterr().out

    # --migrations alias still works; --dry-run writes nothing.
    assert main(["make:migration", "create_tags_table", "--migrations", "db/mig"]) == 0
    assert len(list((tmp_path / "db/mig").glob("*create_tags_table.py"))) == 1
    assert main(["make:migration", "create_x_table", "--dry-run"]) == 0
    assert not list((tmp_path / "database/migrations").glob("*create_x_table.py"))


def test_cli_help_lists_make_commands(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    for kind in GENERATOR_KINDS:
        assert f"make:{kind}" in out


def test_generate_view_nested_and_validation(tmp_path):
    result = generate("view", "posts/index", base_path=tmp_path)
    assert result.path == tmp_path / "app/views/posts/index.spans"
    assert result.content.startswith("@view")
    assert result.path.read_text(encoding="utf-8") == result.content

    flat = generate("view", "welcome", base_path=tmp_path)
    assert flat.path == tmp_path / "app/views/welcome.spans"

    for bad in ("../evil", "posts/../evil", "posts//index", "/posts", "posts/", "9lives/x", ""):
        with pytest.raises(ValueError):
            generate("view", bad, base_path=tmp_path)

    dry = generate("view", "tags/show", base_path=tmp_path, dry_run=True)
    assert dry.written is False
    assert not dry.path.exists()
    with pytest.raises(FileExistsError):
        generate("view", "posts/index", base_path=tmp_path)
    assert generate("view", "posts/index", base_path=tmp_path, force=True).written


def test_generate_model_mvc_project_dirs(tmp_path):
    # Empty project: legacy models/ default.
    legacy = generate("model", "User", base_path=tmp_path, dry_run=True)
    assert legacy.path == tmp_path / "models/user.py"

    # MVC project markers move models into app/models/.
    (tmp_path / "app" / "views").mkdir(parents=True)
    mvc = generate("model", "User", base_path=tmp_path)
    assert mvc.path == tmp_path / "app/models/user.py"

    other = tmp_path / "other"
    (other / "app" / "models").mkdir(parents=True)
    assert generate("model", "Tag", base_path=other).path == other / "app/models/tag.py"


def test_generate_mvc_full_set(tmp_path):
    results = generate_mvc("Post", tmp_path)
    paths = [result.path.relative_to(tmp_path).as_posix() for result in results]
    assert paths == [
        "app/models/post.py",
        "app/controllers/post_controller.py",
        "app/views/posts/index.spans",
        "app/views/posts/show.spans",
        "app/views/posts/create.spans",
        "app/views/posts/edit.spans",
        "routes/posts.py",
    ]
    assert all(result.written for result in results)
    for result in results:
        assert result.path.read_text(encoding="utf-8") == result.content
        if result.path.suffix == ".py":
            compile(result.content, str(result.path), "exec")
        else:
            assert result.content.startswith("@view")
    routes = (tmp_path / "routes/posts.py").read_text(encoding="utf-8")
    assert 'app.mvc_resource("/posts", PostController)' in routes


def test_generate_mvc_dry_run_and_exists_checks_all_first(tmp_path):
    dry = generate_mvc("Post", tmp_path, dry_run=True)
    assert len(dry) == 7
    assert all(not result.written for result in dry)
    assert list(tmp_path.iterdir()) == []  # nothing written, no directories

    # One pre-existing target blocks the whole set: nothing else is written.
    blocker = tmp_path / "app/views/posts/show.spans"
    blocker.parent.mkdir(parents=True)
    blocker.write_text("mine", encoding="utf-8")
    with pytest.raises(FileExistsError):
        generate_mvc("Post", tmp_path)
    assert blocker.read_text(encoding="utf-8") == "mine"
    assert not (tmp_path / "app/models/post.py").exists()
    assert not (tmp_path / "routes/posts.py").exists()

    forced = generate_mvc("Post", tmp_path, force=True)
    assert all(result.written for result in forced)
    assert blocker.read_text(encoding="utf-8").startswith("@view")

    with pytest.raises(ValueError):
        generate("mvc", "Post", base_path=tmp_path)  # use generate_mvc()
    with pytest.raises(ValueError):
        generate_mvc("../evil", tmp_path)


def test_cli_make_view_and_mvc(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["make:view", "posts/index"]) == 0
    assert (tmp_path / "app/views/posts/index.spans").exists()
    assert "Created view" in capsys.readouterr().out

    assert main(["make:mvc", "Comment", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Would create model" in out and "Would create view" in out
    assert not (tmp_path / "app/models/comment.py").exists()

    assert main(["make:mvc", "Comment"]) == 0
    out = capsys.readouterr().out
    assert "Created controller" in out and "Created mvc" in out
    assert (tmp_path / "app/views/comments/edit.spans").exists()
    assert (tmp_path / "routes/comments.py").exists()

    assert main(["make:mvc", "Comment"]) == 1  # exists, no --force
    assert "already exists" in capsys.readouterr().err
    assert main(["make:mvc", "Comment", "--force"]) == 0
