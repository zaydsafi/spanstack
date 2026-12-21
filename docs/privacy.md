# Privacy center (`spanstack-privacy`)

Status: **TESTED** (0.21.0-alpha). Package README is the source; mirrored here.

Consent records and categories, cookie-consent state serialization, a
consent audit history, data-export and deletion request workflows (with a
grace period), retention policies with an expired-record finder, and a
subject rights summary. Stdlib only, no network, no persistence; time is an
injected clock. Categories, TTLs and grace periods are configurable —
nothing here encodes one jurisdiction's law.

```python
from spanstack_privacy import ConsentManager, PrivacyCenter

center = PrivacyCenter(export_ttl_days=7, deletion_grace_days=30)

center.consent.grant("user-1", ["analytics"], source="banner")
center.consent.has_consent("user-1", "marketing")  # False: opt-in default
center.consent.cookie_value("user-1")  # URL-safe cookie value
center.consent.history("user-1")  # audited changes only

center.register_export_provider("profile", lambda sid: {"email": "..."})
export = center.request_export("user-1")  # pending
center.process_export(export.id)  # -> ready (expires in 7d)
center.export_data(export.id)  # assembled sections

center.register_eraser("profile", lambda sid: delete_profile(sid))
deletion = center.request_deletion("user-1")  # pending
center.approve_deletion(deletion.id)  # grace period starts
center.execute_deletion(deletion.id)  # refused until grace ends
center.due_deletions()  # for your scheduler

center.set_retention("analytics", days=90)
center.find_expired(records)  # dicts/objects with category + created_at
center.rights_summary("user-1")
```

## Rules

- `necessary` categories are always on; trying to switch one off (directly
  or via a cookie) is an error, and unknown categories are refused rather
  than silently ignored. Everything else defaults to **not granted**.
- The audit history records only actual changes, with previous value,
  timestamp, source and policy version.
- Export: `pending → processing → ready → expired` (payload dropped on
  expiry), or `failed` with the provider error recorded and reprocessable.
  Provider output must be JSON-serializable.
- Deletion: `pending → approved` (grace period; cancellable) `→ completed`,
  or `rejected`/`cancelled`. Execution runs registered erasers; if one
  raises, the request stays approved and a retry skips finished erasers.
  `force=True` bypasses the grace period — your call to make and log.
- Retention: a record is expired when `created_at < now - days` for its
  category. Categories without a policy are never expired by the finder.

## Honest limits

- In-memory only: records, history and requests vanish on restart; no
  database, no background scheduler, no email/download delivery — wire
  `process_export`/`due_deletions`/`find_expired` into your own jobs.
- The cookie value is **unsigned** base64 JSON: a client can forge it.
  Treat it as a UI claim and keep the server-side record (this manager, or
  your DB) as the source of truth, or sign it yourself.
- Providers/erasers are trusted callables; this package cannot verify an
  eraser actually deleted anything, and export assembly holds the whole
  payload in memory (no streaming, no archive format).
- This is workflow plumbing, not legal advice and not a compliance claim
  for GDPR/CCPA/any other regime; which categories, periods and rights
  apply is your determination.
