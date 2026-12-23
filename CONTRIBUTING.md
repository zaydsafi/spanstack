# Contributing to Spanstack

Spanstack — Build Anything. Connect Everything.

Spanstack is **0.24.0-alpha**: unpublished, not production-ready, and
still moving quickly. Contributions are welcome, but please read the
honesty rules below — they are the project's core convention. See
also [GOVERNANCE.md](GOVERNANCE.md), [SUPPORT.md](SUPPORT.md),
[SECURITY.md](SECURITY.md) and
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Before you start

- **Bugs**: check [docs/known-limitations.md](docs/known-limitations.md)
  and [docs/feature-status.md](docs/feature-status.md) first — some
  behaviour is a documented mock/subset/structural limit, not a bug.
  Then open an issue with the bug-report template.
- **Features / API changes**: open an issue first (problem, proposed
  API, alternatives). Large or breaking changes need an ADR in
  [docs/architecture/decisions/](docs/architecture/decisions/README.md).
- **Security issues**: never a public issue — see
  [SECURITY.md](SECURITY.md).
- Work milestone by milestone; do not build the whole vision in one
  pull request. Small, reviewable PRs land fastest.

## Setup (from source — Spanstack is not on PyPI yet)

Requirements: Python 3.11+ (3.13 is the tested interpreter), `uv`.
Rust (stable) and Node are optional: Rust builds the native
accelerator (Python fallbacks are identical), Node runs the JS SDK
tests and frontend template builds.

```bash
git clone <repository-url> spanstack
cd spanstack
uv sync
uv run spanstack --version
uv run spanstack doctor
uv run pytest -q
```

Optional native extension:

```bash
uv run maturin develop --manifest-path native/crates/spanstack-native/Cargo.toml
cargo test
```

## Making a change

- Every module: clear responsibility, public API, implementation,
  configuration, error handling, tests, documentation.
- Add or update tests for behaviour you change; a fix without a
  regression test needs a stated reason.
- Update the docs that describe the change, and keep status honest:
  `docs/feature-status.md` (PLANNED / IN DEVELOPMENT / IMPLEMENTED /
  TESTED / PRODUCTION READY), `docs/compatibility.md` evidence, and
  `CHANGELOG.md` for user-visible or breaking changes.
- Respect API stability tiers in
  [docs/api-stability.md](docs/api-stability.md) and the
  [deprecation policy](docs/deprecation-policy.md): warn before
  removing, name the replacement, call out breaks in the changelog.
- Never replace a real implementation with a mock to claim
  completion. Mock/subset/structural work must be labelled as such.
- Never expose API keys, passwords or secrets — in code, tests,
  fixtures, logs, or issues. Use synthetic values in tests.
- Research dependencies for maintenance, security, licensing and
  compatibility before adopting them; prefer minimal dependencies
  (the runtime is standard-library-first, zero runtime deps).
- No destructive operations (data deletion, force-push, history
  rewrite) without maintainer authorization.

## Checks before submitting

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy packages
cargo test
cargo fmt --check
cargo clippy --all-targets
node --test packages/spanstack-frontend/js/tests/*.test.js   # if JS changed
```

CI (Python, Rust, Frontend workflows) must be green. If a check
cannot run in your environment, say so in the PR instead of claiming
it passed.

## Pull requests

Use the pull-request template. In particular:

- Link the issue/ADR, describe the change and its user impact.
- State test evidence honestly (what ran, what was skipped, what is
  mock/subset/structural).
- Flag breaking changes, deprecations, and doc/status updates.
- Keep generated files and lockfiles consistent with their sources;
  do not hand-edit machine-generated docs without updating the
  generator data (see the header of `docs/compatibility.md`).

## Licensing of contributions

By contributing you agree your contribution is licensed under the
project licence in [LICENSE](LICENSE) (MIT, a placeholder choice the
maintainer may change before public release — see
[GOVERNANCE.md](GOVERNANCE.md)). Only contribute code you have the
right to license, and call out any third-party code or assets with
their licence.
