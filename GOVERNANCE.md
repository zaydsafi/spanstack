# Governance

Spanstack is a young, pre-release project (0.24.0-alpha, unpublished).
This document describes how decisions are made today and how that is
expected to change before a public 1.0.0 launch. It is intentionally
simple; it will be revised as the contributor base grows.

## Roles

- **Maintainer (placeholder): Salahuddin** — project owner and, for
  now, sole maintainer. Final decision-maker on scope, releases,
  licensing, naming/trademark, and this governance document.
- **Contributors** — anyone who opens an issue or pull request.
  Contributions are welcome under [CONTRIBUTING.md](CONTRIBUTING.md)
  and the [Code of Conduct](CODE_OF_CONDUCT.md).
- **Reviewers / co-maintainers** — none yet. The maintainer may
  invite trusted contributors to review or merge in defined areas;
  such appointments will be recorded here when they happen.

No foundation, steering committee, or formal voting body exists yet,
and none should be implied.

## Decision process

1. **Small fixes** (bugs, docs, tests): open a pull request; the
   maintainer reviews and merges. Lazy consensus applies — if review
   raises no objection, it lands.
2. **Features and API changes**: open an issue first describing the
   problem, proposed API, and alternatives. Significant or breaking
   changes need an Architecture Decision Record in
   [docs/architecture/decisions/](docs/architecture/decisions/README.md)
   before implementation.
3. **Breaking changes** follow
   [docs/deprecation-policy.md](docs/deprecation-policy.md) and
   [docs/api-stability.md](docs/api-stability.md): alpha minors may
   break, but every break is called out in `CHANGELOG.md`.
4. **Releases**: cut by the maintainer following
   [docs/release-checklist.md](docs/release-checklist.md). Nothing is
   published to PyPI/npm/crates.io until the launch gates there
   (trademark, domain, namespace, CI, hosting, licence, security
   contact) are cleared.
5. **Disagreements**: discuss in the issue/PR with evidence
   (reproductions, benchmarks, prior art). If consensus is not
   reached, the maintainer decides and records the rationale in the
   thread or an ADR. Decisions can be revisited with new evidence.

## Honesty rules (project-wide)

- Feature status is never stronger than its evidence
  ([docs/feature-status.md](docs/feature-status.md),
  [docs/compatibility.md](docs/compatibility.md)): mock, subset,
  structural, and planned work is labelled as such.
- No performance, security, compliance, or production-readiness
  claim without a reproducible measurement or audit behind it.
- Secrets never enter the repository; security reports stay private
  until fixed ([SECURITY.md](SECURITY.md)).

## Licensing and naming

The MIT licence in [LICENSE](LICENSE) is a placeholder choice the
maintainer may change before any public release. The Spanstack name,
logo, domains, and package namespaces are **not** trademark-checked
or cleared; availability spot-checks are not clearance. Contributors
should not register Spanstack names/domains on the project's behalf.

## Changing this document

Governance changes are proposed by pull request and require
maintainer approval. Before 1.0.0 the maintainer will revisit:
co-maintainer appointments, a security contact, release-manager
rotation, and whether a broader contributor model is needed.
