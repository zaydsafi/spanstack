"""Spanstack Chat: DM/group conversations and messaging.

Messages with edit history and soft delete, per-member read receipts,
TTL typing indicators, reactions and member-only search. Realtime is
a callback interface using spanstack-realtime channel naming
(``private-chat.{id}``); see :func:`make_realtime_hook`.
"""

from spanstack_chat.core import (
    ChatError,
    ChatEvent,
    ChatPermissionError,
    ChatService,
    Conversation,
    ConversationKind,
    EditRecord,
    MemberRole,
    Message,
    MessageReaction,
    NotMemberError,
    UnknownConversationError,
    UnknownMessageError,
    channel_for,
    make_realtime_hook,
)

__version__ = "0.23.0-alpha"

__all__ = [
    "ChatError",
    "ChatEvent",
    "ChatPermissionError",
    "ChatService",
    "Conversation",
    "ConversationKind",
    "EditRecord",
    "MemberRole",
    "Message",
    "MessageReaction",
    "NotMemberError",
    "UnknownConversationError",
    "UnknownMessageError",
    "__version__",
    "channel_for",
    "make_realtime_hook",
]
