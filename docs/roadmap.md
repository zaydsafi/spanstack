# Roadmap Beyond 0.24.0-alpha

All 12 brief milestones are implemented at alpha quality, plus
optional ready-made templates (0.20, [templates.md](templates.md)),
advanced batches 1–6 (0.15–0.24, [advanced.md](advanced.md)), MVC
architecture (0.22–0.23, [mvc.md](mvc.md)), and global support
(0.19, [global.md](global.md)). Everything below is PLANNED — none
of it exists yet. Priorities: **P0** = blocks public launch / 1.0,
**P1** = needed for a credible 1.0, **P2** = post-1.0 expansion.
Gates and evidence: [release-checklist.md](release-checklist.md),
[known-limitations.md](known-limitations.md),
[feature-status.md](feature-status.md).

## P0 — before any public launch

1. **Naming/legal**: trademark attorney search for Spanstack +
   Connected-S mark; register domain; reserve PyPI (`spanstack`,
   small chain per
   [ADR 0004](architecture/decisions/0004-monorepo-small-chain-publishing.md)),
   npm `@spanstack/*`, crates.io, GitHub org. Availability
   spot-checks done 2026-12-21 are not clearance.
2. **Licence + contacts**: finalise licence (MIT is a placeholder);
   publish dedicated security and code-of-conduct contacts;
   replace `OWNER/REPO` placeholders in
   `.github/ISSUE_TEMPLATE/config.yml`; enable private vulnerability
   reporting and Discussions if wanted.
3. **CI completeness**: macOS/Windows legs, Python 3.11/3.12 legs
   (or raise the declared floor), live PostgreSQL/MySQL jobs,
   visual-codegen builds; regenerate `docs/compatibility.md` from
   updated `spanstack_cli.compat` data so generated tables match
   evidence.
4. **Security**: third-party security audit; replace unaudited
   crypto paths (field encryption, backup encryption, passkey
   P-256); public-key registry/plugin signing; plugin sandboxing
   or a clearly enforced trust model.
5. **Publishing**: small-chain package publishing with signed
   artifacts, SBOM, checksums; docs-site hosting (multi-version if
   promised); declare Rust MSRV and Node floor.
6. **API freeze for 1.0**: promote Beta surface per
   [api-stability.md](api-stability.md), deprecation cycle enforced
   per [deprecation-policy.md](deprecation-policy.md), LTS decision.

## P1 — 1.0 hardening

- Live verification: PostgreSQL (TCP/password/SSL), MySQL against a
  real server, at least one live AI provider with real keys,
  OIDC/SAML against real IdPs, live Stripe/SMTP/S3/SMS/push,
  Redis queue/cache backends, LDAP, passkey attestation trust
  (x5c/MDS).
- Deployment proof: Docker image built + run in CI, Kubernetes
  manifests on a real cluster, one platform deploy (Fly/Render/
  Railway) end-to-end — or keep STRUCTURAL status.
- Desktop Studio build (Tauri) on macOS/Windows/Linux + signing;
  Studio and generated apps in real browsers (browser matrix).
- Production ASGI server integration + load testing vs peers
  (honest benchmark methodology, no fastest claims); external
  framework benchmarks actually run.
- Persistence for in-memory domain cores (analytics/experiments,
  commerce/booking/social/chat, 0.21/0.24 batches) or a documented
  host-persistence contract per package.
- i18n quality: native-speaker review of catalogs, Jalali/Hijri
  calendars, ICU MessageFormat; full RRULE; geo boundary dataset.
- GraphQL subscriptions/interfaces/unions/SDL; database visual
  manager; gRPC.
- Hosted package registry + marketplace with abuse/moderation
  process; upgrade automation beyond changelog checking.

## P2 — post-1.0 expansion

- Language: IR/optimization passes, native/WASM backends, user
  generics, unions, operator overloading, multiple traits.
- Frontend adapters beyond React/Vue/Next/Nuxt (Angular, Svelte,
  Solid, Astro, …) as real implementations, not registry entries.
- Data: streaming/out-of-core analytics, full XLSX/ODS/PDF
  fidelity, Plotly/Matplotlib adapters, Sentry-server parity.
- ML beyond classical ML-lite; external vector DBs/ANN indexes;
  multi-agent orchestration; full MCP transports.
- Additional databases (SQL Server, Oracle, CockroachDB, MongoDB)
  and styling frameworks, each with live/tested evidence before
  any status claim.
- Governance growth: co-maintainers, release-manager rotation,
  contributor ladder (see [../GOVERNANCE.md](../GOVERNANCE.md)).

Versioning follows semver from 1.0.0; alpha releases may break
APIs. See [compatibility.md](compatibility.md),
[api-stability.md](api-stability.md), and
[release-checklist.md](release-checklist.md).
