"""Admin resource registration: fields, list display, search, filters."""

from __future__ import annotations

import datetime
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any

from spanstack_forms import Form, FormField

from spanstack_admin.repository import Record, Repository

PERMISSION_ACTIONS = ("view", "add", "change", "delete")

# permission(user, action, resource, record) -> bool
PermissionCallback = Callable[[Any, str, "AdminResource", "Record | None"], bool]
# handler(resource, records, user) -> optional status message
BulkHandler = Callable[["AdminResource", list[Record], Any], "str | None"]

_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


class AdminError(Exception):
    status_code = 500


class AdminNotFound(AdminError):
    status_code = 404


class AdminPermissionDenied(AdminError):
    status_code = 403


@dataclass(frozen=True)
class AdminField:
    """Field spec for a resource (converted to a spanstack-forms field)."""

    name: str
    type: str = "text"
    label: str | None = None
    required: bool = False
    choices: Sequence[Any] = ()
    help_text: str | None = None
    readonly: bool = False
    validators: Sequence[Any] = ()

    def to_form_field(self) -> FormField:
        return FormField(
            self.name,
            type=self.type,
            label=self.label,
            required=self.required,
            choices=list(self.choices),
            help_text=self.help_text,
            validators=list(self.validators),
        )


@dataclass(frozen=True)
class FilterSpec:
    field: str
    label: str | None = None
    choices: Sequence[Any] = ()

    @property
    def display_label(self) -> str:
        return self.label or self.field.replace("_", " ").title()


@dataclass(frozen=True)
class BulkAction:
    name: str
    label: str
    handler: BulkHandler | None = None  # None only for built-in delete
    permission: str = "change"


def _infer_type(value: Any) -> str:
    if isinstance(value, bool):
        return "checkbox"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, datetime.date):
        return "date"
    return "text"


@dataclass
class AdminResource:
    """One model-like resource in the admin.

    ``fields`` items may be names, :class:`AdminField` or
    ``spanstack_forms.FormField``. When empty, fields are inferred from the
    first record. ``ordering`` entries are field names, ``-name`` for
    descending. ``permissions`` is called as
    ``permissions(user, action, resource, record)`` with action one of
    ``view``/``add``/``change``/``delete``.
    """

    name: str
    repository: Repository
    fields: Sequence[Any] = ()
    list_display: Sequence[str] = ()
    search_fields: Sequence[str] = ()
    filters: Sequence[Any] = ()
    ordering: Sequence[str] = ()
    label: str | None = None
    page_size: int = 25
    id_field: str = "id"
    readonly_fields: Sequence[str] = ()
    permissions: PermissionCallback | None = None
    actions: Sequence[BulkAction] = ()
    include_delete_action: bool = True

    _filter_specs: list[FilterSpec] = dc_field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        if not _SLUG_RE.match(self.name):
            raise ValueError(f"resource name must be a slug, got {self.name!r}")
        if self.page_size < 1:
            raise ValueError("page_size must be >= 1")
        self._filter_specs = [
            item if isinstance(item, FilterSpec) else FilterSpec(str(item)) for item in self.filters
        ]

    @property
    def display_label(self) -> str:
        return self.label or self.name.replace("_", " ").replace("-", " ").title()

    @property
    def filter_specs(self) -> list[FilterSpec]:
        return list(self._filter_specs)

    def declared_fields(self) -> list[AdminField]:
        declared: list[AdminField] = []
        for item in self.fields:
            if isinstance(item, AdminField):
                declared.append(item)
            elif isinstance(item, FormField):
                declared.append(
                    AdminField(
                        item.name,
                        type=item.type,
                        label=item.label,
                        required=item.required,
                        choices=[(c.value, c.label) for c in item.choices],  # type: ignore[attr-defined]
                        help_text=item.help_text,
                        validators=list(item.validators),
                    )
                )
            else:
                declared.append(AdminField(str(item)))
        return declared

    def all_fields(self, records: Sequence[Record] | None = None) -> list[AdminField]:
        declared = self.declared_fields()
        if declared:
            return declared
        sample = records[0] if records else None
        if sample is None:
            existing = self.repository.list()
            sample = existing[0] if existing else None
        if sample is None:
            return []
        return [
            AdminField(key, type=_infer_type(value))
            for key, value in sample.items()
            if key != self.id_field
        ]

    def form_fields(self, records: Sequence[Record] | None = None) -> list[FormField]:
        readonly = set(self.readonly_fields)
        return [
            item.to_form_field()
            for item in self.all_fields(records)
            if item.name != self.id_field and not item.readonly and item.name not in readonly
        ]

    def make_form(self, records: Sequence[Record] | None = None) -> Form:
        return Form(
            f"admin-{self.name}",
            self.form_fields(records),
            submit_label="Save",
        )

    def list_columns(self, records: Sequence[Record] | None = None) -> list[str]:
        if self.list_display:
            return list(self.list_display)
        columns = [self.id_field]
        columns.extend(item.name for item in self.all_fields(records) if item.name != self.id_field)
        if len(columns) == 1 and records:
            columns.extend(k for k in records[0] if k != self.id_field)
        return columns

    def field_label(self, name: str) -> str:
        for item in self.declared_fields():
            if item.name == name and item.label:
                return item.label
        return name.replace("_", " ").title()

    def bulk_actions(self) -> dict[str, BulkAction]:
        actions: dict[str, BulkAction] = {}
        if self.include_delete_action:
            actions["delete_selected"] = BulkAction(
                "delete_selected", "Delete selected", handler=None, permission="delete"
            )
        for action in self.actions:
            actions[action.name] = action
        return actions


def record_id_of(resource: AdminResource, record: Mapping[str, Any]) -> Any:
    return record.get(resource.id_field)
