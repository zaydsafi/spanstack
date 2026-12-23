# ADR 0006: Ready-made templates are optional and opt-in

- Status: Accepted (implemented 0.20; MVC layout applied 0.23)
- Related: [../../templates.md](../../templates.md),
  [ADR 0001](0001-mvc-default.md)

## Context

Users asked for complete starter applications (SaaS, store, booking,
LMS, helpdesk, social), but a framework whose default project is a
large prebuilt app teaches the template, not the framework, and
bloats every new project.

## Decision

Ready-made templates are **strictly opt-in**:
`spanstack new my-app` creates the minimal MVC project (default);
`spanstack templates` lists the catalog;
`spanstack new my-app --template <id>` generates a complete,
standalone full-stack app (Spanstack backend + `.spans` shell +
vanilla JS SDKs, framework vendored at generation time, runnable
with `python3 run.py`). Templates must be built with Spanstack
itself and ship their own tests; mock pieces (e.g. SaaS billing
`FakeGateway`) are labelled mock everywhere.

## Consequences

- The default path stays small and teachable (quickstart = MVC).
- Templates double as integration tests and honest demos of domain
  packages, including their limits (single-process, JSON document
  store, in-app notifications, demo seed accounts for local use).
- Vendored snapshots age: regenerate to refresh; vendor/ is not a
  public API (Internal tier).
- Not claimed: templates are production apps, real payments, or a
  substitute for modelling your own domain.

## Alternatives considered

- Make a template the default `new`: rejected — hides the framework
  and forces unwanted domain choices.
- External example repos only: rejected — generated, tested,
  version-consistent templates are stronger evidence.
