# Database CLI commands (Milestone 3): migrate / rollback / status /
# fresh / make:migration / seed / database info.
#
# Configuration resolution order for the database URL:
#   --database flag  >  DATABASE_URL env  >  [database] url in
#   spanstack.toml  >  sqlite:///database.sqlite3 (project-local default)
# Migrations directory: --migrations flag > [database] migrations in
# spanstack.toml > database/migrations. Seeders: --seeder module:attr >
# database/seeders.py exposing SEEDERS (list) or seed(db).
from __future__ import annotations

import argparse
import importlib
import importlib.util
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

DEFAULT_URL = "sqlite:///database.sqlite3"
DEFAULT_MIGRATIONS = "database/migrations"


def _project_config() -> dict[str, Any]:
    path = Path.cwd() / "spanstack.toml"
    if not path.exists():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    section = data.get("database", {})
    return section if isinstance(section, dict) else {}


def resolve_database_url(args: argparse.Namespace) -> str:
    return (
        getattr(args, "database", None)
        or os.environ.get("DATABASE_URL")
        or _project_config().get("url")
        or DEFAULT_URL
    )


def resolve_migrations_dir(args: argparse.Namespace) -> Path:
    value = (
        getattr(args, "migrations", None)
        or _project_config().get("migrations")
        or DEFAULT_MIGRATIONS
    )
    return Path(value)


def _open_database(args: argparse.Namespace) -> Any:
    from spanstack_database import Database

    return Database(resolve_database_url(args))


def _migrator(args: argparse.Namespace) -> tuple[Any, Any]:
    from spanstack_database import Migrator

    db = _open_database(args)
    return db, Migrator(db, resolve_migrations_dir(args))


def cmd_migrate(args: argparse.Namespace) -> int:
    db, migrator = _migrator(args)
    try:
        applied = migrator.migrate()
        for warning in getattr(migrator, "warnings", []):
            print(f"warning: {warning}", file=sys.stderr)
        if not applied:
            print("Nothing to migrate — database is up to date.")
        for name in applied:
            print(f"Migrated: {name}")
        return 0
    finally:
        db.close()


def cmd_migrate_rollback(args: argparse.Namespace) -> int:
    db, migrator = _migrator(args)
    try:
        rolled = migrator.rollback(steps=args.steps) if args.steps else migrator.rollback()
        if not rolled:
            print("Nothing to roll back.")
        for name in rolled:
            print(f"Rolled back: {name}")
        return 0
    finally:
        db.close()


def cmd_migrate_status(args: argparse.Namespace) -> int:
    db, migrator = _migrator(args)
    try:
        rows = migrator.status()
        if not rows:
            print(f"No migrations found in {resolve_migrations_dir(args)}")
            return 0
        print(f"{'STATUS':<10} {'BATCH':<7} MIGRATION")
        for row in rows:
            status = "applied" if row["applied"] else "pending"
            batch = row["batch"] if row["batch"] is not None else "-"
            drift = "" if row.get("checksum_ok", True) else "  (checksum changed!)"
            print(f"{status:<10} {batch!s:<7} {row['name']}{drift}")
        return 0
    finally:
        db.close()


def cmd_migrate_fresh(args: argparse.Namespace) -> int:
    if not args.force:
        print(
            "error: migrate:fresh drops ALL tables. Re-run with --force to confirm.",
            file=sys.stderr,
        )
        return 2
    db, migrator = _migrator(args)
    try:
        applied = migrator.fresh(force=True)
        print("Dropped all tables and re-migrated:")
        for name in applied:
            print(f"Migrated: {name}")
        if not applied:
            print("(no migrations found)")
        return 0
    finally:
        db.close()


def cmd_make_migration(args: argparse.Namespace) -> int:
    from spanstack_database import make_migration

    path = make_migration(args.name, resolve_migrations_dir(args))
    print(f"Created migration: {path}")
    return 0


def _load_seeders(args: argparse.Namespace) -> list[Any] | Any | None:
    spec = getattr(args, "seeder", None)
    if spec:
        module_part, _, attr = spec.rpartition(":")
        if str(Path.cwd()) not in sys.path:
            sys.path.insert(0, str(Path.cwd()))
        module = importlib.import_module(module_part)
        return getattr(module, attr or "SEEDERS")
    candidate = Path.cwd() / "database" / "seeders.py"
    if candidate.exists():
        module_spec = importlib.util.spec_from_file_location("spanstack_seeders", candidate)
        if module_spec is None or module_spec.loader is None:
            return None
        module = importlib.util.module_from_spec(module_spec)
        sys.modules["spanstack_seeders"] = module
        module_spec.loader.exec_module(module)
        if hasattr(module, "SEEDERS"):
            return module.SEEDERS
        if hasattr(module, "seed"):
            return module.seed
    return None


def cmd_seed(args: argparse.Namespace) -> int:
    from spanstack_database import run_seeders

    seeders = _load_seeders(args)
    if seeders is None:
        print(
            "error: no seeders found. Create database/seeders.py with a "
            "SEEDERS list (or seed(db) function), or pass --seeder module:attr.",
            file=sys.stderr,
        )
        return 1
    db = _open_database(args)
    try:
        if callable(seeders) and not isinstance(seeders, (list, tuple)):
            seeders(db)
            print("Seeded database.")
        else:
            run_seeders(db, list(seeders))
            print(f"Seeded database ({len(list(seeders))} seeder(s)).")
        return 0
    finally:
        db.close()


def _masked_url(url: str) -> str:
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url)
    if parts.password:
        netloc = parts.netloc.replace(f":{parts.password}@", ":***@")
        return urlunsplit(parts._replace(netloc=netloc))
    return url


def cmd_database(args: argparse.Namespace) -> int:
    db, migrator = _migrator(args)
    try:
        url = resolve_database_url(args)
        print("Spanstack database")
        print(f"  url         {_masked_url(url)}")
        print(f"  connection  {'ok' if db.ping() else 'FAILED'}")
        tables = db.tables()
        print(f"  tables      {len(tables)}")
        for table in tables:
            try:
                count = db.table(table).count()
            except Exception:  # noqa: BLE001 - info command, keep going
                count = "?"
            print(f"    {table:<30} {count} row(s)")
        rows = migrator.status()
        applied = sum(1 for r in rows if r["applied"])
        print(f"  migrations  {applied}/{len(rows)} applied")
        return 0
    finally:
        db.close()


def add_database_commands(
    sub: argparse._SubParsersAction,
    *,
    include_make_migration: bool = True,  # type: ignore[type-arg]
) -> None:
    def common(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--database", help="Database URL (default: DATABASE_URL / spanstack.toml)"
        )
        parser.add_argument("--migrations", help="Migrations directory")

    migrate = sub.add_parser("migrate", help="Run pending migrations")
    common(migrate)
    migrate.set_defaults(func=cmd_migrate)

    rollback = sub.add_parser("migrate:rollback", help="Roll back the last migration batch")
    common(rollback)
    rollback.add_argument("--steps", type=int, default=0, help="Roll back N migrations instead")
    rollback.set_defaults(func=cmd_migrate_rollback)

    status = sub.add_parser("migrate:status", help="Show migration status")
    common(status)
    status.set_defaults(func=cmd_migrate_status)

    fresh = sub.add_parser("migrate:fresh", help="Drop all tables and re-run migrations")
    common(fresh)
    fresh.add_argument("--force", action="store_true", help="Confirm dropping all tables")
    fresh.set_defaults(func=cmd_migrate_fresh)

    if include_make_migration:
        # main.py registers make:migration via spanstack_cli.generators
        # instead (adds --path/--dry-run/--force, keeps --migrations).
        make = sub.add_parser("make:migration", help="Create a new migration file")
        make.add_argument("name", help="Migration name, e.g. create_users_table")
        make.add_argument("--migrations", help="Migrations directory")
        make.set_defaults(func=cmd_make_migration)

    seed = sub.add_parser("seed", help="Run database seeders")
    common(seed)
    seed.add_argument("--seeder", help="Seeder spec module:attr (default: database/seeders.py)")
    seed.set_defaults(func=cmd_seed)

    database = sub.add_parser("database", help="Show database info (tables, rows, migrations)")
    common(database)
    database.set_defaults(func=cmd_database)
