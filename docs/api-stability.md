# API stability

Spanstack is **0.24.0-alpha**. Nothing is Stable yet in the semver
sense: alpha minor releases may break APIs, and every break must be
called out in `CHANGELOG.md`. This document defines the tiers that
will apply from 1.0.0 and maps today's surface onto them honestly,
so users can judge risk now. Related:
[deprecation-policy.md](deprecation-policy.md),
[support-policy.md](support-policy.md),
[feature-status.md](feature-status.md).

## Tiers

| Tier | Meaning | Change rules |
| --- | --- | --- |
| **Stable** | Public, documented API covered by semver | No breaking change without a major release; deprecation cycle required |
| **Beta** | Public and intended to become Stable; shape mostly settled | Breaking changes possible in minor releases, changelogged, with migration notes |
| **Experimental** | Public but still being designed | May change or be removed in any minor; use at your own risk |
| **Internal** | Not public API (underscore-prefixed, `*_internal`, undocumented, test helpers) | May change at any time without notice |
| **Planned** | Documented intent only; does not exist | Do not code against it; stubs raising `NotImplementedError` are Planned, not API |

Public API = documented names exported in a package's `__all__` (or
documented CLI commands/flags, `.spans` syntax, and generated-project
layout). Anything else is Internal by default.

**Today (alpha):** the ceiling is **Beta**. No package is Stable,
none is production-ready, and "TESTED" in feature-status describes
test evidence, not stability.

## Current mapping (0.24.0-alpha)

### Beta — core surface, intended to stabilise for 1.0

Longest-lived, most-tested, and depended on by generated projects:

- `spanstack-core` (`Application`, config/profiles, DI, providers),
  `spanstack-http` (ASGI request/response, middleware, test client),
  `spanstack-routing` (decorator/resource routing, named routes).
- `spanstack-mvc` (Model/View/Controller, `.spans` view syntax,
  `Route` facade, web resource routes) and the default
  `spanstack new` MVC project layout — see
  [ADR 0001](architecture/decisions/0001-mvc-default.md) and
  [ADR 0002](architecture/decisions/0002-spans-views.md).
- `spanstack-database` + `spanstack-orm` on SQLite (PostgreSQL
  dialect Beta-limited: live-tested locally only; MySQL dialect
  Experimental until live-verified).
- `spanstack-validation`, `spanstack-templates` (legacy `{{ }}/{% %}`
  engine; new pages should use `.spans` views).
- `spanstack-auth` core flows (passwords, JWT/refresh, RBAC).
- CLI core commands (`new`, `dev`, `routes`, `doctor`, `test`,
  `migrate`, `make:*`) and their documented flags.
- `.spans` language syntax as specified in
  `specifications/language/SPEC.md` (gradual typing; see Planned).

### Experimental — public, tested at alpha quality, shape may move

Everything else that exists and is tested, including the advanced
batches (0.15–0.24) and domain packages: e.g. `spanstack-ai`
(mock-tested providers), `spanstack-graphql`, `spanstack-oauth`,
`spanstack-mail`, `spanstack-storage`, `spanstack-search`,
`spanstack-i18n`, `spanstack-realtime`, `spanstack-notifications`,
`spanstack-payments` (mock), `spanstack-passkeys` (subset),
`spanstack-money`, `spanstack-workflow`, `spanstack-analytics`,
`spanstack-experiments`, `spanstack-backup`, `spanstack-uploads`,
`spanstack-geo`, `spanstack-calendar`, `spanstack-forms`,
`spanstack-admin`, commerce/booking/lms/helpdesk/social/chat and
the 0.21/0.24 domain cores (crm/forum/wiki/surveys/kanban/reviews/
media/rules/webhooks/privacy, invoicing/inventory/hr/pos/listings/
careers/events/donations/memberships/loyalty), `spanstack-visual`,
`spanstack-data`, `spanstack-studio` web mode, `spanstack-lsp`,
`spanstack-enterprise`, `spanstack-plugins`, `spanstack-registry`
(local/private only), `spanstack-queues`, `spanstack-cache`,
`spanstack-runtime`, JS SDKs (`@spanstack/*`, unpublished), and the
optional ready-made templates
([ADR 0006](architecture/decisions/0006-optional-templates.md)).

In-memory/single-process domain cores are Experimental by
definition: persistence, auth, and delivery contracts belong to the
host app and may be formalised before 1.0.

### Internal

Underscore-prefixed names, modules marked internal, generator
internals, Studio/registry wire formats not documented as public,
test fixtures/helpers, and vendored framework copies inside
generated templates (regenerate to refresh; do not patch vendor/
as an API).

### Planned (not API)

Hosted public registry/marketplace, LDAP, full WebAuthn attestation
trust, Redis/RabbitMQ backends, live-verified AI/OAuth/Stripe/SMTP/
S3/SMS/push, MySQL live support, SQL Server/Oracle/MongoDB,
Angular/Svelte/etc. frontend adapters, Tauri desktop binary,
`.spans` native/WASM/JIT backends, LTS releases, PyPI/npm/crates.io
publication. See [roadmap.md](roadmap.md).

## Rules for changing tiers

- Promotion (Experimental → Beta → Stable) requires: documented
  public surface, tests, feature-status/compatibility evidence, and
  a changelog entry. Stable additionally requires the 1.0.0 launch
  gates in [release-checklist.md](release-checklist.md).
- Demotion or removal follows
  [deprecation-policy.md](deprecation-policy.md).
- A tier is never stronger than its evidence: mock-tested stays
  Experimental however polished the API looks.
