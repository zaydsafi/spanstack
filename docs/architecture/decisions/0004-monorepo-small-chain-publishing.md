# ADR 0004: Monorepo with small-chain package publishing

- Status: Accepted; **publishing has not started** (nothing on
  PyPI/npm/crates.io at 0.24.0-alpha)
- Related: [../../release-checklist.md](../../release-checklist.md),
  [../../api-stability.md](../../api-stability.md)

## Context

Spanstack is 82 Python packages plus JS SDKs and Rust crates that
evolve together (one version line, cross-package tests, generated
projects vendoring a consistent snapshot). Publishing 82 packages
independently from day one would create version-skew and namespace
risk before names are even cleared; a single mega-package would
force every user to install everything and blur API tiers.

## Decision

Develop in **one monorepo** (uv + Cargo workspaces) with one
version line. When publishing begins — only after the launch gates
(trademark, domain, namespace reservation, hosting, licence,
security contact) — publish as a **small chain of packages**:
a core chain users actually install (e.g. core/http/routing/mvc/
database/orm/auth/cli and their dependencies), with optional/domain
packages published as opt-ins, rather than 82 simultaneous
first releases or one monolith. JS SDKs (`@spanstack/*`) and Rust
crates follow the same rule once their namespaces are verified.
Until then, source installs and vendored generated apps are the
distribution mechanism, and docs must say so.

## Consequences

- Cross-package changes land atomically with full-suite CI; version
  consistency is tool-checked (`validate_release`).
- First public release can be reviewed package-by-package; API
  tiers (Beta core vs Experimental domain) map onto the chain.
- Costs: monorepo tooling, lockfile churn, and release tooling
  (artifacts/SBOM/checksums) must handle many packages.
- Not claimed: any namespace is reserved or cleared; availability
  spot-checks are not clearance. Exact chain membership is a
  pre-launch decision recorded by superseding this ADR if needed.

## Alternatives considered

- Publish every package at once: rejected — namespace/support
  burden and skew risk before demand is proven.
- Single `spanstack` mega-package only: rejected — install weight,
  blurred stability tiers, no opt-in domain packages.
- Split into many repositories now: rejected — atomic changes and
  honest cross-package status are worth more at alpha stage.
