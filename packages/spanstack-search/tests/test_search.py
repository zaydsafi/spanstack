# spanstack-search: FTS5 + LIKE engines, filters, highlights, model hooks.
import pytest
from spanstack_search import (
    FTS5SearchEngine,
    LikeSearchEngine,
    Searchable,
    SearchHooks,
    create_search_engine,
    delete_model,
    fts5_available,
    index_model,
    sanitize_query,
)

ENGINES = [LikeSearchEngine] + ([FTS5SearchEngine] if fts5_available() else [])


@pytest.fixture(params=ENGINES)
def engine(request):
    eng = request.param()
    eng.index(
        "1",
        {"title": "Spanstack search", "body": "Fast full text search for Spanstack apps"},
        metadata={"author": "ada", "published": True, "year": 2026},
    )
    eng.index(
        "2",
        {"title": "Cooking notes", "body": "Rice, saffron and slow cooking"},
        metadata={"author": "bibi", "published": True, "year": 2025},
    )
    eng.index(
        "3",
        {"title": "Search ranking", "body": "search search search ranking matters"},
        metadata={"author": "ada", "published": False, "year": 2026},
    )
    yield eng
    eng.close()


def test_search_ranking_and_total(engine):
    result = engine.search("search")
    assert result.total == 2
    assert set(result.ids) == {"1", "3"}
    assert result.hits[0].score >= result.hits[-1].score
    if isinstance(engine, FTS5SearchEngine):
        assert result.hits[0].rank is not None


def test_multi_term_and_prefix(engine):
    assert engine.search("spanstack search").ids == ["1"]
    if isinstance(engine, FTS5SearchEngine):
        assert engine.search("spanst").ids == ["1"]  # prefix match


def test_metadata_filters(engine):
    assert engine.search("search", filters={"author": "ada"}).total == 2
    assert engine.search("search", filters={"author": "bibi"}).total == 0
    assert engine.search("", filters={"published": True}).ids == ["1", "2"]
    assert engine.search("", filters={"year": [2025, 2026]}).total == 3
    assert engine.search("", filters={"missing": None}).total == 3
    with pytest.raises(ValueError):
        engine.search("x", filters={"bad key!": 1})


def test_pagination(engine):
    page1 = engine.search("", limit=2, offset=0)
    page2 = engine.search("", limit=2, offset=2)
    assert page1.ids == ["1", "2"] and page1.total == 3 and page1.has_more
    assert page2.ids == ["3"] and not page2.has_more


def test_highlight_and_snippet_escape_html(engine):
    engine.index("4", {"body": "<script>alert(1)</script> spanstack"}, metadata={})
    hit = engine.search("spanstack").hits[-1]
    assert "<mark>" in hit.snippet
    assert "<script>" not in hit.snippet
    assert "&lt;script&gt;" in hit.highlights["body"]


def test_update_delete_get_count(engine):
    engine.update(
        "2", {"title": "Search cooking", "body": "searchable recipes"}, metadata={"author": "bibi"}
    )
    assert "2" in engine.search("searchable").ids
    assert engine.get("2").fields["title"] == "Search cooking"
    assert engine.count() == 3
    assert engine.delete("2") is True
    assert engine.delete("2") is False
    assert engine.search("searchable").total == 0
    engine.clear()
    assert engine.count() == 0


def test_query_sanitization_no_crash(engine):
    for hostile in [
        '" OR *',
        "NEAR(search cooking)",
        "title:search",
        "search AND (",
        "*",
        '"""',
        "search; DROP TABLE x",
        "٪",
    ]:
        result = engine.search(hostile)  # must not raise
        assert result.total >= 0
    assert sanitize_query('a "b" NEAR(c) *') == ["a", "b", "near", "c"]
    assert engine.count() == 3  # nothing dropped


def test_bulk_and_document_indexing():
    eng = create_search_engine()
    assert (
        eng.bulk_index(
            [
                {"id": 10, "fields": {"title": "Alpha"}, "metadata": {"kind": "doc"}},
                {"id": 11, "title": "Beta", "metadata": {"kind": "doc"}},
            ]
        )
        == 2
    )
    assert eng.search("alpha").ids == ["10"]
    assert eng.search("", filters={"kind": "doc"}).total == 2
    eng.close()


def test_searchable_mixin_and_hooks():
    class Post(Searchable):
        search_fields = ("title", "body")
        search_metadata_fields = ("author",)

        def __init__(self, id, title, body, author):
            self.id, self.title, self.body, self.author = id, title, body, author

    eng = create_search_engine()
    hooks = SearchHooks(eng)
    post = Post(7, "Hello Pashto", "سلام نړۍ", "ada")
    hooks.after_save(post)
    assert eng.search("pashto").ids == ["7"]
    assert eng.search("", filters={"model": "Post", "author": "ada"}).total == 1
    post.title = "Hello Dari"
    post.index_in(eng)
    assert eng.search("dari").ids == ["7"]
    assert hooks.after_delete(post) is True
    assert eng.count() == 0
    eng.close()


def test_index_model_dict_and_delete_by_id():
    eng = create_search_engine()
    index_model(eng, {"id": "d1", "title": "Dict doc", "body": "from a dict"})
    assert eng.search("dict").total == 1
    assert delete_model(eng, "d1") is True
    eng.close()


def test_persistent_path(tmp_path):
    path = tmp_path / "search.sqlite3"
    eng = create_search_engine(path)
    eng.index("1", {"title": "Persisted"}, metadata={})
    eng.close()
    reopened = create_search_engine(path)
    assert reopened.search("persisted").ids == ["1"]
    reopened.close()
