# Editor services: diagnostics, symbols, completion, hover, definition, format.
from spanstack_studio import Workspace
from spanstack_studio.editor import (
    completions_for,
    definition_for,
    detect_language,
    diagnostics_for,
    format_content,
    hover_for,
    symbols_for,
)

SPANSTACK_SOURCE = """class Greeter {
    name: String
    function greet() -> String { return "hi {this.name}" }
}
function make_greeter() {
    return new Greeter()
}
let instance = make_greeter()
"""


def test_detect_language():
    assert detect_language("a.spans") == "spanstack"
    assert detect_language("a.py") == "python"
    assert detect_language("Dockerfile") == "dockerfile"
    assert detect_language("a.unknownext") == "plaintext"


def test_diagnostics_broken_spanstack_python_json_toml():
    spanstack = diagnostics_for("a.spans", 'let x: Int = "nope"\nprint(undefined_name)\n')
    assert [d["code"] for d in spanstack] == ["SS4001", "SS3001"]
    assert spanstack[0]["line"] == 1 and spanstack[0]["source"] == "spanstack"

    python = diagnostics_for("a.py", "def broken(:\n")
    assert python[0]["severity"] == "error"
    assert python[0]["source"] == "python"
    assert python[0]["line"] == 1

    json_diags = diagnostics_for("a.json", '{"a": }')
    assert json_diags[0]["source"] == "json" and json_diags[0]["line"] == 1

    toml_diags = diagnostics_for("a.toml", "a = [1,\n")
    assert toml_diags and toml_diags[0]["source"] == "toml"

    assert diagnostics_for("a.spans", "let x = 1\nprint(x)\n") == []
    assert diagnostics_for("a.json", '{"a": 1}') == []


def test_symbols_spanstack_and_python():
    symbols = symbols_for("a.spans", SPANSTACK_SOURCE)
    by_name = {s["name"]: s for s in symbols}
    assert by_name["Greeter"]["kind"] == "class"
    assert by_name["greet"]["kind"] == "method"
    assert by_name["greet"]["container"] == "Greeter"
    assert by_name["name"]["kind"] == "field"
    assert by_name["make_greeter"]["kind"] == "function"
    assert by_name["instance"]["kind"] == "variable"

    python = symbols_for("a.py", "class A:\n    def m(self):\n        pass\n\ndef f():\n    pass\n")
    kinds = {s["name"]: s["kind"] for s in python}
    assert kinds == {"A": "class", "m": "method", "f": "function"}


def test_completion_hover_definition(tmp_path):
    (tmp_path / "lib.spans").write_text("function helper() {\n    return 1\n}\n", encoding="utf-8")
    workspace = Workspace(tmp_path)
    content = "let value = hel"
    items = completions_for("main.spans", content, 1, len(content) + 1, workspace=workspace)
    labels = {item["label"] for item in items}
    assert "helper" in labels

    keyword_items = completions_for("main.spans", "fun", 1, 4)
    assert "function" in {item["label"] for item in keyword_items}
    member_items = completions_for("main.spans", "import spanstack.ma", 1, 20)
    assert "math" in {item["label"] for item in member_items}
    stdlib_items = completions_for("main.spans", "let r = math.sq", 1, 16)
    assert "sqrt" in {item["label"] for item in stdlib_items}

    assert "function" in hover_for("main.spans", "function main() {}", 1, 3)
    assert "print" in hover_for("main.spans", "print(1)", 1, 3)
    assert hover_for("main.spans", "zzz_unknown", 1, 3) is None

    locations = definition_for("main.spans", "let v = helper()", 1, 10, workspace=workspace)
    assert locations == [{"path": "lib.spans", "line": 1, "column": 1}]


def test_format_python_json_and_basic():
    formatted, changed = format_content("a.json", '{"a":1}')
    assert changed and formatted == '{\n  "a": 1\n}\n'
    formatted, changed = format_content("a.spans", "let x = 1   \n\n\n")
    assert changed and formatted == "let x = 1\n"
    formatted, changed = format_content("a.py", "x=1\n")
    assert "x" in formatted  # ruff format when available, basic otherwise
    formatted, changed = format_content("a.txt", "already fine\n")
    assert not changed
