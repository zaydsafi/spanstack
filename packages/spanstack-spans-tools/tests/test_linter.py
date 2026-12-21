# spanstack-spans-tools: linter rules, seeded issues.
from spanstack_spans_tools import lint_source

CLEAN = """module demo

import python:math

// Adds one.
function add_one(value: Int) -> Int {
    let result = value + 1
    print(math.sqrt(4))
    return result
}
"""


def codes(source, **kwargs):
    return [issue.code for issue in lint_source(source, **kwargs)]


def test_clean_source_has_no_issues():
    assert lint_source(CLEAN, filename="demo.spans") == []


def test_trailing_whitespace_long_line_tabs_and_final_newline():
    source = "function f() -> Int {\n\treturn 1   \n}"
    found = codes(source)
    assert "ST001" in found  # trailing whitespace
    assert "ST008" in found  # tab indentation
    assert "ST009" in found  # missing final newline
    long_line = 'let x = "' + "a" * 120 + '"\n'
    assert "ST002" in codes(long_line)
    assert "ST002" not in codes(long_line, max_line_length=200)


def test_todo_comment_but_not_in_string():
    source = '// TODO: fix this\nfunction f() -> String {\n    return "TODO in a string"\n}\n'
    issues = [i for i in lint_source(source) if i.code == "ST003"]
    assert len(issues) == 1
    assert issues[0].line == 1
    assert "TODO" in issues[0].message


def test_naming_conventions():
    source = """class bad_class {
    BadField: Int
}
function BadFunction(BadParam: Int) -> Int {
    const lower_const = 1
    let BadVar = lower_const
    return BadVar + BadParam
}
enum color {
    red
}
"""
    messages = [i.message for i in lint_source(source) if i.code == "ST004"]
    assert any("bad_class" in m and "PascalCase" in m for m in messages)
    assert any("BadField" in m for m in messages)
    assert any("BadFunction" in m and "snake_case" in m for m in messages)
    assert any("BadParam" in m for m in messages)
    assert any("lower_const" in m and "UPPER_SNAKE_CASE" in m for m in messages)
    assert any("BadVar" in m for m in messages)
    assert any("color" in m for m in messages)
    assert any("red" in m for m in messages)


def test_unused_import_and_used_import():
    source = """module demo
import spanstack.ai
from spanstack.http import Response
import python:math

function main() {
    print(math.sqrt(9))
}
"""
    unused = [i.message for i in lint_source(source) if i.code == "ST005"]
    assert unused == ["unused import 'ai'", "unused import 'Response'"]


def test_unused_variable_and_loop_variable():
    source = """function main() {
    let unused_var = 1
    let _ignored = 2
    let used = 3
    print(used)
    for item in [1, 2] {
        print(used)
    }
    for shown in [1, 2] {
        print(shown)
    }
}
"""
    unused = [i.message for i in lint_source(source) if i.code == "ST006"]
    assert "unused variable 'unused_var'" in unused
    assert "unused loop variable 'item'" in unused
    assert not any("_ignored" in m or "'used'" in m for m in unused)


def test_missing_type_hints():
    source = """function untyped(value) {
    return value
}
function typed(value: Int) -> Int {
    return value
}
function main() {
    print(typed(1))
}
"""
    issues = [i for i in lint_source(source) if i.code == "ST007"]
    assert len(issues) == 1
    assert "untyped" in issues[0].message
    assert "value" in issues[0].message


def test_syntax_error_reported_and_line_rules_still_run():
    source = "function broken( {\n    return 1   \n}\n"
    issues = lint_source(source, filename="broken.spans")
    assert any(i.code == "ST000" and i.severity == "error" for i in issues)
    assert any(i.code == "ST001" for i in issues)
    assert str(issues[0]).startswith("broken.spans:")


def test_disabled_rules_and_sorting():
    source = "// FIXME later\nfunction BadName() {\n    return 1\n}\n"
    assert "ST003" in codes(source)
    assert "ST003" not in codes(source, disabled={"ST003"})
    issues = lint_source(source)
    assert issues == sorted(issues, key=lambda i: (i.line, i.col, i.code))
