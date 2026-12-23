"""Spanstack UI: accessible server-rendered HTML components with brand CSS."""

from spanstack_ui.components import (
    Alert,
    Badge,
    Breadcrumb,
    Button,
    Card,
    Checkbox,
    Form,
    Input,
    Modal,
    Nav,
    Pagination,
    SafeString,
    Select,
    Table,
    Tabs,
    Textarea,
    esc,
    join_html,
    mark_safe,
    modal_trigger,
    tabs_script,
)
from spanstack_ui.css import BRAND, brand_css, style_tag
from spanstack_ui.showcase import showcase_page, template_helpers

__version__ = "0.25.0-alpha"

__all__ = [
    "BRAND",
    "Alert",
    "Badge",
    "Breadcrumb",
    "Button",
    "Card",
    "Checkbox",
    "Form",
    "Input",
    "Modal",
    "Nav",
    "Pagination",
    "SafeString",
    "Select",
    "Table",
    "Tabs",
    "Textarea",
    "__version__",
    "brand_css",
    "esc",
    "join_html",
    "mark_safe",
    "modal_trigger",
    "showcase_page",
    "style_tag",
    "tabs_script",
    "template_helpers",
]
