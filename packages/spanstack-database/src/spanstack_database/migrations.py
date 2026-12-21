"""Migrations: timestamped Python files, batches, checksums, rollback.

A migration file (e.g. ``2026_12_21_000001_create_users.py``) either defines
a :class:`Migration` subclass or module-level ``up(schema)``/``down(schema)``
functions. Applied migrations are recorded in ``spanstack_migrations`` with a
sha256 checksum of the file so later edits are flagged as drift.
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import DatabaseError, MigrationError
from .schema import SchemaBuilder, TableBlueprint

HISTORY_TABLE = "spanstack_migrations"

_TEMPLATE = '''"""Migration: {title}."""

from spanstack_database import Migration


class {class_name}(Migration):
    def up(self, schema):
        def build(table):
            table.id()
            table.timestamps()

        schema.create_table("{table}", build)

    def down(self, schema):
        schema.drop_table("{table}", if_exists=True)
'''


class Migration:
    """Base class for class-style migrations."""

    def up(self, schema: SchemaBuilder) -> None:
        raise NotImplementedError

    def down(self, schema: SchemaBuilder) -> None:
        raise NotImplementedError


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    if not slug:
        raise MigrationError(f"Cannot derive a migration name from {name!r}")
    return slug


def _class_name(slug: str) -> str:
    parts = [p for p in slug.split("_") if p]
    name = "".join(p.capitalize() for p in parts)
    if name[:1].isdigit():
        name = "Migration" + name
    return name or "Migration"


def make_migration(name: str, directory: str | Path) -> Path:
    """Create a timestamped migration file and return its path.

    Names look like ``2026_12_21_000001_create_users.py``; the sequence
    number increments within the day, so several migrations created in the
    same second still sort in creation order.
    """
    slug = _slugify(name)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    prefix = datetime.now().strftime("%Y_%m_%d")
    pattern = re.compile(rf"^{prefix}_(\d+)_")
    highest = 0
    for existing in directory.glob(f"{prefix}_*.py"):
        match = pattern.match(existing.name)
        if match:
            highest = max(highest, int(match.group(1)))
    sequence = highest + 1
    while True:
        filename = f"{prefix}_{sequence:06d}_{slug}.py"
        path = directory / filename
        if not path.exists():
            break
        sequence += 1
    table = slug
    for verb in ("create_", "add_", "drop_", "alter_"):
        if table.startswith(verb):
            table = table[len(verb) :]
            break
    if table.endswith("_table"):
        table = table[: -len("_table")]
    path.write_text(
        _TEMPLATE.format(
            title=slug.replace("_", " "),
            class_name=_class_name(slug),
            table=table or "table_name",
        ),
        encoding="utf-8",
    )
    return path


def _checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_migration(path: Path) -> tuple[Any, Any]:
    """Return (up, down) callables from a migration file."""
    module_name = f"spanstack_migration_{path.stem}_{abs(hash(str(path.resolve())))}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise MigrationError(f"Cannot load migration file: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise MigrationError(f"Error loading migration {path.name}: {exc}") from exc
    finally:
        sys.modules.pop(module_name, None)

    for attr in vars(module).values():
        if (
            isinstance(attr, type)
            and issubclass(attr, Migration)
            and attr is not Migration
            and attr.__module__ == module_name
        ):
            instance = attr()
            return instance.up, instance.down
    up = getattr(module, "up", None)
    down = getattr(module, "down", None)
    if callable(up) and callable(down):
        return up, down
    raise MigrationError(
        f"Migration {path.name} must define a Migration subclass or up()/down() functions"
    )


class Migrator:
    """Applies/rolls back migrations in ``path`` against ``database``."""

    def __init__(self, database: Any, path: str | Path) -> None:
        self.database = database
        self.path = Path(path)
        self.warnings: list[str] = []

    # -- history table ---------------------------------------------------------
    def _ensure_history(self, conn: Any) -> None:
        schema = SchemaBuilder(conn)
        if not schema.has_table(HISTORY_TABLE):

            def build(table: TableBlueprint) -> None:
                table.id()
                table.string("migration").unique()
                table.integer("batch")
                table.string("checksum", length=64)
                table.datetime("applied_at")

            schema.create_table(HISTORY_TABLE, build, if_not_exists=True)

    def _applied(self, conn: Any) -> list[dict[str, Any]]:
        self._ensure_history(conn)
        q = conn.dialect.quote_identifier
        return conn.fetch_all(f"SELECT * FROM {q(HISTORY_TABLE)} ORDER BY {q('id')} ASC")

    def _files(self) -> list[Path]:
        if not self.path.exists():
            return []
        return sorted(p for p in self.path.glob("*.py") if not p.name.startswith("_"))

    # -- introspection -----------------------------------------------------------
    def pending(self) -> list[str]:
        with self.database.connection(purpose="write") as conn:
            applied = {row["migration"] for row in self._applied(conn)}
        return [p.stem for p in self._files() if p.stem not in applied]

    def status(self) -> list[dict[str, Any]]:
        """Per-migration status: name, applied, batch, checksum_ok."""
        with self.database.connection(purpose="write") as conn:
            applied_rows = self._applied(conn)
        applied = {row["migration"]: row for row in applied_rows}
        files = {p.stem: p for p in self._files()}
        result: list[dict[str, Any]] = []
        for name in sorted(set(files) | set(applied)):
            row = applied.get(name)
            if row is None:
                result.append({"name": name, "applied": False, "batch": None, "checksum_ok": True})
            else:
                path = files.get(name)
                checksum_ok = path is not None and _checksum(path) == row["checksum"]
                result.append(
                    {
                        "name": name,
                        "applied": True,
                        "batch": row["batch"],
                        "checksum_ok": checksum_ok,
                    }
                )
        return result

    # -- apply / rollback ------------------------------------------------------------
    def migrate(self) -> list[str]:
        """Apply all pending migrations as one new batch; returns their names."""
        self.warnings = []
        files = self._files()
        applied_names: list[str] = []
        with self.database.connection(purpose="write") as conn:
            applied = {row["migration"]: row for row in self._applied(conn)}
            for path in files:
                row = applied.get(path.stem)
                if row is not None and _checksum(path) != row["checksum"]:
                    self.warnings.append(
                        f"Migration {path.stem} has changed since it was applied (checksum drift)"
                    )
            pending = [p for p in files if p.stem not in applied]
            if not pending:
                return []
            batch = max((int(r["batch"]) for r in applied.values()), default=0) + 1
            schema = SchemaBuilder(conn)
            q = conn.dialect.quote_identifier
            ph = conn.dialect.placeholder
            for path in pending:
                up, _down = _load_migration(path)
                with conn.transaction():
                    up(schema)
                    conn.execute(
                        f"INSERT INTO {q(HISTORY_TABLE)} "
                        f"({q('migration')}, {q('batch')}, {q('checksum')}, "
                        f"{q('applied_at')}) VALUES ({ph}, {ph}, {ph}, {ph})",
                        (
                            path.stem,
                            batch,
                            _checksum(path),
                            datetime.now(UTC).isoformat(),
                        ),
                    )
                applied_names.append(path.stem)
        return applied_names

    def rollback(self, steps: int | None = None, batch: bool = True) -> list[str]:
        """Roll back the last batch (default) or the last ``steps`` migrations."""
        rolled_back: list[str] = []
        with self.database.connection(purpose="write") as conn:
            applied = self._applied(conn)  # ascending by id
            if not applied:
                return []
            if steps is not None:
                if steps < 1:
                    raise MigrationError("steps must be >= 1")
                targets = applied[-steps:]
            elif batch:
                last_batch = max(int(r["batch"]) for r in applied)
                targets = [r for r in applied if int(r["batch"]) == last_batch]
            else:
                targets = applied[-1:]
            files = {p.stem: p for p in self._files()}
            schema = SchemaBuilder(conn)
            q = conn.dialect.quote_identifier
            ph = conn.dialect.placeholder
            for row in reversed(targets):
                name = row["migration"]
                path = files.get(name)
                if path is None:
                    raise MigrationError(f"Cannot roll back {name}: migration file is missing")
                _up, down = _load_migration(path)
                with conn.transaction():
                    down(schema)
                    conn.execute(
                        f"DELETE FROM {q(HISTORY_TABLE)} WHERE {q('migration')} = {ph}",
                        (name,),
                    )
                rolled_back.append(name)
        return rolled_back

    def fresh(self, force: bool = False) -> list[str]:
        """Drop every table and re-run all migrations. Requires force=True."""
        if not force:
            raise DatabaseError("fresh() drops all tables; pass force=True to confirm")
        with self.database.connection(purpose="write") as conn:
            schema = SchemaBuilder(conn)
            tables = schema.table_names()
            is_sqlite = conn.dialect.name == "sqlite"
            if is_sqlite:
                conn.execute("PRAGMA foreign_keys = OFF")
            try:
                for table in tables:
                    schema.drop_table(table, if_exists=True)
            finally:
                if is_sqlite:
                    conn.execute("PRAGMA foreign_keys = ON")
        return self.migrate()
