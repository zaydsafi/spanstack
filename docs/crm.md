# CRM (`spanstack-crm`)

Status: **TESTED** (0.21.0-alpha). Package README is the source; mirrored here.

CRM domain core for Spanstack: contacts/companies, a configurable deals
pipeline (move with validation, won/lost/reopen, append-only history),
activities/tasks with due/complete/overdue queries, notes, tags,
explainable rule-based lead scoring, and contact import with dedupe.
Stdlib only; no network, no persistence.

Global-first: no locale, timezone, currency or phone-country defaults.
Datetimes must be timezone-aware, every deal names its currency
explicitly (3-letter code), phone numbers are only digit-normalized,
and pipeline totals are grouped per currency — never summed across.

```python
from datetime import UTC, datetime, timedelta
from spanstack_crm import CRM, ImportStrategy

crm = CRM(stages=["lead", "qualified", "proposal", "negotiation"])
company = crm.add_company("Acme", domain="acme.example")
ada = crm.add_contact(
    "Ada",
    email="ADA@acme.example",
    phone="+1 (555) 010-2030",
    company_id=company.id,
    tags=["engaged"],
    fields={"title": "Chief Engineer", "employees": 80},
)
deal = crm.add_deal("Platform rollout", "12000", "USD", contact_id=ada.id)
crm.move_deal(deal.id, "qualified")
crm.win_deal(deal.id)

task = crm.add_activity("Follow up", datetime.now(UTC) + timedelta(days=1), contact_id=ada.id)
crm.overdue_activities()  # uses injected clock / now= param
crm.score_lead(ada.id).explain()  # per-rule points breakdown
crm.import_contacts(
    [{"name": "Ada L.", "email": "ada@acme.example"}], strategy=ImportStrategy.MERGE
)  # dedupe report
crm.pipeline_totals()  # {stage: {currency: Decimal}} open deals
crm.conversion_stats()  # total/open/won/lost, win & conversion rate
```

## Pieces

- `CRM(stages=..., strict_order=False, clock=..., scorer=...)`: stages are
  configurable; strict mode allows only the next stage. Moving a won/lost
  deal, moving to an unknown/same stage, or closing twice raises.
- Contacts dedupe on normalized email, then phone (`DuplicateError` on
  direct add; import reports instead). `search_contacts`/`search_deals`
  filter by text, tag, company, stage, status and minimum value.
- `LeadScorer` / `ScoringRule`: operators `exists/eq/contains/in/gte/lte`
  over contact attributes and custom `fields`; every score carries a
  per-rule breakdown (`ScoreResult.explain()`). Negative points allowed.
- Import `skip` leaves duplicates untouched; `merge` fills only blank
  fields, unions tags, adds missing custom fields — never overwrites a
  non-empty value. Bad rows land in `ImportReport.errors`, not exceptions.
- Activities: `add_activity` / `complete_activity` / `overdue_activities(now)`
  / `due_activities(start, end, assignee=...)`; notes attach to a contact,
  company or deal; tags apply to all three (`tag_counts()`).

## Honest limits

- In-memory, single-process domain core: no database, no multi-process
  coordination, no auth/permissions, no email/calendar sync, no UI. The
  host owns persistence, identity, authorization and backups.
- Search is a naive case-insensitive substring scan; no ranking, stemming
  or external index. Lead scoring is transparent rules only — no ML.
- No currency conversion (pair with spanstack-money), no recurring tasks,
  no reminders/notifications, no audit log beyond per-deal history.
- IDs are process-local sequences (`contact-1`, ...); hosts that persist
  must map or replace them.
