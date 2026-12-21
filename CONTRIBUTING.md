# Contributing to Spanstack

Spanstack — Build Anything. Connect Everything.

## Setup

```bash
uv sync
uv run pytest -v
cargo test
```

Rust is optional for Python work; the native extension builds with
`uv run maturin develop --manifest-path native/crates/spanstack-native/Cargo.toml`.

## Rules (brief Part 29)

- Work milestone by milestone; do not build the whole vision in one step.
- Every module: clear responsibility, public API, implementation,
  configuration, error handling, tests, documentation.
- Never replace real implementations with mocks to claim completion.
- Update `docs/feature-status.md` honestly (PLANNED / IN DEVELOPMENT /
  IMPLEMENTED / TESTED / PRODUCTION READY).
- Never expose API keys, passwords or secrets. No destructive operations
  without authorization.
- Research dependencies for maintenance, security, licensing and
  compatibility before adopting them; prefer minimal dependencies.
- Run before submitting: `uv run pytest`, `uv run ruff check .`,
  `uv run ruff format .`, `uv run mypy packages`, `cargo test`,
  `cargo fmt --check`, `cargo clippy --all-targets`.
