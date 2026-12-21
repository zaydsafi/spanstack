# OAuth2 social login (`spanstack-oauth`) — TESTED-MOCK

Authorization-code + PKCE generic provider, Google/GitHub presets, state/nonce, userinfo mapping, account-linking hooks/store, injectable transport (mock-tested, no live provider contacted). Limits: `id_token` returned unverified (identity from userinfo; use spanstack-enterprise OIDC for verified ID tokens); in-memory stores single-process.
