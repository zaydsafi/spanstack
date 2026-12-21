"""Spanstack ORM: models, queries, relationships, events.

Design notes
------------
* Models talk to a :class:`spanstack_database.Database` (set once via
  ``Model.set_database(db)``, per-model via ``connection = ...``, or the
  process default ``Database.default()``) through its default connection.
  All values are bound parameters; identifiers are validated and quoted.
* Mass assignment (``__init__``/``create``/``fill``/``update``) raises
  :class:`MassAssignmentError` for non-fillable keys.  Rules: if
  ``fillable`` is set only those keys are allowed; elif ``guarded`` is set
  everything except those; otherwise everything except the primary key.
  Direct attribute assignment is always allowed.
* Events: ``creating/created/updating/updated/saving/saved/deleting/
  deleted/restoring/restored``.  A ``creating``/``updating``/``saving``/
  ``deleting``/``restoring`` callback returning ``False`` cancels the
  operation: ``save()``/``delete()``/``restore()`` return ``False``
  (``save()`` otherwise returns ``self``).
* Cascade deletes are a database concern (declare ``on_delete="cascade"``
  on ``BelongsTo``/fields so ``create_table`` emits the FK).  The ORM
  itself only detaches many-to-many pivot rows on hard delete.
* ``create_table()``/``drop_table()`` are conveniences for examples and
  tests; migrations are preferred for real schemas.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from spanstack_orm.errors import (
    MassAssignmentError,
    ModelNotFoundError,
    OrmError,
    StaleModelError,
)
from spanstack_orm.fields import (
    MISSING,
    DateTimeField,
    Field,
    IntegerField,
)

try:  # spanstack-database is a declared dependency; guard only its absence.
    from spanstack_database import Database
except ModuleNotFoundError as _exc:  # pragma: no cover
    if _exc.name != "spanstack_database":
        raise
    Database = None  # type: ignore[assignment,misc]

__all__ = [
    "BelongsTo",
    "HasMany",
    "HasOne",
    "ManyToMany",
    "Model",
    "ModelQuery",
    "MorphMany",
    "MorphOne",
    "MorphTo",
    "Relationship",
    "model_binder",
]

EVENTS = (
    "creating",
    "created",
    "updating",
    "updated",
    "saving",
    "saved",
    "deleting",
    "deleted",
    "restoring",
    "restored",
)
_CANCELLABLE = {"creating", "updating", "saving", "deleting", "restoring"}
_OPERATORS = {"=", "!=", "<>", "<", "<=", ">", ">=", "like", "not like", "ilike"}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Model registry: class name -> class (latest definition wins).  Used to
# resolve string relationship targets and polymorphic types.
_REGISTRY: dict[str, type] = {}


def _snake(name: str) -> str:
    step = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", step).lower()


_IRREGULAR = {
    "person": "people",
    "man": "men",
    "woman": "women",
    "child": "children",
    "foot": "feet",
    "tooth": "teeth",
    "mouse": "mice",
    "goose": "geese",
}


def _pluralize(word: str) -> str:
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", word):
        return word + "es"
    return word + "s"


def _infer_table(class_name: str) -> str:
    parts = _snake(class_name).split("_")
    parts[-1] = _pluralize(parts[-1])
    return "_".join(parts)


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# SQL helpers (dialect-aware quoting / placeholders, bound values only)
# ---------------------------------------------------------------------------


def _dialect(conn: Any) -> str:
    raw = getattr(conn, "dialect", "sqlite")
    name = getattr(raw, "name", raw)
    return str(name).lower()


def _placeholder(conn: Any) -> str:
    return "%s" if any(d in _dialect(conn) for d in ("postgres", "mysql", "maria")) else "?"


def _quote(conn: Any, ident: str | None) -> str:
    quote = "`" if any(d in _dialect(conn) for d in ("mysql", "maria")) else '"'
    parts = str(ident).split(".")
    for part in parts:
        if part != "*" and not _IDENT.match(part):
            raise OrmError(f"invalid SQL identifier: {ident!r}")
    return ".".join(part if part == "*" else f"{quote}{part}{quote}" for part in parts)


def _execute(conn: Any, sql: str, params: Any = ()) -> Any:
    return conn.execute(sql, list(params))


def _fetch_all(conn: Any, sql: str, params: Any = ()) -> list[dict]:
    return conn.fetch_all(sql, list(params))


def _rowcount(cursor: Any) -> int:
    if isinstance(cursor, int):
        return cursor
    count = getattr(cursor, "rowcount", None)
    return int(count) if isinstance(count, int) and count >= 0 else 0


def _last_insert_id(conn: Any, cursor: Any) -> Any:
    fn = getattr(conn, "last_insert_id", None)
    if callable(fn):
        try:
            return fn(cursor)
        except Exception:
            pass
    return getattr(cursor, "lastrowid", None)


def _is_connection(obj: Any) -> bool:
    return obj is not None and hasattr(obj, "fetch_all") and hasattr(obj, "execute")


# One cached connection per (database, connection name).  spanstack-database
# hands out a fresh pooled wrapper per checkout, so caching is what makes
# ``query_count``/``query_log`` observable across ORM queries (e.g. proving
# eager loading batches) and keeps ORM work on a single connection.
_CONNECTION_CACHE: dict[tuple[int, str | None], tuple[Any, Any]] = {}


def _resolve_connection(model_cls: Any) -> Any:
    conn_attr = getattr(model_cls, "connection", None)
    if _is_connection(conn_attr):
        return conn_attr
    db = None
    for klass in model_cls.__mro__:
        override = klass.__dict__.get("_database_override")
        if override is not None:
            db = override
            break
    if db is None and conn_attr is not None and not isinstance(conn_attr, str):
        db = conn_attr
    if db is None and Database is not None:
        db = Database.default()
    if db is None:
        raise OrmError(
            f"no database configured for {model_cls.__name__}; "
            "call Model.set_database(db) or Database.set_default(db)"
        )
    if _is_connection(db):
        return db
    name = conn_attr if isinstance(conn_attr, str) else None
    key = (id(db), name)
    cached = _CONNECTION_CACHE.get(key)
    if cached is not None and cached[0] is db and not getattr(cached[1], "closed", False):
        return cached[1]
    conn = db.connection(name) if name else db.connection()
    _CONNECTION_CACHE[key] = (db, conn)
    return conn


def _field_for(model_cls: Any, column: str) -> Field | None:
    name = str(column).split(".")[-1]
    return model_cls._fields.get(name)  # type: ignore[attr-defined]


def _convert(model_cls: Any, column: str, value: Any) -> Any:
    field = _field_for(model_cls, column)
    return field.to_db(value) if field is not None else value


# ---------------------------------------------------------------------------
# Relationships (descriptors)
# ---------------------------------------------------------------------------


class Relationship:
    """Base descriptor. ``related`` may be a model class or its name."""

    def __init__(self, related: Any = None) -> None:
        self.related = related
        self.name: str | None = None
        self.owner: Any = None

    def resolve(self) -> Any:
        if isinstance(self.related, str):
            cls = _REGISTRY.get(self.related)
            if cls is None:
                raise OrmError(f"related model {self.related!r} is not registered")
            return cls
        return self.related

    def related_name(self) -> str:
        return self.related if isinstance(self.related, str) else self.related.__name__


class BelongsTo(Relationship):
    """``post.author`` via ``posts.author_id`` -> ``authors.id``."""

    def __init__(
        self,
        related: Any,
        foreign_key: str | None = None,
        owner_key: str = "id",
        on_delete: str | None = None,
    ) -> None:
        super().__init__(related)
        self.foreign_key = foreign_key
        self.owner_key = owner_key
        self.on_delete = on_delete

    def fk(self) -> str:
        return self.foreign_key or f"{self.name}_id"

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        if self.name in obj._relations:
            return obj._relations[self.name]
        fk_value = obj._values.get(self.fk())
        related = None
        if fk_value is not None:
            related = self.resolve().query().where(self.owner_key, fk_value).first()
        obj._relations[self.name] = related
        return related

    def __set__(self, obj: Any, value: Any) -> None:
        if value is None:
            obj._values[self.fk()] = None
            obj._relations[self.name] = None
        elif isinstance(value, Model):
            obj._values[self.fk()] = value._values.get(self.owner_key)
            obj._relations[self.name] = value
        else:  # raw key value
            field = _field_for(type(obj), self.fk())
            obj._values[self.fk()] = field.cast(value) if field else value
            obj._relations.pop(self.name, None)


class _Has(Relationship):
    many = False

    def __init__(
        self,
        related: Any,
        foreign_key: str | None = None,
        local_key: str | None = None,
        on_delete: str | None = None,
    ) -> None:
        super().__init__(related)
        self.foreign_key = foreign_key
        self.local_key = local_key
        self.on_delete = on_delete

    def fk(self) -> str:
        return self.foreign_key or f"{_snake(self.owner.__name__)}_id"  # type: ignore[union-attr]

    def local(self) -> str:
        return self.local_key or self.owner._pk_name  # type: ignore[union-attr]


class HasOne(_Has):
    """``author.profile`` — single related row, or ``None``."""

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        if self.name in obj._relations:
            return obj._relations[self.name]
        local_value = obj._values.get(self.local())
        related = None
        if local_value is not None:
            related = self.resolve().query().where(self.fk(), local_value).first()
        obj._relations[self.name] = related
        return related

    def __set__(self, obj: Any, value: Any) -> None:
        obj._relations[self.name] = value
        if value is not None:
            value._values[self.fk()] = obj._values.get(self.local())
            if obj._exists:
                value.save()


class HasMany(_Has):
    """``author.posts`` — a list-like :class:`RelatedQuery`."""

    many = True

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        return RelatedQuery(obj, self)

    def __set__(self, obj: Any, value: Any) -> None:
        obj._relations[self.name] = list(value) if value is not None else []


class ManyToMany(Relationship):
    """``post.tags`` via a pivot table; access returns a manager."""

    many = True

    def __init__(
        self,
        related: Any,
        pivot_table: str | None = None,
        foreign_pivot_key: str | None = None,
        related_pivot_key: str | None = None,
        pivot_columns: list[str] | None = None,
        on_delete: str | None = "cascade",
    ) -> None:
        super().__init__(related)
        self.pivot_table = pivot_table
        self.foreign_pivot_key = foreign_pivot_key
        self.related_pivot_key = related_pivot_key
        self.pivot_columns = list(pivot_columns or [])
        self.on_delete = on_delete

    def pivot(self) -> str:
        if self.pivot_table:
            return self.pivot_table
        names = sorted([_snake(self.owner.__name__), _snake(self.related_name())])  # type: ignore[union-attr]
        return "_".join(names)

    def fk(self) -> str:
        return self.foreign_pivot_key or f"{_snake(self.owner.__name__)}_id"  # type: ignore[union-attr]

    def rk(self) -> str:
        return self.related_pivot_key or f"{_snake(self.related_name())}_id"

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        return ManyToManyManager(obj, self)

    def __set__(self, obj: Any, value: Any) -> None:
        obj._relations[self.name] = list(value) if value is not None else []

    def create_pivot_table(self, conn: Any = None) -> None:
        """Create the pivot table (convenience; migrations preferred)."""
        owner, related = self.owner, self.resolve()  # type: ignore[assignment]
        conn = conn or _resolve_connection(owner)
        on_delete = f" ON DELETE {self.on_delete.upper()}" if self.on_delete else ""
        sql = (
            f"CREATE TABLE IF NOT EXISTS {_quote(conn, self.pivot())} ("
            f"{_quote(conn, self.fk())} {_sql_type(conn, owner._fields[owner._pk_name])} NOT NULL, "
            f"{_quote(conn, self.rk())} "
            f"{_sql_type(conn, related._fields[related._pk_name])} NOT NULL"
            + "".join(f", {_quote(conn, col)} TEXT" for col in self.pivot_columns)
            + f", PRIMARY KEY ({_quote(conn, self.fk())}, {_quote(conn, self.rk())})"
            f", FOREIGN KEY ({_quote(conn, self.fk())}) REFERENCES "
            f"{_quote(conn, owner.table)}({_quote(conn, owner._pk_name)}){on_delete}"
            f", FOREIGN KEY ({_quote(conn, self.rk())}) REFERENCES "
            f"{_quote(conn, related.table)}({_quote(conn, related._pk_name)}){on_delete})"
        )
        _execute(conn, sql)


class MorphMany(Relationship):
    """Polymorphic one-to-many: ``post.comments`` via ``commentable_*``."""

    many = True

    def __init__(
        self,
        related: Any,
        morph_name: str,
        morph_id: str | None = None,
        morph_type: str | None = None,
    ) -> None:
        super().__init__(related)
        self.morph_name = morph_name
        self.morph_id = morph_id
        self.morph_type = morph_type

    def fk(self) -> str:
        return self.morph_id or f"{self.morph_name}_id"

    def type_column(self) -> str:
        return self.morph_type or f"{self.morph_name}_type"

    def type_value(self, owner_cls: Any) -> str:
        """Stored type string: MorphTo map key if declared, else class name."""
        try:
            related = self.resolve()
        except OrmError:
            return owner_cls.__name__
        for relation in getattr(related, "_relation_defs", {}).values():
            if isinstance(relation, MorphTo) and relation.morph_name == self.morph_name:
                for key, target in relation.types.items():
                    if target is owner_cls or target == owner_cls.__name__:
                        return key
        return owner_cls.__name__

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        return RelatedQuery(obj, self)

    def __set__(self, obj: Any, value: Any) -> None:
        obj._relations[self.name] = list(value) if value is not None else []


class MorphOne(MorphMany):
    many = False

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        if self.name in obj._relations:
            return obj._relations[self.name]
        related = (
            self.resolve()
            .query()
            .where(self.type_column(), self.type_value(type(obj)))
            .where(self.fk(), obj.pk)
            .first()
        )
        obj._relations[self.name] = related
        return related

    def __set__(self, obj: Any, value: Any) -> None:
        obj._relations[self.name] = value
        if value is not None:
            value._values[self.fk()] = obj.pk
            value._values[self.type_column()] = self.type_value(type(obj))
            if obj._exists:
                value.save()


class MorphTo(Relationship):
    """Polymorphic belongs-to: ``comment.commentable``.

    ``types`` maps the stored type string to a model class or class name;
    unmapped values fall back to the model registry by class name.
    """

    def __init__(
        self,
        morph_name: str,
        types: dict[str, Any] | None = None,
        morph_id: str | None = None,
        morph_type: str | None = None,
    ) -> None:
        super().__init__(None)
        self.morph_name = morph_name
        self.types = dict(types or {})
        self.morph_id = morph_id
        self.morph_type = morph_type

    def fk(self) -> str:
        return self.morph_id or f"{self.morph_name}_id"

    def type_column(self) -> str:
        return self.morph_type or f"{self.morph_name}_type"

    def resolve_type(self, type_value: Any) -> Any:
        if type_value is None:
            return None
        target = self.types.get(str(type_value), type_value)
        if isinstance(target, str):
            return _REGISTRY.get(target)
        return target

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        if self.name in obj._relations:
            return obj._relations[self.name]
        cls = self.resolve_type(obj._values.get(self.type_column()))
        fk_value = obj._values.get(self.fk())
        related = cls.find(fk_value) if cls is not None and fk_value is not None else None
        obj._relations[self.name] = related
        return related

    def __set__(self, obj: Any, value: Any) -> None:
        if value is None:
            obj._values[self.fk()] = None
            obj._values[self.type_column()] = None
            obj._relations[self.name] = None
            return
        type_value = next(
            (
                key
                for key, target in self.types.items()
                if target is type(value) or target == type(value).__name__
            ),
            type(value).__name__,
        )
        obj._values[self.fk()] = value.pk
        obj._values[self.type_column()] = type_value
        obj._relations[self.name] = value


# ---------------------------------------------------------------------------
# ModelQuery
# ---------------------------------------------------------------------------


class ModelQuery:
    """Fluent query over one model class.  Values are always bound."""

    def __init__(self, model_cls: Any) -> None:
        self.model = model_cls
        self._conditions: list[tuple] = []
        self._orders: list[tuple[str, str]] = []
        self._limit: int | None = None
        self._offset: int | None = None
        self._select: list[str] | None = None
        self._extra_select: list[str] = []
        self._joins: list[tuple[str, str, str, str, str]] = []
        self._groups: list[str] = []
        self._having: list[tuple[str, str, Any]] = []
        self._distinct = False
        self._eager: list[str] = []
        self._counts: list[str] = []
        self._trashed_mode = "exclude"  # exclude | with | only

    # -- cloning ---
    def clone(self) -> ModelQuery:
        other = ModelQuery(self.model)
        other._conditions = list(self._conditions)
        other._orders = list(self._orders)
        other._limit, other._offset = self._limit, self._offset
        other._select = list(self._select) if self._select else None
        other._extra_select = list(self._extra_select)
        other._joins = list(self._joins)
        other._groups = list(self._groups)
        other._having = list(self._having)
        other._distinct = self._distinct
        other._eager = list(self._eager)
        other._counts = list(self._counts)
        other._trashed_mode = self._trashed_mode
        return other

    def _conn(self) -> Any:
        return _resolve_connection(self.model)

    # -- where clauses ---
    def _add(self, connector: str, *condition: Any) -> ModelQuery:
        self._conditions.append((connector, *condition))
        return self

    def _where(self, connector: str, args: tuple) -> ModelQuery:
        if len(args) == 1 and isinstance(args[0], dict):
            for col, value in args[0].items():
                self._where(connector, (col, value))
            return self
        if len(args) == 2:
            col, value = args
            op = "is" if value is None else "="
            return self._add(connector, "cmp", col, op, value)
        if len(args) == 3:
            col, op, value = args
            op = str(op).lower()
            if op not in _OPERATORS:
                raise OrmError(f"unsupported operator: {op!r}")
            return self._add(connector, "cmp", col, op, value)
        raise TypeError("where() takes (dict), (column, value) or (column, operator, value)")

    def where(self, *args: Any) -> ModelQuery:
        return self._where("AND", args)

    def or_where(self, *args: Any) -> ModelQuery:
        return self._where("OR", args)

    def where_in(self, column: str, values: Any) -> ModelQuery:
        return self._add("AND", "in", column, list(values), False)

    def where_not_in(self, column: str, values: Any) -> ModelQuery:
        return self._add("AND", "in", column, list(values), True)

    def where_between(self, column: str, low: Any, high: Any = MISSING) -> ModelQuery:
        if high is MISSING:
            low, high = low
        return self._add("AND", "between", column, low, high)

    def where_like(self, column: str, pattern: str, *, escape: str | None = None) -> ModelQuery:
        return self._add_like("AND", column, pattern, escape)

    def or_where_like(self, column: str, pattern: str, *, escape: str | None = None) -> ModelQuery:
        return self._add_like("OR", column, pattern, escape)

    def _add_like(
        self, connector: str, column: str, pattern: str, escape: str | None
    ) -> ModelQuery:
        if escape is not None and (len(escape) != 1 or escape in "'\\\""):
            raise OrmError("LIKE escape must be a single character other than a quote")
        return self._add(connector, "cmp", column, "like", pattern, escape)

    def where_null(self, column: str) -> ModelQuery:
        return self._add("AND", "null", column, False)

    def where_not_null(self, column: str) -> ModelQuery:
        return self._add("AND", "null", column, True)

    def where_group(self, callback: Any) -> ModelQuery:
        sub = ModelQuery(self.model)
        callback(sub)
        return self._add("AND", "group", sub)

    def or_where_group(self, callback: Any) -> ModelQuery:
        sub = ModelQuery(self.model)
        callback(sub)
        return self._add("OR", "group", sub)

    def where_json(self, column: str, key: str, value: Any) -> ModelQuery:
        """Match ``column->key == value`` (sqlite ``json_extract``)."""
        if not re.fullmatch(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*", key):
            raise OrmError(f"invalid JSON key path: {key!r}")
        return self._add("AND", "json", column, key, value)

    def where_key(self, value: Any) -> ModelQuery:
        return self.where(self.model._pk_name, value)  # type: ignore[attr-defined]

    # -- shape ---
    def select(self, *columns: str) -> ModelQuery:
        self._select = list(columns)
        return self

    def distinct(self) -> ModelQuery:
        self._distinct = True
        return self

    def order_by(self, column: str, direction: str = "asc") -> ModelQuery:
        direction = direction.lower()
        if direction not in ("asc", "desc"):
            raise OrmError(f"invalid order direction: {direction!r}")
        self._orders.append((column, direction))
        return self

    def latest(self, column: str = "created_at") -> ModelQuery:
        return self.order_by(column, "desc")

    def oldest(self, column: str = "created_at") -> ModelQuery:
        return self.order_by(column, "asc")

    def limit(self, count: int) -> ModelQuery:
        if int(count) < 0:
            raise OrmError("limit must be >= 0")
        self._limit = int(count)
        return self

    def offset(self, count: int) -> ModelQuery:
        if int(count) < 0:
            raise OrmError("offset must be >= 0")
        self._offset = int(count)
        return self

    def join(self, table: str, left: str, op: str, right: str | None = None) -> ModelQuery:
        if right is None:
            op, right = "=", op
        if op not in _OPERATORS:
            raise OrmError(f"unsupported join operator: {op!r}")
        self._joins.append(("JOIN", table, left, op, right))
        return self

    def left_join(self, table: str, left: str, op: str, right: str | None = None) -> ModelQuery:
        if right is None:
            op, right = "=", op
        if op not in _OPERATORS:
            raise OrmError(f"unsupported join operator: {op!r}")
        self._joins.append(("LEFT JOIN", table, left, op, right))
        return self

    def group_by(self, *columns: str) -> ModelQuery:
        self._groups.extend(columns)
        return self

    def having(self, column: str, op: str, value: Any) -> ModelQuery:
        if op.lower() not in _OPERATORS:
            raise OrmError(f"unsupported operator: {op!r}")
        self._having.append((column, op.lower(), value))
        return self

    # -- eager loading / soft deletes ---
    def with_(self, *relations: str) -> ModelQuery:
        """Eager-load relations (batched: one query per relation level)."""
        for relation in relations:
            if isinstance(relation, (list, tuple)):
                self._eager.extend(relation)
            else:
                self._eager.append(relation)
        return self

    def with_count(self, *relations: str) -> ModelQuery:
        self._counts.extend(relations)
        return self

    def with_trashed(self) -> ModelQuery:
        self._trashed_mode = "with"
        return self

    def only_trashed(self) -> ModelQuery:
        self._trashed_mode = "only"
        return self

    # -- scopes ---
    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        scope = getattr(self.model, f"scope_{name}", None)
        if scope is None:
            raise AttributeError(
                f"{type(self).__name__} has no attribute {name!r} "
                f"(and {self.model.__name__} has no scope_{name})"
            )

        def apply_scope(*args: Any, **kwargs: Any) -> ModelQuery:
            result = scope(self, *args, **kwargs)
            return result if isinstance(result, ModelQuery) else self

        return apply_scope

    # -- SQL rendering ---
    def _render_conditions(self, conn: Any) -> tuple[str, list]:
        ph = _placeholder(conn)
        fragments: list[str] = []
        params: list = []
        for index, condition in enumerate(self._conditions):
            connector, kind = condition[0], condition[1]
            if kind == "cmp":
                _, _, col, op, value = condition[:5]
                escape = condition[5] if len(condition) > 5 else None
                if op == "is" or value is None:
                    fragment = f"{_quote(conn, col)} IS NULL"
                else:
                    sql_op = (
                        "LIKE"
                        if op in ("like", "ilike")
                        else op.upper()
                        if op == "not like"
                        else op
                    )
                    fragment = f"{_quote(conn, col)} {sql_op} {ph}"
                    if escape is not None:
                        fragment += f" ESCAPE '{escape}'"
                    params.append(_convert(self.model, col, value))
            elif kind == "in":
                _, _, col, values, negate = condition
                if not values:
                    fragment = "1 = 0" if not negate else "1 = 1"
                else:
                    marks = ", ".join([ph] * len(values))
                    fragment = f"{_quote(conn, col)} {'NOT IN' if negate else 'IN'} ({marks})"
                    params.extend(_convert(self.model, col, v) for v in values)
            elif kind == "between":
                _, _, col, low, high = condition
                fragment = f"{_quote(conn, col)} BETWEEN {ph} AND {ph}"
                params.extend([_convert(self.model, col, low), _convert(self.model, col, high)])
            elif kind == "null":
                _, _, col, negate = condition
                fragment = f"{_quote(conn, col)} IS {'NOT NULL' if negate else 'NULL'}"
            elif kind == "group":
                sub_sql, sub_params = condition[2]._render_conditions(conn)
                fragment = f"({sub_sql})" if sub_sql else "1 = 1"
                params.extend(sub_params)
            elif kind == "json":
                _, _, col, key, value = condition
                dialect = _dialect(conn)
                if "postgres" in dialect:
                    # ->> yields text, so compare as text; walk nested keys
                    # with -> and only the last segment with ->>.
                    parts = key.split(".")
                    expr = _quote(conn, col)
                    for part in parts[:-1]:
                        expr = f"{expr} -> {ph}"
                        params.append(part)
                    expr = f"{expr} ->> {ph}"
                    params.append(parts[-1])
                    fragment = f"{expr} = {ph}"
                    params.append(str(value).lower() if isinstance(value, bool) else str(value))
                else:  # sqlite / mysql json_extract
                    expr = f"json_extract({_quote(conn, col)}, {ph})"
                    params.append("$." + key)
                    fragment = f"{expr} = {ph}"
                    params.append(int(value) if isinstance(value, bool) else value)
            else:  # pragma: no cover
                raise OrmError(f"unknown condition kind {kind!r}")
            fragments.append(fragment if index == 0 else f"{connector} {fragment}")
        return " ".join(fragments), params

    def _where_clause(self, conn: Any) -> tuple[str, list]:
        sql, params = self._render_conditions(conn)
        if getattr(self.model, "soft_deletes", False) and self._trashed_mode != "with":
            deleted = _quote(conn, "deleted_at")
            scope = (
                f"{deleted} IS NOT NULL" if self._trashed_mode == "only" else f"{deleted} IS NULL"
            )
            sql = f"({sql}) AND {scope}" if sql else scope
        return (f" WHERE {sql}" if sql else ""), params

    def _from_clause(self, conn: Any) -> str:
        sql = f" FROM {_quote(conn, self.model.table)}"  # type: ignore[attr-defined]
        for kind, table, left, op, right in self._joins:
            sql += (
                f" {kind} {_quote(conn, table)} ON {_quote(conn, left)} {op} {_quote(conn, right)}"
            )
        return sql

    def _select_sql(self, conn: Any, count_only: bool = False) -> tuple[str, list]:
        where, params = self._where_clause(conn)
        if count_only:
            return (
                f"SELECT COUNT(*) AS {_quote(conn, 'aggregate')}{self._from_clause(conn)}{where}",
                params,
            )
        if self._select:
            columns = ", ".join(_quote(conn, col) for col in self._select)
        elif self._joins:
            columns = f"{_quote(conn, self.model.table)}.*"  # type: ignore[attr-defined]
        else:
            columns = "*"
        if self._extra_select:
            columns += ", " + ", ".join(self._extra_select)
        distinct = "DISTINCT " if self._distinct else ""
        sql = f"SELECT {distinct}{columns}{self._from_clause(conn)}{where}"
        if self._groups:
            sql += " GROUP BY " + ", ".join(_quote(conn, col) for col in self._groups)
        if self._having:
            ph = _placeholder(conn)
            parts = []
            for col, op, value in self._having:
                parts.append(f"{_quote(conn, col)} {op} {ph}")
                params.append(_convert(self.model, col, value))
            sql += " HAVING " + " AND ".join(parts)
        if self._orders:
            sql += " ORDER BY " + ", ".join(
                f"{_quote(conn, col)} {direction.upper()}" for col, direction in self._orders
            )
        if self._limit is not None:
            sql += f" LIMIT {int(self._limit)}"
        if self._offset is not None:
            if self._limit is None and "mysql" in _dialect(conn):
                sql += " LIMIT 18446744073709551615"
            sql += f" OFFSET {int(self._offset)}"
        return sql, params

    def to_sql(self) -> tuple[str, list]:
        return self._select_sql(self._conn())

    # -- execution ---
    def get(self) -> list:
        conn = self._conn()
        sql, params = self._select_sql(conn)
        rows = _fetch_all(conn, sql, params)
        models = [self.model._hydrate(row) for row in rows]  # type: ignore[attr-defined]
        if self._eager and models:
            _eager_load(models, self._eager)
        if self._counts and models:
            _load_counts(models, self._counts)
        return models

    def first(self) -> Any:
        results = self.clone().limit(1).get()
        return results[0] if results else None

    def find(self, pk: Any) -> Any:
        return self.clone().where_key(pk).first()

    def count(self) -> int:
        conn = self._conn()
        sql, params = self._select_sql(conn, count_only=True)
        rows = _fetch_all(conn, sql, params)
        return int(rows[0]["aggregate"]) if rows else 0

    def exists(self) -> bool:
        return self.count() > 0

    def _aggregate(self, fn: str, column: str) -> Any:
        conn = self._conn()
        where, params = self._where_clause(conn)
        sql = (
            f"SELECT {fn}({_quote(conn, column)}) AS {_quote(conn, 'aggregate')}"
            f"{self._from_clause(conn)}{where}"
        )
        rows = _fetch_all(conn, sql, params)
        return rows[0]["aggregate"] if rows else None

    def sum(self, column: str) -> Any:
        return self._aggregate("SUM", column)

    def avg(self, column: str) -> Any:
        return self._aggregate("AVG", column)

    def min(self, column: str) -> Any:
        return self._aggregate("MIN", column)

    def max(self, column: str) -> Any:
        return self._aggregate("MAX", column)

    def paginate(self, page: int = 1, per_page: int = 15) -> dict:
        if page < 1 or per_page < 1:
            raise OrmError("page and per_page must be >= 1")
        total = self.count()
        data = self.clone().limit(per_page).offset((page - 1) * per_page).get()
        pages = (total + per_page - 1) // per_page
        return {
            "data": data,
            "total": total,
            "page": page,
            "per_page": per_page,
            "pages": pages,
            "has_next": page < pages,
            "has_previous": page > 1,
        }

    def update(self, values: dict) -> int:
        """Mass-update matching rows (bypasses fillable, like Laravel)."""
        if not values:
            return 0
        values = dict(values)
        if (
            getattr(self.model, "timestamps", False)
            and "updated_at" not in values
            and "updated_at" in self.model._fields  # type: ignore[attr-defined]
        ):
            values["updated_at"] = _now()
        conn = self._conn()
        ph = _placeholder(conn)
        assignments, params = [], []
        for col, value in values.items():
            assignments.append(f"{_quote(conn, col)} = {ph}")
            params.append(_convert(self.model, col, value))
        where, where_params = self._where_clause(conn)
        sql = f"UPDATE {_quote(conn, self.model.table)} SET {', '.join(assignments)}{where}"  # type: ignore[attr-defined]
        return _rowcount(_execute(conn, sql, params + where_params))

    def delete(self) -> int:
        """Delete matching rows; soft-deletes when the model enables them."""
        if getattr(self.model, "soft_deletes", False):
            return self.update({"deleted_at": _now()})
        return self.force_delete()

    def force_delete(self) -> int:
        conn = self._conn()
        where, params = self._where_clause(conn)
        sql = f"DELETE FROM {_quote(conn, self.model.table)}{where}"  # type: ignore[attr-defined]
        return _rowcount(_execute(conn, sql, params))

    def chunk(self, size: int, callback: Any) -> int:
        """Iterate in batches; callback returning False stops. Returns count."""
        if size < 1:
            raise OrmError("chunk size must be >= 1")
        query = self.clone()
        if not query._orders:
            query.order_by(self.model._pk_name)  # type: ignore[attr-defined]
        processed, offset = 0, 0
        while True:
            batch = query.clone().limit(size).offset(offset).get()
            if not batch:
                break
            processed += len(batch)
            if callback(batch) is False:
                break
            if len(batch) < size:
                break
            offset += size
        return processed

    def __iter__(self):
        return iter(self.get())

    def __len__(self) -> int:
        return self.count()


# ---------------------------------------------------------------------------
# RelatedQuery / ManyToManyManager (list-like relation accessors)
# ---------------------------------------------------------------------------


class _RelationAccessor:
    """Shared list-like behaviour; subclasses provide ``all()``."""

    def all(self) -> list:  # pragma: no cover - overridden
        raise NotImplementedError

    def get(self) -> list:
        return self.all()

    def first(self) -> Any:
        items = self.all()
        return items[0] if items else None

    def __iter__(self):
        return iter(self.all())

    def __len__(self) -> int:
        return len(self.all())

    def __getitem__(self, index: Any) -> Any:
        return self.all()[index]

    def __contains__(self, item: Any) -> bool:
        return item in self.all()

    def __bool__(self) -> bool:
        return len(self.all()) > 0

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, list):
            return self.all() == other
        return NotImplemented

    def __repr__(self) -> str:
        return repr(self.all())


class RelatedQuery(_RelationAccessor):
    """``author.posts``: cached list + scoped query + related create."""

    def __init__(self, parent: Any, relation: Relationship) -> None:
        self.parent = parent
        self.relation = relation

    def _query(self) -> ModelQuery:
        relation = self.relation
        query = relation.resolve().query()
        if isinstance(relation, MorphMany):
            query.where(relation.type_column(), relation.type_value(type(self.parent)))
            query.where(relation.fk(), self.parent.pk)
        else:
            query.where(relation.fk(), self.parent._values.get(relation.local()))  # type: ignore[attr-defined]
        return query

    def all(self) -> list:
        cached = self.parent._relations.get(self.relation.name)
        if cached is not None:
            return list(cached)
        return self.get()

    def get(self) -> list:
        items = self._query().get()
        self.parent._relations[self.relation.name] = items
        return list(items)

    def count(self) -> int:
        cached = self.parent._relations.get(self.relation.name)
        return len(cached) if cached is not None else self._query().count()

    def exists(self) -> bool:
        return self.count() > 0

    def where(self, *args: Any) -> ModelQuery:
        return self._query().where(*args)

    def order_by(self, column: str, direction: str = "asc") -> ModelQuery:
        return self._query().order_by(column, direction)

    def with_(self, *relations: str) -> ModelQuery:
        return self._query().with_(*relations)

    def paginate(self, page: int = 1, per_page: int = 15) -> dict:
        return self._query().paginate(page, per_page)

    def _stamp(self, model: Any) -> None:
        relation = self.relation
        if isinstance(relation, MorphMany):
            model._values[relation.fk()] = self.parent.pk
            model._values[relation.type_column()] = relation.type_value(type(self.parent))
        else:
            model._values[relation.fk()] = self.parent._values.get(relation.local())  # type: ignore[attr-defined]

    def create(self, **kwargs: Any) -> Any:
        """Create a related model with the foreign key set automatically."""
        model = self.relation.resolve()(**kwargs)
        self._stamp(model)
        model.save()
        cached = self.parent._relations.get(self.relation.name)
        if cached is not None:
            cached.append(model)
        return model

    def create_many(self, rows: list[dict]) -> list:
        return [self.create(**row) for row in rows]

    def save(self, model: Any) -> Any:
        self._stamp(model)
        model.save()
        cached = self.parent._relations.get(self.relation.name)
        if cached is not None and model not in cached:
            cached.append(model)
        return model

    def save_many(self, models: list) -> list:
        return [self.save(model) for model in models]


class ManyToManyManager(_RelationAccessor):
    """``post.tags``: list-like access plus attach/detach/sync/toggle."""

    def __init__(self, parent: Any, relation: ManyToMany) -> None:
        self.parent = parent
        self.relation = relation

    # -- querying ---
    def _query(self) -> ModelQuery:
        relation = self.relation
        related = relation.resolve()
        conn = _resolve_connection(type(self.parent))
        query = related.query()
        query.join(
            relation.pivot(),
            f"{relation.pivot()}.{relation.rk()}",
            "=",
            f"{related.table}.{related._pk_name}",
        )
        parent_pk = _convert(type(self.parent), type(self.parent)._pk_name, self.parent.pk)
        query.where(f"{relation.pivot()}.{relation.fk()}", parent_pk)
        query._extra_select.append(
            f"{_quote(conn, relation.pivot())}.{_quote(conn, relation.fk())} "
            f"AS {_quote(conn, '__pivot_fk')}"
        )
        for col in relation.pivot_columns:
            query._extra_select.append(
                f"{_quote(conn, relation.pivot())}.{_quote(conn, col)} "
                f"AS {_quote(conn, '__pivot_' + col)}"
            )
        return query

    def all(self) -> list:
        cached = self.parent._relations.get(self.relation.name)
        if cached is not None:
            return list(cached)
        return self.get()

    def get(self) -> list:
        items = self._query().get()
        self.parent._relations[self.relation.name] = items
        return list(items)

    def count(self) -> int:
        cached = self.parent._relations.get(self.relation.name)
        return len(cached) if cached is not None else self._query().count()

    def exists(self) -> bool:
        return self.count() > 0

    def where(self, *args: Any) -> ModelQuery:
        return self._query().where(*args)

    def order_by(self, column: str, direction: str = "asc") -> ModelQuery:
        return self._query().order_by(column, direction)

    def paginate(self, page: int = 1, per_page: int = 15) -> dict:
        return self._query().paginate(page, per_page)

    def create_table(self) -> None:
        self.relation.create_pivot_table()

    # -- pivot mutation ---
    def _normalize(self, ids: Any) -> list[tuple[Any, dict]]:
        """Accept a model, id, list of either, or {id: pivot_data} dict."""
        if ids is None:
            return []
        if isinstance(ids, dict):
            return [(self._key(k), dict(v or {})) for k, v in ids.items()]
        if isinstance(ids, (list, tuple, set)):
            return [(self._key(item), {}) for item in ids]
        return [(self._key(ids), {})]

    def _key(self, item: Any) -> Any:
        related = self.relation.resolve()
        value = item.pk if isinstance(item, Model) else item
        return _convert(related, related._pk_name, value)

    def _parent_key(self) -> Any:
        return _convert(type(self.parent), type(self.parent)._pk_name, self.parent.pk)

    def _current_ids(self, conn: Any) -> list:
        relation = self.relation
        rows = _fetch_all(
            conn,
            f"SELECT {_quote(conn, relation.rk())} AS {_quote(conn, 'rk')} "
            f"FROM {_quote(conn, relation.pivot())} "
            f"WHERE {_quote(conn, relation.fk())} = {_placeholder(conn)}",
            [self._parent_key()],
        )
        return [row["rk"] for row in rows]

    def attach(self, ids: Any, pivot_data: dict | None = None) -> None:
        relation = self.relation
        conn = _resolve_connection(type(self.parent))
        ph = _placeholder(conn)
        current = {str(v) for v in self._current_ids(conn)}
        for key, data in self._normalize(ids):
            if str(key) in current:
                continue
            merged = {**data, **(pivot_data or {})}
            columns = [relation.fk(), relation.rk(), *merged.keys()]
            sql = (
                f"INSERT INTO {_quote(conn, relation.pivot())} "
                f"({', '.join(_quote(conn, c) for c in columns)}) "
                f"VALUES ({', '.join([ph] * len(columns))})"
            )
            _execute(conn, sql, [self._parent_key(), key, *merged.values()])
        self.parent._relations.pop(relation.name, None)

    def detach(self, ids: Any = None) -> int:
        """Detach given ids/models, or all when ``ids`` is None."""
        relation = self.relation
        conn = _resolve_connection(type(self.parent))
        ph = _placeholder(conn)
        sql = (
            f"DELETE FROM {_quote(conn, relation.pivot())} "
            f"WHERE {_quote(conn, relation.fk())} = {ph}"
        )
        params: list = [self._parent_key()]
        if ids is not None:
            keys = [key for key, _ in self._normalize(ids)]
            if not keys:
                return 0
            sql += f" AND {_quote(conn, relation.rk())} IN ({', '.join([ph] * len(keys))})"
            params.extend(keys)
        count = _rowcount(_execute(conn, sql, params))
        self.parent._relations.pop(relation.name, None)
        return count

    def sync(self, ids: Any) -> dict:
        """Make the pivot match ``ids`` exactly; returns change summary."""
        relation = self.relation
        conn = _resolve_connection(type(self.parent))
        ph = _placeholder(conn)
        desired = self._normalize(ids)
        desired_keys = {str(key) for key, _ in desired}
        current = self._current_ids(conn)
        current_keys = {str(v) for v in current}
        detached = [v for v in current if str(v) not in desired_keys]
        if detached:
            self.detach(detached)
        attached, updated = [], []
        for key, data in desired:
            if str(key) not in current_keys:
                self.attach(key, data)
                attached.append(key)
            elif data:
                assignments = ", ".join(f"{_quote(conn, c)} = {ph}" for c in data)
                _execute(
                    conn,
                    f"UPDATE {_quote(conn, relation.pivot())} SET {assignments} "
                    f"WHERE {_quote(conn, relation.fk())} = {ph} "
                    f"AND {_quote(conn, relation.rk())} = {ph}",
                    [*data.values(), self._parent_key(), key],
                )
                updated.append(key)
        self.parent._relations.pop(relation.name, None)
        return {"attached": attached, "detached": detached, "updated": updated}

    def toggle(self, ids: Any) -> dict:
        conn = _resolve_connection(type(self.parent))
        current = {str(v) for v in self._current_ids(conn)}
        attached, detached = [], []
        for key, data in self._normalize(ids):
            if str(key) in current:
                self.detach(key)
                detached.append(key)
            else:
                self.attach(key, data)
                attached.append(key)
        return {"attached": attached, "detached": detached}

    def create(self, **kwargs: Any) -> Any:
        model = self.relation.resolve()(**kwargs)
        model.save()
        self.attach(model)
        return model

    def save(self, model: Any) -> Any:
        model.save()
        self.attach(model)
        return model


# ---------------------------------------------------------------------------
# Eager loading (one query per relation per level)
# ---------------------------------------------------------------------------


def _group_key(value: Any) -> str:
    return str(value)


def _eager_load(models: list, relations: list[str]) -> None:
    grouped: dict[str, list[str]] = {}
    for relation in relations:
        head, _, rest = relation.partition(".")
        grouped.setdefault(head, [])
        if rest:
            grouped[head].append(rest)
    for head, nested in grouped.items():
        relation = models[0].__class__._relation_defs.get(head)
        if relation is None:
            raise OrmError(f"{models[0].__class__.__name__} has no relation {head!r}")
        _eager_load_one(models, head, relation)
        if nested:
            children: list = []
            for model in models:
                value = model._relations.get(head)
                if isinstance(value, list):
                    children.extend(value)
                elif value is not None:
                    children.append(value)
            if children:
                _eager_load(children, nested)


def _eager_load_one(models: list, name: str, relation: Relationship) -> None:
    if isinstance(relation, BelongsTo):
        related = relation.resolve()
        values = {m._values.get(relation.fk()) for m in models}
        values.discard(None)
        found: dict[str, Any] = {}
        if values:
            for item in related.query().where_in(relation.owner_key, list(values)).get():
                found[_group_key(item._values.get(relation.owner_key))] = item
        for model in models:
            fk = model._values.get(relation.fk())
            model._relations[name] = found.get(_group_key(fk)) if fk is not None else None
    elif isinstance(relation, MorphTo):
        by_type: dict[str, list] = {}
        for model in models:
            by_type.setdefault(str(model._values.get(relation.type_column())), []).append(model)
        for type_value, parents in by_type.items():
            cls = relation.resolve_type(type_value)
            found = {}
            ids = {p._values.get(relation.fk()) for p in parents}
            ids.discard(None)
            if cls is not None and ids:
                for item in cls.query().where_in(cls._pk_name, list(ids)).get():
                    found[_group_key(item.pk)] = item
            for parent in parents:
                fk = parent._values.get(relation.fk())
                parent._relations[name] = found.get(_group_key(fk)) if fk is not None else None
    elif isinstance(relation, ManyToMany):
        related = relation.resolve()
        conn = _resolve_connection(models[0].__class__)
        ph = _placeholder(conn)
        parent_keys = [
            _convert(models[0].__class__, models[0].__class__._pk_name, m.pk) for m in models
        ]
        extra = [
            f"{_quote(conn, relation.pivot())}.{_quote(conn, relation.fk())} "
            f"AS {_quote(conn, '__pivot_fk')}"
        ]
        for col in relation.pivot_columns:
            extra.append(
                f"{_quote(conn, relation.pivot())}.{_quote(conn, col)} "
                f"AS {_quote(conn, '__pivot_' + col)}"
            )
        marks = ", ".join([ph] * len(parent_keys))
        sql = (
            f"SELECT {_quote(conn, related.table)}.*, {', '.join(extra)} "
            f"FROM {_quote(conn, related.table)} "
            f"JOIN {_quote(conn, relation.pivot())} ON "
            f"{_quote(conn, relation.pivot())}.{_quote(conn, relation.rk())} = "
            f"{_quote(conn, related.table)}.{_quote(conn, related._pk_name)} "
            f"WHERE {_quote(conn, relation.pivot())}.{_quote(conn, relation.fk())} IN ({marks})"
        )
        if getattr(related, "soft_deletes", False):
            sql += f" AND {_quote(conn, related.table)}.{_quote(conn, 'deleted_at')} IS NULL"
        grouped_items: dict[str, list] = {}
        for row in _fetch_all(conn, sql, parent_keys):
            item = related._hydrate(row)
            grouped_items.setdefault(_group_key(row.get("__pivot_fk")), []).append(item)
        for model in models:
            key = _convert(models[0].__class__, models[0].__class__._pk_name, model.pk)
            model._relations[name] = grouped_items.get(_group_key(key), [])
    elif isinstance(relation, (HasMany, HasOne, MorphMany, MorphOne)):
        related = relation.resolve()
        if isinstance(relation, MorphMany):
            local_values = {m.pk for m in models}
            query = related.query().where(
                relation.type_column(), relation.type_value(models[0].__class__)
            )
        else:
            local_values = {m._values.get(relation.local()) for m in models}
            query = related.query()
        local_values.discard(None)
        grouped_items = {}
        if local_values:
            query.where_in(relation.fk(), list(local_values)).order_by(related._pk_name)
            for item in query.get():
                grouped_items.setdefault(_group_key(item._values.get(relation.fk())), []).append(
                    item
                )
        for model in models:
            local = (
                model.pk if isinstance(relation, MorphMany) else model._values.get(relation.local())
            )
            items = grouped_items.get(_group_key(local), []) if local is not None else []
            if isinstance(relation, (HasOne, MorphOne)):
                model._relations[name] = items[0] if items else None
            else:
                model._relations[name] = items
    else:  # pragma: no cover
        raise OrmError(f"cannot eager-load relation {name!r}")


def _load_counts(models: list, relations: list[str]) -> None:
    model_cls = models[0].__class__
    conn = _resolve_connection(model_cls)
    ph = _placeholder(conn)
    for name in relations:
        relation = model_cls._relation_defs.get(name)
        if relation is None:
            raise OrmError(f"{model_cls.__name__} has no relation {name!r}")
        counts: dict[str, int] = {}
        if isinstance(relation, BelongsTo):
            for model in models:
                setattr(model, f"{name}_count", 1 if model._values.get(relation.fk()) else 0)
            continue
        if isinstance(relation, ManyToMany):
            table, fk_col = relation.pivot(), relation.fk()
            keys = [_convert(model_cls, model_cls._pk_name, m.pk) for m in models]
            extra_sql, extra_params = "", []
        elif isinstance(relation, MorphMany):
            related = relation.resolve()
            table, fk_col = related.table, relation.fk()
            keys = [_convert(model_cls, model_cls._pk_name, m.pk) for m in models]
            extra_sql = f" AND {_quote(conn, relation.type_column())} = {ph}"
            extra_params = [relation.type_value(model_cls)]
            if getattr(related, "soft_deletes", False):
                extra_sql += f" AND {_quote(conn, 'deleted_at')} IS NULL"
        elif isinstance(relation, (HasMany, HasOne)):
            related = relation.resolve()
            table, fk_col = related.table, relation.fk()
            keys = [
                _convert(model_cls, relation.local(), m._values.get(relation.local()))
                for m in models
            ]
            extra_sql, extra_params = "", []
            if getattr(related, "soft_deletes", False):
                extra_sql = f" AND {_quote(conn, 'deleted_at')} IS NULL"
        else:
            raise OrmError(f"with_count does not support relation {name!r}")
        marks = ", ".join([ph] * len(keys))
        sql = (
            f"SELECT {_quote(conn, fk_col)} AS {_quote(conn, 'k')}, "
            f"COUNT(*) AS {_quote(conn, 'c')} "
            f"FROM {_quote(conn, table)} WHERE {_quote(conn, fk_col)} IN ({marks}){extra_sql} "
            f"GROUP BY {_quote(conn, fk_col)}"
        )
        for row in _fetch_all(conn, sql, [*keys, *extra_params]):
            counts[_group_key(row["k"])] = int(row["c"])
        for model, key in zip(models, keys, strict=True):
            setattr(model, f"{name}_count", counts.get(_group_key(key), 0))


# ---------------------------------------------------------------------------
# DDL helpers for create_table()
# ---------------------------------------------------------------------------


def _sql_type(conn: Any, field: Field) -> str:
    dialect = _dialect(conn)
    kind = field.sql_kind
    if kind == "varchar":
        return f"VARCHAR({getattr(field, 'max_length', 255)})"
    if kind == "decimal":
        return f"DECIMAL({field.max_digits},{field.decimal_places})"  # type: ignore[attr-defined]
    if "postgres" in dialect:
        return {
            "integer": "INTEGER",
            "bigint": "BIGINT",
            "text": "TEXT",
            "boolean": "BOOLEAN",
            "float": "DOUBLE PRECISION",
            "date": "DATE",
            "datetime": "TIMESTAMP",
            "json": "JSONB",
            "uuid": "UUID",
            "binary": "BYTEA",
        }.get(kind, "TEXT")
    if any(d in dialect for d in ("mysql", "maria")):
        return {
            "integer": "INT",
            "bigint": "BIGINT",
            "text": "TEXT",
            "boolean": "TINYINT(1)",
            "float": "DOUBLE",
            "date": "DATE",
            "datetime": "DATETIME",
            "json": "JSON",
            "uuid": "VARCHAR(36)",
            "binary": "BLOB",
        }.get(kind, "TEXT")
    return {  # sqlite and friends
        "integer": "INTEGER",
        "bigint": "INTEGER",
        "text": "TEXT",
        "boolean": "INTEGER",
        "float": "REAL",
        "date": "TEXT",
        "datetime": "TEXT",
        "json": "TEXT",
        "uuid": "TEXT",
        "binary": "BLOB",
    }.get(kind, "TEXT")


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


class ModelMeta(type):
    def __new__(mcs, name: str, bases: tuple, namespace: dict) -> type:
        cls = super().__new__(mcs, name, bases, namespace)
        if name == "Model" and not bases:
            cls._fields, cls._relation_defs, cls._pk_name = {}, {}, "id"  # type: ignore[attr-defined]
            cls._event_handlers = {event: [] for event in EVENTS}  # type: ignore[attr-defined]
            return cls
        fields: dict[str, Field] = {}
        relations: dict[str, Relationship] = {}
        for base in reversed(cls.__mro__[1:]):
            fields.update(base.__dict__.get("_fields", {}))
            relations.update(base.__dict__.get("_relation_defs", {}))
        for attr, value in namespace.items():
            if isinstance(value, Field):
                value.name = attr
                value.column = value.column or attr
                fields[attr] = value
                relations.pop(attr, None)
            elif isinstance(value, Relationship):
                value.name = attr
                value.owner = cls
                relations[attr] = value
                fields.pop(attr, None)
        # Auto primary key when none declared.
        if not any(f.primary_key for f in fields.values()):
            pk = IntegerField(primary_key=True, auto_increment=True)
            pk.name = pk.column = "id"
            fields = {"id": pk, **fields}
            setattr(cls, "id", pk)  # noqa: B010 - dynamic model class
        # Timestamps / soft deletes / optimistic-lock version columns.
        if getattr(cls, "timestamps", True):
            for stamp in ("created_at", "updated_at"):
                if stamp not in fields:
                    field = DateTimeField(nullable=True)
                    field.name = field.column = stamp
                    fields[stamp] = field
                    setattr(cls, stamp, field)
        if getattr(cls, "soft_deletes", False) and "deleted_at" not in fields:
            field = DateTimeField(nullable=True)
            field.name = field.column = "deleted_at"
            fields["deleted_at"] = field
            setattr(cls, "deleted_at", field)  # noqa: B010
        version_field = getattr(cls, "version_field", None)
        if version_field and version_field not in fields:
            version_col = IntegerField(default=1)
            version_col.name = version_col.column = version_field
            fields[version_field] = version_col
            setattr(cls, version_field, version_col)
        for relation in relations.values():
            relation.owner = cls
        cls._fields = fields  # type: ignore[attr-defined]
        cls._relation_defs = relations  # type: ignore[attr-defined]
        cls._pk_name = next(n for n, f in fields.items() if f.primary_key)  # type: ignore[attr-defined]
        if not namespace.get("table"):
            inherited = next(
                (b.__dict__["table"] for b in cls.__mro__[1:] if b.__dict__.get("table")),
                None,
            )
            # Only inherit an explicit table from a concrete parent model.
            setattr(  # noqa: B010 - dynamic model class
                cls,
                "table",
                inherited
                if inherited and bases and bases[0].__name__ != "Model"
                else _infer_table(name),
            )
        cls._event_handlers = {event: [] for event in EVENTS}  # type: ignore[attr-defined]
        _REGISTRY[name] = cls
        return cls

    def __getattr__(cls, name: str) -> Any:
        # Delegate query methods and scopes: Author.where(...), Author.active()
        if name.startswith("_"):
            raise AttributeError(name)
        query = cls.query()  # type: ignore[attr-defined]
        try:
            return getattr(query, name)
        except AttributeError:
            raise AttributeError(f"{cls.__name__} has no attribute {name!r}") from None


class Model(metaclass=ModelMeta):
    """Base class for ORM models.  See module docstring for the rules."""

    table: str | None = None
    fillable: list[str] | None = None
    guarded: list[str] | None = None
    timestamps: bool = True
    soft_deletes: bool = False
    version_field: str | None = None
    validate_on_save: bool = False
    rules: Any = None
    connection: Any = None
    _database_override: Any = None

    # -- construction ---
    def __init__(self, **kwargs: Any) -> None:
        object.__setattr__(self, "_values", {})
        object.__setattr__(self, "_original", {})
        object.__setattr__(self, "_relations", {})
        object.__setattr__(self, "_exists", False)
        object.__setattr__(self, "pivot", None)
        for field_name, field in type(self)._fields.items():
            self._values[field_name] = field.default_value()
        if kwargs:
            self.fill(**kwargs)

    @classmethod
    def _hydrate(cls, row: dict) -> Model:
        obj = cls.__new__(cls)
        object.__setattr__(obj, "_values", {})
        object.__setattr__(obj, "_original", {})
        object.__setattr__(obj, "_relations", {})
        object.__setattr__(obj, "_exists", True)
        pivot = {
            key[len("__pivot_") :]: value
            for key, value in row.items()
            if key.startswith("__pivot_") and key != "__pivot_fk"
        }
        object.__setattr__(obj, "pivot", pivot or None)
        for field_name, field in cls._fields.items():
            column = field.column or field_name
            value = field.from_db(row[column]) if column in row else None
            obj._values[field_name] = value
            obj._original[field_name] = value
        return obj

    # -- database binding ---
    @classmethod
    def set_database(cls, db: Any) -> None:
        """Set the database for this model (on ``Model``: for all models)."""
        cls._database_override = db

    @classmethod
    def _connection(cls) -> Any:
        return _resolve_connection(cls)

    @classmethod
    def get_connection(cls) -> Any:
        """The (cached) connection this model queries through.

        Useful for ``reset_query_log()``/``query_count`` assertions.
        """
        return _resolve_connection(cls)

    # -- mass assignment ---
    @classmethod
    def _is_fillable(cls, key: str) -> bool:
        if cls.fillable is not None:
            return key in cls.fillable
        if cls.guarded is not None:
            return key not in cls.guarded
        return key != cls._pk_name

    def fill(self, **kwargs: Any) -> Model:
        for key, value in kwargs.items():
            if (
                key in type(self)._relation_defs
                or key in type(self)._fields
                and type(self)._is_fillable(key)
            ):
                setattr(self, key, value)
            else:
                raise MassAssignmentError(
                    f"{key!r} is not mass-assignable on {type(self).__name__}"
                )
        return self

    # -- attribute state ---
    @property
    def pk(self) -> Any:
        return self._values.get(type(self)._pk_name)

    def get_key(self) -> Any:
        return self.pk

    @property
    def exists(self) -> bool:
        return self._exists

    @property
    def original(self) -> dict:
        return dict(self._original)

    @property
    def dirty_fields(self) -> dict:
        return {
            name: value for name, value in self._values.items() if self._original.get(name) != value
        }

    def is_dirty(self, field: str | None = None) -> bool:
        if field is not None:
            return self._original.get(field) != self._values.get(field)
        return bool(self.dirty_fields)

    @property
    def is_trashed(self) -> bool:
        return bool(type(self).soft_deletes and self._values.get("deleted_at") is not None)

    def __repr__(self) -> str:
        parts = [f"{type(self)._pk_name}={self.pk!r}"]
        for name in type(self)._fields:
            if name != type(self)._pk_name and len(parts) < 4:
                value = self._values.get(name)
                if value is not None:
                    parts.append(f"{name}={value!r}")
        return f"<{type(self).__name__} {' '.join(parts)}>"

    def __eq__(self, other: Any) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return self.pk is not None and self.pk == other.pk

    def __hash__(self) -> int:
        return hash((type(self), self.pk)) if self.pk is not None else id(self)

    # -- serialization ---
    def to_dict(self, include_relations: bool = False) -> dict:
        """Field dict; dates/decimals/UUIDs become strings.

        With ``include_relations=True`` only already-loaded (cached)
        relations are included, so serialization never triggers queries.
        """
        data: dict[str, Any] = {}
        for name in type(self)._fields:
            value = self._values.get(name)
            if isinstance(value, (datetime, date)):
                value = value.isoformat()
            elif isinstance(value, (Decimal, UUID)):
                value = str(value)
            data[name] = value
        if include_relations:
            for name, value in self._relations.items():
                if isinstance(value, list):
                    data[name] = [item.to_dict() for item in value]
                elif value is None:
                    data[name] = None
                else:
                    data[name] = value.to_dict()
        return data

    def to_json(self, include_relations: bool = False) -> str:
        return json.dumps(
            self.to_dict(include_relations=include_relations),
            default=lambda v: v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v),
        )

    # -- events ---
    @classmethod
    def on(cls, event: str, callback: Any = None) -> Any:
        """Register an event callback; usable as a decorator."""
        if event not in EVENTS:
            raise OrmError(f"unknown model event {event!r}; expected one of {EVENTS}")
        if callback is None:

            def decorator(fn: Any) -> Any:
                cls._event_handlers[event].append(fn)
                return fn

            return decorator
        cls._event_handlers[event].append(callback)
        return callback

    @classmethod
    def observe(cls, observer: Any) -> None:
        """Register an observer object/class with event-named methods."""
        instance = observer() if isinstance(observer, type) else observer
        for event in EVENTS:
            method = getattr(instance, event, None)
            if callable(method):
                cls._event_handlers[event].append(method)

    @classmethod
    def clear_events(cls, event: str | None = None) -> None:
        if event is None:
            for handlers in cls._event_handlers.values():
                handlers.clear()
        else:
            cls._event_handlers[event].clear()

    def _fire(self, event: str) -> bool:
        """Run handlers; False means a cancellable event was cancelled."""
        handlers: list = []
        for klass in reversed(type(self).__mro__):
            handlers.extend(klass.__dict__.get("_event_handlers", {}).get(event, []))
        seen: set[int] = set()
        for handler in handlers:
            if id(handler) in seen:
                continue
            seen.add(id(handler))
            if handler(self) is False and event in _CANCELLABLE:
                return False
        return True

    # -- validation ---
    def validate(self) -> bool:
        """Validate against ``rules`` (Schema or dict); raises ValidationError."""
        rules = type(self).rules
        if rules is None:
            return True
        from spanstack_validation import Schema

        if isinstance(rules, dict):
            schema = Schema(rules)
            data = {key: self._values.get(key) for key in rules}
        else:
            schema = rules
            data = dict(self._values)
        cleaned = schema.validate(data)
        for key, value in cleaned.items():
            if key in type(self)._fields:
                self._values[key] = type(self)._fields[key].cast(value)
        return True

    # -- persistence ---
    def _db_values(self, names: Any) -> dict:
        return {
            (type(self)._fields[name].column or name): type(self)
            ._fields[name]
            .to_db(self._values.get(name))
            for name in names
        }

    def save(self) -> Any:
        """Insert or update.  Returns ``self``, or ``False`` if cancelled."""
        cls = type(self)
        if cls.validate_on_save and cls.rules is not None:
            self.validate()
        if not self._fire("saving"):
            return False
        if self._exists:
            if not self._fire("updating"):
                return False
            result = self._perform_update()
            if result is False:
                return False
            self._fire("updated")
        else:
            if not self._fire("creating"):
                return False
            self._perform_insert()
            self._fire("created")
        self._original = dict(self._values)
        self._fire("saved")
        return self

    def _perform_insert(self) -> None:
        cls = type(self)
        now = _now()
        if cls.timestamps:
            if self._values.get("created_at") is None:
                self._values["created_at"] = now
            if self._values.get("updated_at") is None:
                self._values["updated_at"] = now
        names = [
            name
            for name, field in cls._fields.items()
            if not (field.auto_increment and self._values.get(name) is None)
        ]
        data = self._db_values(names)
        conn = cls._connection()
        pk_field = cls._fields[cls._pk_name]
        new_id = None
        table_fn = getattr(conn, "table", None)
        if callable(table_fn):
            try:
                new_id = table_fn(cls.table).insert(data)
            except AttributeError:
                new_id = None
                table_fn = None
        if table_fn is None:
            ph = _placeholder(conn)
            columns = ", ".join(_quote(conn, col) for col in data)
            marks = ", ".join([ph] * len(data))
            cursor = _execute(
                conn,
                f"INSERT INTO {_quote(conn, cls.table)} ({columns}) VALUES ({marks})",
                list(data.values()),
            )
            new_id = _last_insert_id(conn, cursor)
        if pk_field.auto_increment and self._values.get(cls._pk_name) is None and new_id:
            self._values[cls._pk_name] = pk_field.cast(new_id)
        self._exists = True

    def _perform_update(self) -> bool:
        cls = type(self)
        dirty = self.dirty_fields
        if cls.timestamps and "updated_at" in cls._fields and "updated_at" not in dirty:
            self._values["updated_at"] = _now()
            dirty = self.dirty_fields
        version = cls.version_field
        if version and version in dirty:
            dirty.pop(version)  # version is managed by optimistic locking
        if not dirty:
            return True
        conn = cls._connection()
        data = self._db_values(dirty.keys())
        pk_column = cls._fields[cls._pk_name].column or cls._pk_name
        pk_value = cls._fields[cls._pk_name].to_db(self._original.get(cls._pk_name, self.pk))
        if version:
            old_version = self._original.get(version, 1)
            ph = _placeholder(conn)
            assignments = ", ".join(f"{_quote(conn, col)} = {ph}" for col in data)
            version_column = cls._fields[version].column or version
            sql = (
                f"UPDATE {_quote(conn, cls.table)} SET {assignments}, "
                f"{_quote(conn, version_column)} = {ph} "
                f"WHERE {_quote(conn, pk_column)} = {ph} AND {_quote(conn, version_column)} = {ph}"
            )
            cursor = _execute(
                conn, sql, [*data.values(), int(old_version) + 1, pk_value, old_version]
            )
            if _rowcount(cursor) == 0:
                raise StaleModelError(
                    f"{cls.__name__} {self.pk!r} was modified concurrently "
                    f"(expected version {old_version})"
                )
            self._values[version] = int(old_version) + 1
            return True
        table_fn = getattr(conn, "table", None)
        if callable(table_fn):
            try:
                table_fn(cls.table).where(pk_column, pk_value).update(data)
                return True
            except AttributeError:
                pass
        ph = _placeholder(conn)
        assignments = ", ".join(f"{_quote(conn, col)} = {ph}" for col in data)
        _execute(
            conn,
            f"UPDATE {_quote(conn, cls.table)} SET {assignments} "
            f"WHERE {_quote(conn, pk_column)} = {ph}",
            [*data.values(), pk_value],
        )
        return True

    def update(self, **kwargs: Any) -> Any:
        self.fill(**kwargs)
        return self.save()

    def delete(self) -> bool:
        """Soft-delete when enabled, otherwise hard-delete."""
        if not self._exists:
            return False
        if not self._fire("deleting"):
            return False
        cls = type(self)
        if cls.soft_deletes and not self.is_trashed:
            self._values["deleted_at"] = _now()
            if cls.timestamps and "updated_at" in cls._fields:
                self._values["updated_at"] = self._values["deleted_at"]
            data = self._db_values([n for n in ("deleted_at", "updated_at") if n in cls._fields])
            conn = cls._connection()
            ph = _placeholder(conn)
            assignments = ", ".join(f"{_quote(conn, col)} = {ph}" for col in data)
            pk_column = cls._fields[cls._pk_name].column or cls._pk_name
            _execute(
                conn,
                f"UPDATE {_quote(conn, cls.table)} SET {assignments} "
                f"WHERE {_quote(conn, pk_column)} = {ph}",
                [*data.values(), cls._fields[cls._pk_name].to_db(self.pk)],
            )
            self._original = dict(self._values)
        else:
            self._hard_delete()
        self._fire("deleted")
        return True

    def _hard_delete(self) -> None:
        cls = type(self)
        for name, relation in cls._relation_defs.items():
            if isinstance(relation, ManyToMany):
                getattr(self, name).detach()
        conn = cls._connection()
        pk_column = cls._fields[cls._pk_name].column or cls._pk_name
        pk_value = cls._fields[cls._pk_name].to_db(self.pk)
        table_fn = getattr(conn, "table", None)
        done = False
        if callable(table_fn):
            try:
                table_fn(cls.table).where(pk_column, pk_value).delete()
                done = True
            except AttributeError:
                done = False
        if not done:
            _execute(
                conn,
                f"DELETE FROM {_quote(conn, cls.table)} "
                f"WHERE {_quote(conn, pk_column)} = {_placeholder(conn)}",
                [pk_value],
            )
        self._exists = False

    def force_delete(self) -> bool:
        if not self._exists:
            return False
        if not self._fire("deleting"):
            return False
        self._hard_delete()
        self._fire("deleted")
        return True

    def restore(self) -> bool:
        """Undo a soft delete."""
        cls = type(self)
        if not cls.soft_deletes or not self.is_trashed:
            return False
        if not self._fire("restoring"):
            return False
        self._values["deleted_at"] = None
        if cls.timestamps and "updated_at" in cls._fields:
            self._values["updated_at"] = _now()
        data = self._db_values([n for n in ("deleted_at", "updated_at") if n in cls._fields])
        conn = cls._connection()
        ph = _placeholder(conn)
        assignments = ", ".join(f"{_quote(conn, col)} = {ph}" for col in data)
        pk_column = cls._fields[cls._pk_name].column or cls._pk_name
        _execute(
            conn,
            f"UPDATE {_quote(conn, cls.table)} SET {assignments} "
            f"WHERE {_quote(conn, pk_column)} = {ph}",
            [*data.values(), cls._fields[cls._pk_name].to_db(self.pk)],
        )
        self._original = dict(self._values)
        self._fire("restored")
        return True

    def refresh(self) -> Model:
        fresh = type(self).query().with_trashed().find(self.pk)
        if fresh is None:
            raise ModelNotFoundError(f"{type(self).__name__} {self.pk!r} no longer exists")
        self._values = dict(fresh._values)
        self._original = dict(fresh._original)
        self._relations: dict[str, Any] = {}
        self._exists = True
        return self

    # -- class-level query API ---
    @classmethod
    def query(cls) -> ModelQuery:
        return ModelQuery(cls)

    @classmethod
    def create(cls, **kwargs: Any) -> Model:
        model = cls(**kwargs)
        model.save()
        return model

    @classmethod
    def find(cls, pk: Any) -> Model | None:
        if pk is None:
            return None
        try:
            return cls.query().find(pk)
        except (ValueError, TypeError):
            return None

    @classmethod
    def find_or_fail(cls, pk: Any) -> Model:
        model = cls.find(pk)
        if model is None:
            raise ModelNotFoundError(f"{cls.__name__} {pk!r} not found")
        return model

    @classmethod
    def all(cls) -> list:
        return cls.query().get()

    @classmethod
    def first(cls) -> Model | None:
        return cls.query().first()

    @classmethod
    def count(cls) -> int:
        return cls.query().count()

    @classmethod
    def where(cls, *args: Any) -> ModelQuery:
        return cls.query().where(*args)

    @classmethod
    def with_trashed(cls) -> ModelQuery:
        return cls.query().with_trashed()

    @classmethod
    def only_trashed(cls) -> ModelQuery:
        return cls.query().only_trashed()

    @classmethod
    def first_or_create(cls, attrs: dict, defaults: dict | None = None) -> Model:
        model = cls.query().where(attrs).first()
        if model is not None:
            return model
        return cls.create(**{**attrs, **(defaults or {})})

    @classmethod
    def update_or_create(cls, attrs: dict, defaults: dict | None = None) -> Model:
        model = cls.query().where(attrs).first()
        if model is None:
            return cls.create(**{**attrs, **(defaults or {})})
        if defaults:
            model.fill(**defaults)
            model.save()
        return model

    @classmethod
    def insert_many(cls, rows: list[dict]) -> int:
        """Bulk insert (bypasses mass-assignment guards, like Laravel)."""
        if not rows:
            return 0
        prepared: list[dict] = []
        now = _now()
        for row in rows:
            unknown = set(row) - set(cls._fields)
            if unknown:
                raise OrmError(f"unknown fields for {cls.__name__}: {sorted(unknown)}")
            values: dict[str, Any] = {}
            for name, field in cls._fields.items():
                if name in row:
                    values[name] = field.cast(row[name])
                elif field.default is not MISSING:
                    values[name] = field.default_value()
                elif cls.timestamps and name in ("created_at", "updated_at"):
                    values[name] = now
                elif field.auto_increment:
                    continue
                else:
                    values[name] = None
            prepared.append(
                {
                    (cls._fields[name].column or name): cls._fields[name].to_db(value)
                    for name, value in values.items()
                }
            )
        # Normalize key sets so the query builder sees uniform rows.
        all_keys: list[str] = []
        for row in prepared:
            for key in row:
                if key not in all_keys:
                    all_keys.append(key)
        prepared = [{key: row.get(key) for key in all_keys} for row in prepared]
        conn = cls._connection()
        table_fn = getattr(conn, "table", None)
        if callable(table_fn):
            try:
                result = table_fn(cls.table).insert_many(prepared)
                return int(result) if isinstance(result, int) else len(prepared)
            except AttributeError:
                pass
        ph = _placeholder(conn)
        columns = ", ".join(_quote(conn, col) for col in all_keys)
        marks = ", ".join([ph] * len(all_keys))
        for row in prepared:
            _execute(
                conn,
                f"INSERT INTO {_quote(conn, cls.table)} ({columns}) VALUES ({marks})",
                [row[key] for key in all_keys],
            )
        return len(prepared)

    @classmethod
    def chunk(cls, size: int, callback: Any) -> int:
        return cls.query().chunk(size, callback)

    # -- table helpers (convenience; migrations preferred) ---
    @classmethod
    def create_table(cls, schema: Any = None) -> None:
        """Create this model's table from its fields and FK relations.

        Pass a ``SchemaBuilder`` to build through spanstack-database's
        blueprint API instead of the ORM's own DDL.
        """
        if schema is not None:
            cls._create_table_via_schema(schema)
            return
        conn = cls._connection()
        dialect = _dialect(conn)
        definitions: list[str] = []
        for name, field in cls._fields.items():
            column = field.column or name
            quoted = _quote(conn, column)
            if field.primary_key and field.auto_increment:
                if "postgres" in dialect:
                    kind = "BIGSERIAL" if field.sql_kind == "bigint" else "SERIAL"
                    definitions.append(f"{quoted} {kind} PRIMARY KEY")
                elif any(d in dialect for d in ("mysql", "maria")):
                    definitions.append(
                        f"{quoted} {_sql_type(conn, field)} AUTO_INCREMENT PRIMARY KEY"
                    )
                else:
                    definitions.append(f"{quoted} INTEGER PRIMARY KEY AUTOINCREMENT")
                continue
            definition = f"{quoted} {_sql_type(conn, field)}"
            if field.primary_key:
                definition += " PRIMARY KEY"
            elif not field.nullable:
                definition += " NOT NULL"
            if field.unique and not field.primary_key:
                definition += " UNIQUE"
            definitions.append(definition)
        seen_fk: set[str] = set()
        for name, field in cls._fields.items():
            if field.references:
                column = field.column or name
                seen_fk.add(column)
                on_delete = f" ON DELETE {field.on_delete.upper()}" if field.on_delete else ""
                definitions.append(
                    f"FOREIGN KEY ({_quote(conn, column)}) REFERENCES "
                    f"{_quote(conn, field.references[0])}"
                    f"({_quote(conn, field.references[1])}){on_delete}"
                )
        for relation in cls._relation_defs.values():
            if isinstance(relation, BelongsTo) and relation.fk() in cls._fields:
                if relation.fk() in seen_fk:
                    continue
                related = relation.resolve()
                on_delete = f" ON DELETE {relation.on_delete.upper()}" if relation.on_delete else ""
                definitions.append(
                    f"FOREIGN KEY ({_quote(conn, relation.fk())}) REFERENCES "
                    f"{_quote(conn, related.table)}({_quote(conn, relation.owner_key)}){on_delete}"
                )
        _execute(
            conn,
            f"CREATE TABLE IF NOT EXISTS {_quote(conn, cls.table)} ({', '.join(definitions)})",
        )
        for name, field in cls._fields.items():
            if field.index and not field.primary_key:
                column = field.column or name
                index_name = f"idx_{cls.table}_{column}"
                try:
                    _execute(
                        conn,
                        f"CREATE INDEX IF NOT EXISTS {_quote(conn, index_name)} "
                        f"ON {_quote(conn, cls.table)} ({_quote(conn, column)})",
                    )
                except Exception:
                    if not any(d in dialect for d in ("mysql", "maria")):
                        raise

    @classmethod
    def _create_table_via_schema(cls, schema: Any) -> None:
        def build(blueprint: Any) -> None:
            for name, field in cls._fields.items():
                column = field.column or name
                if field.primary_key and field.auto_increment:
                    try:
                        blueprint.id(column)
                    except TypeError:
                        blueprint.id()
                    continue
                method = getattr(blueprint, field.blueprint_method)
                try:
                    if field.blueprint_method == "string":
                        col = method(column, getattr(field, "max_length", 255))
                    elif field.blueprint_method == "decimal":
                        col = method(column, field.max_digits, field.decimal_places)  # type: ignore[attr-defined]
                    else:
                        col = method(column)
                except TypeError:
                    col = method(column)
                if col is not None:
                    if field.primary_key and hasattr(col, "primary"):
                        col.primary()
                    if hasattr(col, "nullable"):
                        try:
                            col.nullable(field.nullable)
                        except TypeError:
                            if field.nullable:
                                col.nullable()
                    if field.unique and hasattr(col, "unique"):
                        col.unique()
                    if field.index and hasattr(col, "index"):
                        col.index()
            for relation in cls._relation_defs.values():
                if isinstance(relation, BelongsTo) and relation.fk() in cls._fields:
                    related = relation.resolve()
                    try:
                        blueprint.foreign(
                            relation.fk(),
                            related.table,
                            relation.owner_key,
                            on_delete=relation.on_delete,
                        )
                    except TypeError:
                        blueprint.foreign(relation.fk(), related.table, relation.owner_key)

        try:
            schema.create_table(cls.table, build, if_not_exists=True)
        except TypeError:
            schema.create_table(cls.table, build)

    @classmethod
    def drop_table(cls, schema: Any = None) -> None:
        if schema is not None:
            try:
                schema.drop_table(cls.table, True)
            except TypeError:
                schema.drop_table(cls.table)
            return
        conn = cls._connection()
        _execute(conn, f"DROP TABLE IF EXISTS {_quote(conn, cls.table)}")


def model_binder(model_cls: Any, key: str = "id") -> Any:
    """Route-model binding: ``binder(value, request=None) -> Model | None``.

    The router turns a ``None`` result into a 404.
    """

    def bind(value: Any, request: Any = None) -> Any:
        if value is None:
            return None
        if key == model_cls._pk_name:
            return model_cls.find(value)
        try:
            return model_cls.query().where(key, value).first()
        except (ValueError, TypeError):
            return None

    return bind
