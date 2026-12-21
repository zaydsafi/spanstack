# Spanstack Core: application lifecycle, configuration, DI, logging, errors.
from spanstack_core.application import Application
from spanstack_core.config import PROFILES, Config, profile_defaults
from spanstack_core.container import Container
from spanstack_core.context import get_current_app, get_current_request
from spanstack_core.errors import CircularDependencyError, ConfigurationError, SpanstackError
from spanstack_core.logging import configure_logging, get_logger
from spanstack_core.openapi import docs_html, generate_openapi, generate_typescript_client
from spanstack_core.providers import ServiceProvider

__version__ = "0.22.0-alpha"

__all__ = [
    "Application",
    "CircularDependencyError",
    "Config",
    "ConfigurationError",
    "Container",
    "SpanstackError",
    "PROFILES",
    "ServiceProvider",
    "__version__",
    "configure_logging",
    "docs_html",
    "generate_openapi",
    "generate_typescript_client",
    "get_current_app",
    "get_current_request",
    "get_logger",
    "profile_defaults",
]
