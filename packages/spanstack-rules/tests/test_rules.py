import pytest

from spanstack_rules import (
    ActionRegistry,
    DuplicateRuleError,
    InvalidConditionError,
    InvalidRuleError,
    Rule,
    RuleEngine,
    UnknownActionError,
    __version__,
    evaluate_condition,
    validate_condition,
    validate_rule,
)

CTX = {
    "user": {"name": "Amina", "age": 30, "tier": "vip", "email": "a@example.com"},
    "cart": {"total": 120, "items": ["book", "pen"]},
    "country": "DE",
}


def leaf(field, op, value=None):
    condition = {"field": field, "op": op}
    if op != "exists":
        condition["value"] = value
    return condition


def make_engine():
    engine = RuleEngine()
    engine.register_action("discount", lambda ctx, params: params["percent"])
    engine.register_action("notify", lambda ctx, params: f"notify:{params['team']}")
    engine.register_action("tag", lambda ctx, params: params["label"])
    return engine


def test_version():
    assert __version__ == "0.23.0-alpha"


@pytest.mark.parametrize(
    "op,value,expected",
    [
        ("eq", "vip", True),
        ("eq", "free", False),
        ("ne", "free", True),
        ("ne", "vip", False),
    ],
)
def test_eq_ne(op, value, expected):
    assert evaluate_condition(leaf("user.tier", op, value), CTX).passed is expected


@pytest.mark.parametrize(
    "op,value,expected",
    [
        ("gt", 100, True),
        ("gt", 120, False),
        ("gte", 120, True),
        ("lt", 200, True),
        ("lte", 120, True),
        ("lte", 119, False),
    ],
)
def test_numeric_comparisons(op, value, expected):
    assert evaluate_condition(leaf("cart.total", op, value), CTX).passed is expected


def test_in_and_not_in():
    assert evaluate_condition(leaf("country", "in", ["DE", "FR"]), CTX).passed
    assert not evaluate_condition(leaf("country", "in", ["FR"]), CTX).passed
    assert evaluate_condition(leaf("country", "not_in", ["FR"]), CTX).passed


def test_contains_string_list_and_dict():
    assert evaluate_condition(leaf("user.email", "contains", "@example"), CTX).passed
    assert evaluate_condition(leaf("cart.items", "contains", "pen"), CTX).passed
    assert not evaluate_condition(leaf("cart.items", "contains", "mug"), CTX).passed
    assert evaluate_condition(leaf("user", "contains", "age"), CTX).passed


def test_exists_and_missing_field_semantics():
    assert evaluate_condition(leaf("user.email", "exists"), CTX).passed
    trace = evaluate_condition(leaf("user.phone", "exists"), CTX)
    assert not trace.passed and "missing" in trace.detail
    # Missing field fails every other comparison, even ne / not_in.
    assert not evaluate_condition(leaf("user.phone", "ne", "x"), CTX).passed
    assert not evaluate_condition(leaf("user.phone", "not_in", ["x"]), CTX).passed


def test_matches_regex():
    assert evaluate_condition(leaf("user.email", "matches", r"^[^@]+@example\.com$"), CTX).passed
    assert not evaluate_condition(leaf("user.email", "matches", r"@other\.com$"), CTX).passed
    trace = evaluate_condition(leaf("user.age", "matches", r"^3"), CTX)
    assert not trace.passed and "string" in trace.detail


def test_dotted_access_into_lists():
    assert evaluate_condition(leaf("cart.items.0", "eq", "book"), CTX).passed
    assert not evaluate_condition(leaf("cart.items.9", "exists"), CTX).passed


def test_and_or_not_and_trace_tree():
    condition = {
        "and": [
            leaf("user.tier", "eq", "vip"),
            {"or": [leaf("cart.total", "gt", 500), leaf("country", "eq", "DE")]},
            {"not": leaf("user.age", "lt", 18)},
        ]
    }
    trace = evaluate_condition(condition, CTX)
    assert trace.passed and trace.kind == "and"
    assert [c.passed for c in trace.children] == [True, True, True]
    assert trace.children[1].children[0].passed is False
    assert trace.children[1].children[1].actual == "DE"


def test_type_mismatch_fails_with_detail_not_exception():
    trace = evaluate_condition(leaf("user.name", "gt", 5), CTX)
    assert not trace.passed and "cannot compare" in trace.detail


def test_validate_condition_errors_are_clear():
    with pytest.raises(InvalidConditionError, match="non-empty dict"):
        validate_condition({})
    with pytest.raises(InvalidConditionError, match=r"condition\.and\[1\]\.op"):
        validate_condition({"and": [leaf("a", "eq", 1), leaf("b", "approx", 2)]})
    with pytest.raises(InvalidConditionError, match="requires a value"):
        validate_condition({"field": "a", "op": "eq"})
    with pytest.raises(InvalidConditionError, match="list of values"):
        validate_condition(leaf("a", "in", "DE"))
    with pytest.raises(InvalidConditionError, match="invalid regex"):
        validate_condition(leaf("a", "matches", "[unclosed"))
    with pytest.raises(InvalidConditionError, match="unknown keys"):
        validate_condition({"field": "a", "op": "eq", "value": 1, "extra": 2})
    with pytest.raises(InvalidConditionError, match="empty path segment"):
        validate_condition(leaf("a..b", "eq", 1))


def test_no_eval_injection_possible():
    # A field name is just a lookup key, never executed.
    trace = evaluate_condition(leaf("__import__('os')", "exists"), CTX)
    assert not trace.passed


def test_rule_from_dict_and_roundtrip():
    definition = {
        "name": "vip",
        "when": leaf("user.tier", "eq", "vip"),
        "then": [{"action": "discount", "params": {"percent": 15}}],
        "priority": 10,
        "stop": True,
    }
    rule = validate_rule(definition)
    assert isinstance(rule, Rule) and rule.actions[0].name == "discount"
    assert Rule.from_dict(rule.to_dict()) == rule


def test_validate_rule_errors():
    with pytest.raises(InvalidRuleError, match="missing 'name'"):
        validate_rule({"when": leaf("a", "eq", 1)})
    with pytest.raises(InvalidRuleError, match="missing 'when'"):
        validate_rule({"name": "x"})
    with pytest.raises(InvalidRuleError, match="unknown keys"):
        validate_rule({"name": "x", "when": leaf("a", "eq", 1), "bogus": 1})
    with pytest.raises(InvalidRuleError, match="rule 'x'.*unknown operator"):
        validate_rule({"name": "x", "when": leaf("a", "approx", 1)})


def test_engine_all_match_fires_in_priority_order():
    engine = make_engine()
    engine.add_rule(
        {
            "name": "low",
            "when": leaf("country", "eq", "DE"),
            "then": [{"action": "tag", "params": {"label": "de"}}],
            "priority": 1,
        }
    )
    engine.add_rule(
        {
            "name": "high",
            "when": leaf("user.tier", "eq", "vip"),
            "then": [{"action": "discount", "params": {"percent": 15}}],
            "priority": 10,
        }
    )
    engine.add_rule(
        {"name": "never", "when": leaf("country", "eq", "FR"), "then": ["notify"], "priority": 99}
    )
    result = engine.evaluate(CTX, mode="all")
    assert result.matched_rules == ("high", "low")
    assert result.actions_fired == ("discount", "tag")
    assert [r.value for r in result.action_results] == [15, "de"]
    traces = {t.rule: t for t in result.traces}
    assert traces["never"].matched is False
    assert traces["never"].condition.passed is False
    assert traces["high"].actions_fired == ("discount",)


def test_engine_first_match_mode():
    engine = make_engine()
    engine.add_rule(
        {
            "name": "first",
            "when": leaf("country", "eq", "DE"),
            "then": [{"action": "tag", "params": {"label": "a"}}],
            "priority": 5,
        }
    )
    engine.add_rule(
        {
            "name": "second",
            "when": leaf("country", "eq", "DE"),
            "then": [{"action": "tag", "params": {"label": "b"}}],
            "priority": 1,
        }
    )
    result = engine.evaluate(CTX, mode="first")
    assert result.matched_rules == ("first",)
    skipped = result.traces[1]
    assert skipped.rule == "second" and "first-match" in skipped.skipped_reason
    assert skipped.condition is None


def test_engine_stop_flag_halts_lower_priority():
    engine = make_engine()
    engine.add_rule(
        {
            "name": "blocker",
            "when": leaf("user.tier", "eq", "vip"),
            "then": [{"action": "notify", "params": {"team": "ops"}}],
            "priority": 10,
            "stop": True,
        }
    )
    engine.add_rule(
        {
            "name": "later",
            "when": leaf("country", "eq", "DE"),
            "then": [{"action": "tag", "params": {"label": "x"}}],
            "priority": 1,
        }
    )
    result = engine.evaluate(CTX)
    assert result.matched_rules == ("blocker",)
    assert "stop=True" in result.traces[1].skipped_reason


def test_engine_disabled_rule_skipped():
    engine = make_engine()
    engine.add_rule(Rule("off", leaf("country", "eq", "DE"), ("tag",), enabled=False))
    result = engine.evaluate(CTX)
    assert result.matched_rules == ()
    assert result.traces[0].skipped_reason == "disabled"


def test_priority_ties_keep_insertion_order():
    engine = make_engine()
    for name in ("one", "two", "three"):
        engine.add_rule(
            {
                "name": name,
                "when": leaf("country", "eq", "DE"),
                "then": [{"action": "tag", "params": {"label": name}}],
            }
        )
    assert engine.evaluate(CTX).matched_rules == ("one", "two", "three")


def test_unknown_action_rejected_at_add_time():
    engine = make_engine()
    with pytest.raises(UnknownActionError, match="unregistered action 'explode'"):
        engine.add_rule({"name": "bad", "when": leaf("a", "eq", 1), "then": ["explode"]})


def test_duplicate_rule_and_remove():
    engine = make_engine()
    engine.add_rule({"name": "r", "when": leaf("a", "eq", 1), "then": []})
    with pytest.raises(DuplicateRuleError):
        engine.add_rule({"name": "r", "when": leaf("a", "eq", 2), "then": []})
    engine.remove_rule("r")
    assert engine.rules == ()
    with pytest.raises(InvalidRuleError):
        engine.remove_rule("r")


def test_invalid_mode_and_context():
    engine = make_engine()
    with pytest.raises(InvalidRuleError, match="mode"):
        engine.evaluate(CTX, mode="some")
    with pytest.raises(InvalidRuleError, match="context"):
        engine.evaluate([("a", 1)])


def test_action_registry_decorator_and_errors():
    registry = ActionRegistry()

    @registry.register("greet")
    def greet(ctx, params):
        return f"hello {params['who']}"

    assert registry.names() == ("greet",)
    assert registry.get("greet")(CTX, {"who": "Amina"}) == "hello Amina"
    with pytest.raises(UnknownActionError):
        registry.get("missing")
    with pytest.raises(InvalidRuleError):
        registry.register("bad", "not-callable")
    registry.unregister("greet")
    assert "greet" not in registry


def test_actions_receive_context_and_params_copy():
    engine = RuleEngine()
    seen = {}

    def capture(ctx, params):
        seen["params"] = params
        params["mutated"] = True
        return ctx["country"]

    engine.register_action("capture", capture)
    engine.add_rule(
        {
            "name": "r",
            "when": leaf("country", "eq", "DE"),
            "then": [{"action": "capture", "params": {"k": 1}}],
        }
    )
    result = engine.evaluate(CTX)
    assert result.action_results[0].value == "DE"
    assert result.action_results[0].params == {"k": 1}  # copy, not mutated
    assert seen["params"] == {"k": 1, "mutated": True}
