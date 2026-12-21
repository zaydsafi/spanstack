"""Form schema, validation binding and HTML rendering (spanstack-ui kit).

All user-controlled strings (labels, values, choices, help, errors, action,
attributes) are escaped by the UI components or ``esc`` here; attribute
names are validated and ``on*`` handlers are refused. Password values are
never re-rendered.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any

from spanstack_ui import (
    Button,
    Checkbox,
    Input,
    SafeString,
    Select,
    Textarea,
    esc,
    style_tag,
)
from spanstack_ui import Form as _UiForm

from spanstack_forms.csrf import CSRF_FIELD_NAME, csrf_field
from spanstack_forms.fields import FileValue, FormField
from spanstack_forms.validators import run_validators

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ATTR_NAME_RE = re.compile(r"^[A-Za-z][\w-]*$")
_TRUE_VALUES = {"1", "true", "on", "yes"}
_INPUT_TYPES = {"text", "email", "password", "number", "date", "hidden", "file"}


def _safe_attrs(attrs: Mapping[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for raw_name, value in attrs.items():
        name = str(raw_name).replace("_", "-")
        if not _ATTR_NAME_RE.match(name) or name.lower().startswith("on"):
            raise ValueError(f"invalid or unsafe attribute name: {raw_name!r}")
        cleaned[str(raw_name)] = value
    return cleaned


def _coerce_file(raw: Any) -> FileValue | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, FileValue):
        return raw if raw.filename else None
    if isinstance(raw, Mapping):
        filename: Any = str(raw.get("filename", "") or "")
        if not filename:
            return None
        content = raw.get("content", b"") or b""
        return FileValue(
            filename=filename,
            content_type=str(raw.get("content_type", "") or ""),
            size=int(raw.get("size", len(content)) or 0),
            content=bytes(content),
        )
    filename = getattr(raw, "filename", None)
    if filename is not None:  # UploadFile-shaped object (spanstack-http)
        if not filename:
            return None
        content = getattr(raw, "content", b"") or b""
        size = getattr(raw, "size", len(content))
        return FileValue(
            filename=str(filename),
            content_type=str(getattr(raw, "content_type", "") or ""),
            size=int(size or 0),
            content=bytes(content),
        )
    text = str(raw).strip()
    return FileValue(filename=text) if text else None


@dataclass
class FormResult:
    """Outcome of validating submitted data against a :class:`Form`."""

    is_valid: bool
    cleaned_data: dict[str, Any] = dc_field(default_factory=dict)
    errors: dict[str, list[str]] = dc_field(default_factory=dict)
    data: dict[str, Any] = dc_field(default_factory=dict)


class Form:
    """A declarative form schema.

    >>> form = Form("signup", [FormField("email", type="email", required=True)])
    >>> result = form.validate({"email": "a@example.com"})
    >>> result.is_valid, result.cleaned_data
    (True, {'email': 'a@example.com'})
    """

    def __init__(
        self,
        name: str,
        fields: Sequence[FormField],
        *,
        submit_label: str = "Submit",
    ) -> None:
        if not name:
            raise ValueError("form name must be non-empty")
        names = [f.name for f in fields]
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate field names in form {name!r}: {names}")
        self.name = name
        self.fields = tuple(fields)
        self.submit_label = submit_label

    def field(self, name: str) -> FormField:
        for item in self.fields:
            if item.name == name:
                return item
        raise KeyError(name)

    def visible_fields(self, data: Mapping[str, Any] | None = None) -> list[FormField]:
        values = self._with_defaults(data or {})
        return [f for f in self.fields if f.is_visible(values)]

    def _with_defaults(self, data: Mapping[str, Any]) -> dict[str, Any]:
        merged = {f.name: f.default for f in self.fields if f.default is not None}
        merged.update(data)
        return merged

    # -- validation -------------------------------------------------------- #
    def validate(
        self,
        data: Mapping[str, Any] | None = None,
        *,
        files: Mapping[str, Any] | None = None,
        only: Sequence[str] | None = None,
    ) -> FormResult:
        """Coerce + validate submitted ``data`` (and uploaded ``files``).

        Invisible fields are skipped entirely. ``only`` restricts validation
        to the named fields (used per wizard step); conditions still see the
        full submitted data.
        """
        raw: dict[str, Any] = dict(data or {})
        uploads = dict(files or {})
        cleaned: dict[str, Any] = {}
        errors: dict[str, list[str]] = {}
        for item in self.fields:
            if only is not None and item.name not in only:
                continue
            if not item.is_visible(raw):
                continue
            value, field_errors = self._validate_field(item, raw, uploads)
            if field_errors:
                errors[item.name] = field_errors
            elif value is not _MISSING:
                cleaned[item.name] = value
        return FormResult(is_valid=not errors, cleaned_data=cleaned, errors=errors, data=raw)

    def _validate_field(
        self, item: FormField, raw: Mapping[str, Any], uploads: Mapping[str, Any]
    ) -> tuple[Any, list[str]]:
        required = item.is_required(raw)
        present = item.name in raw or item.name in uploads
        value: Any = uploads.get(item.name, raw.get(item.name))
        if not present or value is None or (isinstance(value, str) and value.strip() == ""):
            if item.type == "checkbox":
                value = False
                if required and not value:
                    return _MISSING, ["This field is required."]
                return value, run_validators(item.validators, value)
            if required:
                return _MISSING, ["This field is required."]
            return _MISSING, []

        errors: list[str] = []
        coerced: Any
        if item.type == "checkbox":
            coerced = (
                value if isinstance(value, bool) else str(value).strip().lower() in _TRUE_VALUES
            )
            if required and not coerced:
                errors.append("This field is required.")
        elif item.type == "number":
            text = str(value).strip()
            try:
                coerced = int(text) if re.fullmatch(r"[+-]?\d+", text) else float(text)
            except ValueError:
                return _MISSING, ["Enter a number."]
        elif item.type == "date":
            if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
                coerced = value
            else:
                try:
                    coerced = datetime.date.fromisoformat(str(value).strip())
                except ValueError:
                    return _MISSING, ["Enter a valid date (YYYY-MM-DD)."]
        elif item.type == "file":
            coerced = _coerce_file(value)
            if coerced is None:
                if required:
                    return _MISSING, ["This field is required."]
                return _MISSING, []
        elif item.type == "email":
            coerced = str(value).strip()
            if not _EMAIL_RE.match(coerced):
                errors.append("Enter a valid email address.")
        elif item.type == "password":
            coerced = str(value)
        elif item.type in ("select", "radio"):
            coerced = str(value)
            if coerced not in item.choice_values:
                errors.append("Select a valid choice.")
        else:  # text, textarea, hidden
            coerced = str(value).strip() if item.type != "textarea" else str(value)
        errors.extend(run_validators(item.validators, coerced))
        if errors:
            return _MISSING, errors
        return coerced, []

    def bind(
        self,
        data: Mapping[str, Any] | None = None,
        *,
        files: Mapping[str, Any] | None = None,
    ) -> BoundForm:
        return BoundForm(self, data, files=files)

    # -- rendering --------------------------------------------------------- #
    def render(
        self,
        values: Mapping[str, Any] | None = None,
        *,
        errors: Mapping[str, Sequence[str]] | None = None,
        action: str = "",
        method: str = "post",
        csrf_token: str | None = None,
        submit_label: str | None = None,
        include_style: bool = False,
        extra_hidden: Mapping[str, Any] | None = None,
        buttons: Sequence[Any] | None = None,
    ) -> SafeString:
        """Render the full ``<form>`` with UI-kit styling and escaping."""
        current = self._with_defaults(values or {})
        error_map = errors or {}
        parts: list[Any] = []
        if csrf_token:
            parts.append(csrf_field(csrf_token))
        for key, value in (extra_hidden or {}).items():
            parts.append(
                SafeString(f'<input type="hidden" name="{esc(key)}" value="{esc(value)}">')
            )
        visible = [f for f in self.fields if f.is_visible(current)]
        for item in visible:
            parts.append(self._render_field(item, current, list(error_map.get(item.name, ()))))
        if buttons is not None:
            parts.extend(buttons)
        else:
            parts.append(
                Button(submit_label or self.submit_label, type="submit", variant="primary")
            )
        attrs: dict[str, Any] = {}
        if any(f.type == "file" for f in visible):
            attrs["enctype"] = "multipart/form-data"
        form_html = _UiForm(parts, action=action, method=method, attrs=attrs)
        if include_style:
            return SafeString(f"{style_tag()}{form_html}")
        return form_html

    def _render_field(
        self, item: FormField, values: Mapping[str, Any], errors: list[str]
    ) -> SafeString:
        value = values.get(item.name, item.default)
        error_text = "; ".join(errors) if errors else None
        required = item.is_required(values)
        attrs = _safe_attrs(item.attrs)
        if item.type in _INPUT_TYPES:
            shown = None if item.type in ("password", "file") else value
            if item.type == "date" and isinstance(shown, datetime.date):
                shown = shown.isoformat()
            if item.accept and item.type == "file":
                attrs.setdefault("accept", item.accept)
            return Input(
                item.name,
                label=item.display_label if item.type != "hidden" else None,
                type=item.type,
                value=shown,
                error=error_text,
                help_text=item.help_text,
                required=required,
                placeholder=item.placeholder,
                autocomplete=item.autocomplete,
                attrs=attrs,
            )
        if item.type == "textarea":
            return Textarea(
                item.name,
                label=item.display_label,
                value="" if value is None else str(value),
                rows=item.rows,
                error=error_text,
                help_text=item.help_text,
                required=required,
                placeholder=item.placeholder,
                attrs=attrs,
            )
        if item.type == "select":
            return Select(
                item.name,
                [(c.value, c.label) for c in item.choices],  # type: ignore[attr-defined]
                label=item.display_label,
                selected=value,
                error=error_text,
                help_text=item.help_text,
                required=required,
                placeholder=item.placeholder,
                attrs=attrs,
            )
        if item.type == "checkbox":
            checked = value if isinstance(value, bool) else str(value).lower() in _TRUE_VALUES
            return Checkbox(
                item.name,
                label=item.display_label,
                checked=bool(checked),
                error=error_text,
                help_text=item.help_text,
                required=required,
                attrs=attrs,
            )
        # radio group (no UI-kit component; escaped by hand, same classes)
        field_id = f"ss-{item.name}"
        marker = ' <span class="ss-required" aria-hidden="true">*</span>' if required else ""
        described = []
        if item.help_text:
            described.append(f"{field_id}-help")
        if error_text:
            described.append(f"{field_id}-error")
        described_attr = f' aria-describedby="{esc(" ".join(described))}"' if described else ""
        options = []
        for choice in item.choices:  # type: ignore[attr-defined]
            option_id = f"{field_id}-{choice.value}"
            checked_attr = " checked" if str(value) == choice.value else ""
            required_attr = " required" if required else ""
            options.append(
                '<div class="ss-checkbox">'
                f'<input id="{esc(option_id)}" name="{esc(item.name)}" type="radio" '
                f'value="{esc(choice.value)}"{checked_attr}{required_attr}>'
                f'<label class="ss-label" for="{esc(option_id)}">{esc(choice.label)}</label>'
                "</div>"
            )
        parts = [
            f'<fieldset class="ss-field" id="{esc(field_id)}"{described_attr}>',
            f'<legend class="ss-label">{esc(item.display_label)}{marker}</legend>',
            *options,
        ]
        if item.help_text:
            parts.append(f'<p class="ss-help" id="{esc(field_id)}-help">{esc(item.help_text)}</p>')
        if error_text:
            parts.append(
                f'<p class="ss-error" id="{esc(field_id)}-error" role="alert">{esc(error_text)}</p>'
            )
        parts.append("</fieldset>")
        return SafeString("".join(parts))


class _Missing:
    pass


_MISSING = _Missing()


class BoundForm:
    """A form bound to submitted data: validate once, re-render with errors."""

    def __init__(
        self,
        form: Form,
        data: Mapping[str, Any] | None = None,
        *,
        files: Mapping[str, Any] | None = None,
    ) -> None:
        self.form = form
        self.data: dict[str, Any] = dict(data or {})
        self.files = dict(files or {})
        self.result = form.validate(self.data, files=self.files)

    @property
    def is_valid(self) -> bool:
        return self.result.is_valid

    @property
    def cleaned_data(self) -> dict[str, Any]:
        return self.result.cleaned_data

    @property
    def errors(self) -> dict[str, list[str]]:
        return self.result.errors

    def render(self, **kwargs: Any) -> SafeString:
        """Re-render keeping submitted values and per-field errors."""
        kwargs.setdefault("values", self.data)
        kwargs.setdefault("errors", self.errors)
        return self.form.render(**kwargs)


__all__ = ["CSRF_FIELD_NAME", "BoundForm", "Form", "FormResult"]
