# spanstack-core

Core application foundation for the Spanstack framework: the
`Application` object, configuration profiles, dependency-injection
container, service providers, structured logging, error types and
OpenAPI generation. Depends on `spanstack-http`, `spanstack-routing`,
`spanstack-templates` and `spanstack-validation`.

```python
from spanstack_core import Application

app = Application("my-app")


@app.get("/")
async def home():
    return {"message": "Welcome to Spanstack"}
```

Part of the Spanstack chain (`spanstack-http` ← `spanstack-routing` ←
`spanstack-core` / `spanstack-mvc` ← `spanstack-cli`). Most users install
the root meta-package instead: `spanstack` for the small chain, or
`spanstack[full]` for the complete 82-package ecosystem.

Alpha software (0.24.0-alpha); APIs may change. MIT licensed — see
`LICENSE`. Source: https://github.com/zaydsafi/spanstack
