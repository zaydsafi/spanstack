import json

from spanstack_cli import docsgen


def _fixture(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "# Home\n\nWelcome **here**. See [guide](guide.md) and "
        "[missing anchor](guide.md#nope).\n\n```python\nx = 1\n```\n"
    )
    (docs / "guide.md").write_text(
        "# Guide\n\n## Install\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
        "- one\n- two\n\n```python\ndef broken(:\n```\n"
    )
    pkgs = tmp_path / "packages" / "demo-pkg" / "src" / "demo_pkg"
    pkgs.mkdir(parents=True)
    (pkgs / "__init__.py").write_text(
        '"""Demo."""\n\n\ndef greet(name: str) -> str:\n'
        '    """Greet someone."""\n    return name\n\n\n'
        'class Greeter:\n    """A greeter."""\n\n'
        '    def hello(self) -> str:\n        """Say hello."""\n'
        '        return "hi"\n'
    )
    return docs, tmp_path / "packages"


def test_build_docs_and_link_check(tmp_path):
    docs, pkgs = _fixture(tmp_path)
    out = tmp_path / "site"
    result = docsgen.build_docs(docs, out, packages_dir=pkgs)
    assert "index.html" in result["pages"]
    assert result["api_pages"] == ["api/demo-pkg.html"]
    index = (out / "index.html").read_text()
    assert "#6366F1" not in index  # palette lives in CSS
    css = (out / "assets" / "style.css").read_text()
    for color in ("#6366F1", "#8B5CF6", "#06B6D4", "#101426"):
        assert color in css
    assert "theme-toggle" in index and "search" in index
    assert 'href="guide.html"' in index  # .md rewritten
    search = json.loads((out / "search-index.json").read_text())
    assert {p["url"] for p in search} >= {"index.html", "guide.html"}
    api = (out / "api" / "demo-pkg.html").read_text()
    assert "greet" in api and "Greet someone" in api
    broken = docsgen.check_links(out)
    assert len(broken) == 1 and broken[0]["problem"] == "anchor missing"


def test_markdown_subset_and_code_examples(tmp_path):
    html = docsgen.markdown_to_html("# T\n\n- a\n- b\n\n> quote\n")
    assert '<h1 id="t">T</h1>' in html and "<li>a</li>" in html
    assert "<blockquote>quote</blockquote>" in html
    docs, _ = _fixture(tmp_path)
    examples = docsgen.extract_code_examples(docs)
    assert len(examples) == 2
    problems = docsgen.check_code_examples(docs)
    assert len(problems) == 1 and "guide.md" in problems[0]["file"]


def test_api_reference_does_not_import(tmp_path):
    # Module that would explode on import must still parse fine.
    pkgs = tmp_path / "packages" / "boom" / "src" / "boom"
    pkgs.mkdir(parents=True)
    (pkgs / "__init__.py").write_text(
        'raise RuntimeError(\'imported!\')\n\n\ndef f() -> None:\n    """Eff."""\n'
    )
    ref = docsgen.api_reference(tmp_path / "packages")
    assert ref["boom"]["boom"][0]["name"] == "f"
