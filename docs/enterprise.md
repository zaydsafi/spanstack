# Enterprise (Milestone 11)

`spanstack-enterprise` adds multi-tenancy, SSO/identity, enterprise
security, audit/compliance helpers, the Part 15 admin panel,
monitoring/alerting and scaling support. It is stdlib-only and
standalone (duck-typed ASGI); external identity providers, LDAP and
vaults are **mock-tested interfaces — never live-verified here**.
No compliance or certification claim is made anywhere in this
milestone.

## Multi-tenancy

```python
from spanstack_enterprise import TenantStore, TenantMiddleware, TenantScopedStore, current_tenant

tenants = TenantStore("tenants.sqlite3")
tenants.create(
    "acme",
    "Acme Inc",
    quotas={"users": 50},
    branding={"color": "#6366F1"},
    feature_flags={"beta": True},
)
app.add_middleware(
    TenantMiddleware,
    store=tenants,
    strategies=("subdomain", "header", "path", "jwt", "api_key"),
    base_domain="example.com",
)
notes = TenantScopedStore("data.sqlite3")  # row-level isolation
notes.insert("notes", {"title": "Roadmap"})  # tenant from context; unscoped raises
```

Resolution strategies: subdomain (`acme.example.com`), `X-Tenant`
header, path prefix `/t/{slug}/`, JWT `tenant` claim, API-key tenant
mapping. An explicit identifier that matches no tenant is a hard miss
(no fall-through to another strategy). Unknown tenant → 404,
suspended → 403 (with `required=False`, requests pass through with no
tenant and handlers decide). Tenant context is a `contextvars`
variable, so it is async-safe.

| Isolation mode | Status |
| --- | --- |
| Row-level `tenant_id` scoping (`TenantScopedStore`, `TenantScopedMixin.tenant_filter()` guard) | TESTED (cross-tenant read/update/delete leak tests) |
| Database-per-tenant (SQLite file per slug, `TenantDatabaseRouter`, provision migrate/seed callbacks) | TESTED (SQLite) |
| Schema-per-tenant (`schema_per_tenant_sql`) | SQL generated + dialect-tested only; **not live-verified** on PostgreSQL |
| Tenant-aware cache keys / file confinement / queue job tagging | TESTED (traversal raises) |
| Per-tenant settings/branding/feature flags/quotas (`check_quota`) | TESTED |

Provisioning lifecycle: create → (migrate/seed callbacks) → suspend /
activate → export (`export_tenant`) → delete. CLI:
`spanstack tenant create|list|suspend|export|delete --db tenants.sqlite3`.

## SSO & identity

| Capability | Status |
| --- | --- |
| OIDC authorization code + PKCE, discovery parsing, token exchange (injectable transport), ID-token validation RS256-pinned (JWK RSA verify, iss/aud/exp/iat/nonce; `none`/HS256 confusion rejected) | **TESTED-MOCK** (in-process mock IdP with generated RSA key; no live IdP) |
| OAuth2 presets Google/Microsoft/GitHub | Config shapes, TESTED-MOCK (GitHub is OAuth2, not OIDC) |
| SAML 2.0 SP (AuthnRequest, response parsing, Conditions/audience, RSA-SHA256 over SignedInfo bytes, XXE rejected) | **SUBSET** — no XML canonicalization, encryption or metadata; assertion content outside SignedInfo is not covered. Real deployments need a vetted SAML library |
| SCIM 2.0 provisioning (Users CRUD, `userName eq` filter, Bearer auth, deactivation) | TESTED (in-memory store) |
| MFA TOTP (RFC 6238, provisioning URI) + hashed single-use recovery codes | TESTED (replay inside the time window is not blocked — track used codes if that matters) |
| Session management (list/revoke/revoke-all, idle + absolute timeouts, concurrent limit evicting oldest) | TESTED (in-memory) |
| LDAP, WebAuthn/passkeys | **PLANNED** stubs raising `NotImplementedError` — not faked |

CLI: `spanstack sso [--provider google|microsoft|github]` prints this
matrix / preset shapes. It does not contact any provider.

## Enterprise security

- **RBAC**: role hierarchy + permission wildcards (`users.*`, `*`),
  tenant-scoped assignments (a `tenant=None` assignment is global; a
  tenant-scoped assignment applies only in that tenant).
- **ABAC**: `PolicyEngine` with allow/deny policies, attribute
  conditions, deny-overrides, default deny, `explain()`.
- **API keys**: `nxk_<prefix>_<secret>`, only the sha256 hash stored,
  scopes, expiry, per-key IP allowlist, rotation (old key revoked),
  last-used tracking. CLI: `spanstack keys create|list|revoke`.
- **IP allow/deny** CIDR middleware (deny wins).
- **Field encryption at rest**: ChaCha20 (RFC 8439 test vectors) +
  HMAC-SHA256 encrypt-then-MAC, versioned keys, token rotation,
  `EncryptedField` helper. **This is not AES/Fernet and is
  unaudited** — for production prefer an audited library/KMS; the
  token format and rotation hooks are the integration surface.
- **Secrets providers**: env, JSON file, vault-shaped HTTP client
  (mock-tested transport).
- **Password policy** (length/classes/history/breach-checker hook),
  **account lockout** with anomaly hook, **CSP builder** +
  security headers, **signed webhooks** (HMAC, replay window,
  retrying delivery with dead-letter), **data classification** tags.

## Audit & compliance helpers

Append-only SQLite audit log with a tamper-evident hash chain
(each entry hashes the previous hash + canonical JSON);
`verify()` detects edits and deletions. `AuditMiddleware` records
method/path/status/actor/tenant; `audit_change` diffs before/after
with sensitive fields redacted. Query/export JSON+CSV; retention via
`prune_before` (exports old entries, leaves an anchor so the chain
still verifies). CLI: `spanstack audit verify|export`.

GDPR helpers: consent records, user-data export bundle,
right-to-erasure workflow with per-source anonymizers and a report.
`compliance_report` summarises a controls checklist **with an
explicit "not a certification" disclaimer**.

## Admin panel (Part 15)

```python
from spanstack_enterprise import AdminSite, AdminModel, AdminField

site = AdminSite(audit=audit_log)
site.register(
    AdminModel(
        "users",
        [AdminField("name"), AdminField("email"), AdminField("role", choices=["admin", "member"])],
        search_fields=["name", "email"],
    )
)
site.mount(app, prefix="/admin", auth_checker=check_admin)  # required_role="admin"
```

Branded dashboard (counts, recent activity, inline SVG chart),
list/search/filter/sort/pagination (HTML + `?format=json`),
create/edit forms from field types incl. relation selects and
choices, bulk delete, CSV/XLSX export (formula-injection
neutralised), users/roles/tenants screens, settings editor
(secret-looking values masked). Auth: checker returning
None/False → 401, missing role → 403; **no checker = allow,
development only**. Every mutation is audit-recorded. The record
store is in-memory/process-local by design — wire `AdminModel`
records to your database layer for persistence. `spanstack admin`
prints mount instructions.

## Monitoring & alerting

Extends Milestone 10 metrics: SLO/error-budget calculator with
multi-window burn-rate alerts, alert rules engine
(threshold / rate-of-change / absent-data; transition-only
notifications) with console/file/webhook/email-hook channels,
status page (operational/degraded/down + HTML), W3C
`traceparent` propagation + span recorder with OTLP-shaped JSON
export (mock shape — no collector was contacted), structured-log
query, and a dashboard data API for admin/Studio.

## Scaling

- Bounded local load check (2026-12-21, this machine, stdlib dev
  server, enterprise-saas `/health`, 200 requests, concurrency 10):
  0 errors, ~156 req/s, p50 ~11 ms, p95 ~17 ms, p99 ~1008 ms
  (a ~1 s outlier — dev server, shared CPU; not a capacity claim).
- `validate_scaling_config` — flags in-memory cache/queue with
  multiple workers, non-stateless sessions, missing secret,
  debug-in-production; sticky sessions are **not** required when
  cache/queue/sessions are shared (two-instance shared-cache rate
  limiter test proves the pattern locally).
- `ReplicaRouter` health-based failover (mock health checks),
  pool presets + worker-count heuristic, distributed fixed-window
  rate limiter over the cache backend (boundary-burst caveat
  documented), bounded local `load_test`, `capacity_plan`
  arithmetic with explicit assumptions (estimates, not guarantees).
- `kubernetes_manifests` generates Deployment/Service/HPA/ConfigMap
  YAML templates with health probes and `secretKeyRef` (no secret
  values). **STRUCTURAL — not cluster-tested**; deployment proper
  is Milestone 12.

## Language & example

`spanstack.enterprise` stdlib module (`current_tenant()`, `totp()`,
`verify_totp()`, `permission_matches()`, `audit_verify()`) via the
usual lazy bridge; see `examples/language/enterprise.spans`.
`examples/enterprise-saas` runs two isolated tenants, mock SSO,
MFA, API keys, audit verification and the admin panel over HTTP.

## Honest limits

External IdPs/LDAP/vaults/Kubernetes are mock-tested or structural,
never live. SAML is a subset. Field encryption is unaudited
ChaCha20+HMAC. SCIM/session/consent/admin stores are in-memory.
Schema-per-tenant SQL is not live-verified on PostgreSQL. Nothing
here is a compliance certification. Trademark/domain/namespace
remain not checked or cleared (§0.8).
