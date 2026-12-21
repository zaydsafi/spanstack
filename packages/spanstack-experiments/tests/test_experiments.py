# spanstack-experiments: bucketing, A/B/n, flags, z-test/chi-square values.
import math

import pytest

from spanstack_experiments import (
    Experiment,
    ExperimentManager,
    ExperimentStatus,
    FeatureFlag,
    FlagSet,
    InvalidExperimentError,
    TargetingRule,
    UnknownExperimentError,
    Variant,
    analyze_counts,
    chi_square_sf,
    chi_square_test,
    hash_bucket,
    in_rollout,
    normal_cdf,
    split_units,
    z_test_proportions,
)

# -- statistics: known values ----------------------------------------------


def test_normal_cdf_known_values():
    assert normal_cdf(0.0) == 0.5
    assert normal_cdf(1.96) == pytest.approx(0.9750021, abs=1e-6)
    assert normal_cdf(-1.96) == pytest.approx(0.0249979, abs=1e-6)
    assert normal_cdf(1.0) == pytest.approx(0.8413447, abs=1e-6)


def test_z_test_known_values():
    # Control 100/1000 (10%) vs treatment 130/1000 (13%).
    result = z_test_proportions(100, 1000, 130, 1000)
    assert result.control_rate == 0.10 and result.treatment_rate == 0.13
    assert result.difference == pytest.approx(0.03)
    assert result.relative_lift == pytest.approx(0.30)
    assert result.z_statistic == pytest.approx(2.10274, abs=1e-4)
    assert result.p_value == pytest.approx(0.035488, abs=1e-5)
    assert result.is_significant(0.05) and not result.is_significant(0.01)
    assert result.ci_low == pytest.approx(0.00207, abs=1e-4)
    assert result.ci_high == pytest.approx(0.05793, abs=1e-4)


def test_z_test_one_sided():
    greater = z_test_proportions(100, 1000, 130, 1000, alternative="greater")
    less = z_test_proportions(100, 1000, 130, 1000, alternative="less")
    assert greater.p_value == pytest.approx(0.035488 / 2, abs=1e-5)
    assert less.p_value == pytest.approx(1 - 0.035488 / 2, abs=1e-5)


def test_z_test_no_difference_and_zero_rates():
    assert z_test_proportions(50, 500, 50, 500).p_value == 1.0
    zero = z_test_proportions(0, 500, 0, 500)
    assert zero.p_value == 1.0 and zero.relative_lift is None
    assert z_test_proportions(0, 500, 25, 500).p_value < 0.001


def test_z_test_invalid_inputs():
    with pytest.raises(InvalidExperimentError):
        z_test_proportions(0, 0, 1, 10)
    with pytest.raises(InvalidExperimentError):
        z_test_proportions(11, 10, 1, 10)
    with pytest.raises(InvalidExperimentError):
        z_test_proportions(1, 10, 1, 10, alternative="sideways")  # type: ignore[arg-type]


def test_chi_square_2x2_known_values():
    result = chi_square_test([[10, 20], [20, 10]])
    assert result.chi2 == pytest.approx(6.666667, abs=1e-5)
    assert result.dof == 1
    assert result.p_value == pytest.approx(0.0098233, abs=1e-6)
    assert result.expected == ((15.0, 15.0), (15.0, 15.0))
    assert result.is_significant(0.01)


def test_chi_square_2x3_known_values():
    # dof=2 survival is exp(-chi2/2): exp(-3.3333) = 0.035674.
    result = chi_square_test([[10, 20, 30], [20, 10, 30]])
    assert result.chi2 == pytest.approx(6.666667, abs=1e-5)
    assert result.dof == 2
    assert result.p_value == pytest.approx(math.exp(-result.chi2 / 2), abs=1e-9)
    assert result.p_value == pytest.approx(0.035674, abs=1e-5)


def test_chi_square_sf_critical_values():
    # Standard 5% critical values from chi-square tables.
    for chi2, dof in [(3.841, 1), (5.991, 2), (7.815, 3), (9.488, 4), (18.307, 10)]:
        assert chi_square_sf(chi2, dof) == pytest.approx(0.05, abs=5e-4)
    assert chi_square_sf(0.0, 3) == 1.0


def test_chi_square_yates_correction():
    result = chi_square_test([[10, 20], [20, 10]], yates_correction=True)
    assert result.chi2 == pytest.approx(5.4)  # 4 * 4.5^2 / 15
    assert result.p_value == pytest.approx(0.02014, abs=1e-4)
    with pytest.raises(InvalidExperimentError):
        chi_square_test([[1, 2, 3], [4, 5, 6]], yates_correction=True)


def test_chi_square_invalid_tables():
    with pytest.raises(InvalidExperimentError):
        chi_square_test([[1, 2]])
    with pytest.raises(InvalidExperimentError):
        chi_square_test([[1, 2], [3]])
    with pytest.raises(InvalidExperimentError):
        chi_square_test([[0, 0], [1, 2]])


def test_z_and_chi_square_agree_on_2x2():
    # z^2 == chi2 for the same 2x2 table, so p-values must match.
    z = z_test_proportions(100, 1000, 130, 1000)
    chi = chi_square_test([[100, 900], [130, 870]])
    assert chi.chi2 == pytest.approx(z.z_statistic**2, rel=1e-9)
    assert chi.p_value == pytest.approx(z.p_value, rel=1e-9)


# -- bucketing & assignment -------------------------------------------------


def test_hash_bucket_stable_and_in_range():
    bucket = hash_bucket("exp", "user-1")
    assert bucket == hash_bucket("exp", "user-1")
    assert 0.0 <= bucket < 1.0
    assert hash_bucket("exp", "user-1", salt="v2") != bucket
    assert hash_bucket("other-exp", "user-1") != bucket
    with pytest.raises(InvalidExperimentError):
        hash_bucket("exp", "")


def test_assignment_distribution_roughly_even():
    experiment = Experiment("even", (Variant("control"), Variant("b")))
    assigned = split_units(experiment, [f"user-{i}" for i in range(10_000)])
    share_b = sum(1 for v in assigned.values() if v == "b") / 10_000
    assert 0.47 < share_b < 0.53
    assert None not in assigned.values()


def test_assignment_weights_and_allocation():
    weighted = Experiment("weighted", (Variant("control", weight=3), Variant("b", weight=1)))
    assigned = split_units(weighted, [f"u{i}" for i in range(10_000)])
    share_b = sum(1 for v in assigned.values() if v == "b") / 10_000
    assert 0.22 < share_b < 0.28

    half = Experiment("half", (Variant("control"), Variant("b")), allocation=0.5)
    assigned = split_units(half, [f"u{i}" for i in range(10_000)])
    enrolled = sum(1 for v in assigned.values() if v is not None) / 10_000
    assert 0.47 < enrolled < 0.53
    # Enrolled units still split evenly between variants.
    enrolled_b = sum(1 for v in assigned.values() if v == "b")
    assert 0.45 < enrolled_b / (enrolled * 10_000) < 0.55


def test_assignment_stable_and_status_gates():
    experiment = Experiment("stable", (Variant("control"), Variant("b"), Variant("c")))  # A/B/n
    first = experiment.assign("user-42")
    assert first == experiment.assign("user-42") and first in {"control", "b", "c"}
    experiment.status = ExperimentStatus.PAUSED
    assert experiment.assign("user-42") is None
    experiment.status = ExperimentStatus.DRAFT
    assert experiment.assign("user-42") is None


def test_experiment_validation():
    with pytest.raises(InvalidExperimentError):
        Experiment("x", (Variant("only"),))
    with pytest.raises(InvalidExperimentError):
        Experiment("x", (Variant("a"), Variant("a")))
    with pytest.raises(InvalidExperimentError):
        Experiment("x", (Variant("a"), Variant("b")), allocation=0)
    with pytest.raises(InvalidExperimentError):
        Variant("a", weight=0)


# -- manager: tracking & winner detection -----------------------------------


def _manager_with_data(control_conv_rate=0.10, b_rate=0.20, n=2000):
    manager = ExperimentManager()
    manager.register(Experiment("exp", (Variant("control"), Variant("b"))))
    for i in range(n):
        variant = manager.expose("exp", f"user-{i}")
        rate = control_conv_rate if variant == "control" else b_rate
        if i % 100 < rate * 100:
            manager.convert("exp", f"user-{i}")
    return manager


def test_exposure_and_conversion_dedupe():
    manager = ExperimentManager()
    manager.register(Experiment("exp", (Variant("control"), Variant("b"))))
    variant = manager.expose("exp", "user-1")
    assert manager.expose("exp", "user-1") == variant
    assert manager.convert("exp", "user-1") is True
    assert manager.convert("exp", "user-1") is False  # duplicate
    assert manager.convert("exp", "never-exposed") is False
    result = manager.results("exp", min_sample_per_variant=0)
    assert sum(v.exposures for v in result.variants) == 1
    assert sum(v.conversions for v in result.variants) == 1
    with pytest.raises(UnknownExperimentError):
        manager.expose("nope", "user-1")
    with pytest.raises(InvalidExperimentError):
        manager.register(Experiment("exp", (Variant("a"), Variant("b"))))


def test_winner_detected_with_significance():
    result = _manager_with_data().results("exp", min_sample_per_variant=100)
    assert result.winner == "b"
    assert "beats control" in result.winner_reason
    control, b = result.variants
    assert control.vs_control is None
    assert b.vs_control is not None and b.vs_control.p_value < 0.001
    assert result.chi_square is not None and result.chi_square.dof == 1
    assert result.to_dict()["winner"] == "b"


def test_winner_guardrail_min_sample():
    # Huge lift but far below the minimum sample: no winner may be called.
    result = analyze_counts({"control": (1, 20), "b": (10, 20)}, min_sample_per_variant=100)
    assert result.winner is None
    assert "minimum sample" in result.winner_reason


def test_winner_guardrail_not_significant():
    result = analyze_counts({"control": (100, 1000), "b": (105, 1000)}, min_sample_per_variant=100)
    assert result.winner is None
    assert "not significant" in result.winner_reason


def test_winner_guardrail_min_lift_and_control_best():
    result = analyze_counts(
        {"control": (1000, 10_000), "b": (1150, 10_000)},
        min_sample_per_variant=100,
        min_relative_lift=0.20,
    )
    assert result.winner is None and "lift" in result.winner_reason
    losing = analyze_counts({"control": (200, 1000), "b": (100, 1000)}, min_sample_per_variant=100)
    assert losing.winner is None and "no variant beats" in losing.winner_reason


def test_analyze_counts_abn_and_validation():
    result = analyze_counts(
        {"control": (100, 1000), "b": (130, 1000), "c": (90, 1000)},
        min_sample_per_variant=100,
    )
    assert [v.name for v in result.variants] == ["control", "b", "c"]
    assert result.chi_square is not None and result.chi_square.dof == 2
    assert result.winner == "b"  # p=0.035 < 0.05, lift 30%
    with pytest.raises(InvalidExperimentError):
        analyze_counts({"control": (5, 4), "b": (1, 10)})


# -- feature flags -----------------------------------------------------------


def test_targeting_rule_operators():
    context = {"plan": "pro", "country": "AF", "age": 30, "tags": ["beta", "staff"]}
    assert TargetingRule("plan", "eq", "pro").matches(context)
    assert TargetingRule("plan", "ne", "free").matches(context)
    assert TargetingRule("country", "in", ["AF", "PK"]).matches(context)
    assert TargetingRule("country", "not_in", ["US"]).matches(context)
    assert TargetingRule("age", "gte", 18).matches(context)
    assert TargetingRule("age", "lt", 65).matches(context)
    assert TargetingRule("tags", "contains", "beta").matches(context)
    assert TargetingRule("plan", "exists").matches(context)
    assert TargetingRule("missing", "exists", False).matches(context)
    assert TargetingRule("plan", "regex", "^pr").matches(context)
    assert not TargetingRule("missing", "eq", "x").matches(context)
    assert not TargetingRule("age", "gt", "old").matches(context)  # incomparable
    with pytest.raises(InvalidExperimentError):
        TargetingRule("plan", "in", "pro")  # needs a collection
    with pytest.raises(InvalidExperimentError):
        TargetingRule("plan", "regex", "[unclosed")


def test_flag_evaluation_order_and_reasons():
    flag = FeatureFlag(
        "new-checkout",
        rules=(TargetingRule("plan", "eq", "pro"),),
        rollout_percentage=50,
    )
    assert flag.evaluate({"plan": "free"}, unit_id="u1").reason == "targeting_mismatch"
    included = next(f"u{i}" for i in range(100) if in_rollout("new-checkout", f"u{i}", 50))
    excluded = next(f"u{i}" for i in range(100) if not in_rollout("new-checkout", f"u{i}", 50))
    assert flag.evaluate({"plan": "pro"}, unit_id=included).enabled
    result = flag.evaluate({"plan": "pro"}, unit_id=excluded)
    assert not result.enabled and result.reason == "rollout_excluded"
    # Unit can come from context; no unit + partial rollout excludes.
    assert flag.is_enabled({"plan": "pro", "user_id": included})
    assert flag.evaluate({"plan": "pro"}).reason == "rollout_excluded"
    disabled = FeatureFlag("off", enabled=False)
    assert disabled.evaluate({}).reason == "disabled"
    full = FeatureFlag("full")
    assert full.is_enabled({})  # 100% needs no unit


def test_rollout_is_monotonic():
    units = [f"user-{i}" for i in range(2000)]
    at_10 = {u for u in units if in_rollout("flag", u, 10)}
    at_50 = {u for u in units if in_rollout("flag", u, 50)}
    assert at_10 < at_50  # raising % only adds units
    assert 0.07 < len(at_10) / len(units) < 0.13
    assert not any(in_rollout("flag", u, 0) for u in units)
    assert all(in_rollout("flag", u, 100) for u in units)


def test_flag_value_and_flagset():
    flag = FeatureFlag("theme", value="dark", default_value="light", enabled=False)
    assert flag.evaluate({}).value == "light"
    flag.enabled = True
    assert flag.evaluate({}).value == "dark"

    flags = FlagSet([FeatureFlag("a"), FeatureFlag("b", enabled=False)])
    assert flags.is_enabled("a") and not flags.is_enabled("b")
    assert flags.is_enabled("unknown") is False
    assert flags.is_enabled("unknown", default=True) is True
    assert set(flags.evaluate_all({})) == {"a", "b"}
    with pytest.raises(UnknownExperimentError):
        flags.get("unknown")
