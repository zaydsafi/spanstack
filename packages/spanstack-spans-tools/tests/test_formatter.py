# spanstack-spans-tools: formatter spacing/indent/idempotency.
from pathlib import Path

import pytest
from spanstack_language import parse
from spanstack_spans_tools import FormatError, format_source, is_formatted

EXAMPLES = Path(__file__).resolve().parents[3] / "examples" / "language"


def test_expands_block_and_normalizes_spacing():
    source = "function main(){print( 1+2 )}\n"
    assert format_source(source) == ("function main() {\n    print(1 + 2)\n}\n")


def test_reindents_nested_blocks():
    source = (
        "class Person {\n"
        "name: String\n"
        "function greet() -> String {\n"
        "if true {\n"
        "return this.name\n"
        "}\n"
        'return "anon"\n'
        "}\n"
        "}\n"
    )
    formatted = format_source(source)
    assert "    name: String\n" in formatted
    assert "        if true {\n            return this.name\n        }\n" in formatted
    assert is_formatted(formatted)


def test_dicts_lists_and_ranges_stay_inline():
    source = (
        "function f() {\n"
        'let user={"name":"Ada","tags":[1,2,3]}\n'
        "for i in 0..10 {\n"
        "print(user.tags[i])\n"
        "}\n"
        "}\n"
    )
    formatted = format_source(source)
    assert 'let user = {"name": "Ada", "tags": [1, 2, 3]}' in formatted
    assert "for i in 0..10 {" in formatted


def test_types_ternary_optional_and_python_import():
    source = "import python:math\nfunction f(x:Int?)->Int{\nlet y=x??0\nreturn y>0?y:-y\n}\n"
    formatted = format_source(source)
    assert "import python:math\n" in formatted
    assert "function f(x: Int?) -> Int {" in formatted
    assert "let y = x ?? 0" in formatted
    assert "return y > 0 ? y : -y" in formatted


def test_comments_and_strings_preserved():
    source = (
        "// leading\n"
        "function main() { // trailing\n"
        'print("keep  spaces {1 + 2}") # note\n'
        "/* block */ print('single')\n"
        "}\n"
    )
    formatted = format_source(source)
    assert "// leading\n" in formatted
    assert "function main() {  // trailing\n" in formatted
    assert 'print("keep  spaces {1 + 2}")  # note' in formatted
    assert "/* block */ print('single')" in formatted
    assert format_source(formatted) == formatted


def test_match_try_else_joining():
    source = (
        "function describe(value) -> String {\n"
        "return match value {\n"
        '0=>"zero",\n'
        '_=>"other"\n'
        "}\n"
        "}\n"
        "function f() {\n"
        "try {\n"
        "print(1)\n"
        "}\n"
        "catch (e) {\n"
        "print(e)\n"
        "}\n"
        "if true {\n"
        "print(2)\n"
        "}\n"
        "else {\n"
        "print(3)\n"
        "}\n"
        "}\n"
    )
    formatted = format_source(source)
    assert '0 => "zero",' in formatted
    assert "} catch (e) {" in formatted
    assert "} else {" in formatted
    parse(formatted)


def test_blank_lines_collapse_and_final_newline():
    source = "\n\nfunction f() {\n\n\nprint(1)   \n\n\n}\n\n\n"
    assert format_source(source) == "function f() {\n    print(1)\n}\n"
    assert format_source("") == ""
    assert format_source("  \n\n") == ""


def test_semicolons_split_statements():
    source = "function f() { print(1); print(2) }\n"
    assert format_source(source) == ("function f() {\n    print(1);\n    print(2)\n}\n")


def test_lambda_block_vs_dict_and_decorators():
    source = (
        '@route("/users")\n'
        "function f() {\n"
        "let block = fn(x) => { return x + 1 }\n"
        "let pair = fn(x) => [x, x]\n"
        "}\n"
    )
    formatted = format_source(source)
    assert '@route("/users")\nfunction f() {' in formatted
    assert "let block = fn(x) => {\n        return x + 1\n    }" in formatted
    assert format_source(formatted) == formatted


def test_custom_indent_and_lexical_error():
    assert format_source("function f() { print(1) }\n", indent=2) == (
        "function f() {\n  print(1)\n}\n"
    )
    with pytest.raises(FormatError):
        format_source('function f() { print("unterminated) }\n')
    with pytest.raises(ValueError):
        format_source("let x = 1\n", indent=0)


IDEMPOTENT_SAMPLES = [
    ("module a.b\n\nimport python:math\n\nfunction f(x: Int) -> Int {\n    return x * x\n}\n"),
    (
        'function f() {\n    let xs = [\n        {"a": 1},\n'
        '        {"a": 2}\n    ]\n    print(xs)\n}\n'
    ),
    "enum Color {\n    Red\n    Blue = 10\n}\n",
    ("function f() {\n    let q = 7 // 2\n    let u = user?.name\n    return q\n}\n"),
    "const MAX = 100\nlet x = -1\nlet ok = !false\n",
]


@pytest.mark.parametrize("source", IDEMPOTENT_SAMPLES)
def test_idempotent_samples(source):
    once = format_source(source)
    assert format_source(once) == once
    parse(once)


def test_examples_format_idempotently_and_parse():
    files = sorted(EXAMPLES.rglob("*.spans"))
    if not files:
        pytest.skip("examples/language not present")
    for path in files:
        source = path.read_text(encoding="utf-8")
        formatted = format_source(source, filename=str(path))
        assert format_source(formatted) == formatted, path
        parse(formatted, str(path))  # formatting never breaks the program
        # The shipped examples are already in formatted style.
        assert formatted == source, path
