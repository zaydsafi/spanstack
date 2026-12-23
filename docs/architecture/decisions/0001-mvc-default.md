# ADR 0001: MVC is the default application architecture

- Status: Accepted (implemented 0.22, applied across projects 0.23)
- Related: [../../mvc.md](../../mvc.md), [ADR 0002](0002-spans-views.md)

## Context

Spanstack grew as an API-first framework (decorator routes, resource
controllers, templates). Full-stack apps built with it (blog, Tasks,
CMS, templates) each invented their own page structure. A single,
conventional architecture was needed so generated projects, examples,
templates, and docs all teach the same shape.

## Decision

`spanstack new` generates an **MVC project by default**:
`app/models` (`spanstack_mvc.Model`, ORM + validation rules),
`app/views/*.spans`, `app/controllers` (`spanstack_mvc.Controller`),
routes module using the `Route` facade, `public/` assets.
Web resource routes (`index/create/store/show/edit/update/destroy`)
with named routes are the conventional CRUD shape.
`spanstack new --api` keeps the previous API-only style; the API
resource routes are unchanged.

## Consequences

- One mental model across framework, examples, templates, Studio.
- Generators (`make:model/controller/view/mvc`) scaffold the same
  layout; docs/quickstart teach MVC first.
- Existing API-style projects keep working via `--api`; no forced
  migration, but new docs assume MVC.
- MVC is Beta-tier API (see [../../api-stability.md](../../api-stability.md)):
  shape is intended to stabilise, alpha breaks still possible.
- Not claimed: client-side hydration/component framework; views are
  server-rendered (see ADR 0002).

## Alternatives considered

- Stay API-first with optional pages: rejected — full-stack use is a
  core goal and inconsistency was already visible.
- Adopt an external framework's conventions wholesale: rejected —
  Spanstack's own Model/View/Controller keeps zero runtime deps.
