# Getting Started

Spanstack 0.25.0-alpha — **alpha software, not production-ready.** It is
not published to PyPI/npm and the name/trademark/domain/namespace are
not checked or cleared (see [release-checklist.md](release-checklist.md)).
New here? Start with the [quickstart tutorial](quickstart.md).

## From a clean checkout

Requirements: Python 3.11+ (3.13 tested), `uv`. Rust/Node are optional
(native acceleration and JS SDK tests).

```bash
uv sync
uv run spanstack --version
uv run spanstack doctor
uv run spanstack new myapp
cd myapp
uv run spanstack dev --app app.main:app
```

Then open `http://127.0.0.1:8000/`.

The default `new` above creates an **MVC project**
(`app/models`, `app/views/*.spans`, `app/controllers`, `routes/`,
`public/` — see [mvc.md](mvc.md)); `spanstack new myapi --api`
keeps the previous API style. Optional ready-made full-stack apps
(saas/store/booking/lms/helpdesk/social) remain opt-in:

```bash
uv run spanstack templates
uv run spanstack new my-store --template store
cd my-store && SPANSTACK_SEED_DEMO=1 python3 run.py
```

See [templates.md](templates.md).

## A minimal app

```python
from spanstack_core import Application
from spanstack_http import JSONResponse
from spanstack_routing import Router

app = Application()
router = Router()


@router.get("/")
def home(request):
    return JSONResponse({"hello": "Spanstack"})


app.include_router(router)
```

## Where to go next

- MVC: [mvc.md](mvc.md) · Backend: [architecture.md](architecture.md), [database.md](database.md)
- Language: [language.md](language.md)
- Frontend: [frontend.md](frontend.md) · Ready-made templates (optional): [templates.md](templates.md)
- AI: [ai.md](ai.md) (live providers NOT verified; local provider is
  an offline stand-in, not a real model)
- Studio: [studio.md](studio.md) · Visual: [visual-builder.md](visual-builder.md)
- Data: [data.md](data.md) · Runtime/benchmarks: [runtime.md](runtime.md),
  [benchmarks.md](benchmarks.md)
- Enterprise: [enterprise.md](enterprise.md)
- Plugins/registry/marketplace: [plugins-registry.md](plugins-registry.md)
- Deployment: [deployment.md](deployment.md) (templates STRUCTURAL)
- Honest status of everything: [feature-status.md](feature-status.md),
  [compatibility.md](compatibility.md), [known-limitations.md](known-limitations.md)
