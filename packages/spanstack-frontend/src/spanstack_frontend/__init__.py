# Spanstack frontend integration (Python side): adapters, config,
# static/SPA serving, dev proxy, styling manager.
# The JS SDKs live in packages/spanstack-frontend/js/ (@spanstack/client,
# @spanstack/auth, @spanstack/react, @spanstack/vue, @spanstack/next, @spanstack/nuxt).
from spanstack_frontend.adapters import (
    ADAPTERS,
    GENERATOR_FRAMEWORKS,
    Detection,
    FrontendAdapter,
    compatibility_matrix,
    detect_adapter,
    detect_frontend,
    detect_package_manager,
    detect_styling,
    get_adapter,
)
from spanstack_frontend.config import (
    FrontendConfig,
    dump_toml,
    find_project_root,
    load_frontend_config,
    load_frontend_configs,
    load_spanstack_toml,
    write_frontend_config,
)
from spanstack_frontend.proxy import DevProxy, dev_proxy
from spanstack_frontend.static import cache_control_for, mount_frontend, resolve_static_file
from spanstack_frontend.styling import (
    STYLING_OPTIONS,
    StylingError,
    StylingOption,
    StylingResult,
    add_styling,
    check_styling,
    get_styling_option,
    list_styling,
    remove_styling,
)

__version__ = "0.16.0-alpha"

__all__ = [
    "ADAPTERS",
    "GENERATOR_FRAMEWORKS",
    "STYLING_OPTIONS",
    "Detection",
    "DevProxy",
    "FrontendAdapter",
    "FrontendConfig",
    "StylingError",
    "StylingOption",
    "StylingResult",
    "__version__",
    "add_styling",
    "cache_control_for",
    "check_styling",
    "compatibility_matrix",
    "detect_adapter",
    "detect_frontend",
    "detect_package_manager",
    "detect_styling",
    "dev_proxy",
    "dump_toml",
    "find_project_root",
    "get_adapter",
    "get_styling_option",
    "list_styling",
    "load_frontend_config",
    "load_frontend_configs",
    "load_spanstack_toml",
    "mount_frontend",
    "remove_styling",
    "resolve_static_file",
    "write_frontend_config",
]
