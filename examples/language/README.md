# Spanstack language examples (Milestone 4)

Run any example, check it, or compile it to Python:

```bash
spanstack run examples/language/hello.spans
spanstack check examples/language/classes.spans
spanstack compile examples/language/fibonacci.spans -o fib.py
spanstack repl
```

- `hello.spans` — functions, string interpolation, `main()`
- `fibonacci.spans` — recursion with static types, inclusive ranges
- `classes.spans` — class, interface, trait, struct, enum, `private`
- `collections.spans` — lists/dicts, lambdas, `match`, `??`
- `async_interop.spans` — async/await, `gather`, `python:` imports
- `errors.spans` — throw/try/catch/finally, Python exception handling
- `ai.spans` — `spanstack.ai` chat/embed (Milestone 6; local offline provider by default, not a real model)
- `data.spans` — `spanstack.data` tables/analytics/charts/reports (Milestone 9; lazy bridge to spanstack-data)
- `web/` — the brief §3.2 `UserController` written in Spanstack, served
  by the framework: `spanstack dev --app examples/language/web/main.py:app`
  then `GET /users` and `GET /users/1`

See [docs/language.md](../../docs/language.md) and the
[specification](../../specifications/language/SPEC.md).
