# Security Policy

Spanstack is **0.24.0-alpha**: alpha software, **not production-ready**,
not published to PyPI/npm/crates.io, and not trademark/domain/namespace
cleared. Do not deploy it to production, and do not store real user data,
secrets, or money in an application built on this alpha. Honest limits are
tracked in [docs/known-limitations.md](docs/known-limitations.md) and
[docs/feature-status.md](docs/feature-status.md).

## Supported versions

| Version | Supported |
| --- | --- |
| Latest `0.24.x-alpha` (this line) | Best-effort security fixes only; no SLA |
| Any earlier alpha (`0.1`–`0.23`) | Not supported — upgrade first |
| `1.0.0` / LTS | Do not exist yet; see [docs/support-policy.md](docs/support-policy.md) |

Alpha releases may break APIs between minor versions. There is no
long-term-support line and no backport promise before 1.0.0.

## Reporting a vulnerability

**Do not open a public issue for a suspected vulnerability.**

- Preferred, once the repository is public: use GitHub's private
  vulnerability reporting / security advisories for this repository
  ("Security" tab → "Report a vulnerability"), if enabled.
- Until then, contact the maintainer privately: **Salahuddin**
  (project owner; a dedicated security contact address is a
  pre-public-launch gate in
  [docs/release-checklist.md](docs/release-checklist.md) and is
  **not yet published** — do not invent one).

Please include: affected version/commit and package, a minimal
reproduction, impact, and any suggested fix. Do not include real
credentials, personal data, or third-party data in a report; use
synthetic examples.

### What to expect

This is a small, pre-release project, so these are goals, not a
contractual SLA:

- Acknowledgement as soon as the maintainer is able (target: within
  7 days).
- Triage and, if confirmed, a fix or mitigation on the latest alpha
  line, credited to the reporter if they wish.
- Coordinated disclosure: please allow a reasonable window for a fix
  before publishing details. If a report is not acknowledged, a
  reminder through the same private channel is welcome.

There is no bug-bounty program.

## Scope

In scope: code in this repository (Python packages under `packages/`,
Rust crates under `native/`, JS SDKs, templates/generators, Studio).

Out of scope / known and documented (see known-limitations):

- Mock/subset/structural integrations presented as such (live AI,
  OAuth/OIDC, SAML subset, payments, deployment templates).
- Unaudited cryptographic constructions that are labelled as such
  (field encryption, backup encryption, passkey pure-Python P-256).
  Reports that improve or replace them are still welcome.
- Vulnerabilities in third-party services, or in an application you
  built, that are not caused by Spanstack code.
- The bundled `spanstack dev` server and demo/template seed accounts:
  local development only, never production.

## Security guidance for users

- Never commit API keys, passwords, or secrets. Use environment
  variables (prefix `SPANSTACK_`) or a `.env` file excluded from
  version control. Rotate any secret that was ever committed.
- Set a strong, unique production secret (e.g.
  `SPANSTACK_AUTH_SECRET`) for any non-local experiment; never reuse
  demo credentials (`demo-password-123` etc.) outside local demos.
- Run behind a real ASGI server and TLS-terminating proxy for any
  shared deployment; the stdlib dev server is not hardened for that.
- Treat plugins as trusted code: plugin permissions are a contract,
  **not a sandbox**. Only install plugins you trust.
- Keep `{{ }}` escaped output in `.spans` views; `{!! !!}` raw output
  is the author's responsibility. Use parameterized SQL / the query
  builder; never interpolate untrusted input into SQL, shell, or paths.
- Studio binds to `127.0.0.1` with a per-launch token by default;
  treat that token URL as a credential and do not expose it.

## Security features and their honest status

Implemented and tested at alpha quality (see feature-status for
evidence): scrypt password hashing, JWT + rotating hashed refresh
tokens, API tokens, RBAC, CSRF/session/security-header/rate-limit
middleware, parameterized SQL, autoescaping templates/views, path
confinement in Studio, secret masking in AI tooling, hash-chained
audit log, MFA TOTP, tenant isolation tests.

Not a security guarantee: no third-party security audit has been
performed, several integrations are mock/subset only, and in-memory
stores (rate limits, sessions in places) are single-process. A
third-party audit and replacement of unaudited crypto paths are
pre-1.0 gates in [docs/roadmap.md](docs/roadmap.md).
