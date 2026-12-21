# The Spanstack Language

Milestone 4 adds the original Spanstack programming language (`.spans`
files): lexer, parser, AST, semantic analysis, gradual type checking,
a tree-walking interpreter, Python interoperability both ways, and a
Python code-generation backend. The full specification — grammar,
semantics, and the implemented-vs-PLANNED table — is in
`specifications/language/SPEC.md` (repository root).
Nothing beyond what is documented there is advertised as working;
there is no native/JIT backend and no performance claim.

## Quickstart

```bash
uv run spanstack run examples/language/hello.spans
uv run spanstack check examples/language/fibonacci.spans
uv run spanstack check --json path/to/file.spans   # diagnostics as JSON
uv run spanstack compile examples/language/hello.spans -o hello.py
uv run spanstack repl
```

## A taste

```spanstack
module app

from spanstack.http import Response

class UserController {
    async function index() -> Response {
        users = await User.all()
        return Response.json({"success": true, "data": users})
    }
}
```

That is the brief §3.2 pattern, working: see
`examples/language/web/app.spans`, served by the framework via
`examples/language/web/main.py`
(`spanstack dev --app examples/language/web/main.py:app`, then
`GET /users`). Note `Response` is imported explicitly with
`from spanstack.http import Response`.

```spanstack
function fib(n: Int) -> Int {
    if n < 2 {
        return n
    }
    return fib(n - 1) + fib(n - 2)
}

let describe = fn(value) => match value {
    0 => "zero",
    n if n > 0 => "positive {n}",
    _ => "something else"
}

print(describe(fib(6)))   // positive 8
```

Highlights: braces and `function`/`async function`, `-> Type`
returns, gradual static typing (`Int`, `List[T]`, `Dict[K, V]`,
`T?` optionals with null-safety checks), classes/interfaces/traits/
structs/enums, closures, pattern matching with guards, string
interpolation `"{name}"`, inclusive ranges `1..10`, `?.` and `??`,
exceptions with typed catch, async/await with `gather`, and Python
interop (`import python:math`, `from python:json import dumps`).

## Examples

| File | Shows |
| --- | --- |
| `examples/language/hello.spans` | functions, interpolation, `main()` |
| `examples/language/fibonacci.spans` | recursion, static types, ranges |
| `examples/language/classes.spans` | class/interface/trait/struct/enum, `private` |
| `examples/language/collections.spans` | lists/dicts, lambdas, `match`, `??` |
| `examples/language/async_interop.spans` | async/await, `gather`, `python:` imports |
| `examples/language/errors.spans` | throw/try/catch/finally, Python errors |
| `examples/language/ai.spans` | `spanstack.ai` chat/embed (Milestone 6, local offline provider) |
| `examples/language/web/` | §3.2 controller served by the framework |

Every example is checked clean, run interpreted, and compiled to
Python with identical output in the test suite.

## From Python

```python
from spanstack_language import check_source, compile_source, load_module, run_file

diagnostics = check_source(source, filename="app.spans")  # never raises
module = load_module("app.spans")  # functions/classes callable from Python
run_file("app.spans", args=["--flag"])  # calls main() if defined
python_source = compile_source(source)
```

## Standard library

`spanstack.math`, `spanstack.string`, `spanstack.json`, `spanstack.http`
(`Response` bridges to the framework), `spanstack.time`, `spanstack.random`,
and — since Milestone 6 — `spanstack.ai`:

```spanstack
import spanstack.ai
from spanstack.ai import chat, embed

function main() {
    print(ai.chat("hello from spanstack"))
    print(len(embed("hello world")))
    print("local" in ai.providers())
}
```

`spanstack.ai` lazy-imports the `spanstack-ai` package (the language package
keeps zero hard dependencies, with a clear error if it is absent) and is
env-configured: `SPANSTACK_AI_PROVIDER` defaults to `local`, a
deterministic offline stand-in that is **not a real model**; real
providers take API keys from environment variables only. See
[docs/ai.md](ai.md).

## Honest limits

Gradual typing only (no user generics, no unions, covariant
collections); single trait via `extends`; no operator overloading,
extension methods, dict destructuring patterns or full reflection;
codegen caveats (`?.`/`??` double evaluation, `private` unenforced in
compiled output) and the full PLANNED list are in the specification.
The LSP server is Milestone 7 — `spanstack check --json` is the tooling
surface today.


Milestone 9 adds the `spanstack.data` standard-library module (CSV/JSON/workbook loading, analytics, charts, reports) bridging to `spanstack-data`; see `docs/data.md` and `examples/language/data.spans`.


Milestone 10 adds the AST optimizer (constant folding + dead-branch
elimination, on by default; `optimize=False` or `SPANSTACK_NO_OPTIMIZE=1`
disables; debugger/checker never optimize) and a member-access
inline cache. Runtime errors such as division by zero are never
folded away. See `docs/runtime.md`.
