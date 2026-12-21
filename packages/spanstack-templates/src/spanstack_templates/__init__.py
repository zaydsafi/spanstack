# Spanstack templates: safe Jinja-like templating, autoescape by default.
from spanstack_templates.engine import (
    Environment,
    Template,
    TemplateError,
    TemplateNotFound,
    TemplateRenderError,
    TemplateSyntaxError,
)
from spanstack_templates.filters import FILTERS, Markup, escape

__version__ = "0.19.0-alpha"

__all__ = [
    "FILTERS",
    "Environment",
    "Markup",
    "Template",
    "TemplateError",
    "TemplateNotFound",
    "TemplateRenderError",
    "TemplateSyntaxError",
    "__version__",
    "escape",
]
