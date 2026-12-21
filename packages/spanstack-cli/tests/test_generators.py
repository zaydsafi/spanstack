import importlib.util
import re
import sys

import pytest
from spanstack_cli.generators import GENERATOR_KINDS, generate, render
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
        compile(render(kind, "BlogPost"), f"<{kind}>", "exec")
    assert "class BlogPostController" in render("controller", "BlogPost")
    assert "class BlogPostController" in render("controller", "blog_post_controller")
    assert "class BlogPost:" in render("model", "blog-post")
    assert "def handle(self)" in render("job", "SendEmail")
    assert "class SendEmailJob" in render("job", "SendEmail")


def test_generated_model_imports_and_roundtrips(tmp_path):
    result = generate("model", "BlogPost", base_path=tmp_path)
    spec = importlib.util.spec_from_file_location("generated_blog_post", result.path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        post = module.BlogPost.from_dict({"id": 1, "name": "x", "extra": 2})
        assert post.to_dict() == {"id": 1, "name": "x", "extra": 2}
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
