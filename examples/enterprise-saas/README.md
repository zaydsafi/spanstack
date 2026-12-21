# Enterprise SaaS example (Milestone 11)

Multi-tenant demo: two tenants (`acme`, `globex`) with row-level
isolation, mock OIDC SSO login (in-process test IdP — **no real
identity provider is contacted**), TOTP MFA enrollment/verification,
scoped API keys, a hash-chained audit log, and the Part 15 admin
panel gated by a demo token header.

```bash
uv run spanstack dev --app examples.enterprise-saas.app:app   # or import app in tests
curl -H "X-Tenant: acme" localhost:8000/notes
curl -H "X-Tenant: globex" localhost:8000/notes   # different data — isolation
curl localhost:8000/auth/mock-callback            # mock SSO -> validated ID token
curl localhost:8000/mfa/enroll
curl localhost:8000/audit/verify
curl -H "X-Admin-Token: demo-admin-token" localhost:8000/admin
```

Demo-only: in-memory stores, generated mock IdP keypair, demo admin
token. Production needs real secrets from env/vault, a real IdP, and
persistent stores — see `docs/enterprise.md` for the honest matrix.
