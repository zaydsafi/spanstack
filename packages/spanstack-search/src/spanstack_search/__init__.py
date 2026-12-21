"""Spanstack Search: SQLite FTS5 full-text search with LIKE fallback."""

from spanstack_search.core import (
    FTS5SearchEngine,
    LikeSearchEngine,
    Searchable,
    SearchEngine,
    SearchHit,
    SearchHooks,
    SearchResult,
    create_search_engine,
    delete_model,
    fts5_available,
    index_model,
    index_models,
    sanitize_query,
)

__version__ = "0.20.0-alpha"

__all__ = [
    "FTS5SearchEngine",
    "LikeSearchEngine",
    "SearchEngine",
    "SearchHit",
    "SearchHooks",
    "SearchResult",
    "Searchable",
    "__version__",
    "create_search_engine",
    "delete_model",
    "fts5_available",
    "index_model",
    "index_models",
    "sanitize_query",
]
