# spanstack-registry

Spanstack package registry + marketplace backend (Milestone 12).
Stdlib-only, standalone (`spanstack-plugins` is an optional lazy import
used only for install-then-enable).

- **Store** (`RegistryStore`): file-backed (`index.json` + artifacts),
  immutable versions (republish → 409), yank, search, download stats,
  categories, ratings/reviews, featured/trending, sanitized README
  rendering, updates-available. API keys stored as SHA-256 hashes.
- **Server** (`create_registry_app`): standalone ASGI app —
  publish/yank/search/detail/versions/download/categories/featured/
  trending/stats/reviews under `/registry/*`. Publish/yank require an
  API key when keys are configured (`X-API-Key` / Bearer); no keys =
  open local registry. `serve_registry()` runs it on stdlib HTTP.
- **Client** (`RegistryClient`): local-directory or HTTP transport;
  publish (zips a plugin dir, checksum + optional HMAC signature),
  search, install with semver dependency resolution + conflict report,
  checksum/signature verification, safe extraction into
  `<project>/plugins/`, `spanstack-lock.json`, update/remove/list,
  rollback on failed installs.
- **Signing**: SHA-256 checksum + HMAC-SHA256 (`signing.py`) — shared
  secret, not public-key; see `docs/plugins-registry.md`.
- **Marketplace** (`Marketplace`): browse/detail/rate/install facade
  used by Studio's `/api/marketplace/*`.

A hosted public registry/marketplace is **PLANNED** — this package is
the local/private-registry implementation. Full guide:
`docs/plugins-registry.md`.
