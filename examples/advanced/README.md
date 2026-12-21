# Advanced example (0.15.0-alpha)

GraphQL (`/graphql` + playground), FTS5 search (`/search?q=`), i18n
negotiation (`/greet` with `Accept-Language: fa|ps|en`), idempotency +
request-id middleware (`POST /notes` with `Idempotency-Key`), health
probes (`/health/live`, `/health/ready` via `application`).

Run: `spanstack dev --app examples/advanced/main.py:app`
