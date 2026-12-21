# spanstack-spans-tools: doc generator signatures + comments.
import pytest
from spanstack_language.diagnostics import SpanstackSyntaxError
from spanstack_spans_tools import extract_symbols, generate_docs, generate_project_docs

SOURCE = """// Greeter module docs.
// Second line.
module examples.greeter

import spanstack.http
from spanstack.ai import chat as talk

const MAX_GREETINGS = 100

// Greets a person by name.
// Always polite and kind.
function greet(name: String, punct: String = "!") -> String {
    return "Hello, {name}{punct}"
}

interface Greeter {
    // Say hello.
    function greet() -> String
}

// A person.
class Person extends Loud implements Greeter {
    name: String
    private secret: String = "hidden"

    // Create a person.
    function init(name: String) {
        this.name = name
    }

    async function greet() -> String {
        return "hi"
    }
}

enum Color {
    Red
    Blue = 10
}
"""


def test_generate_docs_structure_and_intro():
    markdown = generate_docs(SOURCE, filename="greeter.spans")
    assert markdown.startswith("# examples.greeter\n")
    assert "Greeter module docs.\nSecond line." in markdown
    assert "## Imports" in markdown
    assert "- `import spanstack.http`" in markdown
    assert "- `from spanstack.ai import chat as talk`" in markdown


def test_generate_docs_signatures_and_comments():
    markdown = generate_docs(SOURCE)
    assert 'function greet(name: String, punct: String = "!") -> String' in markdown
    assert "Greets a person by name.\nAlways polite and kind." in markdown
    assert "const MAX_GREETINGS = 100" in markdown
    assert "interface Greeter" in markdown
    assert "Say hello." in markdown
    assert "class Person extends Loud implements Greeter" in markdown
    assert "async function greet() -> String" in markdown
    assert "Create a person." in markdown
    assert "enum Color" in markdown
    assert "Blue = 10" in markdown


def test_private_members_omitted_by_default():
    assert "secret" not in generate_docs(SOURCE)
    assert "secret" in generate_docs(SOURCE, include_private=True)


def test_extract_symbols_kinds_and_members():
    symbols = extract_symbols(SOURCE)
    by_name = {symbol.name: symbol for symbol in symbols}
    assert by_name["greet"].kind == "function"
    assert by_name["MAX_GREETINGS"].kind == "constant"
    person = by_name["Person"]
    assert person.kind == "class"
    assert [m.name for m in person.members] == ["name", "init", "greet"]
    assert by_name["Color"].members[1].signature == "Blue = 10"
    assert by_name["greet"].doc.startswith("Greets a person")


def test_generate_docs_title_fallback_and_empty():
    markdown = generate_docs("let x = 1\n", filename="thing.spans")
    assert markdown.startswith("# thing\n")
    assert "let x = 1" in markdown
    empty = generate_docs("// only a comment\n", filename="empty.spans")
    assert "_No public symbols._" in empty


def test_generate_project_docs_combines_files():
    combined = generate_project_docs(
        {
            "a.spans": "module a\n\nfunction one() -> Int {\n    return 1\n}\n",
            "b.spans": "module b\n\nfunction two() -> Int {\n    return 2\n}\n",
        }
    )
    assert "# a" in combined and "# b" in combined
    assert "\n---\n" in combined


def test_generate_docs_rejects_broken_source():
    with pytest.raises(SpanstackSyntaxError):
        generate_docs("function broken( {\n")
