# Architecture Decision Records

Short records of significant, hard-to-reverse decisions: context,
decision, consequences, and honest status. New large or breaking
changes should add an ADR before implementation (see
[../../../GOVERNANCE.md](../../../GOVERNANCE.md) and
[../../../CONTRIBUTING.md](../../../CONTRIBUTING.md)).

| ADR | Title | Status |
| --- | --- | --- |
| [0001](0001-mvc-default.md) | MVC is the default application architecture | Accepted (0.22) |
| [0002](0002-spans-views.md) | `.spans` files are the view layer | Accepted (0.22–0.23) |
| [0003](0003-python-orchestration-rust-optional.md) | Python orchestration, Rust optional acceleration | Accepted (Phase 1) |
| [0004](0004-monorepo-small-chain-publishing.md) | Monorepo with small-chain package publishing | Accepted; publishing not started |
| [0005](0005-global-first-i18n.md) | Global-first i18n, money, timezones, RTL | Accepted (0.19) |
| [0006](0006-optional-templates.md) | Ready-made templates are optional and opt-in | Accepted (0.20) |

## Format

Each ADR: title, status/date, context, decision, consequences
(including what is explicitly **not** claimed), alternatives
considered. Superseded ADRs are kept and marked, never deleted.
