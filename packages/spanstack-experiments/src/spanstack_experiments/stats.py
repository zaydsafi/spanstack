"""Pure-Python significance tests: two-proportion z-test and chi-square.

P-values come from ``math.erfc`` (normal / 1-dof chi-square) and a
regularized upper incomplete gamma implementation (series + continued
fraction, after Numerical Recipes) for general chi-square degrees of
freedom. No third-party statistics library is needed.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .errors import InvalidExperimentError

Alternative = Literal["two-sided", "greater", "less"]


def normal_cdf(z: float) -> float:
    """Standard normal CDF Φ(z)."""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _gammaincc(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x) = Γ(a, x) / Γ(a)."""
    if a <= 0 or x < 0:
        raise InvalidExperimentError("gammaincc requires a > 0 and x >= 0")
    if x == 0:
        return 1.0
    log_factor = -x + a * math.log(x) - math.lgamma(a)
    if x < a + 1.0:
        # Series representation for P(a, x); Q = 1 - P.
        term = 1.0 / a
        total = term
        n = 1
        while n < 10_000:
            term *= x / (a + n)
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
            n += 1
        return 1.0 - total * math.exp(log_factor)
    # Continued fraction representation for Q(a, x) directly (Lentz).
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b if b != 0 else 1.0 / tiny
    h = d
    for i in range(1, 10_000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return math.exp(log_factor) * h


def chi_square_sf(chi2: float, dof: int) -> float:
    """Survival function P(X >= chi2) for a chi-square with ``dof`` d.o.f."""
    if dof <= 0:
        raise InvalidExperimentError("dof must be positive")
    if chi2 < 0:
        raise InvalidExperimentError("chi2 must be >= 0")
    if dof == 1:
        return math.erfc(math.sqrt(chi2 / 2.0))
    return min(1.0, max(0.0, _gammaincc(dof / 2.0, chi2 / 2.0)))


@dataclass(frozen=True)
class ZTestResult:
    """Two-proportion z-test: treatment (2) compared against control (1)."""

    control_conversions: int
    control_n: int
    treatment_conversions: int
    treatment_n: int
    control_rate: float
    treatment_rate: float
    difference: float  # treatment_rate - control_rate
    relative_lift: float | None  # difference / control_rate (None if control 0)
    z_statistic: float
    p_value: float
    alternative: Alternative
    ci_low: float  # Wald CI for the difference at the given confidence
    ci_high: float
    confidence: float

    def is_significant(self, alpha: float = 0.05) -> bool:
        return self.p_value < alpha

    def to_dict(self) -> dict[str, Any]:
        return {
            "control_rate": self.control_rate,
            "treatment_rate": self.treatment_rate,
            "difference": self.difference,
            "relative_lift": self.relative_lift,
            "z_statistic": self.z_statistic,
            "p_value": self.p_value,
            "alternative": self.alternative,
            "ci_low": self.ci_low,
            "ci_high": self.ci_high,
            "confidence": self.confidence,
        }


def _z_critical(confidence: float) -> float:
    """Two-sided critical z for a confidence level (bisection on Φ)."""
    if not 0.0 < confidence < 1.0:
        raise InvalidExperimentError("confidence must be between 0 and 1")
    target = 0.5 + confidence / 2.0
    low, high = 0.0, 10.0
    for _ in range(200):
        mid = (low + high) / 2.0
        if normal_cdf(mid) < target:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0


def z_test_proportions(
    control_conversions: int,
    control_n: int,
    treatment_conversions: int,
    treatment_n: int,
    *,
    alternative: Alternative = "two-sided",
    confidence: float = 0.95,
) -> ZTestResult:
    """Pooled two-proportion z-test (treatment vs control).

    ``alternative="greater"`` tests treatment > control, ``"less"`` the
    reverse. The confidence interval for the rate difference uses the
    unpooled (Wald) standard error.
    """
    for conversions, n, label in (
        (control_conversions, control_n, "control"),
        (treatment_conversions, treatment_n, "treatment"),
    ):
        if n <= 0:
            raise InvalidExperimentError(f"{label}_n must be positive")
        if not 0 <= conversions <= n:
            raise InvalidExperimentError(f"{label} conversions must be within [0, n]")
    if alternative not in ("two-sided", "greater", "less"):
        raise InvalidExperimentError(f"unknown alternative: {alternative!r}")

    p1 = control_conversions / control_n
    p2 = treatment_conversions / treatment_n
    pooled = (control_conversions + treatment_conversions) / (control_n + treatment_n)
    pooled_se = math.sqrt(pooled * (1.0 - pooled) * (1.0 / control_n + 1.0 / treatment_n))
    difference = p2 - p1
    if pooled_se == 0.0:
        # Both rates are 0 or both are 1: no evidence of any difference.
        z_statistic, p_value = 0.0, 1.0
    else:
        z_statistic = difference / pooled_se
        if alternative == "two-sided":
            p_value = math.erfc(abs(z_statistic) / math.sqrt(2.0))
        elif alternative == "greater":
            p_value = 1.0 - normal_cdf(z_statistic)
        else:
            p_value = normal_cdf(z_statistic)

    wald_se = math.sqrt(p1 * (1.0 - p1) / control_n + p2 * (1.0 - p2) / treatment_n)
    margin = _z_critical(confidence) * wald_se
    return ZTestResult(
        control_conversions=control_conversions,
        control_n=control_n,
        treatment_conversions=treatment_conversions,
        treatment_n=treatment_n,
        control_rate=p1,
        treatment_rate=p2,
        difference=difference,
        relative_lift=difference / p1 if p1 > 0 else None,
        z_statistic=z_statistic,
        p_value=min(1.0, max(0.0, p_value)),
        alternative=alternative,
        ci_low=difference - margin,
        ci_high=difference + margin,
        confidence=confidence,
    )


@dataclass(frozen=True)
class ChiSquareResult:
    chi2: float
    dof: int
    p_value: float
    expected: tuple[tuple[float, ...], ...]

    def is_significant(self, alpha: float = 0.05) -> bool:
        return self.p_value < alpha

    def to_dict(self) -> dict[str, Any]:
        return {
            "chi2": self.chi2,
            "dof": self.dof,
            "p_value": self.p_value,
            "expected": [list(row) for row in self.expected],
        }


def chi_square_test(
    table: Sequence[Sequence[float]], *, yates_correction: bool = False
) -> ChiSquareResult:
    """Pearson chi-square test of independence on a contingency table.

    ``table`` is rows × columns of observed counts (at least 2×2, no empty
    row/column). Yates' continuity correction is available for 2×2 tables.
    Expected counts are returned so callers can check the usual
    "expected >= 5" rule of thumb themselves.
    """
    rows = [list(row) for row in table]
    if len(rows) < 2 or any(len(row) < 2 for row in rows):
        raise InvalidExperimentError("table must be at least 2x2")
    width = len(rows[0])
    if any(len(row) != width for row in rows):
        raise InvalidExperimentError("table rows must all have the same length")
    if any(value < 0 for row in rows for value in row):
        raise InvalidExperimentError("counts must be >= 0")
    if yates_correction and (len(rows) != 2 or width != 2):
        raise InvalidExperimentError("Yates correction applies to 2x2 tables only")

    row_totals = [sum(row) for row in rows]
    col_totals = [sum(rows[r][c] for r in range(len(rows))) for c in range(width)]
    total = sum(row_totals)
    if total == 0 or any(t == 0 for t in row_totals) or any(t == 0 for t in col_totals):
        raise InvalidExperimentError("table must have no empty row or column")

    expected = tuple(
        tuple(row_totals[r] * col_totals[c] / total for c in range(width)) for r in range(len(rows))
    )
    chi2 = 0.0
    for r in range(len(rows)):
        for c in range(width):
            diff = abs(rows[r][c] - expected[r][c])
            if yates_correction:
                diff = max(0.0, diff - 0.5)
            chi2 += diff * diff / expected[r][c]
    dof = (len(rows) - 1) * (width - 1)
    return ChiSquareResult(chi2=chi2, dof=dof, p_value=chi_square_sf(chi2, dof), expected=expected)
