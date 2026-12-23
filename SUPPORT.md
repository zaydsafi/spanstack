# Support

Spanstack is **0.24.0-alpha**, unpublished and not production-ready.
Support is best-effort and community-style; there is no paid support,
no SLA, and no supported production deployment yet.

## Before asking

1. Check the docs: [quickstart](docs/quickstart.md),
   [getting started](docs/getting-started.md), [FAQ](docs/faq.md),
   [feature status](docs/feature-status.md),
   [known limitations](docs/known-limitations.md),
   [compatibility](docs/compatibility.md) and the
   [support policy](docs/support-policy.md).
2. Run `uv run spanstack doctor` and `uv run spanstack --version`
   from the repository root and note the output.
3. Try to reproduce with the smallest example (a generated
   `spanstack new` project or an `examples/` app) on the latest
   alpha. Earlier alphas are unsupported — upgrade first.

## Where to ask

| Need | Channel |
| --- | --- |
| Bug in Spanstack | GitHub issue using the bug-report template (once issues are open) |
| Feature idea | GitHub issue using the feature-request template |
| Question / how-to | GitHub Discussions if enabled; otherwise an issue labelled as a question |
| Security vulnerability | **Privately** — see [SECURITY.md](SECURITY.md); never a public issue |
| Code of conduct concern | Privately to the maintainer — see [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) |

Until the repository is public, these channels are placeholders for
the launch setup; the maintainer is **Salahuddin** (see
[GOVERNANCE.md](GOVERNANCE.md)).

## What to include

Version/commit, OS, Python/Rust/Node versions, the exact command,
expected vs actual behaviour, and a minimal reproduction. Remove
secrets, tokens, and personal data from logs before posting.

## What support covers

- Reproducible bugs on the latest alpha in a tested environment
  (see [docs/support-policy.md](docs/support-policy.md)).
- Documentation corrections and clarifications.

Best-effort only: untested OS/Python/Node combinations, mock/subset
integrations against live third-party services, and generated
deployment templates. Not covered: production incidents (alpha —
do not run production on it), third-party services themselves, and
applications built with Spanstack beyond framework bugs.
