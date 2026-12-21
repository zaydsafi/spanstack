"""Semantic analysis + gradual type checking tests."""

from spanstack_language import check_source
from spanstack_language.ast_nodes import TypeExpr
from spanstack_language.typesys import (
    ANY,
    FLOAT,
    INT,
    NULL,
    STRING,
    Type,
    from_type_expr,
    is_assignable,
    list_of,
    unify,
)


def codes(source: str) -> list[str]:
    return [d.code for d in check_source(source)]


def assert_clean(source: str) -> None:
    diagnostics = check_source(source)
    assert diagnostics == [], [str(d) for d in diagnostics]


# -- typesys unit tests -------------------------------------------------------


def test_typesys_assignability() -> None:
    assert is_assignable(INT, FLOAT)  # widening
    assert not is_assignable(FLOAT, INT)
    assert is_assignable(ANY, INT) and is_assignable(INT, ANY)
    assert is_assignable(NULL, STRING.as_optional())
    assert is_assignable(STRING, STRING.as_optional())
    assert not is_assignable(STRING.as_optional(), STRING)
    assert not is_assignable(NULL, STRING)
    assert is_assignable(list_of(INT), list_of(FLOAT))  # covariant-ish
    assert not is_assignable(list_of(STRING), list_of(INT))


def test_typesys_display_and_unify() -> None:
    assert list_of(INT).display() == "List[Int]"
    assert STRING.as_optional().display() == "String?"
    assert unify(INT, FLOAT) == FLOAT
    assert unify(STRING, NULL) == STRING.as_optional()
    assert unify(INT, STRING) == ANY
    assert from_type_expr(None) == ANY
    assert from_type_expr(TypeExpr("Optional", [TypeExpr("Int")])) == INT.as_optional()
    assert from_type_expr(TypeExpr("List", [TypeExpr("Int")], optional=True)) == Type(
        "List", (INT,), True
    )


# -- semantic errors ------------------------------------------------------------


def test_undefined_name() -> None:
    assert "SS3001" in codes("print(nope)")


def test_bare_assignment_declares() -> None:
    assert_clean("x = 41\nprint(x + 1)")


def test_redeclaration_same_scope() -> None:
    assert "SS3002" in codes("let x = 1\nlet x = 2")
    assert "SS3002" in codes("function f() {}\nfunction f() {}")


def test_const_reassignment() -> None:
    assert "SS3003" in codes("const limit = 10\nlimit = 20")


def test_break_continue_outside_loop() -> None:
    assert "SS3004" in codes("break")
    assert "SS3004" in codes("function f() { continue }")


def test_return_outside_function() -> None:
    assert "SS3005" in codes("return 1")


def test_await_outside_async() -> None:
    assert "SS3006" in codes("async function g() { return 1 }\nfunction f() { return await g() }")
    # Top-level await is supported by the loader, so it is not an error.
    assert_clean("async function g() { return 1 }\nprint(await g())")


def test_duplicate_class_member() -> None:
    assert "SS3007" in codes("class A { x: Int = 1\n x: Int = 2 }")


def test_interface_incomplete() -> None:
    source = """
interface Shape { function area() -> Float }
class Square implements Shape {
  side: Float = 1.0
}
"""
    assert "SS3008" in codes(source)


def test_interface_complete_passes() -> None:
    assert_clean(
        """
interface Shape { function area() -> Float }
class Square implements Shape {
  side: Float = 1.0
  function area() -> Float { return this.side * this.side }
}
"""
    )


def test_private_access_outside_class() -> None:
    source = """
class Vault {
  private code: Int = 42
  function reveal() -> Int { return this.code }
}
let v = new Vault()
print(v.code)
"""
    assert "SS3010" in codes(source)
    assert_clean(source.replace("print(v.code)", "print(v.reveal())"))


def test_multiple_diagnostics_collected() -> None:
    found = codes('print(nope)\nbreak\nlet x: Int = "s"')
    assert "SS3001" in found and "SS3004" in found and "SS4001" in found


def test_syntax_error_is_diagnostic_not_raise() -> None:
    diagnostics = check_source("function broken( {")
    assert diagnostics
    assert all(d.severity == "error" for d in diagnostics)


# -- type errors ------------------------------------------------------------------


def test_assign_string_to_int_var() -> None:
    assert "SS4001" in codes('let x: Int = "hello"')
    assert "SS4001" in codes('let x: Int = 1\nx = "hello"')


def test_int_widens_to_float() -> None:
    assert_clean("let x: Float = 1\nprint(x)")


def test_argument_type_and_count() -> None:
    source = 'function f(a: Int) -> Int { return a }\nprint(f("s"))'
    assert "SS4001" in codes(source)
    source = "function f(a: Int) -> Int { return a }\nprint(f(1, 2))"
    assert "SS4002" in codes(source)
    source = "function f(a: Int, b: Int) -> Int { return a }\nprint(f(1))"
    assert "SS4002" in codes(source)


def test_return_type() -> None:
    assert "SS4001" in codes('function f() -> Int { return "s" }')


def test_unknown_type() -> None:
    assert "SS4006" in codes("let x: Banana = 1")
    # Response is only known when imported.
    assert "SS4006" in codes("let r: Response = null")
    assert_clean("from spanstack.http import Response\nlet r: Response? = null")


def test_optional_misuse() -> None:
    source = """
function shout(p: String?) -> String { return p.upper() }
"""
    assert "SS4007" in codes(source)


def test_optional_safe_access_and_narrowing() -> None:
    assert_clean(
        """
function shout(p: String?) -> String {
  if p != null { return p.upper() }
  return "none"
}
function maybe(p: String?) { return p?.upper() ?? "none" }
"""
    )


def test_condition_must_be_bool() -> None:
    assert "SS4005" in codes("if 1 { print(1) }")
    assert "SS4005" in codes('while "x" { break }')


def test_bool_operands() -> None:
    assert "SS4004" in codes("let ok = 1 && true")


def test_string_plus_int_is_error() -> None:
    assert "SS4004" in codes('let s = "a" + 1')


def test_constructor_argument_types() -> None:
    source = """
class User {
  name: String
  function init(name: String) { this.name = name }
}
let u = new User(42)
"""
    assert "SS4001" in codes(source)


# -- valid gradual programs ---------------------------------------------------------


def test_gradual_untyped_program_passes() -> None:
    assert_clean(
        """
function add(a, b) { return a + b }
let xs = [1, 2, 3]
let total = 0
for x in xs { total += x }
print(add(total, 1), xs[0])
"""
    )


def test_typed_collections() -> None:
    assert_clean(
        """
let xs: List[Int] = [1, 2, 3]
let scores: Dict[String, Int] = {ada: 10}
let first: Int = xs[0]
let score: Int = scores["ada"]
print(first, score)
"""
    )
    assert "SS4001" in codes('let xs: List[Int] = ["a"]')


def test_hoisting_and_recursion() -> None:
    assert_clean(
        """
print(fib(10))
function fib(n: Int) -> Int {
  if n < 2 { return n }
  return fib(n - 1) + fib(n - 2)
}
"""
    )


def test_class_field_and_method_types() -> None:
    assert_clean(
        """
class Counter {
  count: Int = 0
  function bump() { this.count += 1 }
  function value() -> Int { return this.count }
}
let c = new Counter()
c.bump()
let v: Int = c.value()
print(v)
"""
    )
    assert "SS4001" in codes(
        """
class Counter {
  count: Int = 0
  function value() -> Int { return this.count }
}
let c = new Counter()
let v: String = c.value()
"""
    )


def test_match_and_ternary_unify() -> None:
    assert_clean(
        """
function label(n: Int) -> String {
  return match n {
    0 => "zero",
    _ => "many"
  }
}
let s: String = true ? "a" : "b"
print(label(0), s)
"""
    )


def test_lambda_and_pattern_bindings() -> None:
    assert_clean(
        """
let double = fn(x: Int) => x * 2
let pair = [1, 2]
let text = match pair {
  [a, b] => "{a}-{b}",
  _ => "none"
}
print(double(2), text)
"""
    )
