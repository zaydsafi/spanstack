"""Server-rendered HTML components (strings, escaped by default).

Every component returns a :class:`SafeString`. Plain ``str`` children and
attribute values are HTML-escaped; pass ``mark_safe(...)`` / another
component's output to nest markup intentionally. Markup is accessible by
construction: labels are wired with ``for``/``id``, errors use
``aria-invalid`` + ``aria-describedby``, and interactive patterns carry
the ARIA roles/states screen readers expect.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

Child = str | Iterable["Child"] | None


class SafeString(str):
    """A string already known to be safe HTML (not re-escaped)."""


def mark_safe(value: str) -> SafeString:
    return SafeString(value)


def esc(value: Any) -> SafeString:
    """HTML-escape a value for text or attribute context."""
    return SafeString(html.escape("" if value is None else str(value), quote=True))


def _children(content: Child) -> SafeString:
    if content is None:
        return SafeString("")
    if isinstance(content, SafeString):
        return content
    if isinstance(content, str):
        return esc(content)
    return SafeString("".join(_children(item) for item in content))


def join_html(*parts: Child) -> SafeString:
    return _children(list(parts))


_ATTR_NAME_RE = re.compile(r"^[A-Za-z][\w-]*$")


def _attrs(attrs: Mapping[str, Any] | None = None, **extra: Any) -> str:
    merged: dict[str, Any] = dict(attrs or {})
    merged.update(extra)
    rendered: list[str] = []
    for raw_name, value in merged.items():
        if value is None or value is False:
            continue
        name = raw_name[:-1] if raw_name.endswith("_") else raw_name
        name = name.replace("_", "-")
        if not _ATTR_NAME_RE.match(name):
            raise ValueError(f"invalid attribute name: {raw_name!r}")
        if value is True:
            rendered.append(f" {name}")
        else:
            rendered.append(f' {name}="{esc(value)}"')
    return "".join(rendered)


def _check(value: str, allowed: Sequence[str], field_name: str) -> str:
    if value not in allowed:
        raise ValueError(f"{field_name} must be one of {tuple(allowed)}, got {value!r}")
    return value


_ID_CLEAN_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _field_id(name: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    cleaned = _ID_CLEAN_RE.sub("-", name).strip("-") or "field"
    return f"ss-{cleaned}"


def _described_by(field_id: str, help_text: str | None, error: str | None) -> str | None:
    ids = []
    if help_text:
        ids.append(f"{field_id}-help")
    if error:
        ids.append(f"{field_id}-error")
    return " ".join(ids) or None


def _field_shell(
    field_id: str,
    label: str | None,
    control: SafeString,
    *,
    help_text: str | None,
    error: str | None,
    required: bool,
) -> SafeString:
    parts = ['<div class="ss-field">']
    if label:
        marker = ' <span class="ss-required" aria-hidden="true">*</span>' if required else ""
        parts.append(f'<label class="ss-label" for="{esc(field_id)}">{esc(label)}{marker}</label>')
    parts.append(str(control))
    if help_text:
        parts.append(f'<p class="ss-help" id="{esc(field_id)}-help">{esc(help_text)}</p>')
    if error:
        parts.append(
            f'<p class="ss-error" id="{esc(field_id)}-error" role="alert">{esc(error)}</p>'
        )
    parts.append("</div>")
    return SafeString("".join(parts))


# --------------------------------------------------------------------------- #
# Buttons and badges
# --------------------------------------------------------------------------- #

BUTTON_VARIANTS = ("primary", "secondary", "ghost", "danger")
SIZES = ("sm", "md", "lg")


def Button(
    label: Child,
    *,
    variant: str = "primary",
    size: str = "md",
    href: str | None = None,
    type: str = "button",
    disabled: bool = False,
    attrs: Mapping[str, Any] | None = None,
) -> SafeString:
    _check(variant, BUTTON_VARIANTS, "variant")
    _check(size, SIZES, "size")
    classes = f"ss-btn ss-btn--{variant}" + (f" ss-btn--{size}" if size != "md" else "")
    content = _children(label)
    if href is not None:
        extra: dict[str, Any] = {"class": classes, "href": href}
        if disabled:
            extra.update({"aria_disabled": "true", "tabindex": "-1"})
            extra.pop("href")
        return SafeString(f"<a{_attrs(attrs, **extra)}>{content}</a>")
    _check(type, ("button", "submit", "reset"), "type")
    extra = {"class": classes, "type": type, "disabled": disabled}
    return SafeString(f"<button{_attrs(attrs, **extra)}>{content}</button>")


def Badge(text: Child, *, variant: str = "neutral") -> SafeString:
    _check(variant, ("neutral", "primary", "accent", "success", "warning", "danger"), "variant")
    classes = "ss-badge" + (f" ss-badge--{variant}" if variant != "neutral" else "")
    return SafeString(f'<span class="{classes}">{_children(text)}</span>')


# --------------------------------------------------------------------------- #
# Form controls
# --------------------------------------------------------------------------- #

INPUT_TYPES = (
    "text",
    "email",
    "password",
    "search",
    "tel",
    "url",
    "number",
    "date",
    "time",
    "datetime-local",
    "hidden",
    "file",
    "color",
)


def Input(
    name: str,
    *,
    label: str | None = None,
    type: str = "text",
    value: Any = None,
    error: str | None = None,
    help_text: str | None = None,
    required: bool = False,
    placeholder: str | None = None,
    autocomplete: str | None = None,
    id: str | None = None,
    attrs: Mapping[str, Any] | None = None,
) -> SafeString:
    _check(type, INPUT_TYPES, "type")
    field_id = _field_id(name, id)
    control = SafeString(
        "<input"
        + _attrs(
            attrs,
            class_="ss-input",
            id=field_id,
            name=name,
            type=type,
            value=value,
            placeholder=placeholder,
            autocomplete=autocomplete,
            required=required,
            aria_invalid="true" if error else None,
            aria_describedby=_described_by(field_id, help_text, error),
            aria_label=label if type == "hidden" else None,
        )
        + ">"
    )
    if type == "hidden":
        return control
    return _field_shell(
        field_id, label, control, help_text=help_text, error=error, required=required
    )


def Textarea(
    name: str,
    *,
    label: str | None = None,
    value: str = "",
    rows: int = 4,
    error: str | None = None,
    help_text: str | None = None,
    required: bool = False,
    placeholder: str | None = None,
    id: str | None = None,
    attrs: Mapping[str, Any] | None = None,
) -> SafeString:
    if rows < 1:
        raise ValueError("rows must be >= 1")
    field_id = _field_id(name, id)
    control = SafeString(
        "<textarea"
        + _attrs(
            attrs,
            class_="ss-textarea",
            id=field_id,
            name=name,
            rows=rows,
            placeholder=placeholder,
            required=required,
            aria_invalid="true" if error else None,
            aria_describedby=_described_by(field_id, help_text, error),
        )
        + f">{esc(value)}</textarea>"
    )
    return _field_shell(
        field_id, label, control, help_text=help_text, error=error, required=required
    )


def _option_parts(option: Any) -> tuple[str, str]:
    if isinstance(option, Mapping):
        return str(option["value"]), str(option.get("label", option["value"]))
    if isinstance(option, (tuple, list)) and len(option) == 2:
        return str(option[0]), str(option[1])
    return str(option), str(option)


def Select(
    name: str,
    options: Sequence[Any],
    *,
    label: str | None = None,
    selected: Any = None,
    error: str | None = None,
    help_text: str | None = None,
    required: bool = False,
    placeholder: str | None = None,
    id: str | None = None,
    attrs: Mapping[str, Any] | None = None,
) -> SafeString:
    field_id = _field_id(name, id)
    rendered = []
    if placeholder is not None:
        rendered.append(
            f'<option value="" disabled{" selected" if selected is None else ""}>'
            f"{esc(placeholder)}</option>"
        )
    for option in options:
        value, text = _option_parts(option)
        is_selected = selected is not None and str(selected) == value
        rendered.append(
            f'<option value="{esc(value)}"{" selected" if is_selected else ""}>{esc(text)}</option>'
        )
    control = SafeString(
        "<select"
        + _attrs(
            attrs,
            class_="ss-select",
            id=field_id,
            name=name,
            required=required,
            aria_invalid="true" if error else None,
            aria_describedby=_described_by(field_id, help_text, error),
        )
        + ">"
        + "".join(rendered)
        + "</select>"
    )
    return _field_shell(
        field_id, label, control, help_text=help_text, error=error, required=required
    )


def Checkbox(
    name: str,
    *,
    label: str,
    checked: bool = False,
    value: str = "1",
    error: str | None = None,
    help_text: str | None = None,
    required: bool = False,
    id: str | None = None,
    attrs: Mapping[str, Any] | None = None,
) -> SafeString:
    field_id = _field_id(name, id)
    control = SafeString(
        "<input"
        + _attrs(
            attrs,
            id=field_id,
            name=name,
            type="checkbox",
            value=value,
            checked=checked,
            required=required,
            aria_invalid="true" if error else None,
            aria_describedby=_described_by(field_id, help_text, error),
        )
        + ">"
    )
    marker = ' <span class="ss-required" aria-hidden="true">*</span>' if required else ""
    parts = [
        '<div class="ss-field"><div class="ss-checkbox">',
        str(control),
        f'<label class="ss-label" for="{esc(field_id)}">{esc(label)}{marker}</label>',
        "</div>",
    ]
    if help_text:
        parts.append(f'<p class="ss-help" id="{esc(field_id)}-help">{esc(help_text)}</p>')
    if error:
        parts.append(
            f'<p class="ss-error" id="{esc(field_id)}-error" role="alert">{esc(error)}</p>'
        )
    parts.append("</div>")
    return SafeString("".join(parts))


def Form(
    children: Child,
    *,
    action: str = "",
    method: str = "post",
    csrf_token: str | None = None,
    attrs: Mapping[str, Any] | None = None,
) -> SafeString:
    _check(method.lower(), ("get", "post"), "method")
    hidden = ""
    if csrf_token:
        hidden = f'<input type="hidden" name="csrf_token" value="{esc(csrf_token)}">'
    return SafeString(
        f"<form{_attrs(attrs, action=action, method=method.lower())}>"
        f"{hidden}{_children(children)}</form>"
    )


# --------------------------------------------------------------------------- #
# Content: card, alert, table
# --------------------------------------------------------------------------- #

ALERT_VARIANTS = ("info", "success", "warning", "danger")
_ALERT_ICONS = {"info": "i", "success": "✓", "warning": "!", "danger": "!"}


def Alert(
    message: Child,
    *,
    variant: str = "info",
    title: str | None = None,
    dismissible: bool = False,
) -> SafeString:
    _check(variant, ALERT_VARIANTS, "variant")
    role = "alert" if variant in ("warning", "danger") else "status"
    title_html = f'<span class="ss-alert__title">{esc(title)}</span> ' if title else ""
    dismiss = (
        '<button type="button" class="ss-alert__dismiss" aria-label="Dismiss" '
        'onclick="this.parentElement.remove()">&times;</button>'
        if dismissible
        else ""
    )
    return SafeString(
        f'<div class="ss-alert ss-alert--{variant}" role="{role}">'
        f'<span aria-hidden="true">{_ALERT_ICONS[variant]}</span>'
        f"<div>{title_html}{_children(message)}</div>{dismiss}</div>"
    )


def Card(
    body: Child,
    *,
    title: str | None = None,
    footer: Child = None,
    heading_level: int = 2,
    attrs: Mapping[str, Any] | None = None,
) -> SafeString:
    if not 1 <= heading_level <= 6:
        raise ValueError("heading_level must be between 1 and 6")
    title_html = (
        f'<h{heading_level} class="ss-card__title">{esc(title)}</h{heading_level}>' if title else ""
    )
    footer_html = (
        f'<div class="ss-card__footer">{_children(footer)}</div>' if footer is not None else ""
    )
    return SafeString(
        f"<section{_attrs(attrs, class_='ss-card')}>{title_html}"
        f"<div>{_children(body)}</div>{footer_html}</section>"
    )


def Table(
    columns: Sequence[Any],
    rows: Sequence[Any],
    *,
    caption: str | None = None,
    striped: bool = False,
    empty_message: str = "No records.",
    row_header: bool = False,
) -> SafeString:
    """Columns are labels or ``(key, label)`` pairs; rows are sequences or mappings."""
    keys: list[str | None] = []
    labels: list[str] = []
    for column in columns:
        if isinstance(column, (tuple, list)) and len(column) == 2:
            keys.append(str(column[0]))
            labels.append(str(column[1]))
        else:
            keys.append(None)
            labels.append(str(column))
    head = "".join(f'<th scope="col">{esc(label)}</th>' for label in labels)
    body_rows: list[str] = []
    for row in rows:
        if isinstance(row, Mapping):
            cells = [row.get(key) if key else None for key in keys]
        else:
            cells = list(row)
        rendered_cells = []
        for index in range(len(labels)):
            value = cells[index] if index < len(cells) else None
            if index == 0 and row_header:
                rendered_cells.append(f'<th scope="row">{_children(_cell(value))}</th>')
            else:
                rendered_cells.append(f"<td>{_children(_cell(value))}</td>")
        body_rows.append(f"<tr>{''.join(rendered_cells)}</tr>")
    if not body_rows:
        body_rows.append(f'<tr><td colspan="{len(labels)}">{esc(empty_message)}</td></tr>')
    caption_html = f"<caption>{esc(caption)}</caption>" if caption else ""
    classes = "ss-table ss-table--striped" if striped else "ss-table"
    return SafeString(
        f'<div class="ss-table-wrap"><table class="{classes}">{caption_html}'
        f"<thead><tr>{head}</tr></thead><tbody>{''.join(body_rows)}</tbody></table></div>"
    )


def _cell(value: Any) -> Child:
    if value is None:
        return ""
    if isinstance(value, SafeString):
        return value
    return str(value)


# --------------------------------------------------------------------------- #
# Modal (native <dialog>)
# --------------------------------------------------------------------------- #


def Modal(
    id: str,
    title: str,
    body: Child,
    *,
    footer: Child = None,
    open: bool = False,
) -> SafeString:
    if not re.match(r"^[A-Za-z][\w-]*$", id):
        raise ValueError(f"modal id must be a simple HTML id, got {id!r}")
    title_id = f"{id}-title"
    footer_html = (
        f'<div class="ss-modal__footer">{_children(footer)}</div>' if footer is not None else ""
    )
    return SafeString(
        f'<dialog class="ss-modal" id="{esc(id)}" aria-labelledby="{esc(title_id)}"'
        f"{' open' if open else ''}>"
        f'<div class="ss-modal__header"><h2 class="ss-modal__title" id="{esc(title_id)}">'
        f"{esc(title)}</h2>"
        '<form method="dialog"><button type="submit" class="ss-modal__close" '
        'aria-label="Close">&times;</button></form></div>'
        f'<div class="ss-modal__body">{_children(body)}</div>{footer_html}</dialog>'
    )


def modal_trigger(label: Child, modal_id: str, **button_kwargs: Any) -> SafeString:
    """A button that opens the dialog with ``modal_id`` via ``showModal()``."""
    if not re.match(r"^[A-Za-z][\w-]*$", modal_id):
        raise ValueError(f"modal_id must be a simple HTML id, got {modal_id!r}")
    attrs = dict(button_kwargs.pop("attrs", {}) or {})
    attrs.setdefault("aria_haspopup", "dialog")
    attrs.setdefault("aria_controls", modal_id)
    attrs.setdefault("onclick", f"document.getElementById('{modal_id}').showModal()")
    return Button(label, attrs=attrs, **button_kwargs)


# --------------------------------------------------------------------------- #
# Navigation patterns
# --------------------------------------------------------------------------- #


def Nav(
    brand: str,
    links: Sequence[Any],
    *,
    brand_href: str = "/",
    aria_label: str = "Main",
) -> SafeString:
    """Links are ``(label, href)`` or ``(label, href, active)`` tuples."""
    items = []
    for link in links:
        label, href = str(link[0]), str(link[1])
        active = len(link) > 2 and bool(link[2])
        current = ' aria-current="page"' if active else ""
        items.append(
            f'<li><a class="ss-nav__link" href="{esc(href)}"{current}>{esc(label)}</a></li>'
        )
    return SafeString(
        f'<header class="ss-nav"><a class="ss-nav__brand" href="{esc(brand_href)}">'
        f'<span class="ss-nav__mark" aria-hidden="true"></span>{esc(brand)}</a>'
        f'<nav aria-label="{esc(aria_label)}"><ul class="ss-nav__links">'
        f"{''.join(items)}</ul></nav></header>"
    )


def Breadcrumb(items: Sequence[Any], *, aria_label: str = "Breadcrumb") -> SafeString:
    """Items are ``(label, href)``; the last (or href=None) is the current page."""
    rendered = []
    for index, item in enumerate(items):
        label = str(item[0])
        href = item[1] if len(item) > 1 else None
        is_last = index == len(items) - 1
        if href and not is_last:
            rendered.append(f'<li><a href="{esc(href)}">{esc(label)}</a></li>')
        else:
            rendered.append(f'<li aria-current="page">{esc(label)}</li>')
    return SafeString(
        f'<nav class="ss-breadcrumb" aria-label="{esc(aria_label)}">'
        f"<ol>{''.join(rendered)}</ol></nav>"
    )


def _page_window(page: int, total_pages: int, window: int) -> list[int | None]:
    pages: set[int] = {1, total_pages}
    pages.update(range(max(1, page - window), min(total_pages, page + window) + 1))
    ordered = sorted(pages)
    result: list[int | None] = []
    previous = 0
    for number in ordered:
        if previous and number - previous > 1:
            result.append(None)  # ellipsis
        result.append(number)
        previous = number
    return result


def Pagination(
    page: int,
    total_pages: int,
    *,
    url_for: Callable[[int], str] | None = None,
    url_template: str = "?page={page}",
    window: int = 2,
    aria_label: str = "Pagination",
) -> SafeString:
    if total_pages < 1:
        raise ValueError("total_pages must be >= 1")
    if not 1 <= page <= total_pages:
        raise ValueError(f"page must be within 1..{total_pages}, got {page}")
    make_url = url_for or (lambda number: url_template.format(page=number))
    items: list[str] = []
    if page > 1:
        items.append(
            f'<li><a href="{esc(make_url(page - 1))}" rel="prev" '
            'aria-label="Previous page">&lsaquo;</a></li>'
        )
    else:
        items.append(
            '<li><span aria-disabled="true" aria-label="Previous page">&lsaquo;</span></li>'
        )
    for number in _page_window(page, total_pages, window):
        if number is None:
            items.append('<li><span aria-hidden="true">&hellip;</span></li>')
        elif number == page:
            items.append(
                f'<li><a href="{esc(make_url(number))}" aria-current="page" '
                f'aria-label="Page {number}, current page">{number}</a></li>'
            )
        else:
            items.append(
                f'<li><a href="{esc(make_url(number))}" aria-label="Page {number}">'
                f"{number}</a></li>"
            )
    if page < total_pages:
        items.append(
            f'<li><a href="{esc(make_url(page + 1))}" rel="next" '
            'aria-label="Next page">&rsaquo;</a></li>'
        )
    else:
        items.append('<li><span aria-disabled="true" aria-label="Next page">&rsaquo;</span></li>')
    return SafeString(
        f'<nav class="ss-pagination" aria-label="{esc(aria_label)}"><ul>{"".join(items)}</ul></nav>'
    )


def Tabs(
    id: str,
    tabs: Sequence[tuple[str, Child]],
    *,
    active: int = 0,
    aria_label: str = "Tabs",
) -> SafeString:
    """ARIA tabs pattern; pair with :func:`tabs_script` for keyboard support."""
    if not re.match(r"^[A-Za-z][\w-]*$", id):
        raise ValueError(f"tabs id must be a simple HTML id, got {id!r}")
    if not tabs:
        raise ValueError("tabs must not be empty")
    if not 0 <= active < len(tabs):
        raise ValueError(f"active must be within 0..{len(tabs) - 1}, got {active}")
    buttons: list[str] = []
    panels: list[str] = []
    for index, (label, content) in enumerate(tabs):
        selected = index == active
        buttons.append(
            f'<button type="button" role="tab" class="ss-tabs__tab" '
            f'id="{esc(id)}-tab-{index}" aria-selected="{"true" if selected else "false"}" '
            f'aria-controls="{esc(id)}-panel-{index}" tabindex="{"0" if selected else "-1"}">'
            f"{esc(label)}</button>"
        )
        hidden = "" if selected else " hidden"
        panels.append(
            f'<div role="tabpanel" class="ss-tabs__panel" id="{esc(id)}-panel-{index}" '
            f'aria-labelledby="{esc(id)}-tab-{index}" tabindex="0"{hidden}>'
            f"{_children(content)}</div>"
        )
    return SafeString(
        f'<div class="ss-tabs" data-ss-tabs><div role="tablist" class="ss-tabs__list" '
        f'aria-label="{esc(aria_label)}">{"".join(buttons)}</div>{"".join(panels)}</div>'
    )


def tabs_script() -> SafeString:
    """Small progressive-enhancement script: click + arrow-key tab switching."""
    return SafeString(
        """<script>
document.querySelectorAll("[data-ss-tabs]").forEach((root) => {
  const tabs = Array.from(root.querySelectorAll('[role="tab"]'));
  const select = (tab, focus) => {
    tabs.forEach((item) => {
      const selected = item === tab;
      item.setAttribute("aria-selected", String(selected));
      item.tabIndex = selected ? 0 : -1;
      document.getElementById(item.getAttribute("aria-controls")).hidden = !selected;
    });
    if (focus) tab.focus();
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => select(tab, false));
    tab.addEventListener("keydown", (event) => {
      let next = null;
      if (event.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
      if (event.key === "ArrowLeft") next = tabs[(index - 1 + tabs.length) % tabs.length];
      if (event.key === "Home") next = tabs[0];
      if (event.key === "End") next = tabs[tabs.length - 1];
      if (next) { event.preventDefault(); select(next, true); }
    });
  });
});
</script>"""
    )
