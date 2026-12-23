# ADR 0002: `.spans` files are the view layer

- Status: Accepted (implemented 0.22, framework pages converted 0.23)
- Related: [../../mvc.md](../../mvc.md), [ADR 0001](0001-mvc-default.md)

## Context

Spanstack has its own language (`.spans` programs) and a Jinja-like
template engine (`spanstack-templates`). MVC views needed one syntax
that is recognisably Spanstack, XSS-safe by default, and sandboxed —
without forcing every file type (Python/CSS/JS/TS) into `.spans`.

## Decision

Framework **pages are `.spans` view files**: first line `@view`
(distinguishing them from `.spans` programs, which the language
checker/formatter/linter handle separately), with `@extends`,
`@section/@yield`, `@include`, `@component`, `@if/@foreach`,
`@csrf/@method`, escaped `{{ }}` output by default and explicit raw
`{!! !!}`. Only registered helpers (`url/route/asset/csrf/old/
method_field`) are callable; arbitrary method calls and private
attribute access are forbidden. `ViewEngine` resolves names,
caches compiled views (mtime-invalidated), and rejects path
traversal outside the views directory.

Only framework pages use `.spans`. Python stays `.py`, CSS `.css`,
JavaScript/TypeScript `.js`/`.tsx`, generated visual sites `.html`.

## Consequences

- One view syntax for generated apps, templates, welcome/error/auth
  pages; escaping is the default, raw output is opt-in and the
  author's responsibility.
- The legacy template engine remains for compatibility; new pages
  should use `.spans` views.
- Not claimed: hydration, client components, or a general-purpose
  expression language in views — limits are by design (sandboxing).

## Alternatives considered

- Keep Jinja-like templates as the view layer: rejected — a second
  syntax to learn, and no Spanstack identity in pages.
- Convert all project files to `.spans`: rejected — breaks tooling
  and ecosystems for Python/CSS/JS for no user benefit.
