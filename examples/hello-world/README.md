# Spanstack hello-world (MVC)

The minimal example, in MVC form:

| Layer | Where |
| --- | --- |
| Model | `app/models/__init__.py` — `User` dataclass + sample directory |
| View | `app/views/layouts/app.spans`, `app/views/home.spans`, `app/views/user.spans` |
| Controller | `app/controllers/main.py` — `HomeController`, `UserController` (`spanstack_mvc.Controller`) |
| Routes | `routes.py` — registered by `main.py` via the `spanstack_mvc.Route` facade |
| Entrypoint | `main.py` — exports `app` |

```bash
uv run spanstack dev --app examples/hello-world/main.py:app
# HTML pages:  http://127.0.0.1:8000/home , /users/42/page
# JSON (the original endpoints, unchanged):
#              / , /users/42 , /hello/world?lang=en

uv run spanstack routes --app examples/hello-world/main.py:app
```

`/` deliberately stays JSON (`{"message": "Welcome to Spanstack"}`):
`tests/test_example.py` pins the original JSON shapes of `/`,
`/users/{id}` and `/hello/{name}`, so the HTML home page lives at
`/home` instead of replacing `/`. The controllers read users through
the `User` model for both the JSON and HTML responses.
