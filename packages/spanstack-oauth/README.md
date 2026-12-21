# spanstack-oauth

OAuth2 social login for Spanstack: authorization-code flow with PKCE,
stdlib-only. **Status: TESTED-MOCK** — the full flow is tested against
recorded-shape provider fixtures through an injectable transport; no live
Google/GitHub call has been made. Identity comes from the provider
userinfo endpoint; `id_token`s are returned **unverified** (see Limits).

- Generic `OAuthProvider` from a `ProviderConfig`, plus `google_provider`
  / `github_provider` presets (GitHub private-email fallback via
  `/user/emails`, primary+verified preferred).
- `begin_authorization()` generates state + nonce + PKCE verifier and the
  redirect URL; persist them server-side or pass an `InMemoryStateStore`
  (single-process) and finish with `authenticate_with_store()`.
- Callback validation: provider `error` param, constant-time state check,
  missing code, token-endpoint errors (JSON and GitHub form-encoded),
  missing email (`MissingEmailError`, opt out with `require_email=False`).
- `SocialUser` mapping: `provider`, `provider_id`, `email`, `name`,
  `avatar_url`, `email_verified`, raw profile.
- Account linking: `AccountLinker(store, find_or_create, get_user=...)`
  with `InMemoryLinkStore`; implement `AccountLinkStore` over your DB in
  production. Only auto-link by email when `email_verified` is true.
- Transport is injectable: `transport(HttpRequest) -> HttpResponse`.
  Default is `UrllibTransport`.

```python
from spanstack_oauth import google_provider, InMemoryStateStore

store = InMemoryStateStore()
google = google_provider(client_id, client_secret, "https://app.example.com/auth/google/callback")
request = google.begin_authorization(store=store)
# redirect the browser to request.url ...
user, tokens, pending = google.authenticate_with_store(callback_params, store=store)
```

## Limits

- No OIDC id_token signature validation — verify with a proper OIDC
  library before trusting claims; `verify_nonce` only compares the nonce
  on already-validated claims.
- No token storage/refresh scheduling (a `refresh()` call exists), no
  provider discovery, no device/implicit flows.
- `InMemoryStateStore`/`InMemoryLinkStore` are single-process.
