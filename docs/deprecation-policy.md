# Deprecation policy

How Spanstack retires public API without surprising users. Applies
together with [api-stability.md](api-stability.md) (tiers),
[support-policy.md](support-policy.md) (supported lines), and
[compatibility.md](compatibility.md) (versioning summary).

## Principles

1. **Warn before removing.** A public API is deprecated first, with
   a runtime warning where feasible, and removed only later.
2. **Name the replacement.** Every deprecation states what to use
   instead, or explicitly that there is no replacement.
3. **Changelog everything.** Deprecations, removals, and breaking
   changes are called out in `CHANGELOG.md` so
   `spanstack upgrade check` can surface them.
4. **No silent breaks.** If a break is unavoidable (security fix,
   correctness), it is still changelogged as breaking with a
   migration note.

## Timeline

### Alpha (today, 0.x)

- Alpha minor releases **may** break Beta/Experimental APIs, but
  deprecation-first is still the default where feasible:
  deprecate in one minor (warning + changelog), remove in a later
  minor.
- Immediate removal without a warning period is reserved for
  security fixes, APIs that never worked, and Internal/Planned
  surface (which carries no promise).
- There is no supported old alpha line, so users are expected to
  upgrade and read the changelog between minors.

### From 1.0.0 (semver)

- **Stable** API: deprecated for at least one full minor release
  (runtime `DeprecationWarning` + changelog + docs note naming the
  replacement), removed only in the next major release.
- **Beta** API: deprecated for at least one minor where feasible;
  breaking changes allowed in minors with changelog + migration
  notes.
- **Experimental** API: may change or be removed in any minor;
  changelogged, warning where feasible.
- **Internal / Planned**: no deprecation promise.

Version numbers follow semver from 1.0.0: MAJOR = breaking Stable
changes, MINOR = backward-compatible features, PATCH =
backward-compatible fixes (including security fixes on the latest
line; see support policy for backports/LTS, neither of which exists
yet).

## How a deprecation is implemented

1. Mark it in code (docstring + `DeprecationWarning` naming the
   replacement and the earliest removal version), in docs, and in
   `CHANGELOG.md` under a "Deprecated" heading.
2. Keep the old behaviour working during the deprecation window;
   tests for the old path stay until removal.
3. On removal, delete code + tests together, and add a "Removed /
   Breaking" changelog entry with the migration path.
4. Generated projects/templates: a layout or generator change is a
   breaking change for generated code — changelog it and note
   whether regeneration or a manual edit is the migration.

## Exceptions

- **Security**: a vulnerable API may be changed or removed
  immediately in a patch/alpha release; the changelog explains why
  and what to use instead (details coordinated per
  [../SECURITY.md](../SECURITY.md)).
- **Legal/naming**: trademark or licence changes required before
  public launch may rename packages/commands; such renames are
  changelogged as breaking with old→new mappings.
