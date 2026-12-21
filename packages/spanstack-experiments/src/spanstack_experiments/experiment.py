"""A/B/n experiments: definition, assignment, tracking, winner detection."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from .bucketing import hash_bucket
from .errors import InvalidExperimentError, UnknownExperimentError
from .stats import ChiSquareResult, ZTestResult, chi_square_test, z_test_proportions


class ExperimentStatus(StrEnum):
    DRAFT = "draft"
    RUNNING = "running"
    PAUSED = "paused"
    CONCLUDED = "concluded"


@dataclass(frozen=True)
class Variant:
    """One experiment arm; ``weight`` is its relative share of traffic."""

    name: str
    weight: float = 1.0

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise InvalidExperimentError("variant name must be non-empty")
        if self.weight <= 0:
            raise InvalidExperimentError("variant weight must be positive")


@dataclass
class Experiment:
    """An A/B/n test. The first variant is the control.

    ``allocation`` is the fraction of units enrolled at all (0–1); enrolled
    units split across variants by weight. Assignment is a pure function of
    (key, salt, unit_id): stable forever, no storage needed. Only RUNNING
    experiments assign; others return ``None`` (serve the control/default).
    """

    key: str
    variants: tuple[Variant, ...]
    allocation: float = 1.0
    salt: str = ""
    status: ExperimentStatus = ExperimentStatus.RUNNING
    hypothesis: str = ""

    def __post_init__(self) -> None:
        if not self.key or not self.key.strip():
            raise InvalidExperimentError("experiment key must be non-empty")
        self.variants = tuple(
            variant if isinstance(variant, Variant) else Variant(str(variant))
            for variant in self.variants
        )
        if len(self.variants) < 2:
            raise InvalidExperimentError("an experiment needs at least two variants")
        names = [variant.name for variant in self.variants]
        if len(set(names)) != len(names):
            raise InvalidExperimentError("variant names must be unique")
        if not 0.0 < self.allocation <= 1.0:
            raise InvalidExperimentError("allocation must be in (0, 1]")

    @property
    def control(self) -> Variant:
        return self.variants[0]

    def assign(self, unit_id: str) -> str | None:
        """Variant name for ``unit_id``, or ``None`` if not enrolled."""
        if self.status is not ExperimentStatus.RUNNING:
            return None
        bucket = hash_bucket(self.key, unit_id, salt=self.salt)
        if bucket >= self.allocation:
            return None
        # Rescale the enrolled slice to [0, 1) so weights split it exactly.
        position = bucket / self.allocation
        total_weight = sum(variant.weight for variant in self.variants)
        cumulative = 0.0
        for variant in self.variants:
            cumulative += variant.weight / total_weight
            if position < cumulative:
                return variant.name
        return self.variants[-1].name  # float-rounding guard


@dataclass(frozen=True)
class Exposure:
    experiment_key: str
    unit_id: str
    variant: str
    at: datetime


@dataclass(frozen=True)
class Conversion:
    experiment_key: str
    unit_id: str
    value: float
    at: datetime


@dataclass(frozen=True)
class VariantResult:
    name: str
    exposures: int
    conversions: int
    conversion_rate: float
    total_value: float
    vs_control: ZTestResult | None  # None for the control itself / no data

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "exposures": self.exposures,
            "conversions": self.conversions,
            "conversion_rate": self.conversion_rate,
            "total_value": self.total_value,
            "vs_control": self.vs_control.to_dict() if self.vs_control else None,
        }


@dataclass(frozen=True)
class ExperimentResult:
    experiment_key: str
    variants: tuple[VariantResult, ...]
    chi_square: ChiSquareResult | None  # across all variants, when computable
    winner: str | None
    winner_reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "experiment_key": self.experiment_key,
            "variants": [variant.to_dict() for variant in self.variants],
            "chi_square": self.chi_square.to_dict() if self.chi_square else None,
            "winner": self.winner,
            "winner_reason": self.winner_reason,
        }


@dataclass
class _ExperimentData:
    exposures: dict[str, Exposure] = field(default_factory=dict)  # unit -> first exposure
    conversions: dict[str, Conversion] = field(default_factory=dict)  # unit -> first conversion


def _build_result(
    experiment_key: str,
    variant_names: list[str],
    counts: dict[str, list[int]],  # name -> [exposures, conversions]
    values: dict[str, float],
    *,
    alpha: float,
    min_sample_per_variant: int,
    min_relative_lift: float,
) -> ExperimentResult:
    control_name = variant_names[0]
    control_n, control_conv = counts[control_name]
    variant_results: list[VariantResult] = []
    for name in variant_names:
        n, conv = counts[name]
        vs_control = None
        if name != control_name and n > 0 and control_n > 0:
            vs_control = z_test_proportions(control_conv, control_n, conv, n)
        variant_results.append(
            VariantResult(
                name=name,
                exposures=n,
                conversions=conv,
                conversion_rate=conv / n if n else 0.0,
                total_value=values[name],
                vs_control=vs_control,
            )
        )

    chi_square = None
    table = [[counts[name][1], counts[name][0] - counts[name][1]] for name in variant_names]
    if (
        all(sum(row) > 0 for row in table)
        and sum(row[0] for row in table) > 0
        and sum(row[1] for row in table) > 0
    ):
        chi_square = chi_square_test(table)

    winner, reason = _detect_winner(
        variant_results, alpha, min_sample_per_variant, min_relative_lift
    )
    return ExperimentResult(experiment_key, tuple(variant_results), chi_square, winner, reason)


class ExperimentManager:
    """Registry + in-memory exposure/conversion tracking + result analysis.

    Exposures and conversions are deduplicated per unit (first one wins), so
    refreshing a page or double-firing a conversion cannot inflate counts.
    A conversion only counts for a unit that was exposed. Tracking state is
    process-local; persist exposures/conversions yourself (e.g. via
    spanstack-analytics events) if you need cross-restart analysis, and feed
    counts to :mod:`spanstack_experiments.stats` directly.
    """

    def __init__(self) -> None:
        self._experiments: dict[str, Experiment] = {}
        self._data: dict[str, _ExperimentData] = {}
        self._lock = threading.Lock()

    def register(self, experiment: Experiment) -> Experiment:
        with self._lock:
            if experiment.key in self._experiments:
                raise InvalidExperimentError(f"experiment already registered: {experiment.key}")
            self._experiments[experiment.key] = experiment
            self._data[experiment.key] = _ExperimentData()
        return experiment

    def get(self, key: str) -> Experiment:
        try:
            return self._experiments[key]
        except KeyError:
            raise UnknownExperimentError(key) from None

    def keys(self) -> list[str]:
        return sorted(self._experiments)

    def assign(self, key: str, unit_id: str) -> str | None:
        """Assign without recording an exposure."""
        return self.get(key).assign(unit_id)

    def expose(self, key: str, unit_id: str, *, at: datetime | None = None) -> str | None:
        """Assign and record the exposure (deduplicated). Returns the variant."""
        experiment = self.get(key)
        variant = experiment.assign(unit_id)
        if variant is None:
            return None
        with self._lock:
            data = self._data[key]
            if unit_id not in data.exposures:
                data.exposures[unit_id] = Exposure(key, unit_id, variant, at or datetime.now(UTC))
            return data.exposures[unit_id].variant

    def convert(
        self, key: str, unit_id: str, *, value: float = 1.0, at: datetime | None = None
    ) -> bool:
        """Record a conversion for an exposed unit. True if it counted."""
        self.get(key)
        with self._lock:
            data = self._data[key]
            if unit_id not in data.exposures or unit_id in data.conversions:
                return False
            data.conversions[unit_id] = Conversion(
                key, unit_id, float(value), at or datetime.now(UTC)
            )
            return True

    def results(
        self,
        key: str,
        *,
        alpha: float = 0.05,
        min_sample_per_variant: int = 100,
        min_relative_lift: float = 0.0,
    ) -> ExperimentResult:
        """Per-variant rates, z-tests vs control, chi-square, winner verdict.

        Guardrails: a winner must beat the control with ``p < alpha``
        (two-sided), have at least ``min_sample_per_variant`` exposures in
        both arms, and clear ``min_relative_lift``. Otherwise ``winner`` is
        ``None`` and ``winner_reason`` says which guardrail stopped it.
        """
        experiment = self.get(key)
        if not 0.0 < alpha < 1.0:
            raise InvalidExperimentError("alpha must be between 0 and 1")
        if min_sample_per_variant < 0:
            raise InvalidExperimentError("min_sample_per_variant must be >= 0")
        with self._lock:
            data = self._data[key]
            exposures = dict(data.exposures)
            conversions = dict(data.conversions)

        counts: dict[str, list[int]] = {v.name: [0, 0] for v in experiment.variants}
        values: dict[str, float] = {v.name: 0.0 for v in experiment.variants}
        for unit_id, exposure in exposures.items():
            counts[exposure.variant][0] += 1
            if unit_id in conversions:
                counts[exposure.variant][1] += 1
                values[exposure.variant] += conversions[unit_id].value

        return _build_result(
            key,
            [variant.name for variant in experiment.variants],
            counts,
            values,
            alpha=alpha,
            min_sample_per_variant=min_sample_per_variant,
            min_relative_lift=min_relative_lift,
        )


def _detect_winner(
    variants: list[VariantResult],
    alpha: float,
    min_sample: int,
    min_relative_lift: float,
) -> tuple[str | None, str]:
    control = variants[0]
    candidates = [v for v in variants[1:] if v.vs_control is not None]
    if not candidates:
        return None, "no treatment data yet"
    best = max(candidates, key=lambda v: v.conversion_rate)
    assert best.vs_control is not None
    if control.exposures < min_sample or best.exposures < min_sample:
        return None, (
            f"below minimum sample ({min_sample}/variant): "
            f"control={control.exposures}, {best.name}={best.exposures}"
        )
    if best.conversion_rate <= control.conversion_rate:
        return None, "no variant beats the control"
    lift = best.vs_control.relative_lift
    if lift is not None and lift < min_relative_lift:
        return None, f"relative lift {lift:.2%} below minimum {min_relative_lift:.2%}"
    if not best.vs_control.is_significant(alpha):
        return None, f"not significant at alpha={alpha} (p={best.vs_control.p_value:.4f})"
    return best.name, (
        f"{best.name} beats control: {best.conversion_rate:.2%} vs "
        f"{control.conversion_rate:.2%}, p={best.vs_control.p_value:.4f}"
    )


def analyze_counts(
    counts: Mapping[str, tuple[int, int]],
    *,
    alpha: float = 0.05,
    min_sample_per_variant: int = 100,
    min_relative_lift: float = 0.0,
) -> ExperimentResult:
    """Analyze externally-collected ``{variant: (conversions, exposures)}``.

    The first entry is the control. Useful when exposures/conversions were
    tracked in another system (analytics events, a warehouse, ...).
    """
    if len(counts) < 2:
        raise InvalidExperimentError("need at least two variants")
    normalized: dict[str, list[int]] = {}
    for name, (conversions, exposures) in counts.items():
        if exposures < 0 or not 0 <= conversions <= exposures:
            raise InvalidExperimentError(f"invalid counts for {name!r}")
        normalized[name] = [exposures, conversions]
    return _build_result(
        "external",
        list(counts),
        normalized,
        {name: float(conv) for name, (conv, _n) in counts.items()},
        alpha=alpha,
        min_sample_per_variant=min_sample_per_variant,
        min_relative_lift=min_relative_lift,
    )


def split_units(experiment: Experiment, unit_ids: Iterable[str]) -> dict[str, str | None]:
    """Bulk-assign many units (e.g. to preview a split before launch)."""
    return {unit_id: experiment.assign(unit_id) for unit_id in unit_ids}
