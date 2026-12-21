# Memberships (`spanstack-memberships`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Membership/subscription domain core for Spanstack: plans (price + currency,
monthly/yearly interval, trial days, entitlement set), the subscription
lifecycle (`trialing`/`active`/`past_due`/`canceled`/`expired`), cancel at
period end vs immediate, plan changes with Decimal proration, renewal
charge generation, dunning retries with a grace window and final cancel,
entitlement checks, and MRR per currency. Stdlib only; no network, no
persistence, no payment processing.

Global-first: no locale, timezone or currency defaults. Datetimes must be
timezone-aware, every plan names its currency explicitly (3-letter code),
money is `Decimal` (floats rejected), and MRR is grouped per currency —
never summed across. Periods use calendar arithmetic (Jan 31 monthly ends
Feb 28/29, clamped).

```python
from datetime import UTC, datetime, timedelta
from spanstack_memberships import DunningPolicy, Memberships

m = Memberships(
    clock=lambda: datetime(2026, 1, 1, tzinfo=UTC),
    dunning=DunningPolicy(retry_offsets_days=(1, 3, 7), grace_days=14),
)
pro = m.add_plan("Pro", "20", "USD", "monthly", trial_days=14, entitlements=["export", "api"])
sub = m.subscribe("customer-1", pro.id)  # trialing, no charge yet
m.has_entitlement("customer-1", "export")  # True during trial
charges = m.advance(datetime(2026, 1, 15, tzinfo=UTC))  # trial converts, 1 charge
m.change_plan(sub.id, other_plan_id)  # Proration(credit, debit, net_due)
m.cancel(sub.id)  # at period end -> expired
m.cancel(sub.id, immediate=True)  # -> canceled, access ends now
m.mark_payment_failed(sub.id)  # past_due + retry schedule
m.process_dunning()  # [DunningAction retry/canceled]
m.mrr()  # {"USD": Decimal(...)} per currency
```

## Pieces

- `add_plan(name, price, currency, interval, trial_days=, entitlements=,
  plan_id=)`; `deactivate_plan` stops new subscriptions, existing ones renew.
  One live subscription per customer+plan (`DuplicateError`); different
  plans for one customer are fine (add-ons).
- `subscribe(customer, plan, start=, trial_days=)` — trial override per
  subscription. `advance(now)` (alias `generate_renewals`) sweeps time:
  trials convert with a charge, ended periods renew catching up one charge
  per period, scheduled cancels become `expired` at the boundary.
- `change_plan` proration is `Decimal` throughout, unrounded to minor units
(repeating fractions use Decimal context precision): same interval
  keeps the period end (credit unused old, debit remaining new); a
  different interval starts a fresh period (debit = full new price);
  trialing switches free. Cross-currency changes raise — no FX here.
  Negative `net_due` is credit the host owes back; nothing is charged.
- Dunning: `mark_payment_failed` enters `past_due`; `process_dunning`
  emits `retry` actions at the policy offsets and cancels when grace ends.
  The host attempts the charge and reports via `mark_payment_succeeded`
  (back to `active`; call `advance` to catch up periods) or fails again.
- Entitlements: trialing/active grant their plan's set (a scheduled cancel
  keeps access until period end); `past_due` keeps access through grace;
  canceled/expired grant nothing. `customer_entitlements` unions live plans.
- `mrr(include_trialing=False)` counts active only (yearly = price/12,
  unrounded); `arr()` is MRR x 12. `past_due` never counts.

## Honest limits

- In-memory, single-process domain core: no database, no payment gateway,
  no invoices/tax/discounts/coupons, no usage-based billing, no seats.
  `Renewal`/`Proration` are charge instructions for the host to collect.
- No currency conversion (pair with spanstack-money); no proration rounding
  to minor units — the host decides how to round for its gateway.
- Time only moves when the host calls `advance`/`process_dunning` (or
  passes `now=`); there is no scheduler or background job.
- IDs are process-local sequences (`plan-1`, `subscription-1`, ...); hosts
  that persist must map or replace them.
