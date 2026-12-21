# Spanstack routing: decorator registration, typed path parameters, groups,
# resource/controller routes, URL generation.
from spanstack_routing.controllers import (
    WEB_RESOURCE_ACTIONS,
    ApiController,
    Controller,
    action,
    controller_middleware,
)
from spanstack_routing.router import Route, RouteMiddleware, Router, WebSocketRoute, coerce_response

__version__ = "0.23.0-alpha"

__all__ = [
    "WEB_RESOURCE_ACTIONS",
    "ApiController",
    "Controller",
    "Route",
    "RouteMiddleware",
    "Router",
    "WebSocketRoute",
    "__version__",
    "action",
    "coerce_response",
    "controller_middleware",
]
