"""Agent loop over AIClient tool calls, with trace, limits and approval hooks."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from spanstack_ai.prompting import parse_json_output, validate_against_schema
from spanstack_ai.tools import ToolContext, ToolRegistry
from spanstack_ai.types import Message, StructuredOutputError, Usage


@dataclass
class AgentStep:
    kind: str  # "tool" | "final" | "error"
    tool_name: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    error: str | None = None
    latency_ms: float = 0.0


@dataclass
class AgentResult:
    text: str
    steps: list[AgentStep] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stopped_reason: str = "final"  # final|max_steps|timeout|loop_detected
    structured: Any = None


class Agent:
    """``Agent(client, tools)``; ``run(task) -> AgentResult``.

    Sensitive tools go through the approval hook (default: deny). Identical
    repeated tool calls are detected and stop the loop. ``memory`` persists
    task/final pairs across runs (scratchpad = the step trace)."""

    def __init__(
        self,
        client: Any,
        tools: ToolRegistry,
        *,
        system_prompt: str = "You are a helpful agent. Use tools when needed.",
        max_steps: int = 8,
        timeout_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        approval_hook: Callable[[str, dict[str, Any], ToolContext], bool] | None = None,
        permissions: Sequence[str] = (),
        user_id: str | None = None,
        max_repeated_calls: int = 2,
    ) -> None:
        self.client = client
        self.tools = tools
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.timeout_seconds = timeout_seconds
        self._clock = clock
        self.context = ToolContext(
            user_id=user_id, permissions=frozenset(permissions), approval_hook=approval_hook
        )
        self.user_id = user_id
        self.max_repeated_calls = max_repeated_calls
        self.memory: list[Message] = []

    def run(self, task: str, *, model: str | None = None) -> AgentResult:
        messages: list[Message] = [Message.system(self.system_prompt)]
        messages.extend(self.memory)
        messages.append(Message.user(task))
        steps: list[AgentStep] = []
        usage = Usage()
        call_counts: dict[str, int] = {}
        started = self._clock()
        definitions = self.tools.definitions()

        for _step in range(self.max_steps):
            if self.timeout_seconds is not None and self._clock() - started > self.timeout_seconds:
                return self._finish(task, "", steps, usage, "timeout")
            response = self.client.chat(
                messages, tools=definitions, model=model, user_id=self.user_id
            )
            usage = usage + response.usage
            if not response.tool_calls:
                steps.append(AgentStep(kind="final", result=response.text))
                return self._finish(task, response.text, steps, usage, "final")
            messages.append(Message.assistant(response.text, response.tool_calls))
            for tool_call in response.tool_calls:
                signature = (
                    tool_call.name
                    + ":"
                    + json.dumps(tool_call.arguments, sort_keys=True, default=str)
                )
                call_counts[signature] = call_counts.get(signature, 0) + 1
                if call_counts[signature] > self.max_repeated_calls:
                    steps.append(
                        AgentStep(
                            kind="error",
                            tool_name=tool_call.name,
                            arguments=tool_call.arguments,
                            error="repeated identical tool call; loop detected",
                        )
                    )
                    return self._finish(
                        task,
                        "Stopped: the agent repeated the same tool call "
                        f"({tool_call.name}) too many times.",
                        steps,
                        usage,
                        "loop_detected",
                    )
                step_started = self._clock()
                try:
                    result = self.tools.call(tool_call.name, tool_call.arguments, self.context)
                    observation = (
                        result if isinstance(result, str) else json.dumps(result, default=str)
                    )
                    steps.append(
                        AgentStep(
                            kind="tool",
                            tool_name=tool_call.name,
                            arguments=tool_call.arguments,
                            result=result,
                            latency_ms=(self._clock() - step_started) * 1000,
                        )
                    )
                except Exception as exc:  # denial / tool error -> observation
                    observation = f"Error: {exc}"
                    steps.append(
                        AgentStep(
                            kind="error",
                            tool_name=tool_call.name,
                            arguments=tool_call.arguments,
                            error=str(exc),
                            latency_ms=(self._clock() - step_started) * 1000,
                        )
                    )
                messages.append(Message.tool(tool_call.id, observation, name=tool_call.name))
        return self._finish(
            task, "Stopped: maximum agent steps reached.", steps, usage, "max_steps"
        )

    def _finish(
        self, task: str, text: str, steps: list[AgentStep], usage: Usage, reason: str
    ) -> AgentResult:
        self.memory.append(Message.user(task))
        self.memory.append(Message.assistant(text))
        return AgentResult(text=text, steps=steps, usage=usage, stopped_reason=reason)

    def run_structured(
        self, task: str, schema: dict[str, Any], *, model: str | None = None
    ) -> AgentResult:
        """Run, then parse/validate the final answer as JSON against schema."""
        instruction = f"{task}\n\nReply with ONLY JSON matching this schema: {json.dumps(schema)}"
        result = self.run(instruction, model=model)
        try:
            data = parse_json_output(result.text)
        except ValueError as exc:
            raise StructuredOutputError(str(exc), errors=[str(exc)]) from exc
        errors = validate_against_schema(data, schema)
        if errors:
            raise StructuredOutputError("agent output failed schema validation", errors=errors)
        result.structured = data
        return result
