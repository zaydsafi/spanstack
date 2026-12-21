"""Rules, actions registry and the evaluation engine.

Conflict handling: rules run highest ``priority`` first (ties keep
insertion order). ``mode="first"`` fires only the first matching rule;
``mode="all"`` fires every matching rule, except that a matched rule
with ``stop=True`` halts evaluation of lower-priority rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dc_field

from .conditions import ConditionTrace, evaluate_condition, validate_condition
from .errors import (
    DuplicateRuleError,
    InvalidConditionError,
    InvalidRuleError,
    UnknownActionError,
)

MODES = ("first", "all")


@dataclass(frozen=True)
class ActionCall:
    """A named action invocation with optional params (data, not code)."""

    name: str
    params: dict = dc_field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidRuleError("action name must be a non-empty string")
        if not isinstance(self.params, dict):
            raise InvalidRuleError(f"action {self.name!r}: params must be a dict")


def _normalize_action(action) -> ActionCall:
    if isinstance(action, ActionCall):
        return action
    if isinstance(action, str):
        return ActionCall(action)
    if isinstance(action, dict):
        name = action.get("action", action.get("name"))
        if name is None:
            raise InvalidRuleError(f"action dict {action!r} needs an 'action' (or 'name') key")
        unknown = set(action) - {"action", "name", "params"}
        if unknown:
            raise InvalidRuleError(f"action {name!r}: unknown keys {sorted(unknown)}")
        return ActionCall(name, dict(action.get("params") or {}))
    raise InvalidRuleError(f"invalid action {action!r}; use a name or {{'action': name}} dict")


@dataclass(frozen=True)
class Rule:
    """One rule: when ``condition`` passes, fire ``actions`` in order."""

    name: str
    condition: dict
    actions: tuple = ()
    priority: int = 0
    stop: bool = False
    enabled: bool = True
    description: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidRuleError("rule name must be a non-empty string")
        try:
            validate_condition(self.condition)
        except InvalidConditionError as exc:
            raise InvalidRuleError(f"rule {self.name!r}: {exc}") from None
        object.__setattr__(self, "actions", tuple(_normalize_action(a) for a in self.actions))
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise InvalidRuleError(f"rule {self.name!r}: priority must be an integer")

    @classmethod
    def from_dict(cls, definition: dict) -> Rule:
        """Build from data: ``{name, when|condition, then|actions, ...}``."""
        if not isinstance(definition, dict):
            raise InvalidRuleError("rule definition must be a dict")
        unknown = set(definition) - {
            "name",
            "when",
            "condition",
            "then",
            "actions",
            "priority",
            "stop",
            "enabled",
            "description",
        }
        if unknown:
            raise InvalidRuleError(f"rule definition: unknown keys {sorted(unknown)}")
        if "name" not in definition:
            raise InvalidRuleError("rule definition: missing 'name'")
        condition = definition.get("when", definition.get("condition"))
        if condition is None:
            raise InvalidRuleError(f"rule {definition['name']!r}: missing 'when'/'condition'")
        actions = definition.get("then", definition.get("actions", ()))
        if isinstance(actions, (str, dict)):
            actions = (actions,)
        return cls(
            name=definition["name"],
            condition=condition,
            actions=tuple(actions),
            priority=definition.get("priority", 0),
            stop=bool(definition.get("stop", False)),
            enabled=bool(definition.get("enabled", True)),
            description=str(definition.get("description", "")),
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "when": self.condition,
            "then": [{"action": a.name, "params": dict(a.params)} for a in self.actions],
            "priority": self.priority,
            "stop": self.stop,
            "enabled": self.enabled,
            "description": self.description,
        }


def validate_rule(definition) -> Rule:
    """Validate a rule (dict definition or Rule) and return the Rule."""
    if isinstance(definition, Rule):
        validate_condition(definition.condition)
        return definition
    return Rule.from_dict(definition)


class ActionRegistry:
    """Named callables that rules may fire: ``fn(context, params)``."""

    def __init__(self) -> None:
        self._actions: dict[str, object] = {}

    def register(self, name: str, fn=None):
        """Register ``fn`` under ``name``; also usable as a decorator."""
        if not isinstance(name, str) or not name.strip():
            raise InvalidRuleError("action name must be a non-empty string")
        if fn is None:
            return lambda func: self.register(name, func)
        if not callable(fn):
            raise InvalidRuleError(f"action {name!r} is not callable")
        self._actions[name] = fn
        return fn

    def unregister(self, name: str) -> None:
        if name not in self._actions:
            raise UnknownActionError(f"unknown action {name!r}")
        del self._actions[name]

    def get(self, name: str):
        try:
            return self._actions[name]
        except KeyError:
            raise UnknownActionError(
                f"unknown action {name!r}; registered: {sorted(self._actions) or 'none'}"
            ) from None

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._actions))

    def __contains__(self, name: object) -> bool:
        return name in self._actions


@dataclass(frozen=True)
class ActionResult:
    rule: str
    action: str
    params: dict
    value: object = None


@dataclass(frozen=True)
class RuleTrace:
    """Per-rule outcome: matched?, condition trace, actions fired."""

    rule: str
    matched: bool
    condition: ConditionTrace | None  # None when skipped (disabled/halted)
    actions_fired: tuple[str, ...] = ()
    skipped_reason: str = ""


@dataclass(frozen=True)
class EvaluationResult:
    mode: str
    matched_rules: tuple[str, ...]
    traces: tuple[RuleTrace, ...]
    action_results: tuple[ActionResult, ...]

    @property
    def actions_fired(self) -> tuple[str, ...]:
        return tuple(r.action for r in self.action_results)


class RuleEngine:
    """Holds rules + actions and evaluates them against a context dict."""

    def __init__(self, actions: ActionRegistry | None = None) -> None:
        self.actions = actions or ActionRegistry()
        self._rules: list[Rule] = []

    def register_action(self, name: str, fn):
        return self.actions.register(name, fn)

    def add_rule(self, rule) -> Rule:
        """Add a Rule or dict definition. Actions must already be registered."""
        rule = validate_rule(rule)
        if any(r.name == rule.name for r in self._rules):
            raise DuplicateRuleError(f"rule {rule.name!r} already exists")
        for call in rule.actions:
            if call.name not in self.actions:
                raise UnknownActionError(
                    f"rule {rule.name!r} references unregistered action {call.name!r}; "
                    "register it first"
                )
        self._rules.append(rule)
        return rule

    def remove_rule(self, name: str) -> Rule:
        for i, rule in enumerate(self._rules):
            if rule.name == name:
                return self._rules.pop(i)
        raise InvalidRuleError(f"unknown rule {name!r}")

    @property
    def rules(self) -> tuple[Rule, ...]:
        """Rules in evaluation order (priority desc, insertion order ties)."""
        return tuple(
            rule
            for _, rule in sorted(
                enumerate(self._rules), key=lambda pair: (-pair[1].priority, pair[0])
            )
        )

    def evaluate(self, context: dict, *, mode: str = "all") -> EvaluationResult:
        if mode not in MODES:
            raise InvalidRuleError(f"mode must be one of {MODES}, got {mode!r}")
        if not isinstance(context, dict):
            raise InvalidRuleError("context must be a dict")
        traces: list[RuleTrace] = []
        matched: list[str] = []
        results: list[ActionResult] = []
        halted = ""
        for rule in self.rules:
            if halted:
                traces.append(RuleTrace(rule.name, False, None, skipped_reason=halted))
                continue
            if not rule.enabled:
                traces.append(RuleTrace(rule.name, False, None, skipped_reason="disabled"))
                continue
            trace = evaluate_condition(rule.condition, context)
            if not trace.passed:
                traces.append(RuleTrace(rule.name, False, trace))
                continue
            matched.append(rule.name)
            fired = []
            for call in rule.actions:
                fn = self.actions.get(call.name)
                value = fn(context, dict(call.params))
                fired.append(call.name)
                results.append(ActionResult(rule.name, call.name, dict(call.params), value))
            traces.append(RuleTrace(rule.name, True, trace, actions_fired=tuple(fired)))
            if mode == "first":
                halted = "first-match mode: an earlier rule already matched"
            elif rule.stop:
                halted = f"stopped by rule {rule.name!r} (stop=True)"
        return EvaluationResult(mode, tuple(matched), tuple(traces), tuple(results))
