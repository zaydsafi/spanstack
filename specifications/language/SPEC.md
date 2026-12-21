# Spanstack Language Specification

Version 0.7.0-alpha (language introduced in Milestone 4; `spanstack.ai` stdlib added in Milestone 6; debugger + LSP in Milestone 7). Source files use the `.spans`
extension. This document describes what is **implemented and tested**
in `packages/spanstack-language`; anything else from brief §3.1 is listed
as PLANNED in the table at the end and must not be advertised as
supported (brief §3.2, §31). There is no native, JIT or WebAssembly
backend and no performance claim (brief §3.4).

Pipeline: lexer → parser (AST) → semantic analysis + gradual type
checking → tree-walking interpreter, or Python code generation
(`spanstack compile`). The IR/lowering stage is PLANNED (design note
below); interpreter and codegen consume the AST directly.

## 1. Lexical structure

- Identifiers are Unicode. Keywords: `module import from as class
  interface enum struct trait extends implements function async return
  if else while for in break continue try catch finally throw let var
  const true false null this super match new public private static
  await is not and or fn`.
- Numbers: integers (decimal, `0x`/`0b`/`0o`, `_` separators) and
  floats (fraction/exponent).
- Strings: single-quoted are plain; double-quoted interpolate
  `{expression}`. Escapes: `\n \t \\ \" \' \{ \} \uXXXX`.
- Comments: `//` line, `/* ... */` block, `#` line. Note: `//` after a
  value followed by operand-like text is floor division (`7 // 2`);
  use `#` or `/* */` for a one-word trailing comment there.
- Operators: `+ - * / // % ** == != < <= > >= && || ! = += -= *= /=
  %= -> => ?. ?? .. . , : ; ? ( ) { } [ ] @ |`, plus word operators
  `and or not in is` (normalized to `&& || !` etc.).
- Semicolons are optional; statements are brace-delimited and
  newline-insensitive. A `return` value must start on the same line.
- Every token carries a source span; lexer errors are diagnostics
  (SS1xxx) with hints.

## 2. Grammar (EBNF, abbreviated)

```ebnf
program     = [ "module" dotted ] { import } { declaration | statement } ;
import      = "import" [ "python:" ] dotted [ "as" ident ]
            | "from" [ "python:" ] dotted "import" import_name { "," import_name } ;
import_name = ident [ "as" ident ] ;
declaration = { decorator } ( function | class | struct | trait
            | interface | enum ) ;
decorator   = "@" ( ident | dotted ) [ "(" [ args ] ")" ] ;
function    = [ "async" ] "function" ident "(" [ params ] ")"
              [ "->" type ] block ;
params      = param { "," param } ;
param       = [ "..." ] ident [ ":" type ] [ "=" expression ] ;
class       = "class" ident [ "extends" dotted ]
              [ "implements" dotted { "," dotted } ] "{" { member } "}" ;
struct      = "struct" ident "{" { member } "}" ;
trait       = "trait" ident "{" { member } "}" ;
interface   = "interface" ident [ "extends" dotted { "," dotted } ]
              "{" { function_signature } "}" ;
enum        = "enum" ident "{" variant { [ "," ] variant } "}" ;
variant     = ident [ "=" expression ] ;
member      = [ "public" | "private" ] [ "static" ] [ "async" ]
              ( "function" ident "(" [ params ] ")" [ "->" type ] block
              | ident "(" [ params ] ")" [ "->" type ] block   (* shorthand *)
              | ident [ ":" type ] [ "=" expression ] ) ;     (* field *)
type        = dotted [ "[" type { "," type } "]" ] [ "?" ] ;
statement   = block
            | ( "let" | "var" | "const" ) ident [ ":" type ] [ "=" expression ]
            | "if" expression block { "else" "if" expression block }
              [ "else" block ]
            | "while" expression block
            | "for" ident "in" expression block
            | "return" [ expression ] | "break" | "continue"
            | "throw" expression
            | "try" block { "catch" [ "(" ident [ ":" dotted ] ")" | ident ] block }
              [ "finally" block ]
            | expression [ assignment_op expression ] ;
expression  = assignment ;
assignment  = ternary [ ( "=" | "+=" | "-=" | "*=" | "/=" | "%=" ) assignment ] ;
ternary     = coalesce [ "?" expression ":" expression ] ;
coalesce    = logic_or { "??" logic_or } ;
logic_or    = logic_and { ( "||" | "or" ) logic_and } ;
logic_and   = equality { ( "&&" | "and" ) equality } ;
equality    = comparison { ( "==" | "!=" | "is" ) comparison } ;
comparison  = range { ( "<" | "<=" | ">" | ">=" | "in" ) range } ;
range       = additive [ ".." additive ] ;
additive    = multiplicative { ( "+" | "-" ) multiplicative } ;
multiplicative = power { ( "*" | "/" | "//" | "%" ) power } ;
power       = unary [ "**" power ] ;
unary       = ( "-" | "!" | "not" | "await" ) unary | postfix ;
postfix     = primary { "(" [ args ] ")" | "." ident | "?." ident
              | "[" expression "]" } ;
primary     = literal | ident | "this" | "super" | "(" expression ")"
            | "[" [ expression { "," expression } ] "]"
            | "{" [ dict_entry { "," dict_entry } ] "}"
            | lambda | match | "new" dotted "(" [ args ] ")" ;
dict_entry  = ( string | ident ) ":" expression | ident ;  (* shorthand *)
lambda      = [ "async" ] "fn" "(" [ params ] ")" "=>" ( expression | block )
            | "(" [ params ] ")" "=>" ( expression | block )
            | ident "=>" expression ;
match       = "match" expression "{" { arm } "}" ;
arm         = pattern [ "if" expression ] "=>" ( expression | block ) [ "," ] ;
pattern     = literal | [ "-" ] number | ident | "_"
            | "[" [ pattern { "," pattern } ] "]"
            | pattern "|" pattern ;
args        = arg { "," arg } ;
arg         = expression | ident ( "=" | ":" ) expression ;
literal     = integer | float | string | "true" | "false" | "null" ;
```

Parentheses around `if`/`while`/`for` conditions are optional.
Single-statement bodies without braces are accepted as a leniency.
`T[]` is accepted for `List[T]`; `<...>` type arguments are accepted
for `[...]`.

## 3. Types and gradual checking

Types: `Int Float String Bool Null Any Void`, `List[T]`,
`Dict[K, V]`, `Optional[T]` / `T?`, class/interface/enum/struct types,
function types are inferred (no written function-type syntax yet).

Checking is **gradual**: annotations and inferred types are checked
where known; unannotated code is inferred or `Any`, and `Any` is
compatible both ways. Rules include: `Int` widens to `Float`;
assignment/initializer, argument count and types, return type,
condition must be `Bool` when known, binary-operator operand types,
member access on known class types, unknown type names are errors
(import the type first, e.g. `from spanstack.http import Response`),
using an `Optional[T]` value as `T` without a null check is an
error (`if x != null { ... }` narrows inside the branch; early-return
narrowing is PLANNED). `List`/`Dict` element types are checked
covariantly — convenient but technically unsound, documented here.
There are no union types; unifying different types degrades to `Any`.

Semantic checks (SS3xxx) and type checks (SS4xxx) collect **multiple**
diagnostics with codes, spans and hints; `spanstack check --json` emits
them as JSON for tooling (an LSP server is Milestone 7, PLANNED).

Scopes: module / class / function / block. Top-level declarations and
imports are hoisted. Bare assignment (`users = await User.all()`, as
in brief §3.2) declares a variable in the current scope;
`let`/`var`/`const` declare explicitly, `const` cannot be reassigned,
redeclaration in one scope is an error. `break`/`continue` outside a
loop, `return` outside a function, `await` inside a non-async
function, duplicate class members, incomplete interface
implementations and private-member access from outside the class are
errors. Top-level `await` in scripts is allowed.

## 4. Runtime semantics

- Values: `Int/Float/String/Bool/Null`, lists, dicts (member access
  prefers keys, then methods), class instances, enums, functions.
  Display (`print`, interpolation): `true`/`false`/`null` lowercase,
  nested strings quoted in lists/dicts, `Point(x=1, y=2)`,
  `Color.Red`.
- Truthiness is Python-like (`false`, `null`, `0`, `""`, `[]`, `{}`
  are falsy). `is` is identity for objects, value+type for
  primitives. `a..b` is the inclusive range. `?.` is null-safe member
  access; `??` is null coalescing. String `+` concatenates; other
  arithmetic is numeric.
- Classes: fields with per-instance defaults, `function init(...)`
  constructor, single inheritance via `extends`, `super.method()` /
  `super.init(...)`, `static` fields/methods, `private` enforced at
  runtime, instantiation is `ClassName(args)` (`new` optional).
  `struct` gets an automatic field constructor, equality and display.
  `trait` methods are mixed in via `extends TraitName` (single trait;
  multiple traits PLANNED). `interface` is checked statically.
  `enum` variants auto-number from 0 or take explicit values;
  `.name`/`.value` access. Decorators apply at runtime to
  functions/classes.
- Closures capture by reference. Lambdas: `fn(x) => expr`,
  `(x) => expr`, `x => expr`, block bodies, `async fn`.
- `match` is an expression (also usable as a statement): literal,
  binding, wildcard `_`, list and or-patterns, guards (`if ...`); a
  guard that raises means the arm does not match. No arm matching
  yields `null`.
- Exceptions: `throw value`, `try/catch/finally`, typed catch by
  Spanstack class hierarchy or Python exception class name. Caught Python
  exceptions expose `.message` and `.type`. Uncaught throws and
  runtime errors report a Spanstack stack trace (file:line:function).
  Recursion limit defaults to 200 Spanstack frames.
- Async: `async function`, `await` on Spanstack or Python awaitables,
  builtin `gather(...)`, top-level await in scripts. Concurrency
  beyond asyncio (threads/workers) is PLANNED.
- Builtins: `print len str int float bool type_of range assert
  gather args`. List/dict/string methods pass through to Python
  (`append`, `keys`, `get`, `upper`, `split`, `join`, ...).
- Standard library modules: `spanstack.math`, `spanstack.string`,
  `spanstack.json`, `spanstack.http` (`Response.json/.text/.html/.notFound`
  bridging to the framework), `spanstack.time`, `spanstack.random` (seeded),
  `spanstack.ai` (`chat`/`embed`/`providers`, Milestone 6; lazy bridge to
  the `spanstack-ai` package, env-configured, local offline provider by
  default — not a real model; see docs/ai.md).
- A script's `main()` is called by `spanstack run` (awaited if async);
  `load_module` from Python does not call it.

## 5. Python interoperability (brief §3.3)

- `import python:math`, `from python:json import dumps` — call Python
  functions/classes, pass primitives/lists/dicts, instantiate Python
  classes, await async Python functions; Python exceptions are
  catchable in Spanstack with their original type name.
- Spanstack modules import by dotted path from the filesystem
  (`a/b.spans` relative to the importing file, search paths, cwd),
  with circular-import detection. `.py` files sit alongside `.spans`
  files and are imported via `python:`.
- From Python: `spanstack_language.load_module(path)` returns a namespace
  whose functions/classes are callable (sync functions run directly,
  async functions return coroutines), instances support attribute
  access and bound methods.
- Rust interoperability is through Python (PyO3 native extension,
  Milestone 1) — direct Spanstack↔Rust FFI is PLANNED.

## 6. Compiler backend

`spanstack compile file.spans [-o out.py]` emits readable Python with
`# spanstack:line N` source-mapping comments and a small helper preamble.
Equivalence with the interpreter is test-verified on representative
programs and every shipped example. Known codegen caveats: `?.`/`??`
may evaluate the left operand twice; `private` is not enforced in
compiled output; member/index assignment as a nested expression is
unsupported (statement position works); top-level await wraps the
program in `_spanstack_main` (names not exported); a block lambda nested
inside an expression lambda captures statement scope, not the outer
lambda's parameters. A shared IR/lowering stage, optimization passes,
source maps beyond line comments, and native/WASM/AOT/JIT backends
are PLANNED.

## 7. Implemented vs PLANNED (brief §3.1)

| §3.1 feature | Status |
| --- | --- |
| Static typing, dynamic typing where appropriate, type inference | IMPLEMENTED (gradual) |
| Primitive types, collections, generic types (`List[T]`, `Dict[K,V]`) | IMPLEMENTED |
| User-defined generic classes/functions | PLANNED |
| Classes, interfaces, traits, structures, enumerations | IMPLEMENTED (single trait via `extends`) |
| Inheritance, composition, encapsulation (`private`), polymorphism | IMPLEMENTED |
| Functional (lambdas, closures, higher-order functions) | IMPLEMENTED |
| OOP + procedural styles | IMPLEMENTED |
| Pattern matching (literal/binding/list/or + guards) | IMPLEMENTED |
| Dict/object destructuring patterns | PLANNED |
| Async/await, concurrency | IMPLEMENTED (asyncio); threads/workers PLANNED |
| Exception handling | IMPLEMENTED |
| Modules, imports, packages (filesystem) | IMPLEMENTED |
| Namespaces beyond module paths | PLANNED |
| Decorators/annotations | IMPLEMENTED (runtime application) |
| Reflection | PARTIAL (`type_of`); full reflection PLANNED |
| Operator overloading | PLANNED |
| Dependency injection in-language | PLANNED (framework DI exists, Milestone 2) |
| Extension methods | PLANNED |
| Documentation comments | PLANNED (comments exist; doc extraction does not) |
| Compile-time validation | IMPLEMENTED (`spanstack check`) |
| Python interoperability | IMPLEMENTED both directions |
| Rust interoperability | PARTIAL via Python/PyO3; direct FFI PLANNED |
| IR, optimization, native/WASM/AOT/JIT backends, source maps | PLANNED (line comments only) |
| LSP server / Studio integration | PLANNED (Milestone 7; JSON diagnostics now) |


Milestone 9 adds the `spanstack.data` standard-library module (CSV/JSON/workbook loading, analytics, charts, reports) bridging to `spanstack-data`; see `docs/data.md` and `examples/language/data.spans`.
