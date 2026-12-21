# Route guards: authentication/permission/role middleware + policies.
#
# Preferred usage (middleware factories on the service):
#
#     auth = mount_auth(app, db)
#
#     @app.get("/posts", middleware=[auth.require_auth()])
#     async def posts(request):
#         user = current_user(request)
#
#     @app.post("/posts", middleware=[auth.requires_permission("posts.create")])
#     async def create_post(request): ...
#
# API-token abilities are enforced alongside RBAC: a request
# authenticated with an nx_ token must hold the permission as an
# ability (or "*"/"posts.*") *and* the user must hold it via roles.
from __future__ import annotations

import functools
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from spanstack_http import Request, Response

from spanstack_auth.models import User
from spanstack_auth.service import AuthError, AuthService, failure

Next = Callable[[Request], Awaitable[Response]]
RouteMiddleware = Callable[[Request, Next], Awaitable[Response]]


def current_user(request: Request) -> User | None:
    """The authenticated user for this request, or None."""
    user = request.state.get("user")
    if user is not None:
        return user  # type: ignore[return-value]
    service = request.state.get("auth_service")
    if isinstance(service, AuthService):
        return service.authenticate_request(request)
    return None


def _ability_allows(request: Request, permission: str) -> bool:
    abilities = request.state.get("abilities")
    if abilities is None:  # JWT/session auth: RBAC decides alone
        return True
    abilities = list(abilities)
    if permission in abilities or "*" in abilities:
        return True
    resource = permission.split(".", 1)[0]
    return f"{resource}.*" in abilities


def auth_middleware(service: AuthService) -> RouteMiddleware:
    async def middleware(request: Request, nxt: Next) -> Response:
        try:
            service.require_user(request)
        except AuthError as exc:
            return failure(exc)
        return await nxt(request)

    return middleware


def permission_middleware(service: AuthService, permission: str) -> RouteMiddleware:
    async def middleware(request: Request, nxt: Next) -> Response:
        try:
            user = service.require_user(request)
            if not user.has_permission(permission) or not _ability_allows(request, permission):
                raise AuthError(403, f"Missing permission: {permission}")
        except AuthError as exc:
            return failure(exc)
        return await nxt(request)

    return middleware


def role_middleware(service: AuthService, role: str) -> RouteMiddleware:
    async def middleware(request: Request, nxt: Next) -> Response:
        try:
            user = service.require_user(request)
            if not user.has_role(role):
                raise AuthError(403, f"Missing role: {role}")
        except AuthError as exc:
            return failure(exc)
        return await nxt(request)

    return middleware


def require_auth(service: AuthService | None = None) -> Any:
    """``require_auth(auth)`` -> route middleware.

    Bare ``@require_auth`` decorates a handler taking ``request`` and
    relies on an earlier middleware/service having authenticated it
    (request.state["user"] / ["auth_service"]).
    """
    if service is not None:
        return auth_middleware(service)

    def decorator(handler: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(handler)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            request = kwargs.get("request") or next(
                (arg for arg in args if isinstance(arg, Request)), None
            )
            if request is None or current_user(request) is None:
                return failure(AuthError(401, "Unauthenticated"))
            result = handler(*args, **kwargs)
            if inspect.isawaitable(result):
                result = await result
            return result

        return wrapper

    return decorator


def requires_permission(service: AuthService, permission: str) -> RouteMiddleware:
    return permission_middleware(service, permission)


def requires_role(service: AuthService, role: str) -> RouteMiddleware:
    return role_middleware(service, role)


class Policy:
    """Base policy: subclass and override ``can`` (default: deny).

    class PostPolicy(Policy):
        def can(self, user, action, resource=None):
            if action == "view":
                return True
            return resource is not None and resource.author_id == user.id

    PostPolicy().authorize(user, "update", post)  # raises AuthError 403
    """

    def can(self, user: User | None, action: str, resource: Any = None) -> bool:
        return False

    def authorize(self, user: User | None, action: str, resource: Any = None) -> None:
        if user is None:
            raise AuthError(401, "Unauthenticated")
        if not self.can(user, action, resource):
            raise AuthError(403, "This action is unauthorized")


class PermissionPolicy(Policy):
    """Policy backed by RBAC permissions: action -> "resource.action"."""

    def __init__(self, resource: str) -> None:
        self.resource = resource

    def can(self, user: User | None, action: str, resource: Any = None) -> bool:
        return user is not None and user.has_permission(f"{self.resource}.{action}")
