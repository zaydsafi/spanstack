"""Spanstack Experiments: A/B/n tests, bucketing, flags, significance."""

from .bucketing import hash_bucket, in_rollout
from .errors import ExperimentError, InvalidExperimentError, UnknownExperimentError
from .experiment import (
    Conversion,
    Experiment,
    ExperimentManager,
    ExperimentResult,
    ExperimentStatus,
    Exposure,
    Variant,
    VariantResult,
    analyze_counts,
    split_units,
)
from .flags import FeatureFlag, FlagEvaluation, FlagSet, TargetingRule
from .stats import (
    ChiSquareResult,
    ZTestResult,
    chi_square_sf,
    chi_square_test,
    normal_cdf,
    z_test_proportions,
)

__version__ = "0.23.0-alpha"

__all__ = [
    "ChiSquareResult",
    "Conversion",
    "Experiment",
    "ExperimentError",
    "ExperimentManager",
    "ExperimentResult",
    "ExperimentStatus",
    "Exposure",
    "FeatureFlag",
    "FlagEvaluation",
    "FlagSet",
    "InvalidExperimentError",
    "TargetingRule",
    "UnknownExperimentError",
    "Variant",
    "VariantResult",
    "ZTestResult",
    "__version__",
    "analyze_counts",
    "chi_square_sf",
    "chi_square_test",
    "hash_bucket",
    "in_rollout",
    "normal_cdf",
    "split_units",
    "z_test_proportions",
]
