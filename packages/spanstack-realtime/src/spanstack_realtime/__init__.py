"""Spanstack Realtime: public/private/presence channel pub/sub.

In-memory broker plus WebSocket/SSE transport helpers that integrate
duck-typed with spanstack-core ``Application`` / spanstack-http, or run
standalone as :class:`RealtimeASGIApp`. JS client: ``@spanstack/realtime``.
"""

from spanstack_realtime.asgi import (
    RealtimeASGIApp,
    RealtimeSession,
    format_sse_frame,
    make_websocket_handler,
    mount,
    sse_events,
)
from spanstack_realtime.core import (
    PRESENCE_MEMBER_ADDED,
    PRESENCE_MEMBER_REMOVED,
    PRESENCE_SUBSCRIPTION_SUCCEEDED,
    AuthorizationError,
    ChannelKind,
    InMemoryBroker,
    Message,
    RealtimeError,
    Subscription,
    parse_channel,
    validate_channel_name,
)

__version__ = "0.22.0-alpha"

__all__ = [
    "PRESENCE_MEMBER_ADDED",
    "PRESENCE_MEMBER_REMOVED",
    "PRESENCE_SUBSCRIPTION_SUCCEEDED",
    "AuthorizationError",
    "ChannelKind",
    "InMemoryBroker",
    "Message",
    "RealtimeASGIApp",
    "RealtimeError",
    "RealtimeSession",
    "Subscription",
    "__version__",
    "format_sse_frame",
    "make_websocket_handler",
    "mount",
    "parse_channel",
    "sse_events",
    "validate_channel_name",
]
