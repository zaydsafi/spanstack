"""Spanstack Visual Development (Milestone 8): document model, component
library, themes/tokens, code generation and the workspace service
behind the Studio visual builder.

Custom-component instances are nodes of type ``"custom:<id>"``.
The html code-generation target is runnable; framework targets are
generated-structural (see docs/visual-builder.md).
"""

from spanstack_visual.codegen import STYLINGS, TARGETS, generate, write_generated
from spanstack_visual.components import (
    COMPONENTS,
    expand_custom,
    get_block,
    get_component,
    instantiate_custom,
    list_blocks,
    list_components,
    make_node,
)
from spanstack_visual.errors import VisualError
from spanstack_visual.model import (
    SCHEMA_VERSION,
    DocumentHistory,
    apply_patch,
    blank_page,
    export_json,
    find_node,
    import_json,
    make_snapshot,
    migrate_project,
    new_project,
    sanitize_project_id,
    validate_node,
    validate_project,
    validate_theme,
)
from spanstack_visual.sanitize import (
    escape_attr,
    escape_text,
    sanitize_style_value,
    sanitize_styles,
    sanitize_url,
)
from spanstack_visual.service import VisualService
from spanstack_visual.themes import (
    PRESET_THEMES,
    get_preset_theme,
    list_preset_themes,
    theme_to_css_vars,
)

__version__ = "0.22.0-alpha"

__all__ = [
    "COMPONENTS",
    "PRESET_THEMES",
    "SCHEMA_VERSION",
    "STYLINGS",
    "TARGETS",
    "DocumentHistory",
    "VisualError",
    "VisualService",
    "__version__",
    "apply_patch",
    "blank_page",
    "escape_attr",
    "escape_text",
    "expand_custom",
    "export_json",
    "find_node",
    "generate",
    "get_block",
    "get_component",
    "get_preset_theme",
    "import_json",
    "instantiate_custom",
    "list_blocks",
    "list_components",
    "list_preset_themes",
    "make_node",
    "make_snapshot",
    "migrate_project",
    "new_project",
    "sanitize_project_id",
    "sanitize_style_value",
    "sanitize_styles",
    "sanitize_url",
    "theme_to_css_vars",
    "validate_node",
    "validate_project",
    "validate_theme",
    "write_generated",
]
