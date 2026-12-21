"""@view sources: formatter/linter skip them, docgen notes the view."""

from __future__ import annotations

from spanstack_spans_tools import format_source, generate_docs, is_formatted, lint_source

VIEW = (
    "@view\n"
    '@extends("layouts/app")\n'
    '@section("title")Posts@endsection\n'
    '@section("content")\n'
    "@foreach(post in posts)<h2>{{ post.title }}</h2>@endforeach\n"
    '@include("partials/post_card")\n'
    '@component("alert", type="success")Saved.@endcomponent\n'
    "<form>@csrf</form>\n"
    "@endsection\n"
)


def test_format_source_returns_view_unchanged():
    assert format_source(VIEW) == VIEW
    assert is_formatted(VIEW)


def test_lint_source_skips_views():
    assert lint_source(VIEW, filename="posts/index.spans") == []


def test_generate_docs_notes_view_sections_and_directives():
    docs = generate_docs(VIEW, filename="posts/index.spans")
    assert docs.startswith("# index\n")
    assert "View (`.spans` page)" in docs
    assert "spanstack_mvc.ViewEngine" in docs
    assert "`layouts/app`" in docs
    assert "`title`" in docs and "`content`" in docs
    assert "`partials/post_card`" in docs
    assert "`alert`" in docs
    assert "`@foreach`" in docs and "`@csrf`" in docs
