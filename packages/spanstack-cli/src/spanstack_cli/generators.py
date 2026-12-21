# `spanstack make:*` code generators.
#
# Each command writes ONE compilable Python scaffold (make:mvc writes
# the model + controller + views + routes snippet as a set):
#
#   make:controller    app/controllers/<name>_controller.py
#                      (spanstack_mvc.Controller subclass)
#   make:model         app/models/<name>.py in an MVC project (when
#                      app/models/ or app/views/ exists), else the
#                      legacy models/<name>.py; spanstack_mvc.Model
#                      subclass either way
#   make:view          app/views/<name>.spans (nested names allowed,
#                      e.g. posts/index -> app/views/posts/index.spans)
#   make:mvc           model + controller + app/views/<plural>/
#                      {index,show,create,edit}.spans + routes/<plural>.py
#   make:migration     database/migrations/<date>_<seq>_<name>.py
#                      (same timestamped naming as spanstack_database.
#                      make_migration; --migrations is kept as an alias
#                      of --path for compatibility with the old command)
#   make:resource      app/resources/<name>_resource.py
#   make:policy        app/policies/<name>_policy.py
#   make:job           app/jobs/<name>_job.py
#   make:mail          app/mail/<name>_mail.py
#   make:notification  app/notifications/<name>_notification.py
#   make:test          tests/test_<name>.py
#
# --path DIR overrides the directory, --dry-run writes nothing (and
# creates no directories), --force overwrites an existing file.
# Names may be PascalCase, snake_case or kebab-case; leading digits
# are rejected, and path separators only in make:view names (each
# segment is validated on its own).
from __future__ import annotations

import argparse
import keyword
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

__all__ = [
    "GENERATOR_KINDS",
    "GeneratedFile",
    "add_generator_commands",
    "generate",
    "generate_mvc",
    "render",
]

GENERATOR_KINDS = (
    "controller",
    "model",
    "view",
    "mvc",
    "migration",
    "resource",
    "policy",
    "job",
    "mail",
    "notification",
    "test",
)

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_WORD_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z][a-z0-9]*|[a-z]+|[0-9]+")

_DEFAULT_DIRS = {
    "controller": "app/controllers",
    # Legacy default; generate() upgrades this to app/models when the
    # project looks like an MVC project (app/models/ or app/views/).
    "model": "models",
    "view": "app/views",
    "mvc": "app",
    "migration": "database/migrations",
    "resource": "app/resources",
    "policy": "app/policies",
    "job": "app/jobs",
    "mail": "app/mail",
    "notification": "app/notifications",
    "test": "tests",
}
_CLASS_SUFFIXES = {
    "controller": "Controller",
    "resource": "Resource",
    "policy": "Policy",
    "job": "Job",
    "mail": "Mail",
    "notification": "Notification",
}


@dataclass(frozen=True)
class GeneratedFile:
    kind: str
    path: Path
    content: str
    written: bool  # False for --dry-run


def _words(name: str) -> list[str]:
    return [word.lower() for word in _WORD_RE.findall(name.replace("-", "_"))]


def _snake(name: str) -> str:
    return "_".join(_words(name))


def _pascal(name: str) -> str:
    return "".join(word.capitalize() for word in _words(name))


def _plural(snake: str) -> str:
    if snake.endswith(("s", "x", "z", "ch", "sh")):
        return snake + "es"
    if snake.endswith("y") and len(snake) > 1 and snake[-2] not in "aeiou":
        return snake[:-1] + "ies"
    return snake + "s"


def _view_segments(name: str) -> list[str]:
    """Validated snake_case segments for a (possibly nested) view name."""
    cleaned = name[: -len(".spans")] if name.endswith(".spans") else name
    segments = cleaned.split("/")
    if not cleaned or any(not _NAME_RE.match(segment) for segment in segments):
        raise ValueError(
            f"invalid view name {name!r}: '/'-separated segments of letters, "
            "digits, '-' and '_', each starting with a letter"
        )
    return [_snake(segment) for segment in segments]


def _validate(kind: str, name: str) -> None:
    if kind not in GENERATOR_KINDS:
        raise ValueError(f"unknown generator {kind!r}; choose from {', '.join(GENERATOR_KINDS)}")
    if kind == "view":
        _view_segments(name)
        return
    if not _NAME_RE.match(name):
        raise ValueError(
            f"invalid name {name!r}: letters, digits, '-' and '_' only, "
            "starting with a letter (no path separators)"
        )
    if keyword.iskeyword(_snake(name)):
        raise ValueError(f"invalid name {name!r}: {_snake(name)!r} is a Python keyword")


def _base_name(name: str) -> str:
    """PascalCase resource name with any generator suffix stripped."""
    base = _pascal(name)
    for suffix in _CLASS_SUFFIXES.values():
        if base.endswith(suffix) and len(base) > len(suffix):
            return base[: -len(suffix)]
    return base


def _render_view(body: str = "") -> str:
    """One .spans view: extends the app layout, fills its content section.

    ``@extends`` must be the first tag after ``@view`` — nothing (not
    even an HTML comment) may precede it.
    """
    extra = f"\n{body}" if body else ""
    return f"""@view
@extends("layouts/app")

@section("content")
    <h1>{{{{ title }}}}</h1>{extra}
@endsection
"""


def _class_name(kind: str, name: str) -> str:
    pascal = _pascal(name)
    suffix = _CLASS_SUFFIXES.get(kind)
    if suffix and not pascal.endswith(suffix):
        pascal += suffix
    return pascal


def _migration_table(slug: str) -> str:
    table = slug
    for verb in ("create_", "add_", "drop_", "alter_"):
        if table.startswith(verb):
            table = table[len(verb) :]
            break
    if table.endswith("_table"):
        table = table[: -len("_table")]
    return table or "table_name"


def render(kind: str, name: str) -> str:
    """Render the scaffold source for ``kind``/``name`` (no file I/O)."""
    _validate(kind, name)
    cls = _class_name(kind, name)
    snake = _snake(name)
    base = _base_name(name)
    if kind == "view":
        _view_segments(name)  # validate the nested name
        return _render_view()
    if kind == "mvc":
        # The routes snippet: the one file make:mvc cannot infer a home
        # for inside an existing routes module, so it gets its own file
        # under routes/ and register(app) is called from routes/web.py
        # (or app/main.py). Compilable Python, like every scaffold.
        plural = _plural(_snake(base))
        return f'''# {base} web routes — generated by `spanstack make:mvc {name}`.
# Call register(app) from routes/web.py (or app/main.py).
from __future__ import annotations

from typing import Any

from app.controllers.{_snake(base)}_controller import {base}Controller


def register(app: Any) -> None:
    """Register the {plural} resource routes (index/create/store/show/
    edit/update/destroy) on the application."""
    app.mvc_resource("/{plural}", {base}Controller)
'''
    if kind == "controller":
        plural = _plural(_snake(base))
        title = plural.replace("_", " ").title()
        return f'''# {cls} — generated by `spanstack make:controller {name}`.
from __future__ import annotations

from typing import Any

from spanstack_mvc import Controller


class {cls}(Controller):
    """Web controller for {base} resources (views in app/views/{plural}/)."""

    async def index(self, request: Any) -> Any:
        # TODO: load the {plural} from the model instead of an empty list.
        return self.view("{plural}/index", {{"title": "{title}", "items": []}})

    async def create(self, request: Any) -> Any:
        return self.view("{plural}/create", {{"title": "Create {base}"}})

    async def store(self, request: Any) -> Any:
        data = await self.validate({{"name": "required|min:1|max:120"}})
        # TODO: create the {base} from `data`.
        _ = data
        return self.redirect("/{plural}")

    async def show(self, request: Any, id: int) -> Any:
        return self.view(
            "{plural}/show", {{"title": "{base}", "item": {{"id": id}}}}
        )

    async def edit(self, request: Any, id: int) -> Any:
        return self.view(
            "{plural}/edit", {{"title": "Edit {base}", "item": {{"id": id}}}}
        )

    async def update(self, request: Any, id: int) -> Any:
        data = await self.validate({{"name": "required|min:1|max:120"}})
        # TODO: update {base} `id` from `data`.
        _ = data
        return self.redirect(f"/{plural}/{{id}}")

    async def destroy(self, request: Any, id: int) -> Any:
        # TODO: delete {base} `id`.
        return self.redirect("/{plural}")
'''
    if kind == "model":
        return f'''# {base} model — generated by `spanstack make:model {name}`.
from __future__ import annotations

from typing import ClassVar

from spanstack_mvc import Model
from spanstack_orm import IntegerField, StringField


class {base}(Model):
    """MVC model for the {_plural(_snake(base))} table.

    Add fields below (and to `fillable`/`rules`) as the table grows;
    Model provides from_dict()/to_dict(), validation and persistence.
    """

    table: ClassVar[str] = "{_plural(_snake(base))}"
    fillable: ClassVar[list[str]] = ["name"]
    rules: ClassVar[dict[str, str]] = {{"name": "required|min:1|max:120"}}

    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=120)
'''
    if kind == "migration":
        table = _migration_table(snake)
        title = snake.replace("_", " ")
        return f'''"""{title.capitalize()} — generated by `spanstack make:migration {name}`."""


def up(schema):
    def build(table):
        table.id()
        # TODO: add columns, e.g. table.string("name", 120)
        table.timestamps()

    schema.create_table("{table}", build)


def down(schema):
    schema.drop_table("{table}", if_exists=True)
'''
    if kind == "resource":
        return f'''# {cls} — generated by `spanstack make:resource {name}`.
from __future__ import annotations

from typing import Any


class {cls}:
    """Serializer for {base}: controls exactly what the API exposes."""

    fields: tuple[str, ...] = ("id", "name")

    def __init__(self, instance: Any) -> None:
        self.instance = instance

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {{}}
        for field_name in self.fields:
            if isinstance(self.instance, dict):
                data[field_name] = self.instance.get(field_name)
            else:
                data[field_name] = getattr(self.instance, field_name, None)
        return data

    @classmethod
    def collection(cls, instances: Any) -> list[dict[str, Any]]:
        return [cls(instance).to_dict() for instance in instances]
'''
    if kind == "policy":
        return f'''# {cls} — generated by `spanstack make:policy {name}`.
from __future__ import annotations

from typing import Any


class {cls}:
    """Authorization policy for {base}. Deny by default; opt in per action."""

    def view_any(self, user: Any) -> bool:
        return user is not None

    def view(self, user: Any, instance: Any) -> bool:
        return user is not None

    def create(self, user: Any) -> bool:
        return user is not None

    def update(self, user: Any, instance: Any) -> bool:
        return self._is_owner(user, instance)

    def delete(self, user: Any, instance: Any) -> bool:
        return self._is_owner(user, instance)

    @staticmethod
    def _is_owner(user: Any, instance: Any) -> bool:
        if user is None or instance is None:
            return False
        owner_id = (
            instance.get("user_id") if isinstance(instance, dict)
            else getattr(instance, "user_id", None)
        )
        user_id = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
        return owner_id is not None and owner_id == user_id
'''
    if kind == "job":
        return f'''# {cls} — generated by `spanstack make:job {name}`.
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class {cls}:
    """Background job scaffold: enqueue it, the worker calls handle()."""

    payload: dict[str, Any] | None = None
    retries: int = 3
    queue: str = "default"

    def handle(self) -> None:
        # TODO: do the work. Raise to trigger a retry (up to `retries`).
        raise NotImplementedError("{cls}.handle() is not implemented yet")
'''
    if kind == "mail":
        return f'''# {cls} — generated by `spanstack make:mail {name}`.
from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Any


@dataclass
class {cls}:
    """Mailable scaffold: subject + text/HTML bodies, ready to send."""

    recipient: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    subject: str = "{base.replace("_", " ")}"

    def build(self) -> {cls}:
        # TODO: set subject/from/attachments for this message.
        return self

    def render_text(self) -> str:
        name = self.context.get("name", "there")
        return f"Hello {{name}},\\n\\nTODO: write the {base} message.\\n"

    def render_html(self) -> str:
        name = html.escape(str(self.context.get("name", "there")))
        return f"<p>Hello {{name}},</p><p>TODO: write the {base} message.</p>"
'''
    if kind == "notification":
        return f'''# {cls} — generated by `spanstack make:notification {name}`.
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class {cls}:
    """Notification scaffold: declare channels in via(), payload per channel."""

    context: dict[str, Any] = field(default_factory=dict)

    def via(self, notifiable: Any) -> list[str]:
        # TODO: return the delivery channels, e.g. ["mail", "database"].
        return ["mail"]

    def to_dict(self) -> dict[str, Any]:
        return {{"type": "{snake}", **self.context}}

    def to_mail(self, notifiable: Any) -> dict[str, str]:
        return {{
            "subject": "{base}",
            "body": "TODO: write the {base} notification.",
        }}
'''
    # kind == "test"
    test_base = snake[: -len("_test")] if snake.endswith("_test") else snake
    return f"""# Tests for {base} — generated by `spanstack make:test {name}`.
from __future__ import annotations


def test_{test_base}_placeholder():
    # TODO: replace with a real assertion about {base}.
    assert True
"""


def _target_path(kind: str, name: str, directory: Path) -> Path:
    if kind == "migration":
        slug = _snake(name)
        prefix = datetime.now().strftime("%Y_%m_%d")
        pattern = re.compile(rf"^{prefix}_(\d+)_")
        highest = 0
        if directory.is_dir():
            for existing in directory.glob(f"{prefix}_*.py"):
                match = pattern.match(existing.name)
                if match:
                    highest = max(highest, int(match.group(1)))
        sequence = highest + 1
        while (directory / f"{prefix}_{sequence:06d}_{slug}.py").exists():
            sequence += 1
        return directory / f"{prefix}_{sequence:06d}_{slug}.py"
    if kind == "model":
        return directory / f"{_snake(_base_name(name))}.py"
    if kind == "view":
        return directory.joinpath(*_view_segments(name)).with_suffix(".spans")
    if kind == "test":
        snake = _snake(name)
        stem = snake if snake.startswith("test_") else f"test_{snake}"
        return directory / f"{stem}.py"
    return directory / f"{_snake(_class_name(kind, name))}.py"


def generate(
    kind: str,
    name: str,
    *,
    base_path: Path | None = None,
    path: Path | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> GeneratedFile:
    """Generate one scaffold. ``path`` overrides the default directory.

    Raises ValueError for a bad kind/name and FileExistsError when the
    target exists and ``force`` is false.  ``dry_run`` writes nothing
    and creates no directories.
    """
    _validate(kind, name)
    if kind == "mvc":
        raise ValueError("make:mvc writes several files; use generate_mvc() instead")
    root = base_path or Path.cwd()
    if path is not None:
        directory = path
    elif kind == "model" and (
        (root / "app" / "models").is_dir() or (root / "app" / "views").is_dir()
    ):
        # MVC project (spanstack new default): models live in app/models/.
        directory = root / "app" / "models"
    else:
        directory = root / _DEFAULT_DIRS[kind]
    if not directory.is_absolute():
        directory = root / directory
    target = _target_path(kind, name, directory)
    content = render(kind, name)
    if dry_run:
        return GeneratedFile(kind=kind, path=target, content=content, written=False)
    if target.exists() and not force:
        raise FileExistsError(f"{target} already exists (use --force to overwrite)")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return GeneratedFile(kind=kind, path=target, content=content, written=True)


def generate_mvc(
    name: str,
    base_path: Path | None = None,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> list[GeneratedFile]:
    """Generate a full MVC resource: model, controller, the four views
    (index/show/create/edit) and a routes snippet under routes/.

    All targets are checked before anything is written: if any exists
    and ``force`` is false, FileExistsError is raised and no file is
    created.  ``dry_run`` writes nothing and creates no directories.
    """
    _validate("mvc", name)
    root = base_path or Path.cwd()
    base = _base_name(name)
    snake = _snake(base)
    plural = _plural(snake)
    views_dir = root / "app" / "views" / plural
    planned: list[tuple[str, Path, str]] = [
        ("model", root / "app" / "models" / f"{snake}.py", render("model", name)),
        (
            "controller",
            root / "app" / "controllers" / f"{snake}_controller.py",
            render("controller", name),
        ),
        (
            "view",
            views_dir / "index.spans",
            _render_view(f'    <p><a href="/{plural}/create">Create {base}</a></p>'),
        ),
        ("view", views_dir / "show.spans", _render_view()),
        (
            "view",
            views_dir / "create.spans",
            _render_view(
                f'    <form method="post" action="/{plural}">\n'
                "        @csrf\n"
                '        <label>Name <input name="name" maxlength="120" required></label>\n'
                '        <button type="submit">Create</button>\n'
                "    </form>",
            ),
        ),
        (
            "view",
            views_dir / "edit.spans",
            _render_view(
                f'    <form method="post" action="/{plural}">\n'
                "        @csrf\n"
                '        <label>Name <input name="name" maxlength="120" required></label>\n'
                '        <button type="submit">Save</button>\n'
                "    </form>",
            ),
        ),
        ("mvc", root / "routes" / f"{plural}.py", render("mvc", name)),
    ]
    if not dry_run and not force:
        existing = [str(target) for _kind, target, _content in planned if target.exists()]
        if existing:
            raise FileExistsError(
                f"{', '.join(existing)} already exists (use --force to overwrite)"
            )
    results: list[GeneratedFile] = []
    for kind, target, content in planned:
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        results.append(GeneratedFile(kind=kind, path=target, content=content, written=not dry_run))
    return results


def _cmd_generate(kind: str, args: argparse.Namespace) -> int:
    directory = getattr(args, "path", None) or getattr(args, "migrations", None)
    if kind == "migration" and not directory:
        # Preserve the old make:migration behaviour: [database] migrations
        # in spanstack.toml overrides the database/migrations default.
        from spanstack_cli.database import resolve_migrations_dir

        directory = str(resolve_migrations_dir(args))
    try:
        if kind == "mvc":
            # --path, when given, is the project root for the whole set.
            results = generate_mvc(
                args.name,
                Path(directory) if directory else None,
                dry_run=args.dry_run,
                force=args.force,
            )
            for result in results:
                if result.written:
                    print(f"Created {result.kind}: {result.path}")
                else:
                    print(f"Would create {result.kind}: {result.path} (dry run, nothing written)")
            return 0
        result = generate(
            kind,
            args.name,
            path=Path(directory) if directory else None,
            dry_run=args.dry_run,
            force=args.force,
        )
    except (ValueError, FileExistsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if result.written:
        print(f"Created {kind}: {result.path}")
    else:
        print(f"Would create {kind}: {result.path} (dry run, nothing written)")
    return 0


def add_generator_commands(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    """Register make:controller/model/view/mvc/migration/resource/policy/
    job/mail/notification/test.  (make:plugin lives in production.py.)"""
    for kind in GENERATOR_KINDS:
        parser = sub.add_parser(f"make:{kind}", help=f"Generate a new {kind} scaffold")
        example = "posts/index" if kind == "view" else "User or user_profile"
        parser.add_argument("name", help=f"{kind.capitalize()} name, e.g. {example}")
        parser.add_argument("--path", help="Directory to write into (default: conventional path)")
        if kind == "migration":
            parser.add_argument(
                "--migrations",
                help="Migrations directory (legacy alias of --path)",
            )
        parser.add_argument(
            "--dry-run", action="store_true", help="Show what would be created, write nothing"
        )
        parser.add_argument(
            "--force", action="store_true", help="Overwrite the file if it already exists"
        )
        parser.set_defaults(func=lambda args, _kind=kind: _cmd_generate(_kind, args))
