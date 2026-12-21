# Rules engine (`spanstack-rules`)

Status: **TESTED** (0.21.0-alpha). Package README is the source; mirrored here.

Data-driven rules engine for Spanstack. Conditions are plain dicts
(JSON-safe), evaluated by walking the structure — **no `eval`**, so rule
definitions can come from config files or database rows. Stdlib only.

```python
from spanstack_rules import RuleEngine

engine = RuleEngine()
engine.register_action("discount", lambda ctx, params: params["percent"])
engine.register_action("notify", lambda ctx, params: f"notify {params['team']}")

engine.add_rule(
    {
        "name": "vip-discount",
        "when": {
            "and": [
                {"field": "user.tier", "op": "eq", "value": "vip"},
                {"field": "cart.total", "op": "gte", "value": 100},
            ]
        },
        "then": [{"action": "discount", "params": {"percent": 15}}],
        "priority": 10,
    }
)

result = engine.evaluate({"user": {"tier": "vip"}, "cart": {"total": 120}}, mode="all")
result.matched_rules  # ("vip-discount",)
result.action_results  # values returned by fired actions
result.traces  # per-rule pass/fail + condition trace tree
```

Operators: `eq ne gt gte lt lte in not_in contains exists matches`
(regex), combined with `and` / `or` / `not`. Field access is dotted
(`user.address.city`; numeric segments index lists). A missing field
fails every comparison except `exists`; type mismatches fail with an
explanatory trace detail instead of raising.

Conflict handling: highest `priority` first (ties keep insertion
order). `mode="first"` fires only the first matching rule; `mode="all"`
fires every match until a matched rule with `stop=True` halts the rest.
Actions are named callables `fn(context, params)` registered in advance;
rules referencing unregistered actions are rejected when added.

## Honest limits

- Actions are trusted Python callables supplied by the host application;
  only conditions/params are data. There is no sandbox for action code.
- No persistence, scheduling, rule versioning or UI — definitions are
  dicts the caller stores. `Rule.to_dict()` / `Rule.from_dict()` round-trip.
- Regexes (`matches`) run as-is; a hostile pattern can be slow (ReDoS) —
  validate patterns from untrusted authors before storing them.
- Evaluation is single-threaded and synchronous; action exceptions
  propagate to the caller (no retries or compensation).
