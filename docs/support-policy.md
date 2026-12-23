# Support policy

Spanstack is **0.25.0-alpha**: unpublished (not on PyPI, npm, or
crates.io), not production-ready, and not trademark/domain/namespace
cleared. This policy states what is supported, what is best-effort,
and what is not claimed — based on recorded evidence, not intent.
Per-feature evidence: [feature-status.md](feature-status.md),
[compatibility.md](compatibility.md),
[known-limitations.md](known-limitations.md).

## Version support

| Line | Status |
| --- | --- |
| Latest alpha (`0.25.x-alpha`) | Supported, best-effort: bug and security fixes land here |
| Earlier alphas (`0.1`–`0.23`) | Unsupported; upgrade before reporting |
| `1.0.0` | Does not exist yet; gated on [release-checklist.md](release-checklist.md) |
| LTS | **Planned, none exists.** First LTS decision is gated on 1.0.0; no LTS promise is made today |

Alpha minor releases may break APIs (see
[api-stability.md](api-stability.md) and
[deprecation-policy.md](deprecation-policy.md)). There is no
backport, SLA, or paid-support commitment.

## Environment support: tested vs best-effort

"Tested" means a recorded test/CI run in this project. "Best-effort"
means the code is expected to work (usually stdlib-only/portable)
but no recorded run proves it; bug reports are welcome, fixes are
not guaranteed. "Not claimed" means do not rely on it.

### Python

| Interpreter | Level | Evidence |
| --- | --- | --- |
| CPython 3.13 (Linux) | **Tested** | Full pytest suite + CI on the private repo |
| CPython 3.11 / 3.12 | Best-effort | Declared floor (`requires-python >=3.11`); generated apps state 3.11+; no recorded full-suite run pinned to 3.11/3.12 in the compatibility matrix — verify in CI before claiming |
| CPython 3.14+ | Not claimed | Untested |
| PyPy / other implementations | Not claimed | Untested |

### Operating systems

| OS | Level | Evidence |
| --- | --- | --- |
| Linux x86-64 | **Tested** | All recorded test/benchmark runs; Python/Rust/Frontend CI green on the private GitHub repo (2026-12-21) |
| macOS | Best-effort | Stdlib-first core should port; no recorded macOS CI/test run; Studio PTY is Unix-oriented |
| Windows | Best-effort | No recorded Windows CI/test run; paths/PTY/process behaviour unverified |
| Other architectures (ARM etc.) | Not claimed | Untested; Rust extension would need a local build |

### Rust (optional native extension)

| Item | Level | Evidence |
| --- | --- | --- |
| Rust stable, workspace crates (`cargo test`) | **Tested** | Cargo tests + Rust CI green (2026-12-21) |
| Native PyO3 extension built locally (maturin) | **Tested** | Parity tests vs Python fallbacks |
| Prebuilt wheels for any platform | Not claimed | Nothing is published; build from source or use fallbacks |
| No Rust at all | **Supported** | Every native function has a Python fallback; `SPANSTACK_DISABLE_NATIVE=1` forces it |

No specific minimum Rust version (MSRV) is declared or tested yet;
declaring one is a pre-1.0 task.

### Node / frontend

| Item | Level | Evidence |
| --- | --- | --- |
| Node for JS SDK tests (`node --test`) | **Tested** | SDK suites + Frontend CI `sdk` leg green (2026-12-21) |
| React 19 / Vue 3.5 / Next 16 / Nuxt 4 templates | **Tested-built** | npm-installed, typechecked, built, HTTP-smoke-served 2026-12-21; Frontend CI matrix green |
| Exact Node version floor | Best-effort | No `engines` floor is published/tested across versions yet; use a current LTS |
| Angular/Svelte/etc. adapters | Not claimed | Registry entries only (PLANNED), except visual codegen compile checks |
| Browsers (Studio/generated apps) | Best-effort | Standard HTML/JS; no browser-matrix test recorded |

### Databases

| Database | Level | Evidence |
| --- | --- | --- |
| SQLite (stdlib, WAL) | **Tested** | Full ORM/database suites, examples, templates |
| PostgreSQL 16.2 | **Tested (limited)** | Live-tested 2026-12-21 over local Unix socket; TCP/password/SSL unverified |
| MySQL / MariaDB | Best-effort | Dialect SQL generation tested; **live server not verified** |
| SQL Server / Oracle / CockroachDB / MongoDB / Redis | Not claimed | PLANNED |

### External services

AI providers, OAuth/OIDC identity providers, SAML, Stripe/payments,
SMTP, S3, SMS/push: **mock/subset-tested only, live not verified**
(see compatibility matrix). First live use is integration testing.
The bundled `local` AI provider is a deterministic offline stand-in,
not a real model.

## What support means in practice

- Reproducible bugs on the latest alpha in a Tested environment get
  priority. Best-effort environments: reports welcome, reproduction
  help appreciated.
- Security reports follow [../SECURITY.md](../SECURITY.md)
  (private, best-effort, no bounty, no SLA).
- Questions follow [../SUPPORT.md](../SUPPORT.md).
- Support never upgrades a status claim: a feature becomes
  "supported/tested" only when evidence is recorded in
  feature-status/compatibility.
