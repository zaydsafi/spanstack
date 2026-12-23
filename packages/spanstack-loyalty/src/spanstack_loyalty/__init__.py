"""Spanstack Loyalty: points accounts, earn rules, tiers, lots, coupons."""

from .errors import (
    CouponError,
    DuplicateError,
    InsufficientPointsError,
    LoyaltyError,
    NotFoundError,
    ValidationError,
)
from .loyalty import (
    Account,
    Coupon,
    CouponStatus,
    EarnResult,
    ExpiryResult,
    LedgerEntry,
    Loyalty,
    PointsLot,
    Redemption,
    Tier,
    TierProgress,
)

__version__ = "0.25.0-alpha"

__all__ = [
    "Account",
    "Coupon",
    "CouponError",
    "CouponStatus",
    "DuplicateError",
    "EarnResult",
    "ExpiryResult",
    "InsufficientPointsError",
    "LedgerEntry",
    "Loyalty",
    "LoyaltyError",
    "NotFoundError",
    "PointsLot",
    "Redemption",
    "Tier",
    "TierProgress",
    "ValidationError",
    "__version__",
]
