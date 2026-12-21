"""Diagram export: Mermaid ``stateDiagram-v2`` and Graphviz DOT text."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from spanstack_workflow.core import Transition, WorkflowDefinition

__all__ = ["to_dot", "to_mermaid"]

_ID_RE = re.compile(r"[^0-9A-Za-z_]")


def _node_id(name: str) -> str:
    node = _ID_RE.sub("_", name)
    if node and node[0].isdigit():
        node = f"s_{node}"
    return node or "state"


def _transition_label(transition: Transition) -> str:
    label = transition.display_label
    guards = transition.guard_names()
    if guards:
        label = f"{label} [{', '.join(guards)}]"
    return label


def to_mermaid(definition: WorkflowDefinition) -> str:
    """Return a Mermaid ``stateDiagram-v2`` for the definition."""
    definition.validate()
    lines = ["stateDiagram-v2"]
    for state in definition.states:
        if state.display_label != state.name or _node_id(state.name) != state.name:
            label = state.display_label.replace('"', "'")
            lines.append(f'    state "{label}" as {_node_id(state.name)}')
    lines.append(f"    [*] --> {_node_id(definition.initial_state)}")
    for transition in definition.transitions:
        label = _transition_label(transition).replace(":", "-")
        for source in transition.sources:
            lines.append(f"    {_node_id(source)} --> {_node_id(transition.target)}: {label}")
    for name in definition.final_states:
        lines.append(f"    {_node_id(name)} --> [*]")
    return "\n".join(lines) + "\n"


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def to_dot(definition: WorkflowDefinition) -> str:
    """Return a Graphviz DOT digraph for the definition."""
    definition.validate()
    lines = [
        f"digraph {_quoted(definition.name)} {{",
        "    rankdir=LR;",
        "    node [shape=rounded, style=rounded];",
        '    __start [shape=circle, label="", width=0.2];',
        f"    __start -> {_quoted(definition.initial_state)};",
    ]
    for state in definition.states:
        shape = "doublecircle" if state.final else "rounded"
        lines.append(
            f"    {_quoted(state.name)} [label={_quoted(state.display_label)}, shape={shape}];"
        )
    for transition in definition.transitions:
        label = _quoted(_transition_label(transition))
        for source in transition.sources:
            lines.append(f"    {_quoted(source)} -> {_quoted(transition.target)} [label={label}];")
    lines.append("}")
    return "\n".join(lines) + "\n"
