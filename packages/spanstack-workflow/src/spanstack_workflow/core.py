"""State-machine workflows: definitions, instances, guards, hooks, audit.

    order = WorkflowDefinition("order", initial="draft")
    order.add_state("draft", on_entry=lambda ctx: ctx.data.setdefault("seen", True))
    order.add_state("paid", final=True)
    order.add_transition(
        "pay", "draft", "paid",
        guard=lambda ctx: ctx.payload.get("amount", 0) > 0 or "amount required",
        after=lambda ctx: ctx.data.update(paid_by=ctx.actor),
    )

    instance = order.create_instance("order-1", data={"total": 42})
    instance.can("pay", payload={"amount": 42})        # True, no side effects
    instance.available_transition_names()              # ["pay"]
    entry = instance.apply("pay", actor="ada", amount=42)
    instance.state, entry.outcome                      # "paid", "applied"

Hook order inside :meth:`WorkflowInstance.apply`: guards, ``before``
actions, source-state ``on_exit``, state change, target-state
``on_entry``, ``after`` actions, audit entry, persistence callback.
If any hook raises, the state and ``data`` are rolled back, a ``failed``
audit entry is recorded and the original exception propagates. Denied
guards and invalid transitions also append audit entries (outcomes
``denied`` / ``invalid``) before raising.

Guards receive a :class:`TransitionContext` and may return ``True`` /
``None`` to allow, ``False`` or a reason string to deny, a
``(allowed, reason)`` tuple, or raise :class:`GuardDeniedError`.
``can()`` / ``available_transitions()`` evaluate guards, so guards must
be side-effect free.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

__all__ = [
    "AuditEntry",
    "DefinitionError",
    "GuardDeniedError",
    "InvalidTransitionError",
    "PersistenceError",
    "State",
    "Transition",
    "TransitionContext",
    "Workflow",
    "WorkflowDefinition",
    "WorkflowError",
    "WorkflowInstance",
    "define_workflow",
]

Hook = Callable[["TransitionContext"], Any]
Guard = Callable[["TransitionContext"], Any]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _as_hooks(value: Hook | Iterable[Hook] | None) -> tuple[Hook, ...]:
    if value is None:
        return ()
    if callable(value):
        return (value,)
    hooks = tuple(value)
    for hook in hooks:
        if not callable(hook):
            raise DefinitionError(f"hook is not callable: {hook!r}")
    return hooks


class WorkflowError(Exception):
    """Base class for workflow errors."""


class DefinitionError(WorkflowError, ValueError):
    """The workflow definition is structurally invalid."""


class PersistenceError(WorkflowError):
    """Saving or loading an instance failed."""


class InvalidTransitionError(WorkflowError):
    """Unknown transition, or transition not allowed from the current state."""

    def __init__(
        self,
        message: str,
        *,
        transition: str | None = None,
        from_state: str | None = None,
        available: Iterable[str] = (),
    ) -> None:
        super().__init__(message)
        self.transition = transition
        self.from_state = from_state
        self.available = tuple(available)


class GuardDeniedError(WorkflowError):
    """A transition guard refused the transition."""

    def __init__(
        self,
        message: str,
        *,
        transition: str | None = None,
        from_state: str | None = None,
        reason: str | None = None,
    ) -> None:
        super().__init__(message)
        self.transition = transition
        self.from_state = from_state
        self.reason = reason or message


@dataclass
class State:
    """One state. ``on_entry``/``on_exit``: a hook or iterable of hooks."""

    name: str
    label: str | None = None
    initial: bool = False
    final: bool = False
    on_entry: Hook | Iterable[Hook] | None = None
    on_exit: Hook | Iterable[Hook] | None = None

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise DefinitionError("state name must be a non-empty string")
        self.entry_hooks = _as_hooks(self.on_entry)
        self.exit_hooks = _as_hooks(self.on_exit)

    @property
    def display_label(self) -> str:
        return self.label or self.name


@dataclass
class Transition:
    """A named transition from one or more source states to a target state."""

    name: str
    source: str | Iterable[str]
    target: str
    guard: Guard | Iterable[Guard] | None = None
    before: Hook | Iterable[Hook] | None = None
    after: Hook | Iterable[Hook] | None = None
    label: str | None = None

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise DefinitionError("transition name must be a non-empty string")
        if isinstance(self.source, str):
            self.sources: tuple[str, ...] = (self.source,)
        else:
            self.sources = tuple(self.source)
        if not self.sources or not all(isinstance(s, str) and s for s in self.sources):
            raise DefinitionError(f"transition {self.name!r} needs source state(s)")
        if not self.target or not isinstance(self.target, str):
            raise DefinitionError(f"transition {self.name!r} needs a target state")
        self.guards = _as_hooks(self.guard)
        self.before_hooks = _as_hooks(self.before)
        self.after_hooks = _as_hooks(self.after)

    @property
    def from_state(self) -> str | tuple[str, ...]:
        """Source state, or tuple of sources when there are several."""
        return self.sources[0] if len(self.sources) == 1 else self.sources

    @property
    def to_state(self) -> str:
        return self.target

    @property
    def display_label(self) -> str:
        return self.label or self.name

    def guard_names(self) -> list[str]:
        names = []
        for guard in self.guards:
            name = getattr(guard, "__name__", "")
            if name and name != "<lambda>":
                names.append(name)
        return names


@dataclass
class TransitionContext:
    """Passed to guards and hooks; mutate ``instance.data`` via ``data``."""

    instance: WorkflowInstance
    transition: Transition | None
    from_state: str | None
    to_state: str | None
    actor: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def data(self) -> dict[str, Any]:
        return self.instance.data

    @property
    def workflow(self) -> WorkflowDefinition:
        return self.instance.definition


@dataclass
class AuditEntry:
    """One recorded event: created / applied / denied / invalid / failed."""

    seq: int
    instance_id: str
    workflow: str
    transition: str | None
    from_state: str | None
    to_state: str | None
    outcome: str
    actor: str | None = None
    message: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "instance_id": self.instance_id,
            "workflow": self.workflow,
            "transition": self.transition,
            "from_state": self.from_state,
            "to_state": self.to_state,
            "outcome": self.outcome,
            "actor": self.actor,
            "message": self.message,
            "payload": copy.deepcopy(self.payload),
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AuditEntry:
        return cls(
            seq=int(data["seq"]),
            instance_id=str(data["instance_id"]),
            workflow=str(data["workflow"]),
            transition=data.get("transition"),
            from_state=data.get("from_state"),
            to_state=data.get("to_state"),
            outcome=str(data.get("outcome", "applied")),
            actor=data.get("actor"),
            message=data.get("message"),
            payload=dict(data.get("payload") or {}),
            timestamp=str(data.get("timestamp") or _now()),
        )


class WorkflowDefinition:
    """A state-machine definition: states plus named transitions.

    ``states`` items are names or :class:`State`; ``transitions`` items
    are :class:`Transition` or dicts of its fields. The initial state is
    the explicit ``initial``, else the state flagged ``initial=True``,
    else the first state added. ``on_save`` is the default persistence
    callback inherited by instances (called with the instance after
    creation and after every applied transition).
    """

    def __init__(
        self,
        name: str,
        states: Iterable[str | State] = (),
        transitions: Iterable[Transition | Mapping[str, Any]] = (),
        *,
        initial: str | None = None,
        on_save: Callable[[WorkflowInstance], Any] | None = None,
    ) -> None:
        if not name or not isinstance(name, str):
            raise DefinitionError("workflow name must be a non-empty string")
        self.name = name
        self._states: dict[str, State] = {}
        self._transitions: dict[str, Transition] = {}
        self._initial = initial
        self.on_save = on_save
        for state in states:
            self.add_state(state)
        for transition in transitions:
            self.add_transition(transition)

    # -- definition building -------------------------------------------------
    def add_state(
        self,
        state: str | State,
        *,
        label: str | None = None,
        initial: bool = False,
        final: bool = False,
        on_entry: Hook | Iterable[Hook] | None = None,
        on_exit: Hook | Iterable[Hook] | None = None,
    ) -> State:
        if isinstance(state, str):
            state = State(
                state,
                label=label,
                initial=initial,
                final=final,
                on_entry=on_entry,
                on_exit=on_exit,
            )
        elif label is not None or initial or final or on_entry or on_exit:
            raise DefinitionError("pass either a State or state options, not both")
        if state.name in self._states:
            raise DefinitionError(f"duplicate state {state.name!r} in {self.name!r}")
        self._states[state.name] = state
        return state

    def add_transition(
        self,
        transition: str | Transition | Mapping[str, Any],
        source: str | Iterable[str] | None = None,
        target: str | None = None,
        *,
        guard: Guard | Iterable[Guard] | None = None,
        before: Hook | Iterable[Hook] | None = None,
        after: Hook | Iterable[Hook] | None = None,
        label: str | None = None,
    ) -> Transition:
        if isinstance(transition, Mapping):
            if source is not None or target is not None or guard or before or after:
                raise DefinitionError("pass either a transition dict or options, not both")
            transition = Transition(**dict(transition))
        elif isinstance(transition, str):
            if source is None or target is None:
                raise DefinitionError("add_transition(name, source, target) needs both")
            transition = Transition(
                transition,
                source,
                target,
                guard=guard,
                before=before,
                after=after,
                label=label,
            )
        elif source is not None or target is not None or guard or before or after:
            raise DefinitionError("pass either a Transition or options, not both")
        if transition.name in self._transitions:
            raise DefinitionError(f"duplicate transition {transition.name!r} in {self.name!r}")
        self._transitions[transition.name] = transition
        return transition

    # -- inspection ----------------------------------------------------------
    @property
    def states(self) -> tuple[State, ...]:
        return tuple(self._states.values())

    @property
    def state_names(self) -> tuple[str, ...]:
        return tuple(self._states)

    @property
    def transitions(self) -> tuple[Transition, ...]:
        return tuple(self._transitions.values())

    @property
    def transition_names(self) -> tuple[str, ...]:
        return tuple(self._transitions)

    @property
    def initial_state(self) -> str:
        flagged = [s.name for s in self._states.values() if s.initial]
        if self._initial is not None:
            return self._initial
        if flagged:
            return flagged[0]
        if self._states:
            return next(iter(self._states))
        raise DefinitionError(f"workflow {self.name!r} has no states")

    @property
    def final_states(self) -> tuple[str, ...]:
        return tuple(s.name for s in self._states.values() if s.final)

    def get_state(self, name: str) -> State:
        try:
            return self._states[name]
        except KeyError:
            raise DefinitionError(f"unknown state {name!r} in workflow {self.name!r}") from None

    def get_transition(self, name: str) -> Transition:
        try:
            return self._transitions[name]
        except KeyError:
            raise InvalidTransitionError(
                f"unknown transition {name!r} in workflow {self.name!r}",
                transition=name,
                available=self.transition_names,
            ) from None

    def transitions_from(self, state: str) -> tuple[Transition, ...]:
        return tuple(t for t in self._transitions.values() if state in t.sources)

    def is_final(self, state: str) -> bool:
        found = self._states.get(state)
        return bool(found and found.final)

    def validate(self) -> list[str]:
        """Return non-fatal issues; raise DefinitionError for structural ones."""
        if not self._states:
            raise DefinitionError(f"workflow {self.name!r} has no states")
        flagged = [s.name for s in self._states.values() if s.initial]
        if len(flagged) > 1:
            raise DefinitionError(f"workflow {self.name!r} has multiple initial states: {flagged}")
        if self._initial is not None and self._initial not in self._states:
            raise DefinitionError(
                f"initial state {self._initial!r} is not a state of {self.name!r}"
            )
        if flagged and self._initial is not None and flagged[0] != self._initial:
            raise DefinitionError(
                f"initial={self._initial!r} conflicts with flagged {flagged[0]!r}"
            )
        for transition in self._transitions.values():
            for source in transition.sources:
                if source not in self._states:
                    raise DefinitionError(
                        f"transition {transition.name!r} starts at unknown state {source!r}"
                    )
            if transition.target not in self._states:
                raise DefinitionError(
                    f"transition {transition.name!r} targets unknown state {transition.target!r}"
                )
        issues: list[str] = []
        reachable = {self.initial_state}
        frontier = [self.initial_state]
        while frontier:
            current = frontier.pop()
            for transition in self.transitions_from(current):
                if transition.target not in reachable:
                    reachable.add(transition.target)
                    frontier.append(transition.target)
        for name in self._states:
            if name not in reachable:
                issues.append(f"state {name!r} is unreachable from the initial state")
            outgoing = self.transitions_from(name)
            if self._states[name].final and outgoing:
                issues.append(f"final state {name!r} has outgoing transitions")
            if not self._states[name].final and not outgoing:
                issues.append(f"state {name!r} is a dead end but not marked final")
        return issues

    # -- instances & diagrams ------------------------------------------------
    def create_instance(
        self,
        instance_id: str | None = None,
        *,
        data: Mapping[str, Any] | None = None,
        actor: str | None = None,
        on_save: Callable[[WorkflowInstance], Any] | None = None,
        run_entry_hook: bool = True,
    ) -> WorkflowInstance:
        """Create an instance in the initial state (entry hooks run)."""
        self.validate()
        instance = WorkflowInstance(
            self,
            instance_id=instance_id or uuid.uuid4().hex,
            state=self.initial_state,
            data=dict(data or {}),
            on_save=on_save if on_save is not None else self.on_save,
        )
        instance._record(None, None, instance.state, "created", actor, {})
        if run_entry_hook:
            ctx = TransitionContext(instance, None, None, instance.state, actor, {})
            for hook in self.get_state(instance.state).entry_hooks:
                hook(ctx)
        instance.save()
        return instance

    def to_mermaid(self) -> str:
        from spanstack_workflow.diagram import to_mermaid

        return to_mermaid(self)

    def to_dot(self) -> str:
        from spanstack_workflow.diagram import to_dot

        return to_dot(self)

    def __repr__(self) -> str:
        return (
            f"WorkflowDefinition({self.name!r}, states={list(self._states)}, "
            f"transitions={list(self._transitions)})"
        )


Workflow = WorkflowDefinition


def define_workflow(
    name: str,
    states: Iterable[str | State] = (),
    transitions: Iterable[Transition | Mapping[str, Any]] = (),
    *,
    initial: str | None = None,
    on_save: Callable[[WorkflowInstance], Any] | None = None,
) -> WorkflowDefinition:
    """Build and validate a :class:`WorkflowDefinition` in one call."""
    definition = WorkflowDefinition(name, states, transitions, initial=initial, on_save=on_save)
    definition.validate()
    return definition


class WorkflowInstance:
    """A running workflow: current state, data dict, and audit trail.

    ``on_save`` (persistence hook) is called with the instance after
    creation and after each applied transition; denied/invalid/failed
    attempts do not trigger it. Use :meth:`save` to invoke it manually
    and :meth:`load` with a load callback to restore an instance.
    """

    def __init__(
        self,
        definition: WorkflowDefinition,
        instance_id: str,
        state: str,
        *,
        data: Mapping[str, Any] | None = None,
        audit: Iterable[AuditEntry] | None = None,
        version: int = 0,
        created_at: str | None = None,
        updated_at: str | None = None,
        on_save: Callable[[WorkflowInstance], Any] | None = None,
    ) -> None:
        definition.get_state(state)
        self.definition = definition
        self.id = str(instance_id)
        self.state = state
        self.data: dict[str, Any] = dict(data or {})
        self.audit: list[AuditEntry] = list(audit or [])
        self.version = int(version)
        self.created_at = created_at or _now()
        self.updated_at = updated_at or self.created_at
        self.on_save = on_save

    @property
    def workflow(self) -> WorkflowDefinition:
        return self.definition

    @property
    def is_final(self) -> bool:
        return self.definition.is_final(self.state)

    @property
    def audit_trail(self) -> list[AuditEntry]:
        return self.audit

    @property
    def history(self) -> list[AuditEntry]:
        return self.audit

    def _record(
        self,
        transition: str | None,
        from_state: str | None,
        to_state: str | None,
        outcome: str,
        actor: str | None,
        payload: Mapping[str, Any],
        message: str | None = None,
    ) -> AuditEntry:
        entry = AuditEntry(
            seq=len(self.audit) + 1,
            instance_id=self.id,
            workflow=self.definition.name,
            transition=transition,
            from_state=from_state,
            to_state=to_state,
            outcome=outcome,
            actor=actor,
            message=message,
            payload=copy.deepcopy(dict(payload)),
        )
        self.audit.append(entry)
        return entry

    def _guard_denial(
        self, transition: Transition, actor: str | None, payload: dict[str, Any]
    ) -> str | None:
        """Return the denial reason, or None when every guard allows."""
        ctx = TransitionContext(self, transition, self.state, transition.target, actor, payload)
        for guard in transition.guards:
            try:
                result = guard(ctx)
            except GuardDeniedError as exc:
                return exc.reason
            if result is None or result is True:
                continue
            if isinstance(result, tuple):
                allowed, reason = (list(result) + [None])[:2]
                if allowed:
                    continue
                return str(reason or f"guard denied {transition.name!r}")
            if isinstance(result, str):
                return result
            if not result:
                return f"guard denied {transition.name!r}"
        return None

    def check(
        self,
        transition_name: str,
        *,
        actor: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> tuple[bool, str | None]:
        """``(allowed, reason)`` without running actions or recording audit."""
        merged = dict(payload or {})
        transition = self.definition._transitions.get(transition_name)
        if transition is None:
            return False, f"unknown transition {transition_name!r}"
        if self.state not in transition.sources:
            return False, (
                f"transition {transition_name!r} is not available from state {self.state!r}"
            )
        denial = self._guard_denial(transition, actor, merged)
        return (denial is None), denial

    def can(
        self,
        transition_name: str,
        *,
        actor: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> bool:
        return self.check(transition_name, actor=actor, payload=payload)[0]

    def available_transitions(
        self,
        *,
        actor: str | None = None,
        payload: Mapping[str, Any] | None = None,
        check_guards: bool = True,
    ) -> list[Transition]:
        """Transitions usable from the current state (guards checked)."""
        result = []
        for transition in self.definition.transitions_from(self.state):
            if check_guards and not self.can(transition.name, actor=actor, payload=payload):
                continue
            result.append(transition)
        return result

    def available_transition_names(self, **kwargs: Any) -> list[str]:
        return [t.name for t in self.available_transitions(**kwargs)]

    def apply(
        self,
        transition_name: str,
        *,
        actor: str | None = None,
        payload: Mapping[str, Any] | None = None,
        **payload_kwargs: Any,
    ) -> AuditEntry:
        """Apply a transition; returns its audit entry.

        Raises :class:`InvalidTransitionError` for an unknown transition
        or wrong source state, :class:`GuardDeniedError` when a guard
        refuses. Hook exceptions roll back state and data.
        """
        merged: dict[str, Any] = {**dict(payload or {}), **payload_kwargs}
        transition = self.definition._transitions.get(transition_name)
        if transition is None or self.state not in transition.sources:
            available = [t.name for t in self.definition.transitions_from(self.state)]
            if transition is None:
                message = (
                    f"unknown transition {transition_name!r} in workflow {self.definition.name!r}"
                )
            else:
                message = (
                    f"transition {transition_name!r} is not available from "
                    f"state {self.state!r} (available: {available or 'none'})"
                )
            self._record(
                transition_name,
                self.state,
                transition.target if transition else None,
                "invalid",
                actor,
                merged,
                message,
            )
            raise InvalidTransitionError(
                message,
                transition=transition_name,
                from_state=self.state,
                available=available,
            )
        denial = self._guard_denial(transition, actor, merged)
        if denial is not None:
            self._record(
                transition_name,
                self.state,
                transition.target,
                "denied",
                actor,
                merged,
                denial,
            )
            raise GuardDeniedError(
                denial,
                transition=transition_name,
                from_state=self.state,
                reason=denial,
            )
        from_state = self.state
        snapshot = copy.deepcopy(self.data)
        ctx = TransitionContext(self, transition, from_state, transition.target, actor, merged)
        try:
            for hook in transition.before_hooks:
                hook(ctx)
            for hook in self.definition.get_state(from_state).exit_hooks:
                hook(ctx)
            self.state = transition.target
            for hook in self.definition.get_state(transition.target).entry_hooks:
                hook(ctx)
            for hook in transition.after_hooks:
                hook(ctx)
        except Exception as exc:
            self.state = from_state
            self.data = snapshot
            self._record(
                transition_name,
                from_state,
                transition.target,
                "failed",
                actor,
                merged,
                f"{type(exc).__name__}: {exc}",
            )
            raise
        self.version += 1
        self.updated_at = _now()
        entry = self._record(
            transition_name,
            from_state,
            transition.target,
            "applied",
            actor,
            merged,
        )
        self.save()
        return entry

    # -- persistence ---------------------------------------------------------
    def save(self) -> bool:
        """Invoke the ``on_save`` persistence hook; False when none is set."""
        if self.on_save is None:
            return False
        self.on_save(self)
        return True

    @classmethod
    def load(
        cls,
        definition: WorkflowDefinition,
        instance_id: str,
        load_callback: Callable[[str], Any],
        *,
        on_save: Callable[[WorkflowInstance], Any] | None = None,
    ) -> WorkflowInstance:
        """Restore via ``load_callback(id)`` returning an instance or dict."""
        loaded = load_callback(str(instance_id))
        if loaded is None:
            raise PersistenceError(f"no saved instance {instance_id!r} for {definition.name!r}")
        if isinstance(loaded, WorkflowInstance):
            if on_save is not None:
                loaded.on_save = on_save
            return loaded
        if isinstance(loaded, Mapping):
            return cls.from_dict(definition, loaded, on_save=on_save)
        raise PersistenceError(
            f"load callback returned {type(loaded).__name__}, expected "
            "WorkflowInstance, dict or None"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "workflow": self.definition.name,
            "state": self.state,
            "data": copy.deepcopy(self.data),
            "version": self.version,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "audit": [entry.to_dict() for entry in self.audit],
        }

    @classmethod
    def from_dict(
        cls,
        definition: WorkflowDefinition,
        data: Mapping[str, Any],
        *,
        on_save: Callable[[WorkflowInstance], Any] | None = None,
    ) -> WorkflowInstance:
        workflow = data.get("workflow")
        if workflow is not None and workflow != definition.name:
            raise PersistenceError(
                f"saved instance belongs to workflow {workflow!r}, not {definition.name!r}"
            )
        return cls(
            definition,
            str(data["id"]),
            str(data["state"]),
            data=dict(data.get("data") or {}),
            audit=[AuditEntry.from_dict(e) for e in data.get("audit") or []],
            version=int(data.get("version") or 0),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
            on_save=on_save if on_save is not None else definition.on_save,
        )

    def __repr__(self) -> str:
        return (
            f"WorkflowInstance({self.definition.name!r}, id={self.id!r}, "
            f"state={self.state!r}, version={self.version})"
        )
