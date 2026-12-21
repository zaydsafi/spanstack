# Spanstack Database & ORM (Milestone 3)

Two packages, standard-library-first:

- **`spanstack-database`** — connections/pooling, dialects, query builder,
  schema builder, transactions, migrations, seeders/factories.
- **`spanstack-orm`** — models, fields/casting, relationships, eager
  loading, soft deletes, events, optimistic locking.

**Honest adapter status:** SQLite (stdlib `sqlite3`) is fully
implemented and tested end-to-end. PostgreSQL and MySQL/MariaDB
dialects and adapters are implemented (placeholder style, quoting,
DDL, upsert/returning differences) and their SQL generation is
unit-tested. PostgreSQL was live-verified 2026-12-21 against a real
16.2 server (user-local, Unix socket) via env-gated tests
(`SPANSTACK_LIVE_PG_URL`); MySQL remains NOT live-verified — treat
live MySQL, and PG over TCP/password/SSL, as unverified until
tested with the optional drivers (`pip install spanstack-database[postgres]`
/ `[mysql]`). SQL Server, Oracle, CockroachDB, MongoDB and Redis
adapters, and the visual database manager (Studio, brief §9.3), are
PLANNED.

## Connections

```python
from spanstack_database import Database

db = Database("sqlite:///app.sqlite3")  # or sqlite:///:memory:
db = Database.from_env()  # DATABASE_URL
db = Database(
    {  # named + read/write split
        "default": "main",
        "connections": {
            "main": {"driver": "sqlite", "database": "app.sqlite3"},
            "replica": {"driver": "sqlite", "database": "replica.sqlite3"},
        },
        "write": "main",
        "read": ["replica"],  # reads round-robin across replicas
    }
)
```

URL forms: `sqlite:///path.db`, `sqlite:///:memory:`,
`postgresql://user:pass@host:5432/dbname`, `mysql://…` (also
`postgres://`, `mariadb://`). Connections are pooled (bounded,
checkout timeout, health check on checkout); `:memory:` SQLite uses
one shared connection so data persists. `db.ping()`, `db.tables()`,
`db.close()` round out the manager. Query-builder reads route to read
replicas, writes to the primary, when configured.

## Query builder

Values are **always bound parameters** — never interpolated — and
identifiers are validated and quoted per dialect.

```python
rows = (
    db.table("posts")
    .where("published", True)
    .where("views", ">", 100)
    .where_in("author_id", [1, 2])
    .or_where("title", "like", "%spanstack%")
    .order_by("created_at", "desc")
    .limit(10)
    .get()
)

db.table("posts").insert({"title": "Hello", "body": "…"})
db.table("posts").where("id", 1).update({"title": "Updated"})
db.table("posts").where("id", 1).delete()
page = db.table("posts").paginate(page=1, per_page=20)  # data/total/pages/…
sql, params = db.table("posts").where("id", 1).to_sql()
```

Also: joins, `group_by`/`having`, aggregates (`count/sum/avg/min/max`),
`exists`, bulk insert, `upsert`, nested `where_group`, raw SQL with
bound params via `db.select(sql, params)` / `db.execute(sql, params)`.

## Schema builder

```python
def build(table):
    table.id()
    table.string("name", 120)
    table.string("email").unique()
    table.boolean("active").default(True)
    table.json_("meta").nullable()
    table.foreign("author_id", "authors", on_delete="cascade")
    table.timestamps()
    table.soft_deletes()
    table.index(["author_id", "created_at"])


db.schema().create_table("posts", build)
```

Column kinds: integer, bigint, string, text, boolean, float, decimal,
date, datetime, json, uuid, binary. Alter helpers: `add_column`,
`drop_column`, `create_index`, `drop_index`, `rename_table`,
`has_table`, `has_column`, `columns`.

## Transactions

```python
with db.transaction():
    db.table("accounts").where("id", 1).update({"balance": 90})
    with db.transaction():  # nested -> SAVEPOINT
        ...  # exception rolls back to the savepoint only
# exception in the outer block rolls back everything
```

`retry_on_locked(fn)` retries SQLite "database is locked" errors with
backoff. An async wrapper (`atransaction`) is provided; it wraps the
sync transaction (no async driver in this milestone).

## Migrations, seeders, factories

Migration files are timestamped Python modules with `up(schema)` /
`down(schema)` functions (or a `Migration` subclass):

```bash
spanstack make:migration create_posts_table
spanstack migrate
spanstack migrate:status
spanstack migrate:rollback          # last batch (--steps N for N migrations)
spanstack migrate:fresh --force     # drop everything + re-migrate (guarded)
spanstack seed                      # database/seeders.py
spanstack database                  # connection, tables, row counts, status
```

History is tracked in `spanstack_migrations` with batch numbers and
SHA-256 checksums; editing an applied migration is flagged as drift
in `migrate:status`. Seeders subclass `Seeder` (`run(db)`); factories
(`Factory` + deterministic seeded `Fake`) generate model instances or
rows for tests/seeds.

CLI configuration: `--database` flag > `DATABASE_URL` env >
`[database] url` in `spanstack.toml` > `sqlite:///database.sqlite3`.
Migrations directory likewise (`--migrations`, default
`database/migrations`).

## ORM

```python
from spanstack_database import Database
from spanstack_orm import BelongsTo, HasMany, IntegerField, Model, StringField, TextField

Model.set_database(Database("sqlite:///app.sqlite3"))


class Author(Model):
    fillable = ["name", "email"]
    id = IntegerField(primary_key=True, auto_increment=True)
    name = StringField(max_length=120)
    email = StringField(unique=True)
    posts = HasMany("Post", foreign_key="author_id")


class Post(Model):
    fillable = ["title", "body", "author_id"]
    soft_deletes = True
    id = IntegerField(primary_key=True, auto_increment=True)
    title = StringField(max_length=120)
    body = TextField()
    author_id = IntegerField(nullable=True)
    author = BelongsTo(Author, foreign_key="author_id")


author = Author.create(name="Salahuddin", email="s@example.com")
post = author.posts.create(title="Hello", body="First post")
posts = Post.query().with_("author").order_by("id", "desc").get()  # eager, no N+1
Post.find_or_fail(post.id)
post.delete()  # soft delete (deleted_at)
Post.query().with_trashed().count()
```

- **Fields/casting:** integer, bigint, string, text, boolean, float,
  decimal, date, datetime, json, uuid, ULID; automatic
  `created_at`/`updated_at`; dirty tracking; `to_dict()`/`to_json()`.
- **Mass assignment:** `fillable`/`guarded` enforced on
  `create`/`update`/`fill` (`MassAssignmentError`).
- **Query:** `where`/scopes (`scope_published` → `query.published()`),
  pagination, chunking, `first_or_create`, `update_or_create`, bulk
  insert, JSON field querying (`where_json`).
- **Relationships:** `BelongsTo`, `HasOne`, `HasMany`, `ManyToMany`
  (pivot attach/detach/sync, pivot columns), polymorphic
  `MorphMany`/`MorphTo`; lazy + eager (`with_`, incl. nested) loading.
  Deleting a model detaches its many-to-many pivots; other cascades
  are database-level (`on_delete` on foreign keys).
- **Events:** creating/created/updating/updated/saving/saved/
  deleting/deleted (+ restore); returning `False` from
  creating/updating/saving/deleting cancels. Observers via
  `Model.observe(...)`.
- **Optimistic locking:** `version_field = "version"` — stale saves
  raise `StaleModelError`.
- **Validation:** opt-in `validate_on_save = True` + `rules` (a
  `spanstack_validation.Schema`); errors surface as `ValidationError`.
- **Route-model binding:** `model_binder(Post)` plugs into the M2
  router binders (missing row → 404), as used by `examples/blog`.

`Model.create_table()` builds DDL from the model definition — handy
for examples/tests; migrations are the recommended path for real
projects.

## Example

`examples/blog` runs on SQLite via the ORM (Author/Post/Comment,
migrations + seeder, JSON API + template pages). Data persists in
`examples/blog/blog.sqlite3` (override with `DATABASE_URL`).
