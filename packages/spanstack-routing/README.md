# spanstack-routing

Routing for the Spanstack framework: decorator registration, typed path
parameters, route groups, API and web resource/controller routes, and
URL generation. Depends on `spanstack-http` only.

```python
from spanstack_routing import Router

router = Router()


@router.get("/users/{id}")
async def show_user(id: int):
    return {"user_id": id}
```

Part of the Spanstack chain (`spanstack-http` ← `spanstack-routing` ←
`spanstack-core` / `spanstack-mvc` ← `spanstack-cli`). Most users install
the root meta-package instead: `spanstack` for the small chain, or
`spanstack[full]` for the complete 82-package ecosystem.

Alpha software (0.24.0-alpha); APIs may change. MIT licensed — see
`LICENSE`. Source: https://github.com/zaydsafi/spanstack
