"""Spanstack Rules: condition DSL as data, safe evaluation, traces."""

from .conditions import OPERATORS, ConditionTrace, evaluate_condition, validate_condition
from .engine import (
    MODES,
    ActionCall,
    ActionRegistry,
    ActionResult,
    EvaluationResult,
    Rule,
    RuleEngine,
    RuleTrace,
    validate_rule,
)
from .errors import (
    DuplicateRuleError,
    InvalidConditionError,
    InvalidRuleError,
    RulesError,
    UnknownActionError,
)

__version__ = "0.24.0-alpha"

__all__ = [
    "MODES",
    "OPERATORS",
    "ActionCall",
    "ActionRegistry",
    "ActionResult",
    "ConditionTrace",
    "DuplicateRuleError",
    "EvaluationResult",
    "InvalidConditionError",
    "InvalidRuleError",
    "Rule",
    "RuleEngine",
    "RuleTrace",
    "RulesError",
    "UnknownActionError",
    "__version__",
    "evaluate_condition",
    "validate_condition",
    "validate_rule",
]
