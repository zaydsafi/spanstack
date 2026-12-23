<!-- Spanstack is 0.24.0-alpha: status claims must never be stronger than evidence. -->

## Summary

<!-- What does this change, and why? Link the issue / ADR. -->

Closes #

## Type of change

- [ ] Bug fix
- [ ] Feature (existing package)
- [ ] New package / subsystem
- [ ] Breaking API change (deprecation plan below)
- [ ] Deprecation (replacement named, warning added)
- [ ] Documentation / community files only
- [ ] Live verification of a mock/subset (evidence below)

## Test evidence (honest)

<!-- What actually ran, what was skipped, what remains mock/subset/structural.
     Do not claim checks you did not run. -->

- [ ] `uv run pytest`
- [ ] `uv run ruff check .` and `uv run ruff format --check .`
- [ ] `uv run mypy packages`
- [ ] `cargo test` / `cargo fmt --check` / `cargo clippy --all-targets` (if Rust touched)
- [ ] Node SDK tests (if JS touched)
- [ ] Manual / real-HTTP smoke (describe):

## Docs and status

- [ ] User-facing docs updated
- [ ] `docs/feature-status.md` / `docs/compatibility.md` evidence updated honestly
- [ ] `CHANGELOG.md` entry added (required for user-visible or breaking changes)
- [ ] ADR added/updated in `docs/architecture/decisions/` (large or breaking changes)

## Breaking changes / deprecations

<!-- None, or: what breaks, who is affected, replacement, migration note.
     See docs/api-stability.md and docs/deprecation-policy.md. -->

## Security / privacy

- [ ] No secrets, tokens, or personal data in code, tests, or fixtures
- [ ] Security-sensitive areas reviewed (auth, crypto, SQL, paths, uploads, templates/raw output, plugins)
- [ ] New dependencies checked for maintenance, security, and licence (or none added)
