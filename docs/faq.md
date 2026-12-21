# FAQ & Troubleshooting

## Is Spanstack production-ready?

No. 0.13.0-alpha, unpublished, trademark/domain/namespace not cleared.
See [known-limitations.md](known-limitations.md).

## `spanstack doctor` says a package is MISSING

Run `uv sync` in the repository root (workspace installs all 22
packages). Native Rust is optional — Python fallbacks are identical.

## AI chat answers look canned

The default `local` provider is a deterministic offline stand-in, not
a real model. Real providers need your own API key in environment
variables and are mock-tested only — first live use is integration
testing. See [ai.md](ai.md).

## PostgreSQL/MySQL connection fails

Dialects are SQL-tested but not live-verified; drivers are optional
and lazily imported. SQLite is the fully tested database.

## Studio desktop app won't build

It is source only (DESKTOP-BUILD-NOT-VERIFIED). Use web mode:
`spanstack studio`. See [studio.md](studio.md).

## Plugin permission denied

Plugins must declare permissions in `plugin.json` and the host must
grant them. Permissions are a contract, not a sandbox — only install
plugins you trust. See [plugins-registry.md](plugins-registry.md).

## Where are benchmarks / performance claims?

Only measured numbers in `benchmarks/RESULTS.md` (one machine).
No fastest-framework claim is made. See [benchmarks.md](benchmarks.md).

## Upgrade between versions

`spanstack upgrade check <from> <to>` summarizes changelog entries and
flagged breaking notes. Alpha APIs may break between minors.
