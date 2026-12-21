# spanstack-wiki: pages, safe markdown, revisions, backlinks, TOC, search, roles.
from datetime import UTC, datetime

import pytest

from spanstack_wiki import (
    DuplicatePageError,
    InvalidPageError,
    PageNotFoundError,
    PermissionDeniedError,
    RevisionNotFoundError,
    Role,
    Wiki,
    extract_toc,
    extract_wikilinks,
    render_markdown,
    slugify,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def make_wiki():
    wiki = Wiki()
    wiki.create_page("Home Page", "# Welcome\nSee [[Guide]].", actor="ada", now=NOW)
    wiki.create_page("Guide", "Back to [[Home Page|home]].", actor="ada", now=NOW)
    return wiki


def test_create_and_get_page_slugified():
    wiki = make_wiki()
    page = wiki.get_page("home-page")
    assert page.title == "Home Page"
    assert page.revision == 1
    assert [p.slug for p in wiki.list_pages()] == ["guide", "home-page"]


def test_slugify_unicode_and_invalid():
    assert slugify("Café Über!") == "café-über"
    assert slugify("  A  B--C ") == "a-b-c"
    with pytest.raises(InvalidPageError):
        slugify("!!!")
    with pytest.raises(InvalidPageError):
        Wiki().create_page("T", slug="Bad Slug!")


def test_duplicate_and_missing_page():
    wiki = make_wiki()
    with pytest.raises(DuplicatePageError):
        wiki.create_page("Home Page", "again")
    with pytest.raises(PageNotFoundError):
        wiki.get_page("nope")


def test_empty_title_rejected():
    with pytest.raises(InvalidPageError):
        Wiki().create_page("   ", "body")


def test_render_headings_paragraph_emphasis_code():
    html = render_markdown("# Title\n\nSome **bold** and *italic* and `x<y`.\n\n## Sub")
    assert '<h1 id="title">Title</h1>' in html
    assert "<strong>bold</strong>" in html
    assert "<em>italic</em>" in html
    assert "<code>x&lt;y</code>" in html
    assert '<h2 id="sub">Sub</h2>' in html


def test_render_lists_quote_rule_and_fence():
    html = render_markdown(
        "- one\n- two\n\n1. first\n2. second\n\n> quoted\n\n---\n\n```\n<b>raw</b>\n```"
    )
    assert "<ul><li>one</li><li>two</li></ul>" in html
    assert "<ol><li>first</li><li>second</li></ol>" in html
    assert "<blockquote><p>quoted</p></blockquote>" in html
    assert "<hr>" in html
    assert "<pre><code>&lt;b&gt;raw&lt;/b&gt;</code></pre>" in html


def test_raw_html_is_escaped_xss():
    html = render_markdown("<script>alert(1)</script> <img src=x onerror=alert(1)>")
    assert "<script>" not in html
    assert "<img" not in html
    assert "&lt;script&gt;" in html


def test_dangerous_link_schemes_have_no_href():
    for url in ("javascript:alert(1)", "data:text/html;base64,PHNjcmlwdD4=", "vbscript:x"):
        html = render_markdown(f"[click]({url})")
        assert "href" not in html
        assert "click" in html


def test_safe_links_render_with_rel():
    html = render_markdown("[site](https://example.org) [mail](mailto:a@b.c) [rel](/docs)")
    assert '<a href="https://example.org" rel="noopener noreferrer">site</a>' in html
    assert '<a href="mailto:a@b.c">mail</a>' in html
    assert '<a href="/docs">rel</a>' in html


def test_link_url_quote_breakout_escaped():
    html = render_markdown('[x](https://e.org/"onclick="alert(1))')
    assert 'onclick="alert' not in html


def test_wikilinks_default_and_label():
    html = render_markdown("See [[Guide]] and [[Home Page|home]].")
    assert '<a class="wikilink" href="/wiki/guide">Guide</a>' in html
    assert '<a class="wikilink" href="/wiki/home-page">home</a>' in html


def test_wikilink_missing_page_span_via_render_page():
    wiki = make_wiki()
    wiki.update_page("guide", body="Go [[Nowhere]] and [[Home Page]].", now=NOW)
    html = wiki.render_page("guide")
    assert '<span class="wikilink-missing">Nowhere</span>' in html
    assert 'href="/wiki/home-page"' in html


def test_extract_wikilinks_ignores_code():
    body = "[[A]] `[[B]]`\n```\n[[C]]\n```\n[[A]] [[D E]]"
    assert extract_wikilinks(body) == ["a", "d-e"]


def test_backlinks_and_broken_links():
    wiki = make_wiki()
    assert wiki.backlinks("home-page") == ["guide"]
    assert wiki.backlinks("guide") == ["home-page"]
    assert wiki.broken_links() == {}
    wiki.update_page("guide", body="[[Ghost]]", now=NOW)
    assert wiki.backlinks("home-page") == []
    assert wiki.backlinks("ghost") == ["guide"]
    assert wiki.broken_links() == {"guide": ["ghost"]}


def test_toc_extraction_dedup_anchors_ignores_fence():
    body = "# Intro\ntext\n## Setup\n```\n# Not A Heading\n```\n## Setup\n### Deep **Dive**"
    toc = extract_toc(body)
    assert [(t.level, t.text, t.anchor) for t in toc] == [
        (1, "Intro", "intro"),
        (2, "Setup", "setup"),
        (2, "Setup", "setup-2"),
        (3, "Deep Dive", "deep-dive"),
    ]


def test_wiki_toc_method():
    assert [t.text for t in make_wiki().toc("home-page")] == ["Welcome"]


def test_search_ranking_title_beats_body():
    wiki = Wiki()
    wiki.create_page("Python Guide", "snakes", now=NOW)
    wiki.create_page("Animals", "python python python", now=NOW)
    wiki.create_page("Other", "nothing here", now=NOW)
    results = wiki.search("python")
    assert [r.slug for r in results] == ["python-guide", "animals"]
    assert results[0].score == 5
    assert results[1].score == 3
    assert "python" in results[1].snippet


def test_search_phrase_bonus_and_empty_query():
    wiki = Wiki()
    wiki.create_page("A", "the quick brown fox", now=NOW)
    wiki.create_page("B", "quick red brown", now=NOW)
    assert wiki.search("quick brown")[0].slug == "a"
    assert wiki.search("   ") == []
    assert wiki.search("absent") == []


def test_revisions_history_diff_restore():
    wiki = make_wiki()
    wiki.update_page("guide", body="line one\nline two", actor="bob", now=NOW)
    wiki.update_page("guide", body="line one\nline 2 changed", actor="bob", now=NOW)
    history = wiki.history("guide")
    assert [r.number for r in history] == [1, 2, 3]
    assert history[1].actor == "bob" and history[1].action == "update"
    diff = wiki.diff("guide", 2, 3)
    assert "-line two" in diff and "+line 2 changed" in diff
    restored = wiki.restore("guide", 2, actor="ada", now=NOW)
    assert restored.body == "line one\nline two"
    assert restored.revision == 4
    assert wiki.history("guide")[-1].action == "restore"
    with pytest.raises(RevisionNotFoundError):
        wiki.get_revision("guide", 99)


def test_external_revision_store_hook():
    calls = []

    class FakeStore:
        def record(self, entity_type, entity_id, data, actor=None):
            calls.append((entity_type, entity_id, data, actor))

    wiki = Wiki(revision_store=FakeStore())
    wiki.create_page("Home", "v1", actor="ada", now=NOW)
    wiki.update_page("home", body="v2", actor="bob", now=NOW)
    assert calls == [
        ("wiki_page", "home", {"title": "Home", "body": "v1"}, "ada"),
        ("wiki_page", "home", {"title": "Home", "body": "v2"}, "bob"),
    ]


def test_external_hook_without_actor_kwarg():
    calls = []

    class BareStore:
        def record(self, entity_type, entity_id, data):
            calls.append((entity_type, entity_id, data))

    Wiki(revision_store=BareStore()).create_page("Home", "v1", now=NOW)
    assert calls == [("wiki_page", "home", {"title": "Home", "body": "v1"})]


def test_viewer_cannot_create_or_edit():
    wiki = make_wiki()
    with pytest.raises(PermissionDeniedError):
        wiki.create_page("New", role=Role.VIEWER)
    with pytest.raises(PermissionDeniedError):
        wiki.update_page("guide", body="x", role="viewer")
    assert wiki.get_page("guide", role=Role.VIEWER).slug == "guide"


def test_editor_cannot_delete_lock_or_protect():
    wiki = make_wiki()
    for action in (
        lambda: wiki.delete_page("guide", role=Role.EDITOR),
        lambda: wiki.set_locked("guide", True, role=Role.EDITOR),
        lambda: wiki.set_protected("guide", True, role=Role.EDITOR),
    ):
        with pytest.raises(PermissionDeniedError):
            action()
    assert wiki.delete_page("guide", role=Role.ADMIN).slug == "guide"
    with pytest.raises(PageNotFoundError):
        wiki.get_page("guide")


def test_protected_page_admin_only_edit():
    wiki = make_wiki()
    wiki.set_protected("guide", True, role=Role.ADMIN)
    with pytest.raises(PermissionDeniedError):
        wiki.update_page("guide", body="x", role=Role.EDITOR)
    assert wiki.update_page("guide", body="admin edit", role=Role.ADMIN).body == "admin edit"
    wiki.set_protected("guide", False, role=Role.ADMIN)
    assert wiki.update_page("guide", body="editor again", role=Role.EDITOR).body == "editor again"


def test_locked_page_nobody_edits_until_unlocked():
    wiki = make_wiki()
    wiki.set_locked("guide", True, role=Role.ADMIN)
    for role in (Role.EDITOR, Role.ADMIN):
        with pytest.raises(PermissionDeniedError):
            wiki.update_page("guide", body="x", role=role)
        with pytest.raises(PermissionDeniedError):
            wiki.restore("guide", 1, role=role)
    wiki.set_locked("guide", False, role=Role.ADMIN)
    assert wiki.update_page("guide", body="free", role=Role.EDITOR).body == "free"


def test_unknown_role_rejected():
    with pytest.raises(InvalidPageError):
        make_wiki().get_page("guide", role="superuser")


def test_naive_now_rejected():
    with pytest.raises(InvalidPageError):
        Wiki().create_page("Home", now=datetime(2026, 1, 1))


def test_page_to_dict_roundtrip_fields():
    data = make_wiki().get_page("guide").to_dict()
    assert data["slug"] == "guide" and data["created_at"] == NOW.isoformat()
    assert data["locked"] is False and data["protected"] is False
