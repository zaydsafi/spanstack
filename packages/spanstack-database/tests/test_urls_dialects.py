import sys

import pytest
from spanstack_database import (
    Database,
    DatabaseError,
    MySQLDialect,
    PostgresDialect,
    SQLiteDialect,
    TableBlueprint,
    parse_database_url,
)


def test_parse_sqlite_memory():
    cfg = parse_database_url("sqlite:///:memory:")
    assert cfg["driver"] == "sqlite"
    assert cfg["database"] == ":memory:"


def test_parse_sqlite_relative_and_absolute():
    assert parse_database_url("sqlite:///app.db")["database"] == "app.db"
    assert parse_database_url("sqlite:///data/app.db")["database"] == "data/app.db"
    assert parse_database_url("sqlite:////var/data/app.db")["database"] == "/var/data/app.db"


def test_parse_postgres():
    cfg = parse_database_url("postgres://alice:s3cret@db.example.com:5433/shop?sslmode=require")
    assert cfg["driver"] == "postgres"
    assert cfg["host"] == "db.example.com"
    assert cfg["port"] == 5433
    assert cfg["username"] == "alice"
    assert cfg["password"] == "s3cret"
    assert cfg["database"] == "shop"
    assert cfg["options"] == {"sslmode": "require"}


def test_parse_postgresql_alias_and_default_port():
    cfg = parse_database_url("postgresql://bob@localhost/shop")
    assert cfg["driver"] == "postgres"
    assert cfg["port"] == 5432
    assert cfg["password"] is None


def test_parse_mysql_and_mariadb():
    cfg = parse_database_url("mysql://root:pw@127.0.0.1/shop")
    assert cfg["driver"] == "mysql"
    assert cfg["port"] == 3306
    assert parse_database_url("mariadb://root@127.0.0.1/shop")["driver"] == "mysql"


def test_parse_password_url_decoded():
    cfg = parse_database_url("postgres://u:p%40ss%2Fword@host/db")
    assert cfg["password"] == "p@ss/word"


def test_parse_unknown_scheme_raises_without_leaking_password():
    with pytest.raises(DatabaseError) as excinfo:
        parse_database_url("oracle://user:topsecret@host/db")
    assert "topsecret" not in str(excinfo.value)


def test_parse_invalid_url():
    with pytest.raises(DatabaseError):
        parse_database_url("not-a-url")
    with pytest.raises(DatabaseError):
        parse_database_url("postgres://host-only")


def test_database_repr_never_shows_password():
    db = Database("postgres://alice:topsecret@db.example.com/shop")
    assert "topsecret" not in repr(db)


def test_dialect_placeholders_and_quoting():
    assert SQLiteDialect().placeholder == "?"
    assert PostgresDialect().placeholder == "%s"
    assert MySQLDialect().placeholder == "%s"
    assert SQLiteDialect().quote_identifier("users.id") == '"users"."id"'
    assert MySQLDialect().quote_identifier("users.id") == "`users`.`id`"
    assert SQLiteDialect().quote_identifier("users.*") == '"users".*'


@pytest.mark.parametrize(
    "bad", ["users; DROP TABLE users", "user name", "1users", 'us"ers', "", "a..b", "a-b"]
)
def test_identifier_validation_rejects_injection(bad):
    with pytest.raises(DatabaseError):
        SQLiteDialect().quote_identifier(bad)
    with pytest.raises(DatabaseError):
        MySQLDialect().quote_identifier(bad)


def test_column_types_all_kinds():
    kinds = [
        "integer",
        "bigint",
        "string",
        "text",
        "boolean",
        "float",
        "decimal",
        "date",
        "datetime",
        "json",
        "uuid",
        "binary",
    ]
    for dialect in (SQLiteDialect(), PostgresDialect(), MySQLDialect()):
        for kind in kinds:
            assert dialect.column_type(kind)
    assert PostgresDialect().column_type("json") == "JSONB"
    assert PostgresDialect().column_type("string", 50) == "VARCHAR(50)"
    assert MySQLDialect().column_type("decimal", (12, 4)) == "DECIMAL(12,4)"
    with pytest.raises(DatabaseError):
        SQLiteDialect().column_type("nonsense")


def test_supports_returning_flags():
    assert PostgresDialect().supports_returning is True
    assert SQLiteDialect().supports_returning is True
    assert MySQLDialect().supports_returning is False


def test_limit_offset_sql():
    sql, params = SQLiteDialect().limit_offset_sql(10, 20, ["x"])
    assert sql == "LIMIT ? OFFSET ?"
    assert params == ["x", 10, 20]
    sql, params = SQLiteDialect().limit_offset_sql(None, 5)
    assert sql == "LIMIT -1 OFFSET ?"
    assert params == [5]
    sql, params = PostgresDialect().limit_offset_sql(None, 5)
    assert sql == "OFFSET %s"
    assert params == [5]
    sql, params = MySQLDialect().limit_offset_sql(None, 5)
    assert sql == "LIMIT 18446744073709551615 OFFSET %s"


def test_upsert_sql_per_dialect():
    cols = ["id", "name"]
    sqlite = SQLiteDialect().upsert_sql("users", cols, ["id"])
    assert 'ON CONFLICT ("id") DO UPDATE SET "name" = excluded."name"' in sqlite
    pg = PostgresDialect().upsert_sql("users", cols, ["id"])
    assert 'EXCLUDED."name"' in pg
    mysql = MySQLDialect().upsert_sql("users", cols, ["id"])
    assert "ON DUPLICATE KEY UPDATE `name` = VALUES(`name`)" in mysql
    nothing = SQLiteDialect().upsert_sql("users", ["id"], ["id"])
    assert "DO NOTHING" in nothing


def _users_blueprint():
    bp = TableBlueprint()
    bp.id()
    bp.string("email").unique()
    bp.string("name").nullable(False)
    bp.boolean("active")
    bp.json_("meta")
    bp.uuid("token")
    bp.timestamps()
    bp.index(["name"])
    return bp


def test_postgres_ddl_generation():
    statements = _users_blueprint().to_sql(PostgresDialect(), "users")
    create = statements[0]
    assert create.startswith('CREATE TABLE "users"')
    assert "GENERATED BY DEFAULT AS IDENTITY" in create
    assert '"email" VARCHAR(255) UNIQUE' in create
    assert '"name" VARCHAR(255) NOT NULL' in create
    assert '"meta" JSONB' in create
    assert '"token" UUID' in create
    assert any("CREATE INDEX" in s and "idx_users_name" in s for s in statements)


def test_mysql_ddl_generation():
    statements = _users_blueprint().to_sql(MySQLDialect(), "users")
    create = statements[0]
    assert create.startswith("CREATE TABLE `users`")
    assert "`id` BIGINT AUTO_INCREMENT PRIMARY KEY" in create
    assert "`meta` JSON" in create
    assert "`token` CHAR(36)" in create


def test_sqlite_ddl_generation():
    statements = _users_blueprint().to_sql(SQLiteDialect(), "users")
    assert '"id" INTEGER PRIMARY KEY AUTOINCREMENT' in statements[0]


def test_missing_postgres_driver_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    db = Database("postgres://u:p@localhost:5432/app")
    with pytest.raises(DatabaseError, match=r"spanstack-database\[postgres\]"):
        db.connection()
    db.close()


def test_missing_mysql_driver_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "pymysql", None)
    db = Database("mysql://u:p@localhost:3306/app")
    with pytest.raises(DatabaseError, match=r"spanstack-database\[mysql\]"):
        db.connection()
    db.close()


def test_postgres_query_options_override_url_parts(monkeypatch):
    """?host=/socket/dir (libpq Unix-socket form) must reach the driver."""
    import types

    captured = {}
    fake_psycopg = types.ModuleType("psycopg")
    fake_rows = types.ModuleType("psycopg.rows")
    fake_rows.dict_row = object()
    fake_psycopg.rows = fake_rows
    fake_psycopg.connect = lambda **kwargs: captured.update(kwargs) or object()
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)
    monkeypatch.setitem(sys.modules, "psycopg.rows", fake_rows)
    config = parse_database_url(
        "postgresql://postgres@/postgres?host=/run/postgresql&sslmode=disable"
    )
    PostgresDialect().connect(config)
    assert captured["host"] == "/run/postgresql"
    assert captured["sslmode"] == "disable"
    assert captured["dbname"] == "postgres"
    assert captured["autocommit"] is True


def test_mysql_query_options_override_url_parts(monkeypatch):
    import types

    captured = {}
    fake_pymysql = types.ModuleType("pymysql")
    fake_cursors = types.ModuleType("pymysql.cursors")
    fake_cursors.DictCursor = object()
    fake_pymysql.cursors = fake_cursors
    fake_pymysql.connect = lambda **kwargs: captured.update(kwargs) or object()
    monkeypatch.setitem(sys.modules, "pymysql", fake_pymysql)
    monkeypatch.setitem(sys.modules, "pymysql.cursors", fake_cursors)
    config = parse_database_url("mysql://root@/shop?unix_socket=/run/mysqld/mysqld.sock")
    MySQLDialect().connect(config)
    assert captured["unix_socket"] == "/run/mysqld/mysqld.sock"
    assert captured["database"] == "shop"
    assert captured["autocommit"] is True
