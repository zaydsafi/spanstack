# Service providers (brief §5.1): register services, then boot.
#
# ``register(app)`` runs immediately when the provider is added (bind
# services into the container); ``boot(app)`` runs at application startup
# (all providers registered by then). Both may be sync or async for boot.
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from spanstack_core.application import Application


class ServiceProvider:
    """Base class for service providers."""

    def register(self, app: Application) -> None:
        """Bind services into ``app.container``."""

    def boot(self, app: Application) -> Any:
        """Run at startup; may return an awaitable."""
        return None
