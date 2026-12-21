# spanstack-search

Full-text search for Spanstack. Stdlib-only (SQLite).

```python
from spanstack_search import Searchable, create_search_engine

engine = create_search_engine("search.sqlite3")  # FTS5, else LIKE fallback
engine.index(
    "post-1",
    {"title": "Hello", "body": "Spanstack search is fast"},
    metadata={"author": "ada", "published": True},
)
engine.update("post-1", {"title": "Hello", "body": "Updated body"}, metadata={"author": "ada"})
engine.delete("post-1")

result = engine.search("spanstack", filters={"author": "ada"}, limit=10, offset=0)
result.total, result.ids, result.has_more
hit = result.hits[0]  # .id .fields .metadata .score .rank (bm25)
hit.highlights  # {"body": "…<mark>Spanstack</mark>…"} (HTML-escaped)
hit.snippet  # excerpt around the first match, <mark>ed


class Post(Searchable):
    search_fields = ("title", "body")
    search_metadata_fields = ("author",)


post.index_in(engine)
post.remove_from(engine)
```

- `FTS5SearchEngine(path=":memory:", table="search_index")`: bm25 ranking
  (`score = -bm25`, higher is better; raw `rank` also exposed), prefix term
  matching, ANDed terms. `LikeSearchEngine` has the identical API with
  occurrence-count scoring. `create_search_engine()` picks FTS5 when the
  SQLite build supports it (`fts5_available()` to probe).
- Documents: `index/update/delete/get/count/clear/bulk_index/index_document`;
  ids are stringified; fields + metadata stored as JSON alongside the index.
- Filters match metadata exactly; a list value means IN, `None` means
  missing/null. Pagination via `limit`/`offset` with accurate `total`.
  Empty query browses all documents in id order.
- Safety: user input is reduced to plain terms before reaching FTS5/LIKE —
  quotes, `*`, `NEAR(...)`, column filters etc. cannot crash or inject.
  Highlights/snippets HTML-escape document text before adding `<mark>`.
- Models: `index_model/delete_model/index_models` duck-type dicts, ORM
  models and dataclasses (`search_fields`, `search_metadata_fields`,
  `search_id_field`, or `to_search_document()`); `SearchHooks(engine)`
  gives `after_save`/`after_delete` for ORM lifecycle wiring.

Limits: term-AND + prefix search only (no phrase/boolean/NEAR syntax, by
design), single-table index per engine, no stemming/synonyms, metadata
filter keys must be simple identifiers.
