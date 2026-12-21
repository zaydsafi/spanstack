"""Full-text search: SQLite FTS5 engine with a LIKE fallback, same API.

    engine = create_search_engine("search.sqlite3")   # FTS5 if available
    engine.index("post-1", {"title": "Hello", "body": "Spanstack search"},
                 metadata={"author": "ada", "published": True})
    result = engine.search("spanstack", filters={"author": "ada"}, limit=10)
    for hit in result:            # SearchHit(id, fields, metadata, score,
        print(hit.id, hit.score, hit.snippet)   # highlights, snippet)

User queries are sanitized to plain terms (prefix-matched, ANDed) before
they reach FTS5/LIKE, so FTS syntax in input (``"``, ``*``, ``NEAR(``,
column filters, ...) can neither crash nor inject. Phrase/boolean query
syntax is intentionally not exposed.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "FTS5SearchEngine",
    "LikeSearchEngine",
    "SearchEngine",
    "SearchHit",
    "SearchHooks",
    "SearchResult",
    "Searchable",
    "create_search_engine",
    "delete_model",
    "fts5_available",
    "index_model",
    "index_models",
    "sanitize_query",
]

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FILTER_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def sanitize_query(query: str) -> list[str]:
    """Extract plain search terms from user input (drops all FTS syntax)."""
    if not query:
        return []
    return [token.lower() for token in _TOKEN_RE.findall(str(query))][:32]


@dataclass
class SearchHit:
    id: str
    fields: dict[str, Any]
    metadata: dict[str, Any]
    score: float = 0.0  # higher is better
    rank: float | None = None  # raw bm25 (lower is better), FTS5 only
    highlights: dict[str, str] = field(default_factory=dict)
    snippet: str = ""


@dataclass
class SearchResult:
    hits: list[SearchHit]
    total: int
    limit: int
    offset: int
    query: str = ""

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self.hits)

    def __len__(self) -> int:
        return len(self.hits)

    @property
    def ids(self) -> list[str]:
        return [hit.id for hit in self.hits]

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.hits) < self.total


def fts5_available() -> bool:
    try:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE VIRTUAL TABLE _probe USING fts5(x)")
        finally:
            conn.close()
        return True
    except sqlite3.Error:
        return False


def _highlight_text(text: str, terms: list[str]) -> str:
    """HTML-escape ``text`` and wrap term (prefix) matches in <mark>."""
    if not terms:
        return html.escape(text)
    pattern = re.compile(
        "(" + "|".join(re.escape(t) + r"[^\W_]*" for t in terms) + ")",
        re.IGNORECASE | re.UNICODE,
    )
    out: list[str] = []
    pos = 0
    for match in pattern.finditer(text):
        out.append(html.escape(text[pos : match.start()]))
        out.append(f"<mark>{html.escape(match.group())}</mark>")
        pos = match.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def _make_snippet(fields: Mapping[str, Any], terms: list[str], width: int = 160) -> str:
    # Prefer body/content-like fields, then any field containing a term.
    ordered = sorted(
        fields.items(),
        key=lambda kv: (0 if kv[0] in ("body", "content", "text") else 1, kv[0]),
    )
    for _name, value in ordered:
        text = str(value)
        lowered = text.lower()
        positions = [lowered.find(term) for term in terms if term in lowered]
        if not positions:
            continue
        start = max(0, min(positions) - width // 3)
        end = min(len(text), start + width)
        excerpt = text[start:end]
        prefix = "…" if start > 0 else ""
        suffix = "…" if end < len(text) else ""
        return prefix + _highlight_text(excerpt, terms) + suffix
    for _name, value in ordered:
        text = str(value)
        if text:
            return html.escape(text[:width]) + ("…" if len(text) > width else "")
    return ""


def _decorate(hit: SearchHit, terms: list[str]) -> SearchHit:
    hit.highlights = {
        name: _highlight_text(str(value), terms)
        for name, value in hit.fields.items()
        if any(term in str(value).lower() for term in terms)
    }
    hit.snippet = _make_snippet(hit.fields, terms)
    return hit


class _BaseEngine:
    """Shared storage: a metadata table + engine-specific content table."""

    engine_name = "base"

    def __init__(self, path: str | Path = ":memory:", *, table: str = "search_index") -> None:
        if not _TABLE_RE.match(table):
            raise ValueError(f"invalid table name {table!r}")
        self.path = str(path)
        self.table = table
        self._meta_table = f"{table}_docs"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute(
                f"CREATE TABLE IF NOT EXISTS {self._meta_table} ("
                "doc_id TEXT PRIMARY KEY, fields TEXT NOT NULL, metadata TEXT NOT NULL)"
            )
            self._create_content_table()

    def _create_content_table(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def _index_content(self, doc_id: str, content: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def _delete_content(self, doc_id: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def _search_rows(
        self, terms: list[str], filters: Mapping[str, Any] | None, limit: int, offset: int
    ) -> tuple[list[sqlite3.Row], int]:  # pragma: no cover
        raise NotImplementedError

    # -- indexing -------------------------------------------------------
    def index(
        self,
        doc_id: Any,
        fields: Mapping[str, Any] | None = None,
        *,
        metadata: Mapping[str, Any] | None = None,
        **field_kwargs: Any,
    ) -> str:
        """Index (or replace) a document. Returns the string document id."""
        merged = {**(fields or {}), **field_kwargs}
        doc_id_str = str(doc_id)
        content = "\n".join(str(v) for v in merged.values() if v is not None)
        with self._lock, self._conn:
            self._delete_content(doc_id_str)
            self._index_content(doc_id_str, content)
            self._conn.execute(
                f"INSERT OR REPLACE INTO {self._meta_table} (doc_id, fields, metadata) "
                "VALUES (?, ?, ?)",
                (
                    doc_id_str,
                    json.dumps(merged, ensure_ascii=False, default=str),
                    json.dumps(dict(metadata or {}), ensure_ascii=False, default=str),
                ),
            )
        return doc_id_str

    # update is index-or-replace, spelled out for call-site clarity.
    def update(self, doc_id: Any, fields: Mapping[str, Any] | None = None, **kw: Any) -> str:
        return self.index(doc_id, fields, **kw)

    def index_document(self, document: Mapping[str, Any]) -> str:
        """Index ``{"id": ..., "fields": {...}, "metadata": {...}}``;
        extra top-level keys are treated as fields."""
        doc = dict(document)
        doc_id = doc.pop("id")
        fields = doc.pop("fields", None)
        metadata = doc.pop("metadata", None)
        merged = {**doc, **(fields or {})}
        return self.index(doc_id, merged, metadata=metadata)

    def bulk_index(self, documents: Iterable[Mapping[str, Any]]) -> int:
        count = 0
        for document in documents:
            self.index_document(document)
            count += 1
        return count

    def delete(self, doc_id: Any) -> bool:
        doc_id_str = str(doc_id)
        with self._lock, self._conn:
            self._delete_content(doc_id_str)
            cursor = self._conn.execute(
                f"DELETE FROM {self._meta_table} WHERE doc_id = ?", (doc_id_str,)
            )
        return cursor.rowcount > 0

    remove = delete

    def get(self, doc_id: Any) -> SearchHit | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT doc_id, fields, metadata FROM {self._meta_table} WHERE doc_id = ?",
                (str(doc_id),),
            ).fetchone()
        if row is None:
            return None
        return SearchHit(
            id=row["doc_id"],
            fields=json.loads(row["fields"]),
            metadata=json.loads(row["metadata"]),
        )

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute(f"SELECT COUNT(*) AS n FROM {self._meta_table}").fetchone()
        return int(row["n"])

    def clear(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(f"DELETE FROM {self._meta_table}")
            self._clear_content()

    def _clear_content(self) -> None:
        self._conn.execute(f"DELETE FROM {self.table}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> _BaseEngine:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- searching --------------------------------------------------------
    def _filter_sql(
        self, filters: Mapping[str, Any] | None, alias: str = "d"
    ) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        for key, value in (filters or {}).items():
            if not _FILTER_KEY_RE.match(str(key)):
                raise ValueError(f"invalid filter key {key!r}")
            if isinstance(value, (list, tuple, set)):
                values = list(value)
                if not values:
                    clauses.append("1 = 0")
                    continue
                placeholders = ", ".join("?" for _ in values)
                clauses.append(f"json_extract({alias}.metadata, '$.{key}') IN ({placeholders})")
                params.extend(_json_scalar(v) for v in values)
            elif value is None:
                clauses.append(f"json_extract({alias}.metadata, '$.{key}') IS NULL")
            else:
                clauses.append(f"json_extract({alias}.metadata, '$.{key}') = ?")
                params.append(_json_scalar(value))
        return clauses, params

    def search(
        self,
        query: str = "",
        *,
        limit: int = 10,
        offset: int = 0,
        filters: Mapping[str, Any] | None = None,
        highlight: bool = True,
    ) -> SearchResult:
        """Search documents. Empty query browses all (id order).
        ``filters`` match metadata values exactly (list = IN)."""
        limit = max(0, int(limit))
        offset = max(0, int(offset))
        terms = sanitize_query(query or "")
        with self._lock:
            rows, total = self._search_rows(terms, filters, limit, offset)
        hits: list[SearchHit] = []
        for row in rows:
            hit = SearchHit(
                id=row["doc_id"],
                fields=json.loads(row["fields"]),
                metadata=json.loads(row["metadata"]),
                score=float(row["score"] or 0.0),
                rank=(float(row["rank"]) if row["rank"] is not None else None),
            )
            hits.append(_decorate(hit, terms) if highlight else hit)
        return SearchResult(hits=hits, total=total, limit=limit, offset=offset, query=query or "")


def _json_scalar(value: Any) -> Any:
    # json_extract returns 1/0 for JSON true/false.
    if isinstance(value, bool):
        return 1 if value else 0
    return value


class FTS5SearchEngine(_BaseEngine):
    """SQLite FTS5 engine: bm25 ranking, prefix term matching."""

    engine_name = "fts5"

    def _create_content_table(self) -> None:
        self._conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {self.table} USING fts5(doc_id UNINDEXED, content)"
        )

    def _index_content(self, doc_id: str, content: str) -> None:
        self._conn.execute(
            f"INSERT INTO {self.table} (doc_id, content) VALUES (?, ?)", (doc_id, content)
        )

    def _delete_content(self, doc_id: str) -> None:
        self._conn.execute(f"DELETE FROM {self.table} WHERE doc_id = ?", (doc_id,))

    def _search_rows(
        self, terms: list[str], filters: Mapping[str, Any] | None, limit: int, offset: int
    ) -> tuple[list[sqlite3.Row], int]:
        clauses, params = self._filter_sql(filters)
        if terms:
            # Each term is a quoted prefix phrase: "term"* — user input can
            # never become FTS5 operators/column filters.
            match = " AND ".join(f'"{term}"*' for term in terms)
            where = [f"{self.table} MATCH ?", *clauses]
            sql_params: list[Any] = [match, *params]
            from_sql = (
                f"FROM {self.table} JOIN {self._meta_table} d ON d.doc_id = {self.table}.doc_id"
            )
            select = (
                f"SELECT d.doc_id, d.fields, d.metadata, "
                f"bm25({self.table}) AS rank, -bm25({self.table}) AS score {from_sql} "
                f"WHERE {' AND '.join(where)} ORDER BY rank ASC, d.doc_id ASC "
                "LIMIT ? OFFSET ?"
            )
            count_sql = f"SELECT COUNT(*) AS n {from_sql} WHERE {' AND '.join(where)}"
        else:
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            select = (
                "SELECT d.doc_id, d.fields, d.metadata, NULL AS rank, 0 AS score "
                f"FROM {self._meta_table} d {where_sql} ORDER BY d.doc_id ASC "
                "LIMIT ? OFFSET ?"
            )
            count_sql = f"SELECT COUNT(*) AS n FROM {self._meta_table} d {where_sql}"
            sql_params = list(params)
        total = int(self._conn.execute(count_sql, sql_params).fetchone()["n"])
        rows = self._conn.execute(select, [*sql_params, limit, offset]).fetchall()
        return rows, total


class LikeSearchEngine(_BaseEngine):
    """Fallback engine using LIKE; score = total term occurrences."""

    engine_name = "like"

    def _create_content_table(self) -> None:
        self._conn.execute(
            f"CREATE TABLE IF NOT EXISTS {self.table} "
            "(doc_id TEXT PRIMARY KEY, content TEXT NOT NULL)"
        )

    def _index_content(self, doc_id: str, content: str) -> None:
        self._conn.execute(
            f"INSERT OR REPLACE INTO {self.table} (doc_id, content) VALUES (?, ?)",
            (doc_id, content),
        )

    def _delete_content(self, doc_id: str) -> None:
        self._conn.execute(f"DELETE FROM {self.table} WHERE doc_id = ?", (doc_id,))

    def _search_rows(
        self, terms: list[str], filters: Mapping[str, Any] | None, limit: int, offset: int
    ) -> tuple[list[sqlite3.Row], int]:
        clauses, params = self._filter_sql(filters)
        score_parts: list[str] = []
        score_params: list[Any] = []
        for term in terms:
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("LOWER(c.content) LIKE ? ESCAPE '\\'")
            params.append(f"%{escaped}%")
            # Occurrence count: (len - len(replaced)) / len(term).
            score_parts.append(
                "((LENGTH(LOWER(c.content)) - LENGTH(REPLACE(LOWER(c.content), ?, ''))) / ?)"
            )
            score_params.extend([term, max(1, len(term))])
        score_sql = " + ".join(score_parts) if score_parts else "0"
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        from_sql = f"FROM {self.table} c JOIN {self._meta_table} d ON d.doc_id = c.doc_id"
        select = (
            f"SELECT d.doc_id, d.fields, d.metadata, NULL AS rank, "
            f"({score_sql}) AS score {from_sql} {where_sql} "
            "ORDER BY score DESC, d.doc_id ASC LIMIT ? OFFSET ?"
        )
        count_sql = f"SELECT COUNT(*) AS n {from_sql} {where_sql}"
        total = int(self._conn.execute(count_sql, params).fetchone()["n"])
        rows = self._conn.execute(select, [*score_params, *params, limit, offset]).fetchall()
        return rows, total


SearchEngine = FTS5SearchEngine


def create_search_engine(
    path: str | Path = ":memory:", *, table: str = "search_index", prefer_fts: bool = True
) -> _BaseEngine:
    """FTS5 engine when the SQLite build supports it, else LIKE fallback."""
    if prefer_fts and fts5_available():
        return FTS5SearchEngine(path, table=table)
    return LikeSearchEngine(path, table=table)


# ---------------------------------------------------------------------------
# Model integration (duck-typed: ORM models, dataclasses, dicts)
# ---------------------------------------------------------------------------


def _read(model: Any, name: str, default: Any = None) -> Any:
    if isinstance(model, Mapping):
        value = model.get(name, default)
    else:
        value = getattr(model, name, default)
    return value() if callable(value) else value


def _model_document(model: Any) -> tuple[str, dict[str, Any], dict[str, Any]]:
    if hasattr(model, "to_search_document"):
        doc = model.to_search_document()
        return str(doc["id"]), dict(doc.get("fields") or {}), dict(doc.get("metadata") or {})
    id_field = getattr(model, "search_id_field", "id")
    fields_spec = getattr(model, "search_fields", None)
    metadata_spec = getattr(model, "search_metadata_fields", ()) or ()
    if fields_spec is None:
        if isinstance(model, Mapping):
            fields_spec = [k for k in model if k != id_field]
        else:
            fields_spec = [k for k in vars(model) if not k.startswith("_") and k != id_field]
    fields = {name: _read(model, name) for name in fields_spec}
    metadata = {name: _read(model, name) for name in metadata_spec}
    # A model class name in metadata makes cross-model indexes filterable.
    metadata.setdefault("model", type(model).__name__)
    return str(_read(model, id_field)), fields, metadata


def index_model(engine: _BaseEngine, model: Any) -> str:
    """Index a duck-typed model/dict. Honours ``search_fields``,
    ``search_metadata_fields``, ``search_id_field`` or a
    ``to_search_document()`` method when present."""
    doc_id, fields, metadata = _model_document(model)
    return engine.index(doc_id, fields, metadata=metadata)


def index_models(engine: _BaseEngine, models: Iterable[Any]) -> int:
    return sum(1 for model in models if index_model(engine, model))


def delete_model(engine: _BaseEngine, model_or_id: Any) -> bool:
    if isinstance(model_or_id, (str, int)):
        return engine.delete(model_or_id)
    doc_id, _fields, _metadata = _model_document(model_or_id)
    return engine.delete(doc_id)


class Searchable:
    """Mixin: give a model ``search_fields`` and index/remove helpers.

    class Post(Searchable):
        search_fields = ("title", "body")
        search_metadata_fields = ("author",)
    post.index_in(engine); post.remove_from(engine)
    """

    search_fields: tuple[str, ...] = ()
    search_metadata_fields: tuple[str, ...] = ()
    search_id_field: str = "id"

    def to_search_document(self) -> dict[str, Any]:
        fields = {name: _read(self, name) for name in self.search_fields}
        metadata = {name: _read(self, name) for name in self.search_metadata_fields}
        metadata.setdefault("model", type(self).__name__)
        return {
            "id": str(_read(self, self.search_id_field)),
            "fields": fields,
            "metadata": metadata,
        }

    def index_in(self, engine: _BaseEngine) -> str:
        return index_model(engine, self)

    def remove_from(self, engine: _BaseEngine) -> bool:
        return delete_model(engine, self)


class SearchHooks:
    """Lifecycle hooks to wire into an ORM/admin save-delete flow::

    hooks = SearchHooks(engine)
    hooks.after_save(post)     # index/update
    hooks.after_delete(post)   # remove
    """

    def __init__(self, engine: _BaseEngine) -> None:
        self.engine = engine

    def after_save(self, model: Any) -> str:
        return index_model(self.engine, model)

    def after_delete(self, model: Any) -> bool:
        return delete_model(self.engine, model)

    # Aliases matching common signal names.
    on_save = after_save
    on_delete = after_delete
