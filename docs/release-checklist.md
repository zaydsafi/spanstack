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
- [ ] **CI**: generated workflows actually run green on a hosted CI
  (they are written but unproven; no push has been authorized).
- [ ] **Hosting**: docs site + package index hosting decided and
  provisioned; multi-version docs if promised.
- [ ] License finalised (MIT is a placeholder choice), security
  contact + disclosure policy published.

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
