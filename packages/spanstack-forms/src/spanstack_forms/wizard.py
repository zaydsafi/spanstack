"""Multi-step form wizard: per-step validation, back/next, final submit.

State is a plain JSON-safe dict of the *raw* submitted values plus the
current step, so it can live in a server-side session. Do not round-trip it
through the client unsigned — a client could skip steps; final submit
re-validates every step, but earlier-step data would still be client-chosen.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any

from spanstack_ui import Button, SafeString, esc

from spanstack_forms.fields import FormField
from spanstack_forms.form import Form

ACTION_FIELD = "_wizard_action"
STEP_FIELD = "_wizard_step"


@dataclass(frozen=True)
class WizardStep:
    title: str
    fields: Sequence[FormField] = ()
    form: Form | None = None

    def as_form(self, wizard_name: str) -> Form:
        if self.form is not None:
            return self.form
        return Form(f"{wizard_name}-step", list(self.fields))


@dataclass
class WizardState:
    step: int = 0
    data: dict[str, Any] = dc_field(default_factory=dict)
    completed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"step": self.step, "data": dict(self.data), "completed": self.completed}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> WizardState:
        raw = raw or {}
        return cls(
            step=int(raw.get("step", 0) or 0),
            data=dict(raw.get("data") or {}),
            completed=bool(raw.get("completed", False)),
        )


@dataclass
class WizardResult:
    state: WizardState
    errors: dict[str, list[str]] = dc_field(default_factory=dict)
    done: bool = False
    cleaned_data: dict[str, Any] = dc_field(default_factory=dict)

    @property
    def is_valid(self) -> bool:
        return not self.errors


class Wizard:
    """Ordered steps over one combined field set.

    ``handle(state, submitted)`` reads the action from
    ``submitted["_wizard_action"]`` (``back`` / ``next`` / ``submit`` /
    ``goto:<n>`` for earlier steps); the rendered buttons set it.
    """

    def __init__(self, name: str, steps: Sequence[WizardStep]) -> None:
        if not steps:
            raise ValueError("wizard requires at least one step")
        self.name = name
        self.steps = tuple(steps)
        self._forms = tuple(step.as_form(name) for step in self.steps)
        all_fields = [f for form in self._forms for f in form.fields]
        self.form = Form(name, all_fields)  # raises on duplicate names

    def start(self) -> WizardState:
        return WizardState()

    def _clamp(self, state: WizardState) -> None:
        state.step = max(0, min(state.step, len(self.steps) - 1))

    def _step_field_names(self, index: int) -> list[str]:
        return [f.name for f in self._forms[index].fields]

    def _merge(self, state: WizardState, submitted: Mapping[str, Any]) -> dict[str, Any]:
        merged = dict(state.data)
        known = {f.name for f in self.form.fields}
        for key, value in submitted.items():
            if key in known:
                merged[key] = value
        return merged

    def handle(
        self,
        state: WizardState,
        submitted: Mapping[str, Any] | None = None,
        *,
        action: str | None = None,
        files: Mapping[str, Any] | None = None,
    ) -> WizardResult:
        submitted = dict(submitted or {})
        self._clamp(state)
        resolved = action or str(submitted.get(ACTION_FIELD) or "")
        if not resolved:
            resolved = "submit" if state.step == len(self.steps) - 1 else "next"
        merged = self._merge(state, submitted)

        if resolved == "back":
            state.data = merged
            state.step = max(0, state.step - 1)
            return WizardResult(state=state)
        if resolved.startswith("goto:"):
            try:
                target = int(resolved.split(":", 1)[1])
            except ValueError:
                target = state.step
            state.data = merged
            if 0 <= target < state.step:  # only backwards jumps are free
                state.step = target
            return WizardResult(state=state)
        if resolved == "next" and state.step < len(self.steps) - 1:
            result = self.form.validate(
                merged, files=files, only=self._step_field_names(state.step)
            )
            state.data = merged
            if not result.is_valid:
                return WizardResult(state=state, errors=result.errors)
            state.step += 1
            return WizardResult(state=state)
        if resolved in ("next", "submit"):
            # Final submit re-validates everything; jump to first bad step.
            result = self.form.validate(merged, files=files)
            state.data = merged
            if not result.is_valid:
                for index in range(len(self.steps)):
                    if any(name in result.errors for name in self._step_field_names(index)):
                        state.step = index
                        break
                return WizardResult(state=state, errors=result.errors)
            state.completed = True
            return WizardResult(state=state, done=True, cleaned_data=result.cleaned_data)
        raise ValueError(f"unknown wizard action: {resolved!r}")

    def render(
        self,
        state: WizardState,
        *,
        errors: Mapping[str, Sequence[str]] | None = None,
        action: str = "",
        csrf_token: str | None = None,
        include_style: bool = False,
        back_label: str = "Back",
        next_label: str = "Next",
        submit_label: str = "Submit",
    ) -> SafeString:
        self._clamp(state)
        step_form = self._forms[state.step]
        is_last = state.step == len(self.steps) - 1
        buttons: list[Any] = []
        if state.step > 0:
            buttons.append(
                Button(
                    back_label,
                    type="submit",
                    variant="secondary",
                    attrs={"name": ACTION_FIELD, "value": "back", "formnovalidate": True},
                )
            )
        buttons.append(
            Button(
                submit_label if is_last else next_label,
                type="submit",
                variant="primary",
                attrs={
                    "name": ACTION_FIELD,
                    "value": "submit" if is_last else "next",
                },
            )
        )
        progress_items = "".join(
            "<li"
            + (' aria-current="step"' if index == state.step else "")
            + f">{esc(step.title)}</li>"
            for index, step in enumerate(self.steps)
        )
        header = SafeString(
            f'<ol class="ss-wizard__steps">{progress_items}</ol>'
            f"<h2>{esc(self.steps[state.step].title)}</h2>"
            f'<p class="ss-help">Step {state.step + 1} of {len(self.steps)}</p>'
        )
        body = step_form.render(
            state.data,
            errors=errors,
            action=action,
            csrf_token=csrf_token,
            extra_hidden={STEP_FIELD: state.step},
            buttons=buttons,
        )
        html = SafeString(f"{header}{body}")
        if include_style:
            from spanstack_ui import style_tag

            return SafeString(f"{style_tag()}{html}")
        return html
