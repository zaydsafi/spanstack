# Donations (`spanstack-donations`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Donations domain core for Spanstack: fundraising campaigns with goals and
deadlines, one-time donations, recurring weekly/monthly pledges, exact
`Decimal` platform fees, goal progress, numbered donor receipts with plain-text rendering, top-donor reporting with anonymous handling, and refunds
that adjust every total. Stdlib only; no network, no persistence.

Global-first: no locale, timezone or currency defaults. Datetimes must be
timezone-aware, every campaign names its currency explicitly (3-letter
code) and donations must use it, money is `Decimal` (floats rejected), and
totals/top-donors are grouped per currency — never summed across.

```python
from datetime import UTC, datetime, timedelta
from spanstack_donations import Donations

donations = Donations(platform_fee_percent="2.9")  # clock= injectable
campaign = donations.create_campaign(
    "Library", "10000", "USD", datetime.now(UTC) + timedelta(days=90)
)
gift = donations.donate(campaign.id, "100.00", "USD", donor_name="Ada")
gift.fee, gift.net, gift.receipt_number  # 2.90, 97.10, "RCPT-000001"
print(donations.render_receipt(gift.id))

pledge = donations.create_pledge(campaign.id, "25", "USD", "monthly", donor_name="Ben")
donations.generate_due_donations()  # records due pledge donations
donations.campaign_progress(campaign.id)  # raised, net, fees, percent, counts
donations.top_donors(campaign.id)  # anonymous aggregated as "Anonymous"
donations.refund(gift.id, "40.00")  # partial; fee reversed proportionally
```

## Pieces

- `Donations(clock=..., platform_fee_percent=..., receipt_prefix="RCPT",
  minor_units={"JPY": 0})`: fee percent is manager-wide with a per-campaign
  override. Fees are exact Decimal arithmetic quantized half-up to the
  currency's minor unit (2 places unless overridden).
  `calculate_fee(amount, currency, percent)` exposes the same math.
- Campaigns: `draft → active → closed`, goal + currency + deadline.
  Donating/pledging to a non-active campaign or after the deadline raises
  `InvalidTransitionError`; a mismatched currency raises `ValidationError`.
- Donations issue a sequentially numbered receipt immediately;
  `get_receipt(id).render()` / `render_receipt(id)` produce plain text
  (campaign, donor, date, amount, fee, net, refunded amount if any).
  Anonymous donors render as `Anonymous` everywhere public, even if a name
  was stored privately.
- Pledges: `weekly`/`monthly`, `pause_pledge` / `resume_pledge` (missed
  periods are not back-billed) / `cancel_pledge`. Monthly pledges remember
  their anchor day (Jan 31 → Feb 28 → Mar 31).
  `generate_due_donations(now)` records one donation per due period
  (catching up missed periods, each dated at its due time); periods after
  the campaign deadline or on a closed campaign are not charged and the
  pledge is cancelled.
- Reporting: `campaign_progress` (raised = gross − refunds, net after fees,
  percent of goal — may exceed 100 — donation/donor counts), `top_donors`
  (grouped by donor email else name, per currency, anonymous aggregated),
  and `totals()` per currency across campaigns.
- `refund(id, amount=None)`: full or partial; the platform fee is reversed
  in proportion to the cumulative refunded share, so progress, top donors,
  totals and the receipt all reflect it.

## Honest limits

- In-memory, single-process domain core: no database, no payment processing
  or donor charging (the host charges; `generate_due_donations` only
  records), no email delivery of receipts, no tax-deductibility logic or
  jurisdiction rules, no UI. The host owns persistence, payments, identity,
  authorization and backups.
- Receipt numbers are process-local sequences (`RCPT-000001`, ...); a host
  that restarts must persist the counter or numbers will repeat. Same for
  entity IDs (`campaign-1`, ...).
- No currency conversion (pair with spanstack-money), no matching gifts,
  donor-advised funds, or in-kind donations. Fee quantization assumes the
  configured minor units; amounts themselves are stored as given.
- Donor identity for grouping is email-or-name only — no deduplication
  beyond that, and anonymous donations are indistinguishable by design.
