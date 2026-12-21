"""Prompt templates, conversations, structured output and preset builders."""

from __future__ import annotations

import json
import re
import string
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from spanstack_ai.client import estimate_message_tokens
from spanstack_ai.types import Message, StructuredOutputError, coerce_messages

# --------------------------------------------------------------------------- #
# Templates: {var} substitution + {% if var %}...{% else %}...{% endif %}
# --------------------------------------------------------------------------- #
_IF_RE = re.compile(
    r"\{%\s*if\s+(not\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*%\}(.*?)"
    r"(?:\{%\s*else\s*%\}(.*?))?\{%\s*endif\s*%\}",
    re.DOTALL,
)


class PromptTemplate:
    """Minimal prompt template.

    ``PromptTemplate("Hi {name}{% if vip %} (VIP){% endif %}").render(name="A")``
    Missing variables raise ``KeyError`` naming the variable.
    """

    def __init__(self, template: str) -> None:
        self.template = template

    @property
    def variables(self) -> set[str]:
        without_tags = re.sub(r"\{%.*?%\}", "", self.template, flags=re.DOTALL)
        names = {name for _, name, _, _ in string.Formatter().parse(without_tags) if name}
        names |= {m.group(2) for m in _IF_RE.finditer(self.template)}
        return names

    def render(self, **variables: Any) -> str:
        def _if(match: re.Match[str]) -> str:
            negated, name, body, otherwise = match.groups()
            value = variables.get(name)
            truthy = bool(value)
            if negated:
                truthy = not truthy
            return body if truthy else (otherwise or "")

        text = self.template
        while True:  # allow nested ifs, innermost resolved by repetition
            replaced = _IF_RE.sub(_if, text)
            if replaced == text:
                break
            text = replaced

        formatter = string.Formatter()
        out: list[str] = []
        for literal, name, spec, conversion in formatter.parse(text):
            out.append(literal)
            if name is None:
                continue
            if name not in variables:
                raise KeyError(f"missing template variable {name!r}")
            value = variables[name]
            if conversion == "r":
                value = repr(value)
            elif conversion == "s":
                value = str(value)
            out.append(format(value, spec) if spec else str(value))
        return "".join(out)

    def to_messages(self, *, system: str | None = None, **variables: Any) -> list[Message]:
        messages = [Message.system(system)] if system else []
        messages.append(Message.user(self.render(**variables)))
        return messages


# --------------------------------------------------------------------------- #
# Conversation with token-budget truncation
# --------------------------------------------------------------------------- #
class Conversation:
    """Chat history that keeps the system prompt and truncates oldest turns
    to fit a token budget; an optional summarizer condenses dropped turns."""

    def __init__(
        self,
        system: str | None = None,
        *,
        max_tokens: int | None = None,
        summarizer: Callable[[list[Message]], str] | None = None,
    ) -> None:
        self.system = system
        self.max_tokens = max_tokens
        self.summarizer = summarizer
        self._history: list[Message] = []

    def add(self, role: str, content: str) -> Message:
        message = Message(role, content)
        self._history.append(message)
        return message

    def add_message(self, message: Message) -> None:
        self._history.append(message)

    @property
    def history(self) -> list[Message]:
        return list(self._history)

    def clear(self) -> None:
        self._history.clear()

    def messages(self) -> list[Message]:
        system_msgs = [Message.system(self.system)] if self.system else []
        if self.max_tokens is None:
            return system_msgs + list(self._history)
        budget = self.max_tokens - estimate_message_tokens(system_msgs)
        kept: list[Message] = []
        used = 0
        for message in reversed(self._history):
            cost = estimate_message_tokens([message])
            if kept and used + cost > budget:
                break
            kept.append(message)
            used += cost
        kept.reverse()
        dropped = self._history[: len(self._history) - len(kept)]
        result = list(system_msgs)
        if dropped and self.summarizer is not None:
            summary = self.summarizer(dropped)
            if summary:
                result.append(Message.system(f"Summary of earlier conversation: {summary}"))
        result.extend(kept)
        return result

    def token_estimate(self) -> int:
        return estimate_message_tokens(self.messages())


# --------------------------------------------------------------------------- #
# Structured output: JSON-schema subset validation + repair loop
# --------------------------------------------------------------------------- #
def validate_against_schema(data: Any, schema: Mapping[str, Any], path: str = "$") -> list[str]:
    """Validate against a JSON-schema subset; returns error strings ([] = ok).

    Supports type (object/array/string/number/integer/boolean/null),
    properties, required, additionalProperties, items, enum, minimum,
    maximum, minLength, maxLength, minItems.
    """
    errors: list[str] = []
    if "enum" in schema and data not in schema["enum"]:
        errors.append(f"{path}: {data!r} not in enum {schema['enum']!r}")
        return errors
    expected = schema.get("type")
    if expected:
        checks = {
            "object": lambda v: isinstance(v, dict),
            "array": lambda v: isinstance(v, list),
            "string": lambda v: isinstance(v, str),
            "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
            "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "boolean": lambda v: isinstance(v, bool),
            "null": lambda v: v is None,
        }
        check = checks.get(str(expected))
        if check is not None and not check(data):
            errors.append(f"{path}: expected {expected}, got {type(data).__name__}")
            return errors
    if isinstance(data, dict):
        properties = schema.get("properties") or {}
        for name in schema.get("required") or []:
            if name not in data:
                errors.append(f"{path}: missing required property {name!r}")
        for name, value in data.items():
            if name in properties:
                errors.extend(validate_against_schema(value, properties[name], f"{path}.{name}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property {name!r}")
    if isinstance(data, list):
        if "minItems" in schema and len(data) < schema["minItems"]:
            errors.append(f"{path}: expected at least {schema['minItems']} items")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for i, item in enumerate(data):
                errors.extend(validate_against_schema(item, item_schema, f"{path}[{i}]"))
    if isinstance(data, str):
        if "minLength" in schema and len(data) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "maxLength" in schema and len(data) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength {schema['maxLength']}")
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    return errors


def parse_json_output(text: str) -> Any:
    """Parse JSON from model output, stripping code fences / surrounding prose."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if 0 <= start < end:
            try:
                return json.loads(cleaned[start : end + 1])
            except ValueError:
                continue
    raise ValueError("no valid JSON found in model output")


def _schema_dict_and_validator(schema: Any) -> tuple[dict[str, Any], Callable[[Any], list[str]]]:
    """Accept a JSON-schema dict or a spanstack-validation-like schema object
    (duck-typed: ``to_json_schema()`` and/or ``validate(data)``)."""
    if isinstance(schema, Mapping):
        schema_dict = dict(schema)
        return schema_dict, lambda data: validate_against_schema(data, schema_dict)
    schema_dict = {}
    if hasattr(schema, "to_json_schema"):
        schema_dict = dict(schema.to_json_schema())
    if hasattr(schema, "validate"):

        def validate(data: Any) -> list[str]:
            try:
                result = schema.validate(data)
            except Exception as exc:  # spanstack-validation ValidationError etc.
                errors = getattr(exc, "errors", None)
                if isinstance(errors, Mapping):
                    return [f"{k}: {v}" for k, v in errors.items()]
                return [str(exc)]
            if isinstance(result, tuple) and len(result) == 2 and result[1]:
                errs = result[1]
                if isinstance(errs, Mapping):
                    return [f"{k}: {v}" for k, v in errs.items()]
                return [str(e) for e in errs]
            return []

        return schema_dict, validate
    if schema_dict:
        return schema_dict, lambda data: validate_against_schema(data, schema_dict)
    raise TypeError("schema must be a dict or expose to_json_schema()/validate()")


def structured_output(
    client: Any,
    messages: Any,
    schema: Any,
    *,
    max_repairs: int = 2,
    model: str | None = None,
    user_id: str | None = None,
) -> Any:
    """Ask the client for JSON matching ``schema``; repair-retry on failure."""
    schema_dict, validate = _schema_dict_and_validator(schema)
    conversation = coerce_messages(messages)
    instruction = (
        "Respond with ONLY a JSON value matching this JSON schema, "
        "no prose and no code fences:\n" + json.dumps(schema_dict)
    )
    conversation = conversation + [Message.user(instruction)]
    errors: list[str] = []
    for _attempt in range(max_repairs + 1):
        response = client.chat(
            conversation, model=model, user_id=user_id, response_format={"type": "json_object"}
        )
        try:
            data = parse_json_output(response.text)
            errors = validate(data)
        except ValueError as exc:
            errors = [str(exc)]
        if not errors:
            return data
        conversation = conversation + [
            Message.assistant(response.text),
            Message.user(
                "That output was invalid: "
                + "; ".join(errors)
                + ". Reply with corrected JSON only."
            ),
        ]
    raise StructuredOutputError(
        f"structured output failed validation after {max_repairs + 1} attempts", errors=errors
    )


# --------------------------------------------------------------------------- #
# Preset builders
# --------------------------------------------------------------------------- #
def summarize_prompt(
    text: str, *, style: str = "concise", max_sentences: int | None = None
) -> list[Message]:
    limit = f" Use at most {max_sentences} sentences." if max_sentences else ""
    return [
        Message.system(
            "You are a precise summarizer. Preserve key facts, names "
            "and numbers; do not add information."
        ),
        Message.user(f"Summarize the following text in a {style} style.{limit}\n\n{text}"),
    ]


def translate_prompt(
    text: str, target_language: str, *, source_language: str | None = None
) -> list[Message]:
    source = f" from {source_language}" if source_language else ""
    return [
        Message.system("You are a professional translator. Output only the translation."),
        Message.user(f"Translate the following text{source} into {target_language}:\n\n{text}"),
    ]


def classify_prompt(text: str, labels: Sequence[str]) -> list[Message]:
    return [
        Message.system("You are a text classifier. Reply with exactly one label."),
        Message.user(f"Labels: {', '.join(labels)}\n\nText:\n{text}\n\nLabel:"),
    ]


def extract_prompt(text: str, fields: Sequence[str]) -> list[Message]:
    schema = {
        "type": "object",
        "properties": {f: {"type": "string"} for f in fields},
        "required": list(fields),
    }
    return [
        Message.system("You extract structured data. Reply with JSON only."),
        Message.user(f"Extract these fields as JSON matching {json.dumps(schema)} from:\n\n{text}"),
    ]
