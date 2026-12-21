"""@view sources are pages for spanstack_mvc.ViewEngine, not programs."""

from __future__ import annotations

import pytest
from spanstack_language import (
    SpanstackSyntaxError,
    check_source,
    compile_source,
    is_view_source,
    load_module,
    parse_source,
    run_file,
    run_source,
)

VIEW = '@view\n@extends("layouts/app")\n@section("content")<h1>{{ title }}</h1>@endsection\n'


def test_is_view_source_variants():
    assert is_view_source(VIEW)
    assert is_view_source("@view posts/index\n<p>hi</p>\n")
    assert is_view_source('\n\n  @view "posts/index"  \n<p>hi</p>\n')
    assert not is_view_source("function main() { print(1) }\n")
    assert not is_view_source("")
    assert not is_view_source("@viewport\n<p>hi</p>\n")
    assert not is_view_source("<p>@view</p>\n")


def test_check_source_skips_views():
    assert check_source(VIEW, "posts/index.spans") == []


def test_parse_compile_run_refuse_views_with_clear_message():
    for fn in (parse_source, compile_source, run_source):
        with pytest.raises(
            SpanstackSyntaxError, match=r"view file: render with spanstack_mvc\.ViewEngine"
        ):
            fn(VIEW, "posts/index.spans")


def test_load_module_and_run_file_refuse_views(tmp_path):
    path = tmp_path / "index.spans"
    path.write_text(VIEW, encoding="utf-8")
    with pytest.raises(SpanstackSyntaxError, match="view file"):
        load_module(path)
    with pytest.raises(SpanstackSyntaxError, match="view file"):
        run_file(path)
