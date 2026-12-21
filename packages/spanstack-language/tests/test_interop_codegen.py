"""Python interop (both directions) and codegen equivalence tests."""

import asyncio

import pytest
from spanstack_language import compile_source, load_module, run_source

HELPER_PY = """
class Greeter:
    def __init__(self, name):
        self.name = name

    def greet(self):
        return f"hello {self.name}"


async def fetch(n):
    return n + 1


def boom():
    raise ValueError("bad input")
"""


def out(capsys, source: str, **kwargs) -> str:
    run_source(source, **kwargs)
    return capsys.readouterr().out


# -- Python -> Spanstack -------------------------------------------------------------


def test_import_python_stdlib(capsys) -> None:
    source = """
import python:math
import python:json
print(math.floor(2.7), math.sqrt(9.0))
print(json.dumps({a: 1}))
let parsed = json.loads('{"b": 2}')
print(parsed["b"])
"""
    assert out(capsys, source) == '2 3.0\n{"a": 1}\n2\n'


def test_python_class_instantiation(capsys) -> None:
    source = """
from python:collections import OrderedDict
let d = OrderedDict()
d["x"] = 1
d["y"] = 2
print(d["x"], len(d), d.get("zz", -1))
"""
    assert out(capsys, source) == "1 2 -1\n"


def test_custom_python_module(capsys, tmp_path, monkeypatch) -> None:
    (tmp_path / "helpermod.py").write_text(HELPER_PY)
    monkeypatch.syspath_prepend(str(tmp_path))
    source = """
import python:helpermod
let g = helpermod.Greeter("Ada")
print(g.greet(), g.name)
print(await helpermod.fetch(41))
try {
  helpermod.boom()
} catch (e: ValueError) {
  print("caught", e.type, e.message)
}
"""
    assert out(capsys, source) == "hello Ada Ada\n42\ncaught ValueError bad input\n"


def test_py_alongside_spanstack(capsys, tmp_path, monkeypatch) -> None:
    (tmp_path / "helpermod.py").write_text(HELPER_PY)
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "lib.spans").write_text(
        "import python:helpermod\nfunction greet(name) { return helpermod.Greeter(name).greet() }\n"
    )
    source = 'import lib\nprint(lib.greet("Bo"))'
    result = out(capsys, source, filename=str(tmp_path / "main.spans"))
    assert result == "hello Bo\n"


# -- Spanstack -> Python ---------------------------------------------------------------


def test_spanstack_function_and_class_from_python(tmp_path, capsys) -> None:
    module_file = tmp_path / "lib.spans"
    module_file.write_text(
        """
function add(a: Int, b: Int) -> Int { return a + b }
async function fetch(n: Int) -> Int { return n + 1 }
class Counter {
  count: Int = 0
  function bump() { this.count += 1 }
  function value() -> Int { return this.count }
}
function main() { print("should not run on load") }
let answer = 42
"""
    )
    module = load_module(module_file)
    assert capsys.readouterr().out == ""  # load_module does not call main()
    assert module.add(2, 3) == 5
    assert module.answer == 42
    counter = module.Counter()
    counter.bump()
    counter.bump()
    assert counter.value() == 2
    assert counter.count == 2
    assert asyncio.run(module.fetch(41)) == 42


def test_sync_spanstack_function_inside_running_loop(tmp_path) -> None:
    module_file = tmp_path / "lib.spans"
    module_file.write_text("function add(a, b) { return a + b }\n")
    module = load_module(module_file)

    async def call_it() -> int:
        return module.add(20, 22)

    assert asyncio.run(call_it()) == 42


# -- codegen equivalence ---------------------------------------------------------------


EQUIVALENCE_PROGRAMS = {
    "fib": """
function fib(n: Int) -> Int {
  if n < 2 { return n }
  return fib(n - 1) + fib(n - 2)
}
for i in 0..7 { print(fib(i)) }
""",
    "classes": """
class Animal {
  name: String
  function init(name: String) { this.name = name }
  function speak() -> String { return "{this.name} makes a sound" }
}
class Dog extends Animal {
  function init(name: String) { super.init(name) }
  function speak() -> String { return "{this.name} barks" }
}
let d = new Dog("Rex")
print(d.speak(), d)
""",
    "struct_enum_match": """
struct Point {
  x: Int
  y: Int = 0
}
enum Color { Red, Green = 5, Blue }
function describe(x) {
  return match x {
    0 => "zero",
    [a, b] => "pair {a} {b}",
    Color.Red => "red",
    n if n > 100 => "big",
    _ => "other"
  }
}
print(Point(1, 2), Point(1, 2) == Point(1, 2), Color.Blue)
print(describe(0), describe([3, 4]), describe(Color.Red), describe(500))
""",
    "closures": """
function make_counter() {
  let count = 0
  return fn() => { count += 1; return count }
}
let c = make_counter()
print(c(), c(), c())
let xs = [1, 2, 3]
let total = 0
for x in xs { total += x }
print(total, xs)
""",
    "exceptions": """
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
""",
    "async": """
async function work(n: Int) -> Int { return n * n }
async function run_all() {
  let a = await work(3)
  let results = await gather(work(2), work(4))
  print(a, results)
}
await run_all()
""",
    "operators": """
let maybe = null
print(maybe?.foo, maybe ?? "fallback", 2 ** 3, 7 // 2, 1..3)
print("hi {1 + 2}", true ? "yes" : "no", [1, "two"], {k: "v"})
""",
    "decorator_trait_interface": """
trait Greeter {
  function hello() -> String { return "hi {this.name}" }
}
interface Named {
  function label() -> String
}
class Person extends Greeter implements Named {
  name: String
  function init(name: String) { this.name = name }
  function label() -> String { return "person:{this.name}" }
}
function logged(f) { return fn(x) => f(x) + 1 }
@logged
function inc(x: Int) -> Int { return x + 1 }
let p = new Person("Ada")
print(p.hello(), p.label(), inc(10))
""",
    "controller": """
import spanstack.http
class UserController {
  function index() {
    return http.Response.json({users: []})
  }
  function show(id: Int) {
    if id == 0 { return http.Response.notFound() }
    return http.Response.json({id: id})
  }
}
let controller = new UserController()
print(controller.index().status_code)
print(controller.show(0).status_code, controller.show(7).status_code)
""",
    "match_statement_and_loops": """
let seen = []
let i = 0
while i < 6 {
  i += 1
  if i == 3 { continue }
  seen.append(i)
}
print(seen)
let label = match i {
  6 => "six",
  _ => "other"
}
print(label)
""",
}


@pytest.mark.parametrize("name", sorted(EQUIVALENCE_PROGRAMS))
def test_codegen_equivalence(capsys, name: str) -> None:
    source = EQUIVALENCE_PROGRAMS[name]
    interpreted = out(capsys, source)
    exec(compile_source(source), {})
    compiled = capsys.readouterr().out
    assert compiled == interpreted


def test_compile_source_is_readable_python() -> None:
    source = """
class UserController {
  function index() {
    return "ok"
  }
}
print(new UserController().index())
"""
    python_source = compile_source(source, filename="app.spans")
    assert "class UserController:" in python_source
    assert "def index(self):" in python_source
    assert "# spanstack:line" in python_source
    compile(python_source, "generated.py", "exec")  # valid Python


def test_compiled_filesystem_import(capsys, tmp_path) -> None:
    (tmp_path / "lib.spans").write_text("function double(n: Int) -> Int { return n * 2 }\n")
    source = "import lib\nprint(lib.double(21))"
    filename = str(tmp_path / "main.spans")
    assert out(capsys, source, filename=filename) == "42\n"
    exec(compile_source(source, filename=filename), {})
    assert capsys.readouterr().out == "42\n"
