"""In-memory donations domain core: campaigns, pledges, fees, receipts.

Global-first: no locale, timezone or currency defaults. Every datetime must
be timezone-aware, every campaign names its currency explicitly (3-letter
code), donations must use their campaign's currency, and totals are grouped
per currency -- never summed across currencies. Money is
:class:`~decimal.Decimal` only; floats are rejected. Platform fees are exact
Decimal arithmetic, quantized half-up to the currency's minor unit
(2 decimal places unless overridden per currency).
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum

from .errors import InvalidTransitionError, NotFoundError, ValidationError

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")

ANONYMOUS_LABEL = "Anonymous"


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _clean_text(value: str, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValidationError(f"{name} must not be blank")
    return text


def _optional_text(value: str | None) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _email(value: str | None) -> str | None:
    text = _optional_text(value)
    if text is None:
        return None
    text = text.lower()
    if not _EMAIL_RE.match(text):
        raise ValidationError(f"invalid email: {value!r}")
    return text


def _decimal(value: Decimal | int | str, name: str) -> Decimal:
    if isinstance(value, (float, bool)):
        raise ValidationError(f"{name} must be Decimal/int/str, not float")
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid {name}: {value!r}") from exc


def _currency(value: str) -> str:
    if not value or not _CURRENCY_RE.match(str(value).strip()):
        raise ValidationError("currency must be an explicit 3-letter code")
    return str(value).strip().upper()


def _fee_percent(value: Decimal | int | str) -> Decimal:
    percent = _decimal(value, "platform fee percent")
    if percent < 0 or percent > 100:
        raise ValidationError("platform fee percent must be between 0 and 100")
    return percent


class CampaignStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    CLOSED = "closed"


class DonationStatus(StrEnum):
    COMPLETED = "completed"
    PARTIALLY_REFUNDED = "partially_refunded"
    REFUNDED = "refunded"


class PledgeFrequency(StrEnum):
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class PledgeStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    CANCELLED = "cancelled"


@dataclass
class Campaign:
    id: str
    title: str
    goal: Decimal
    currency: str
    deadline: datetime
    status: CampaignStatus = CampaignStatus.DRAFT
    description: str | None = None
    platform_fee_percent: Decimal | None = None  # None -> manager default
    created_at: datetime | None = None


@dataclass
class Donation:
    id: str
    campaign_id: str
    donor_name: str | None  # may be kept privately even when anonymous
    donor_email: str | None
    amount: Decimal
    currency: str
    fee: Decimal
    anonymous: bool = False
    status: DonationStatus = DonationStatus.COMPLETED
    refunded_amount: Decimal = Decimal(0)
    refunded_fee: Decimal = Decimal(0)
    receipt_number: str = ""
    pledge_id: str | None = None
    created_at: datetime | None = None

    @property
    def net(self) -> Decimal:
        """Amount kept by the campaign: gross minus fee, refunds applied."""
        return (self.amount - self.refunded_amount) - (self.fee - self.refunded_fee)

    @property
    def display_name(self) -> str:
        return ANONYMOUS_LABEL if self.anonymous or not self.donor_name else self.donor_name


@dataclass
class Pledge:
    id: str
    campaign_id: str
    donor_name: str | None
    donor_email: str | None
    amount: Decimal
    currency: str
    frequency: PledgeFrequency
    next_due: datetime
    status: PledgeStatus = PledgeStatus.ACTIVE
    anonymous: bool = False
    created_at: datetime | None = None
    anchor_day: int = 1  # day-of-month a monthly pledge returns to


@dataclass
class Receipt:
    number: str
    donation_id: str
    campaign_id: str
    campaign_title: str
    donor_name: str  # ANONYMOUS_LABEL when the donor is anonymous
    amount: Decimal
    fee: Decimal
    currency: str
    issued_at: datetime | None
    refunded_amount: Decimal = Decimal(0)

    @property
    def net(self) -> Decimal:
        return self.amount - self.fee

    def render(self) -> str:
        """Plain-text receipt; the host owns layout, branding and delivery."""
        lines = [
            f"Donation receipt {self.number}",
            f"Campaign: {self.campaign_title}",
            f"Donor: {self.donor_name}",
            f"Date: {self.issued_at.isoformat() if self.issued_at else '-'}",
            f"Amount: {self.amount} {self.currency}",
            f"Platform fee: {self.fee} {self.currency}",
            f"Net to campaign: {self.net} {self.currency}",
        ]
        if self.refunded_amount:
            lines.append(f"Refunded: {self.refunded_amount} {self.currency}")
        return "\n".join(lines)


@dataclass
class CampaignProgress:
    campaign_id: str
    currency: str
    goal: Decimal
    raised: Decimal  # gross donations minus refunds
    net_raised: Decimal  # raised minus platform fees (refunds applied)
    fees: Decimal
    percent: Decimal  # raised / goal * 100, may exceed 100
    donation_count: int
    donor_count: int


@dataclass
class DonorTotal:
    name: str  # ANONYMOUS_LABEL for the aggregated anonymous entry
    currency: str
    total: Decimal  # gross minus refunds
    donations: int
    anonymous: bool = False


@dataclass
class CurrencyTotals:
    currency: str
    gross: Decimal = Decimal(0)  # donations minus refunds
    fees: Decimal = Decimal(0)
    net: Decimal = Decimal(0)
    refunded: Decimal = Decimal(0)
    donations: int = 0


def _add_months(moment: datetime, anchor_day: int) -> datetime:
    """Same time next month, clamping to the month's last day if needed.

    The anchor day is remembered, so Jan 31 -> Feb 28 -> Mar 31 (not Mar 28).
    """
    year, month = (moment.year + 1, 1) if moment.month == 12 else (moment.year, moment.month + 1)
    day = min(anchor_day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


class Donations:
    """Campaigns/donations/pledges/receipts/refunds, all in memory.

    ``clock`` is injected for deterministic time; time-sensitive methods also
    accept a ``now=`` override. ``platform_fee_percent`` is the manager-wide
    default fee (a campaign may override it); ``minor_units`` maps currency
    codes to decimal places for fee quantization (default 2, e.g. JPY -> 0).
    """

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        platform_fee_percent: Decimal | int | str = Decimal(0),
        receipt_prefix: str = "RCPT",
        minor_units: Mapping[str, int] | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._fee_percent = _fee_percent(platform_fee_percent)
        self._receipt_prefix = _clean_text(receipt_prefix, "receipt prefix")
        self._minor_units = {_currency(k): int(v) for k, v in (minor_units or {}).items()}
        for places in self._minor_units.values():
            if places < 0:
                raise ValidationError("minor units must not be negative")
        self._campaigns: dict[str, Campaign] = {}
        self._donations: dict[str, Donation] = {}
        self._pledges: dict[str, Pledge] = {}
        self._counters: dict[str, int] = {}

    # -- plumbing ---------------------------------------------------------
    def _now(self, now: datetime | None) -> datetime:
        return _require_aware(now if now is not None else self._clock(), "now")

    def _next_id(self, kind: str) -> str:
        self._counters[kind] = self._counters.get(kind, 0) + 1
        return f"{kind}-{self._counters[kind]}"

    def _quantize(self, amount: Decimal, currency: str) -> Decimal:
        places = self._minor_units.get(currency, 2)
        return amount.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)

    def calculate_fee(
        self, amount: Decimal | int | str, currency: str, percent: Decimal | int | str
    ) -> Decimal:
        """Exact Decimal platform fee, quantized half-up to the minor unit."""
        value = _decimal(amount, "amount")
        if value < 0:
            raise ValidationError("amount must not be negative")
        return self._quantize(value * _fee_percent(percent) / Decimal(100), _currency(currency))

    # -- campaigns ----------------------------------------------------------
    def create_campaign(
        self,
        title: str,
        goal: Decimal | int | str,
        currency: str,
        deadline: datetime,
        *,
        description: str | None = None,
        platform_fee_percent: Decimal | int | str | None = None,
        status: CampaignStatus | str = CampaignStatus.ACTIVE,
        now: datetime | None = None,
    ) -> Campaign:
        goal_amount = _decimal(goal, "goal")
        if goal_amount <= 0:
            raise ValidationError("campaign goal must be positive")
        _require_aware(deadline, "deadline")
        try:
            campaign_status = CampaignStatus(status)
        except ValueError as exc:
            raise ValidationError(f"invalid campaign status: {status!r}") from exc
        if campaign_status is CampaignStatus.CLOSED:
            raise ValidationError("a new campaign must start as draft or active")
        campaign = Campaign(
            id=self._next_id("campaign"),
            title=_clean_text(title, "campaign title"),
            goal=goal_amount,
            currency=_currency(currency),
            deadline=deadline,
            status=campaign_status,
            description=_optional_text(description),
            platform_fee_percent=(
                _fee_percent(platform_fee_percent) if platform_fee_percent is not None else None
            ),
            created_at=self._now(now),
        )
        self._campaigns[campaign.id] = campaign
        return campaign

    def get_campaign(self, campaign_id: str) -> Campaign:
        try:
            return self._campaigns[campaign_id]
        except KeyError as exc:
            raise NotFoundError(f"campaign not found: {campaign_id!r}") from exc

    def list_campaigns(self, *, status: CampaignStatus | str | None = None) -> list[Campaign]:
        campaigns = list(self._campaigns.values())
        if status is not None:
            wanted = CampaignStatus(status)
            campaigns = [c for c in campaigns if c.status is wanted]
        return campaigns

    def activate_campaign(self, campaign_id: str) -> Campaign:
        campaign = self.get_campaign(campaign_id)
        if campaign.status is not CampaignStatus.DRAFT:
            raise InvalidTransitionError(f"cannot activate a {campaign.status} campaign")
        campaign.status = CampaignStatus.ACTIVE
        return campaign

    def close_campaign(self, campaign_id: str) -> Campaign:
        campaign = self.get_campaign(campaign_id)
        if campaign.status is CampaignStatus.CLOSED:
            raise InvalidTransitionError("campaign is already closed")
        campaign.status = CampaignStatus.CLOSED
        return campaign

    # -- donations ----------------------------------------------------------
    def _check_donatable(self, campaign: Campaign, moment: datetime) -> None:
        if campaign.status is not CampaignStatus.ACTIVE:
            raise InvalidTransitionError(f"cannot donate to a {campaign.status} campaign")
        if moment > campaign.deadline:
            raise InvalidTransitionError("campaign deadline has passed")

    def _record_donation(
        self,
        campaign: Campaign,
        amount: Decimal,
        donor_name: str | None,
        donor_email: str | None,
        anonymous: bool,
        moment: datetime,
        pledge_id: str | None = None,
    ) -> Donation:
        percent = (
            campaign.platform_fee_percent
            if campaign.platform_fee_percent is not None
            else self._fee_percent
        )
        donation = Donation(
            id=self._next_id("donation"),
            campaign_id=campaign.id,
            donor_name=donor_name,
            donor_email=donor_email,
            amount=amount,
            currency=campaign.currency,
            fee=self.calculate_fee(amount, campaign.currency, percent),
            anonymous=anonymous,
            receipt_number=f"{self._receipt_prefix}-{self._counters['donation']:06d}",
            pledge_id=pledge_id,
            created_at=moment,
        )
        self._donations[donation.id] = donation
        return donation

    def donate(
        self,
        campaign_id: str,
        amount: Decimal | int | str,
        currency: str,
        *,
        donor_name: str | None = None,
        donor_email: str | None = None,
        anonymous: bool = False,
        now: datetime | None = None,
    ) -> Donation:
        """Record a one-time donation; a numbered receipt is issued at once."""
        moment = self._now(now)
        campaign = self.get_campaign(campaign_id)
        self._check_donatable(campaign, moment)
        value = _decimal(amount, "donation amount")
        if value <= 0:
            raise ValidationError("donation amount must be positive")
        if _currency(currency) != campaign.currency:
            raise ValidationError(
                f"donation currency must match campaign currency {campaign.currency}"
            )
        name = _optional_text(donor_name)
        if name is None and not anonymous:
            raise ValidationError("donor_name is required unless anonymous")
        return self._record_donation(campaign, value, name, _email(donor_email), anonymous, moment)

    def get_donation(self, donation_id: str) -> Donation:
        try:
            return self._donations[donation_id]
        except KeyError as exc:
            raise NotFoundError(f"donation not found: {donation_id!r}") from exc

    def list_donations(
        self, campaign_id: str | None = None, *, donor_email: str | None = None
    ) -> list[Donation]:
        donations = list(self._donations.values())
        if campaign_id is not None:
            self.get_campaign(campaign_id)
            donations = [d for d in donations if d.campaign_id == campaign_id]
        if donor_email is not None:
            wanted = _email(donor_email)
            donations = [d for d in donations if d.donor_email == wanted]
        return donations

    def refund(self, donation_id: str, amount: Decimal | int | str | None = None) -> Donation:
        """Refund all (default) or part of a donation, adjusting every total.

        The platform fee is reversed in proportion to the cumulative refunded
        share, quantized to the minor unit, so progress/top-donor/totals and
        the receipt all reflect the refund.
        """
        donation = self.get_donation(donation_id)
        remaining = donation.amount - donation.refunded_amount
        if remaining <= 0:
            raise InvalidTransitionError("donation is already fully refunded")
        value = remaining if amount is None else _decimal(amount, "refund amount")
        if value <= 0:
            raise ValidationError("refund amount must be positive")
        if value > remaining:
            raise ValidationError(f"refund exceeds remaining {remaining} {donation.currency}")
        donation.refunded_amount += value
        donation.refunded_fee = self._quantize(
            donation.fee * donation.refunded_amount / donation.amount, donation.currency
        )
        donation.status = (
            DonationStatus.REFUNDED
            if donation.refunded_amount == donation.amount
            else DonationStatus.PARTIALLY_REFUNDED
        )
        return donation

    # -- receipts -------------------------------------------------------------
    def get_receipt(self, donation_id: str) -> Receipt:
        donation = self.get_donation(donation_id)
        campaign = self.get_campaign(donation.campaign_id)
        return Receipt(
            number=donation.receipt_number,
            donation_id=donation.id,
            campaign_id=campaign.id,
            campaign_title=campaign.title,
            donor_name=donation.display_name,
            amount=donation.amount,
            fee=donation.fee,
            currency=donation.currency,
            issued_at=donation.created_at,
            refunded_amount=donation.refunded_amount,
        )

    def render_receipt(self, donation_id: str) -> str:
        return self.get_receipt(donation_id).render()

    # -- pledges --------------------------------------------------------------
    def create_pledge(
        self,
        campaign_id: str,
        amount: Decimal | int | str,
        currency: str,
        frequency: PledgeFrequency | str,
        *,
        donor_name: str | None = None,
        donor_email: str | None = None,
        anonymous: bool = False,
        first_due: datetime | None = None,
        now: datetime | None = None,
    ) -> Pledge:
        """Create a recurring pledge; first donation is due at ``first_due``.

        ``first_due`` defaults to now, so the next
        :meth:`generate_due_donations` call records the first donation.
        """
        moment = self._now(now)
        campaign = self.get_campaign(campaign_id)
        self._check_donatable(campaign, moment)
        value = _decimal(amount, "pledge amount")
        if value <= 0:
            raise ValidationError("pledge amount must be positive")
        if _currency(currency) != campaign.currency:
            raise ValidationError(
                f"pledge currency must match campaign currency {campaign.currency}"
            )
        try:
            pledge_frequency = PledgeFrequency(frequency)
        except ValueError as exc:
            raise ValidationError(f"invalid pledge frequency: {frequency!r}") from exc
        name = _optional_text(donor_name)
        if name is None and not anonymous:
            raise ValidationError("donor_name is required unless anonymous")
        due = _require_aware(first_due, "first_due") if first_due is not None else moment
        pledge = Pledge(
            id=self._next_id("pledge"),
            campaign_id=campaign_id,
            donor_name=name,
            donor_email=_email(donor_email),
            amount=value,
            currency=campaign.currency,
            frequency=pledge_frequency,
            next_due=due,
            anonymous=anonymous,
            created_at=moment,
            anchor_day=due.day,
        )
        self._pledges[pledge.id] = pledge
        return pledge

    def get_pledge(self, pledge_id: str) -> Pledge:
        try:
            return self._pledges[pledge_id]
        except KeyError as exc:
            raise NotFoundError(f"pledge not found: {pledge_id!r}") from exc

    def list_pledges(
        self, campaign_id: str | None = None, *, status: PledgeStatus | str | None = None
    ) -> list[Pledge]:
        pledges = list(self._pledges.values())
        if campaign_id is not None:
            self.get_campaign(campaign_id)
            pledges = [p for p in pledges if p.campaign_id == campaign_id]
        if status is not None:
            wanted = PledgeStatus(status)
            pledges = [p for p in pledges if p.status is wanted]
        return pledges

    def pause_pledge(self, pledge_id: str) -> Pledge:
        pledge = self.get_pledge(pledge_id)
        if pledge.status is not PledgeStatus.ACTIVE:
            raise InvalidTransitionError(f"cannot pause a {pledge.status} pledge")
        pledge.status = PledgeStatus.PAUSED
        return pledge

    def resume_pledge(self, pledge_id: str, *, now: datetime | None = None) -> Pledge:
        """Resume a paused pledge; missed periods are not back-billed."""
        pledge = self.get_pledge(pledge_id)
        if pledge.status is not PledgeStatus.PAUSED:
            raise InvalidTransitionError(f"cannot resume a {pledge.status} pledge")
        moment = self._now(now)
        if pledge.next_due < moment:
            pledge.next_due = moment
            pledge.anchor_day = moment.day
        pledge.status = PledgeStatus.ACTIVE
        return pledge

    def cancel_pledge(self, pledge_id: str) -> Pledge:
        pledge = self.get_pledge(pledge_id)
        if pledge.status is PledgeStatus.CANCELLED:
            raise InvalidTransitionError("pledge is already cancelled")
        pledge.status = PledgeStatus.CANCELLED
        return pledge

    def generate_due_donations(self, *, now: datetime | None = None) -> list[Donation]:
        """Record a donation for every due period of every active pledge.

        Catch-up: a pledge several periods behind generates one donation per
        missed period, each dated at its due time. Periods falling after the
        campaign deadline (or on a closed campaign) are not charged; the
        pledge is cancelled instead. Paused/cancelled pledges generate none.
        The host owns actually charging donors -- this only records donations.
        """
        moment = self._now(now)
        generated: list[Donation] = []
        for pledge in list(self._pledges.values()):
            if pledge.status is not PledgeStatus.ACTIVE:
                continue
            campaign = self._campaigns[pledge.campaign_id]
            while pledge.next_due <= moment:
                if campaign.status is not CampaignStatus.ACTIVE or pledge.next_due > (
                    campaign.deadline
                ):
                    pledge.status = PledgeStatus.CANCELLED
                    break
                generated.append(
                    self._record_donation(
                        campaign,
                        pledge.amount,
                        pledge.donor_name,
                        pledge.donor_email,
                        pledge.anonymous,
                        pledge.next_due,
                        pledge_id=pledge.id,
                    )
                )
                pledge.next_due = (
                    pledge.next_due + timedelta(weeks=1)
                    if pledge.frequency is PledgeFrequency.WEEKLY
                    else _add_months(pledge.next_due, pledge.anchor_day)
                )
        return generated

    # -- reporting --------------------------------------------------------------
    def campaign_progress(self, campaign_id: str) -> CampaignProgress:
        campaign = self.get_campaign(campaign_id)
        donations = [d for d in self._donations.values() if d.campaign_id == campaign_id]
        raised = sum((d.amount - d.refunded_amount for d in donations), Decimal(0))
        fees = sum((d.fee - d.refunded_fee for d in donations), Decimal(0))
        donors = {
            (d.donor_email or d.donor_name or ANONYMOUS_LABEL, d.anonymous) for d in donations
        }
        return CampaignProgress(
            campaign_id=campaign_id,
            currency=campaign.currency,
            goal=campaign.goal,
            raised=raised,
            net_raised=raised - fees,
            fees=fees,
            percent=(raised / campaign.goal * 100).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
            donation_count=len(donations),
            donor_count=len(donors),
        )

    def top_donors(self, campaign_id: str | None = None, *, limit: int = 10) -> list[DonorTotal]:
        """Largest donors by gross-minus-refunds, grouped per currency.

        Anonymous donations are aggregated into one ``Anonymous`` entry per
        currency; their names/emails never appear. Donors are identified by
        email when present, else by name.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValidationError("limit must be a positive integer")
        if campaign_id is not None:
            self.get_campaign(campaign_id)
        grouped: dict[tuple[str, str, bool], DonorTotal] = {}
        for donation in self._donations.values():
            if campaign_id is not None and donation.campaign_id != campaign_id:
                continue
            if donation.anonymous:
                key = (ANONYMOUS_LABEL, donation.currency, True)
                name = ANONYMOUS_LABEL
            else:
                identity = donation.donor_email or donation.donor_name or ANONYMOUS_LABEL
                key = (identity, donation.currency, False)
                name = donation.display_name
            entry = grouped.setdefault(
                key, DonorTotal(name, donation.currency, Decimal(0), 0, donation.anonymous)
            )
            entry.total += donation.amount - donation.refunded_amount
            entry.donations += 1
        ranked = sorted(grouped.values(), key=lambda e: (-e.total, e.name, e.currency))
        return ranked[:limit]

    def totals(self) -> dict[str, CurrencyTotals]:
        """All-campaign totals grouped per currency, refunds applied."""
        result: dict[str, CurrencyTotals] = {}
        for donation in self._donations.values():
            entry = result.setdefault(donation.currency, CurrencyTotals(donation.currency))
            entry.gross += donation.amount - donation.refunded_amount
            entry.fees += donation.fee - donation.refunded_fee
            entry.net += donation.net
            entry.refunded += donation.refunded_amount
            entry.donations += 1
        return result


# Friendly alias matching the domain noun.
DonationManager = Donations

__all__ = [
    "ANONYMOUS_LABEL",
    "Campaign",
    "CampaignProgress",
    "CampaignStatus",
    "CurrencyTotals",
    "Donation",
    "DonationManager",
    "DonationStatus",
    "Donations",
    "DonorTotal",
    "Pledge",
    "PledgeFrequency",
    "PledgeStatus",
    "Receipt",
]
