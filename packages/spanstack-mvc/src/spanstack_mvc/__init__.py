# Spanstack MVC: validating models, .spans views, controllers, web routing.
from spanstack_mvc.controller import WEB_RESOURCE_ACTIONS, Controller, middleware
from spanstack_mvc.model import Model, parse_rules
from spanstack_mvc.pages import auth_page, default_engine, error_page, welcome_page
from spanstack_mvc.routing import Route, attach_views, register_mvc, register_resource
from spanstack_mvc.view import VIEW_DIRECTIVE, ViewEngine, ViewNotFound, is_view_source

__version__ = "0.24.0-alpha"

__all__ = [
    "VIEW_DIRECTIVE",
    "WEB_RESOURCE_ACTIONS",
    "Controller",
    "Model",
    "Route",
    "ViewEngine",
    "ViewNotFound",
    "__version__",
    "attach_views",
    "auth_page",
    "default_engine",
    "error_page",
    "is_view_source",
    "middleware",
    "parse_rules",
    "register_mvc",
    "register_resource",
    "welcome_page",
]
