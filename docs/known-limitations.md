# Known Limitations (consolidated, Milestone 12)

Spanstack is **0.13.0-alpha**. Nothing here is production-ready, published,
or legally cleared. Per-milestone detail: [feature-status.md](feature-status.md).

## Launch gates (must clear before any public release)

- Trademark, domain, social usernames, GitHub organization, PyPI/npm
  namespaces (`@spanstack` scope) — **not checked, not cleared** (§0.8).
- CI workflows are written but **unproven** (never pushed to GitHub).
- MIT license is a placeholder choice.
- No hosted registry/marketplace, docs site, or deployment exists.

## Verified vs not

- SQLite fully live-tested; PostgreSQL/MySQL dialect SQL-tested only,
  **not live-verified**. MongoDB/Redis/RabbitMQ/Memcached: PLANNED.
- AI provider adapters (11) are TESTED-MOCK, **live-not-verified**;
  local provider is deterministic offline, not a real model.
- React/Next/Vue/Nuxt: SDKs + generator templates, not npm-built.
  Visual-builder framework codegen is GENERATED-STRUCTURAL, not compiled.
- Studio desktop (Tauri) is source only, DESKTOP-BUILD-NOT-VERIFIED.
  Studio web UI not exercised in a real browser (API + node tests).
- OIDC TESTED-MOCK; SAML is a SUBSET; LDAP/WebAuthn PLANNED.
  Field encryption is unaudited ChaCha20+HMAC, not AES/Fernet.
- XLSX/ODS/PDF are documented SUBSETS, not Excel-complete.
- Deployment templates (Docker/k8s/Helm/Terraform/platform/CI) are
  STRUCTURAL; docker build NOT-RUN (no Docker in build environment);
  nothing applied to a real cluster/cloud.
- Benchmarks: one shared-CPU machine, one run; Django/FastAPI
  comparison NOT RUN; several native utilities are slower than
  fallbacks (see `benchmarks/RESULTS.md`).
- Registry signing is HMAC shared-secret, not public-key; plugins run
  in-process — permissions are a contract, **not a sandbox**.
- In-memory stores in several places (rate limits, sessions, SCIM,
  admin records, agent memory); analytics is in-memory, no out-of-core.
- Language: gradual typing only; no native/WASM/JIT backend, user
  generics, unions, or operator overloading (PLANNED).
- Dev server is stdlib-based (GIL-bound); production needs a real
  ASGI server, which is not bundled/verified here.

## Path to 1.0

See [release-checklist.md](release-checklist.md) and [roadmap.md](roadmap.md).
