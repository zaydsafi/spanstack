# spanstack-enterprise

Enterprise features for Spanstack (Milestone 11). Stdlib-only, standalone
(no cross-package dependencies; ASGI middleware is duck-typed).

- **Tenancy** (`tenancy`): SQLite `TenantStore` (settings/branding/feature
  flags/quotas), resolution by subdomain / `X-Tenant` header / `/t/{slug}/`
  path / JWT claim / API-key mapping, `TenantMiddleware` (404 unknown,
  403 suspended), contextvar current tenant, row-level `TenantScopedStore`
  isolation, database-per-tenant router, schema-per-tenant DDL, quotas,
  tenant-namespaced cache keys / file paths / job tags.
- **Identity** (`identity`): TOTP + recovery codes, OIDC discovery/PKCE/
  RS256 ID-token validation (alg pinned; `none`/HS256 rejected) with a mock
  IdP (`generate_rsa_keypair`, `sign_rs256`) for tests, provider presets
  (google/microsoft/github shapes, no secrets), a documented SAML **subset**
  (AuthnRequest, XXE-rejecting response parsing, Conditions/audience,
  RSA-SHA256 SignedInfo signature), SCIM `/Users` provisioning service,
  session manager with idle/absolute timeouts and concurrent-session
  eviction. LDAP and WebAuthn are **PLANNED** stubs raising
  `NotImplementedError` — not faked.
- **Security** (`security`): wildcard permissions, RBAC hierarchy with
  tenant-scoped assignments (global assignment applies everywhere), ABAC
  deny-overrides policies with `explain()`, scoped API keys (hash-only
  storage, expiry/IP allowlist/rotation), IP allowlist middleware, ChaCha20
  (RFC 8439) field encryption with encrypt-then-MAC and key rotation
  (not AES/Fernet; prefer an audited library/KMS in production), secrets
  providers (env/file/Vault via injectable transport), password policy +
  lockout tracker, CSP/security headers, signed webhooks with replay
  window and retrying delivery, data classification registry.
- **Audit & privacy** (`audit`): hash-chained append-only `AuditLog`
  (tamper-evident `verify()`, JSON/CSV export, prune-with-anchor retention),
  `AuditMiddleware`, change diffs with sensitive-field redaction, GDPR
  consent store / user-data export / erasure report, and a compliance
  report builder (self-assessment only, not a certification).

```python
from spanstack_enterprise import TenantStore, TenantMiddleware, AuditLog

store = TenantStore("tenants.sqlite3")
store.create("acme", "Acme Inc", quotas={"users": 50})
app = TenantMiddleware(app, store, strategies=("header", "subdomain"), base_domain="example.com")
```
