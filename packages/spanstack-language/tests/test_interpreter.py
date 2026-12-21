"""Interpreter tests: run Spanstack source and check stdout / namespace."""

import pytest
from spanstack_language import SpanstackRuntimeError, run_file, run_source


def out(capsys, source: str, **kwargs) -> str:
    run_source(source, **kwargs)
    return capsys.readouterr().out


def test_fib_typed(capsys) -> None:
    source = """
function fib(n: Int) -> Int {
  if n < 2 { return n }
  return fib(n - 1) + fib(n - 2)
}
print(fib(15))
"""
    assert out(capsys, source) == "610\n"


def test_closures_counter(capsys) -> None:
    source = """
function make_counter() {
  let count = 0
  return fn() => { count += 1; return count }
}
let c = make_counter()
print(c(), c(), c())
let add = fn(a) => fn(b) => a + b
print(add(2)(3))
"""
    assert out(capsys, source) == "1 2 3\n5\n"


def test_classes_inheritance_super(capsys) -> None:
    source = """
class Animal {
  name: String
  function init(name: String) { this.name = name }
  function speak() -> String { return "{this.name} makes a sound" }
}
class Dog extends Animal {
  function init(name: String) { super.init(name) }
  function speak() -> String { return "{this.name} barks" }
  function describe() -> String { return super.speak() }
}
let d = new Dog("Rex")
print(d.speak())
print(d.describe())
print(d)
"""
    assert out(capsys, source) == 'Rex barks\nRex makes a sound\nDog(name="Rex")\n'


def test_private_enforced_at_runtime(capsys) -> None:
    source = """
class Vault {
  private code: Int = 42
  function reveal() -> Int { return this.code }
}
let v = new Vault()
print(v.reveal())
"""
    assert out(capsys, source) == "42\n"
    with pytest.raises(SpanstackRuntimeError, match="private"):
        run_source(source + "\nprint(v.code)")


def test_static_members(capsys) -> None:
    source = """
class Counter {
  static total: Int = 0
  count: Int = 0
  static function make() { return new Counter() }
  function bump() { this.count += 1 }
}
let c = Counter.make()
c.bump()
c.bump()
print(c.count, Counter.total)
"""
    assert out(capsys, source) == "2 0\n"


def test_struct_and_enum(capsys) -> None:
    source = """
struct Point {
  x: Int
  y: Int = 0
}
enum Color { Red, Green = 5, Blue }
let p = Point(1, 2)
print(p, p == Point(1, 2), p == Point(9, 9), Point(3))
print(Color.Red, Color.Green.value, Color.Blue.value, Color.Red == Color.Red)
"""
    assert out(capsys, source) == (
        "Point(x=1, y=2) true false Point(x=3, y=0)\nColor.Red 5 6 true\n"
    )


def test_trait_mixed_in(capsys) -> None:
    source = """
trait Greeter {
  function hello() -> String { return "hi {this.name}" }
}
class Person extends Greeter {
  name: String
  function init(name: String) { this.name = name }
}
print(new Person("Ada").hello())
"""
    assert out(capsys, source) == "hi Ada\n"


def test_decorators_function_and_class(capsys) -> None:
    source = """
function logged(f) {
  return fn(x) => f(x) + 1
}
@logged
function inc(x: Int) -> Int { return x + 1 }
function tag(cls) { return cls }
@tag
class Box {
  value: Int = 7
}
print(inc(10), new Box().value)
"""
    assert out(capsys, source) == "12 7\n"


def test_match_patterns_and_guards(capsys) -> None:
    source = """
enum Color { Red, Green }
function describe(x) {
  return match x {
    0 => "zero",
    1 | 2 => "small",
    [a, b] => "pair {a} {b}",
    Color.Red => "red",
    n if type_of(n) == "Int" && n > 100 => "big {n}",
    _ => "other"
  }
}
print(describe(0), describe(2), describe([3, 4]))
print(describe(Color.Red), describe(500), describe("s"))
"""
    assert out(capsys, source) == "zero small pair 3 4\nred big 500 other\n"


def test_exceptions_typed_catch_and_finally(capsys) -> None:
    source = """
class MyError {
  message: String
  function init(m: String) { this.message = m }
}
try {
  throw new MyError("boom")
} catch (e: MyError) {
  print("caught {e.message}")
} finally {
  print("finally")
}
try {
  throw 42
} catch (e: Int) {
  print("int {e}")
}
function early() {
  try { return 1 } finally { print("cleanup") }
}
print(early())
"""
    assert out(capsys, source) == "caught boom\nfinally\nint 42\ncleanup\n1\n"


def test_async_await_and_gather(capsys) -> None:
    source = """
import spanstack.time
async function work(n: Int) -> Int {
  await time.sleep(0.001)
  return n * n
}
async function main_async() {
  let single = await work(5)
  let results = await gather(work(2), work(3))
  print(single, results)
}
await main_async()
"""
    assert out(capsys, source) == "25 [4, 9]\n"


def test_collections_and_lambdas(capsys) -> None:
    source = """
let xs = [3, 1, 2]
xs.append(4)
let doubled = []
for x in xs { doubled.append(x * 2) }
let d = {a: 1, b: 2}
d.c = 3
d["d"] = 4
print(xs, doubled, len(xs), d.a, d["d"], d.get("zz", -1))
let total = 0
for k in d { total += d[k] }
print(total)
print("hello".upper(), "a,b".split(","), "-".join(["x", "y"]))
let apply = fn(f, v) => f(v)
print(apply(fn(n) => n + 100, 1))
"""
    assert out(capsys, source) == (
        '[3, 1, 2, 4] [6, 2, 4, 8] 4 1 4 -1\n10\nHELLO ["a", "b"] x-y\n101\n'
    )


def test_interpolation_and_display(capsys) -> None:
    source = """
let name = "Ada"
print("hi {name}, sum={1 + 2}, ok={true}, none={null}")
print(true, false, null, [1, "two"], {k: "v"})
print(str(42), int("7"), float(1), bool("false"), type_of(1), type_of("s"))
"""
    assert out(capsys, source) == (
        "hi Ada, sum=3, ok=true, none=null\n"
        'true false null [1, "two"] {"k": "v"}\n'
        "42 7 1.0 false Int String\n"
    )


def test_operators_range_optional_coalesce(capsys) -> None:
    source = """
print(2 ** 3, 7 // 2, 7 % 3, 10 / 4)
print(1..4, len(1..10))
let sum = 0
for i in 1..5 { sum += i }
print(sum)
let maybe = null
print(maybe?.foo, maybe ?? "fallback")
let present = {foo: "bar"}
print(present?.foo ?? "fallback")
print("a" in "abc", 3 in [1, 3], not false, true and false, true or false)
let a = [1]
let b = a
print(a is b, [1] is [1], 1 is 1)
print(true ? "yes" : "no")
"""
    assert out(capsys, source) == (
        "8 3 1 2.5\n[1, 2, 3, 4] 10\n15\nnull fallback\nbar\n"
        "true true true false true\ntrue false true\nyes\n"
    )


def test_kwargs_defaults_variadic(capsys) -> None:
    source = """
function greet(name: String, punct: String = "!", ...rest) -> String {
  return "hi {name}{punct} extra={len(rest)}"
}
print(greet("Ada"))
print(greet("Bo", punct = "?"))
print(greet("Cy", "!", 1, 2))
"""
    assert out(capsys, source) == "hi Ada! extra=0\nhi Bo? extra=0\nhi Cy! extra=2\n"


def test_loops_break_continue(capsys) -> None:
    source = """
let seen = []
let i = 0
while true {
  i += 1
  if i == 3 { continue }
  if i > 5 { break }
  seen.append(i)
}
print(seen)
for ch in "ab" { print(ch) }
"""
    assert out(capsys, source) == "[1, 2, 4, 5]\na\nb\n"


def test_stdlib_modules(capsys) -> None:
    source = """
import spanstack.math
import spanstack.json
import spanstack.random
from spanstack.string import upper, trim
print(math.sqrt(16.0), math.floor(2.7), math.max(1, 9, 3))
let data = json.parse('{"a": [1, 2]}')
print(data.a, json.stringify({x: 1}))
random.seed(7)
let roll = random.randint(1, 100)
print(roll >= 1 && roll <= 100, upper(trim(" hi ")))
"""
    assert out(capsys, source) == '4.0 2 9\n[1, 2] {"x": 1}\ntrue HI\n'


def test_stdlib_http_response(capsys) -> None:
    source = """
import spanstack.http
let r = http.Response.json({ok: true})
print(r.status_code)
print(http.Response.notFound().status_code)
print(http.Response.text("hello").status_code)
"""
    assert out(capsys, source) == "200\n404\n200\n"


def test_filesystem_module_import(capsys, tmp_path) -> None:
    package = tmp_path / "lib"
    package.mkdir()
    (package / "mathx.spans").write_text(
        "function double(n: Int) -> Int { return n * 2 }\nlet factor = 10\n"
    )
    source = """
import lib.mathx
from lib.mathx import double
print(mathx.factor, double(21))
"""
    result = out(capsys, source, filename=str(tmp_path / "main.spans"))
    assert result == "10 42\n"


def test_circular_import_detected(tmp_path) -> None:
    (tmp_path / "a.spans").write_text("import b\nlet x = 1\n")
    (tmp_path / "b.spans").write_text("import a\nlet y = 2\n")
    with pytest.raises(SpanstackRuntimeError, match="circular"):
        run_file(tmp_path / "a.spans")


def test_recursion_limit_error() -> None:
    source = """
function boom(n: Int) -> Int { return boom(n + 1) }
print(boom(0))
"""
    with pytest.raises(SpanstackRuntimeError, match="recursion limit") as excinfo:
        run_source(source)
    assert "boom" in str(excinfo.value)


def test_args_builtin_and_main(capsys, tmp_path) -> None:
    assert out(capsys, "print(args)", args=["one", "two"]) == '["one", "two"]\n'
    script = tmp_path / "app.spans"
    script.write_text('function main() { print("main {args[0]}") }\nprint("top")\n')
    run_file(script, args=["go"])
    assert capsys.readouterr().out == "top\nmain go\n"


def test_assert_failure_catchable(capsys) -> None:
    source = """
try {
  assert(false, "nope")
} catch (e: AssertionError) {
  print(e.type, e.message)
}
"""
    assert out(capsys, source) == "AssertionError assertion failed: nope\n"


def test_uncaught_throw_is_runtime_error() -> None:
    with pytest.raises(SpanstackRuntimeError, match="uncaught throw"):
        run_source('throw "lost"')


def test_stdlib_ai_module_local_provider(capsys, monkeypatch) -> None:
    # spanstack.ai (Milestone 6): lazy bridge to spanstack-ai; local provider is
    # the deterministic offline default — no network, no key.
    monkeypatch.delenv("SPANSTACK_AI_PROVIDER", raising=False)
    monkeypatch.delenv("SPANSTACK_AI_MODEL", raising=False)
    source = """
import spanstack.ai
from spanstack.ai import chat, embed
print(ai.chat("hello"))
print(chat("again"))
print(len(embed("hello world")))
print("local" in ai.providers())
"""
    out_text = out(capsys, source)
    assert "not a real model" in out_text
    assert "Echo: hello" in out_text and "Echo: again" in out_text
    assert "\n256\ntrue\n" in out_text


def test_stdlib_data_module(capsys) -> None:
    # spanstack.data (Milestone 9): lazy bridge to spanstack-data.
    pytest.importorskip("spanstack_data")
    source = """
import spanstack.data
from spanstack.data import chart, describe, load_csv, report, table
let sales = table([
    {"region": "North", "revenue": 100},
    {"region": "South", "revenue": 200},
    {"region": "North", "revenue": 300}
])
print(len(sales.rows))
print(len(describe(sales)) > 0)
print(len(data.group_by(sales, ["region"], {"revenue": "sum"})))
print(len(load_csv("region,revenue\\nNorth,100\\n").rows))
print("<svg" in chart(sales, "bar", "region", "revenue", "Revenue"))
print("Sales" in report("Sales", sales))
"""
    out_text = out(capsys, source)
    assert out_text == "3\ntrue\n2\n1\ntrue\ntrue\n"
