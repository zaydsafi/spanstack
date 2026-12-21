# Experiments (`spanstack-experiments`)

Status: **TESTED** (0.17.0-alpha). Package README is the source; mirrored here.

A/B/n experimentation and feature flags for Spanstack. Stdlib-only; the
statistics (z-test, chi-square) are pure Python (`math.erfc` + incomplete
gamma), no scipy.

```python
from spanstack_experiments import Experiment, ExperimentManager, Variant

manager = ExperimentManager()
manager.register(
    Experiment(
        "checkout-button",
        variants=(Variant("control"), Variant("green", weight=1.0)),
        allocation=0.5,  # enroll 50% of units
    )
)

variant = manager.expose("checkout-button", user_id)  # deterministic, deduped
if variant == "green":
    ...  # render treatment
manager.convert("checkout-button", user_id)  # deduped, exposed units only

result = manager.results("checkout-button", min_sample_per_variant=500)
result.winner, result.winner_reason  # guardrails: sample size, alpha, lift
```

- **Deterministic bucketing**: SHA-256 of `salt|experiment|unit_id` → stable
  assignment across processes/restarts with no stored state. Allocation
  enrolls a slice of units; weights split the enrolled slice. Changing the
  salt reshuffles (relaunch); raising allocation keeps existing assignments
  in the same variant proportions only if weights are unchanged.
- **Tracking**: exposures/conversions deduplicated per unit (first wins);
  conversions count only for exposed units. State is in-memory — for
  cross-restart analysis, record events elsewhere (e.g.
  spanstack-analytics) and use `analyze_counts({variant: (conv, n)})`.
- **Statistics**: pooled two-proportion z-test vs control (two-sided /
  greater / less, Wald CI, relative lift) and Pearson chi-square across all
  variants (Yates optional for 2×2). Winner detection refuses to call a
  winner below the minimum sample, below the minimum lift, or when
  `p >= alpha` — and says why. No sequential-testing / peeking correction:
  decide the sample size up front or treat early reads as exploratory.
- **Feature flags** (`FeatureFlag`, `FlagSet`): per-unit targeting rules
  (`eq/ne/in/not_in/gt/gte/lt/lte/contains/exists/regex`, ANDed) plus a
  deterministic, monotonic percentage rollout.

## Boundary vs spanstack-enterprise flags

Enterprise tenancy flags are static per-tenant booleans on the tenant record
(`Tenant.feature_enabled`) — an admin flips them and every user of that
tenant sees the same value ("this tenant has the billing module"). The flags
here are the other axis: evaluated per unit against context attributes and
rollout percentage, with no tenancy, persistence or admin UI ("roll the new
checkout out to 10% of pro-plan users"). They compose: check the tenant
flag first, then the rollout flag.
