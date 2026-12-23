# spanstack-http

HTTP foundation for the Spanstack framework: ASGI request/response,
headers, cookies, middleware (CORS, CSRF, gzip, rate limiting, security
headers, sessions), server-sent events, WebSockets and a `TestClient`.
Pure standard library — no third-party dependencies.

```python
from spanstack_http import JSONResponse, Request, TestClient
```

Part of the Spanstack chain (`spanstack-http` ← `spanstack-routing` ←
`spanstack-core` / `spanstack-mvc` ← `spanstack-cli`). Most users install
the root meta-package instead: `spanstack` for the small chain, or
`spanstack[full]` for the complete 82-package ecosystem.

Alpha software (0.24.0-alpha); APIs may change. MIT licensed — see
`LICENSE`. Source: https://github.com/zaydsafi/spanstack
