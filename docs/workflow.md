# Workflow / state machines (`spanstack-workflow`, 0.16.0-alpha)

State-machine workflows for Spanstack. Stdlib-only (SQLite for the store).

```python
from spanstack_workflow import SqliteWorkflowStore, WorkflowDefinition

order = WorkflowDefinition("order", initial="draft")
order.add_state("draft")
order.add_state("review")
order.add_state("paid", final=True)
order.add_state("cancelled", final=True)
order.add_transition("submit", "draft", "review")
order.add_transition(
    "pay",
    "review",
    "paid",
    guard=lambda ctx: ctx.payload.get("amount", 0) > 0 or "amount required",
    after=lambda ctx: ctx.data.update(paid_by=ctx.actor),
)
order.add_transition("cancel", ["draft", "review"], "cancelled")

store = SqliteWorkflowStore("workflows.sqlite3")
instance = order.create_instance("order-1", data={"total": 42}, on_save=store.save)
instance.apply("submit", actor="ada")
instance.can("pay", payload={"amount": 42})  # True; guards must be pure
instance.available_transition_names()  # ["pay", "cancel"]
instance.apply("pay", actor="ada", amount=42)  # auto-saved via on_save
instance.state, instance.is_final  # "paid", True
instance.audit  # [AuditEntry(...), ...]

restored = store.load(order, "order-1")  # on_save re-bound
print(order.to_mermaid())  # stateDiagram-v2 text
print(order.to_dot())  # Graphviz DOT text
```

- Definitions: `WorkflowDefinition(name, states, transitions, initial=...)`
  or `add_state` / `add_transition`; states/transitions also accept
  `State` / `Transition` objects or dicts. `define_workflow(...)` builds
  and validates in one call. `validate()` raises `DefinitionError` for
  structural problems (unknown endpoints, duplicate/missing initial) and
  returns warnings (unreachable, dead-end, final-with-outgoing states).
- Transitions: one or several source states, `guard` (one or many),
  `before` / `after` actions; states have `on_entry` / `on_exit` hooks.
  All receive a `TransitionContext` (`instance`, `data`, `actor`,
  `payload`, `from_state`, `to_state`). Hook order: guards → before →
  exit → state change → entry → after → audit → save callback. A hook
  exception rolls back state and `data` and records a `failed` entry.
- Guards return `True`/`None` to allow, `False`, a reason string, or a
  `(allowed, reason)` tuple to deny, or raise `GuardDeniedError`.
- Instances: `apply(name, actor=..., **payload)`, `can(...)`,
  `check(...) -> (bool, reason)`, `available_transitions(...)`.
  Unknown/wrong-state transitions raise `InvalidTransitionError`;
  denied guards raise `GuardDeniedError`. Every attempt appends an
  `AuditEntry` (`created`/`applied`/`denied`/`invalid`/`failed`, with
  seq, actor, payload, UTC timestamp).
- Persistence: `on_save` callback on the definition or instance,
  `instance.save()`, `WorkflowInstance.load(definition, id, callback)`,
  `to_dict()` / `from_dict()`, and `SqliteWorkflowStore(path)` with
  `save` / `load` / `exists` / `delete` / `list_ids` / `count`.
- Diagrams: `to_mermaid()` / `to_dot()` on the definition or as module
  functions; final states and named guards are annotated.

Limits: single-process, synchronous hooks only; guards are evaluated by
`can()`/`available_transitions()` so they must be side-effect free;
SQLite store requires JSON-serializable `data`/payloads; no timers,
parallel/hierarchical states, or optimistic-locking enforcement
(`version` is tracked, not checked).
