# Release checklist

Tooling: `spanstack_cli.release` (bump / changelog / notes / artifacts /
SBOM / checksums / signing / validation) and `spanstack_cli.audit`
(secrets scan, dependency inventory, unsafe-pattern grep).
**Nothing in this tooling publishes anything.**

## 0. Section 0.8 gates — REQUIRED before any public launch

These are **not done** and block a public release (alpha → 1.0.0):

- [ ] **Trademark**: "Spanstack" name/logo clearance search (and the
  Connected-S mark) in target jurisdictions.
- [ ] **Domain**: docs/product domain availability + registration.
- [ ] **Namespace**: PyPI package names (`spanstack`, `spanstack-*`), npm
  scope (`@spanstack/*`), crates.io names, GitHub org/repo — verify and
  reserve; today `file:` paths are used and names are unverified.
- [x] **CI (private repo)**: Python, Rust, and Frontend workflows
  run green on the private GitHub repo (2026-12-21; Frontend run
  50798652370, all 5 legs). Still open: macOS/Windows and
  Python 3.11/3.12 matrix legs, live-DB and visual-codegen jobs.
- [ ] **Hosting**: docs site + package index hosting decided and
  provisioned; multi-version docs if promised.
- [ ] License finalised (MIT is a placeholder choice), dedicated
  security/conduct contact published (policy text exists in
  `SECURITY.md` / `CODE_OF_CONDUCT.md`; contact address does not).

## Community / docs / policies evidence (release guide)

Status at 0.24.0-alpha. "Done" means the file exists in-repo and is
internally consistent; it does not clear the §0.8 launch gates.

| Guide item | Evidence | Status |
| --- | --- | --- |
| Security policy | `SECURITY.md` (supported versions, private reporting, scope, guidance) | Done; dedicated contact address **open** |
| Contributing guide | `CONTRIBUTING.md` (source setup, checks, honesty rules) | Done |
| Code of conduct | `CODE_OF_CONDUCT.md` (standards, reporting, enforcement ladder) | Done; dedicated contact **open** |
| Support policy | `SUPPORT.md` + `docs/support-policy.md` (tested vs best-effort matrix) | Done |
| Governance | `GOVERNANCE.md` (maintainer placeholder: Salahuddin; decision process) | Done; co-maintainers none yet |
| Issue templates | `.github/ISSUE_TEMPLATE/bug_report.yml`, `feature_request.yml`, `config.yml` | Done; `config.yml` URLs are `OWNER/REPO` placeholders to replace at launch |
| PR template | `.github/pull_request_template.md` | Done |
| Compatibility matrix | `docs/compatibility.md` + human addendum; `docs/support-policy.md` | Partial: generated tables lag CI/OS evidence — update `spanstack_cli.compat` data and regenerate |
| API stability | `docs/api-stability.md` (Stable/Beta/Experimental/Internal/Planned mapping) | Done; nothing Stable before 1.0 |
| Deprecation policy | `docs/deprecation-policy.md` | Done |
| Architecture decisions | `docs/architecture/decisions/` ADR 0001–0006 + index | Done |
| Quickstart tutorial | `docs/quickstart.md` (source install, MVC walkthrough, run/test) | Done; future `pip install` explicitly not available yet |
| README top restructure | `README.md` (status, install truth, quickstart, architecture, links; detail retained below) | Done |
| Roadmap P0/P1/P2 | `docs/roadmap.md` | Done |
| Licence | `LICENSE` (MIT) | Placeholder choice; finalise before launch |
| Changelog | `CHANGELOG.md` | Exists; per-release entries required by §3 |

## 1. Pre-release validation

- [ ] `validate_release(root)` — version consistency across all
  locations, CHANGELOG entry, LICENSE, no hard-coded version in
  tests, secrets scan clean. (The section-0.8 check fails by design
  until the gates above are cleared.)
- [ ] `audit_repo(root)` reviewed: unreviewed secret findings = 0;
  unsafe-pattern findings reviewed/allowlisted with reasons in
  `.spanstack-audit-allowlist`.
- [ ] Full test suite + ruff + mypy green; node tests for JS SDKs;
  cargo tests for native crates.
- [ ] Compatibility matrix (`docs/compatibility.md`) regenerated from
  `spanstack_cli.compat` data; no status stronger than its evidence.

## 2. Version bump

- [ ] `bump_version(root, "X.Y.Z-alpha", dry_run=True)` — review the
  diff (pyprojects, `__version__`, JS package.json + `@spanstack/*`
  deps, Cargo workspace/desktop, tauri.conf.json).
- [ ] Apply with `dry_run=False` (all-or-nothing, rollback on error),
  then regenerate lockfiles (`uv lock`, `cargo update -w` as needed)
  and fix any test that hard-codes the old version.
- [ ] Semver/deprecation policy in `docs/compatibility.md` honoured;
  breaking changes called out in the changelog for
  `spanstack upgrade check`.

## 3. Changelog and notes

- [ ] `changelog_from_commits(root, version, since=<last tag>)` as a
  draft (conventional commits), then hand-edit: highlights, breaking
  changes, honest status limits (mock/structural/subset items).
- [ ] `release_notes(version, changelog_section=...)` reviewed.

## 4. Artifacts

- [ ] `build_artifacts(root, out_dir)` — sdist+wheel per Python
  package via `uv build` (hatchling), JS tarballs. Inspect failures.
- [ ] Install at least one wheel into a clean venv and import it.
- [ ] `generate_sbom(root)` → `sbom.spdx.json` (SPDX 2.3; licenses as
  declared, `NOASSERTION` where unknown).
- [ ] `write_sha256sums(out_dir)` + `verify_sha256sums(out_dir)`.
- [ ] Sign `SHA256SUMS` (`sign_file`, HMAC or RSA) — local signing
  only; sigstore/GPG/platform code-signing are PLANNED and required
  before public distribution. Keys live in a secret store, never git.

## 5. Alpha → 1.0.0 path

1. Clear every section-0.8 gate above.
2. API freeze: public surface documented, deprecations warned for at
   least one minor, upgrade checker exercised on real changelogs.
3. Live verification upgrades: PostgreSQL/MySQL against real servers,
   at least one live AI provider, k8s manifests on a real cluster,
   Docker image built + run in CI, frontend templates npm-built,
   Studio in real browsers — or keep the honest lower status.
4. Security review (field encryption is unaudited ChaCha20+HMAC;
   SAML is a subset) and a supported-versions/LTS decision
   (`version_support_matrix()` — LTS is PLANNED, none exists yet).
5. Publish to the reserved namespaces, tag, and announce with the
   verified checksums/SBOM.
