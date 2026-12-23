"""Spanstack donations: campaigns, pledges, fees, receipts, refunds."""

from .donations import (
    ANONYMOUS_LABEL,
    Campaign,
    CampaignProgress,
    CampaignStatus,
    CurrencyTotals,
    Donation,
    DonationManager,
    Donations,
    DonationStatus,
    DonorTotal,
    Pledge,
    PledgeFrequency,
    PledgeStatus,
    Receipt,
)
from .errors import (
    DonationsError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)

__version__ = "0.25.0-alpha"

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
    "DonationsError",
    "DonorTotal",
    "InvalidTransitionError",
    "NotFoundError",
    "Pledge",
    "PledgeFrequency",
    "PledgeStatus",
    "Receipt",
    "ValidationError",
    "__version__",
]
