# OPTIONAL ready-made full-stack app templates (opt-in via
# `spanstack new <name> --template <id>`; see docs/templates.md).
from spanstack_cli.app_templates.generator import create_from_template
from spanstack_cli.app_templates.registry import (
    TemplateSpec,
    get_template,
    list_templates,
)

__all__ = ["TemplateSpec", "create_from_template", "get_template", "list_templates"]
