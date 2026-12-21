# Spanstack Chat: DM + group conversations, messages with edit/delete,
# read receipts, typing indicators, reactions and member-only search.
#
#   chat = ChatService(on_event=make_realtime_hook(broker))
#   dm = chat.create_dm("ada", "bob")
#   msg = chat.send_message("ada", dm.id, "hello")
#   chat.mark_read("bob", dm.id)
#   chat.unread_count("bob", dm.id)  # 0
#
# Stdlib-only and process-local. Realtime is a callback interface:
# on_event(channel, event, data) with spanstack-realtime channel
# naming ("private-chat.{id}"), so a realtime broker plugs in via
# make_realtime_hook() with no hard dependency. Non-members can
# neither read nor post: every conversation-scoped call checks.
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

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
    "channel_for",
    "make_realtime_hook",
]

UserId = Hashable
ConversationId = Hashable
MessageId = Hashable

MAX_BODY_LENGTH = 10_000
DEFAULT_TYPING_TTL = 5.0


class ChatError(Exception):
    """Base error for chat misuse."""


class ChatPermissionError(ChatError, PermissionError):
    """The user may not perform this action in this conversation."""


class NotMemberError(ChatPermissionError):
    """The user is not a member of the conversation."""


class UnknownConversationError(ChatError):
    """No conversation with that id."""


class UnknownMessageError(ChatError):
    """No message with that id."""


class ConversationKind(StrEnum):
    DM = "dm"
    GROUP = "group"


class MemberRole(StrEnum):
    OWNER = "owner"
    MEMBER = "member"


@dataclass(frozen=True)
class Conversation:
    """Snapshot of a conversation; mutate via ChatService only."""

    id: ConversationId
    kind: ConversationKind
    title: str = ""
    created_by: UserId | None = None
    created_at: float = 0.0
    members: tuple[UserId, ...] = ()
    roles: Mapping[UserId, MemberRole] = field(default_factory=dict)
    last_message_at: float | None = None

    @property
    def channel(self) -> str:
        """spanstack-realtime channel name for this conversation."""
        return channel_for(self.id)

    def role_of(self, user_id: UserId) -> MemberRole | None:
        return self.roles.get(user_id)

    def is_member(self, user_id: UserId) -> bool:
        return user_id in self.roles


@dataclass(frozen=True)
class EditRecord:
    body: str  # the body before this edit
    edited_at: float


@dataclass(frozen=True)
class Message:
    """Snapshot of a message. Soft-deleted messages expose no body."""

    id: MessageId
    conversation_id: ConversationId
    sender_id: UserId
    body: str = ""
    created_at: float = 0.0
    edited: bool = False
    edited_at: float | None = None
    deleted: bool = False
    edit_history: tuple[EditRecord, ...] = ()
    # Internal monotonic sequence: ordering, read receipts, cursors.
    seq: int = field(default=0, repr=False, compare=False)


@dataclass(frozen=True)
class MessageReaction:
    user_id: UserId
    message_id: MessageId
    reaction: str
    created_at: float = 0.0


@dataclass(frozen=True)
class ChatEvent:
    channel: str
    event: str
    data: dict[str, Any]


def channel_for(conversation_id: ConversationId) -> str:
    """Realtime channel name, matching spanstack-realtime conventions
    (``private-`` prefix => the broker's authorize callback gates it;
    authorize members of conversation ``{id}``)."""
    return f"private-chat.{conversation_id}"


def make_realtime_hook(broker: Any) -> Callable[[str, str, Any], Any]:
    """Adapt a spanstack-realtime broker (duck-typed: anything with
    ``broadcast(event, data, channel=...)``) to the ``on_event``
    callback ChatService expects."""

    def hook(channel: str, event: str, data: Any) -> Any:
        return broker.broadcast(event, data, channel=channel)

    return hook


class _Conversation:
    __slots__ = (
        "id",
        "kind",
        "title",
        "created_by",
        "created_at",
        "roles",
        "last_seq",
        "last_message_at",
    )

    def __init__(self, cid, kind, title, created_by, created_at):
        self.id = cid
        self.kind = kind
        self.title = title
        self.created_by = created_by
        self.created_at = created_at
        self.roles: dict[UserId, MemberRole] = {}  # insertion = join order
        self.last_seq = 0
        self.last_message_at: float | None = None


class _Message:
    __slots__ = (
        "id",
        "conversation_id",
        "sender_id",
        "body",
        "created_at",
        "edited_at",
        "deleted",
        "history",
        "seq",
    )

    def __init__(self, mid, cid, sender, body, created_at, seq):
        self.id = mid
        self.conversation_id = cid
        self.sender_id = sender
        self.body = body
        self.created_at = created_at
        self.edited_at: float | None = None
        self.deleted = False
        self.history: list[EditRecord] = []
        self.seq = seq


class ChatService:
    """In-memory chat service.

    ``on_event(channel, event, data)`` is called synchronously after
    each mutation (message.created/edited/deleted, typing.started/
    stopped, reaction.added/removed, member.added/removed,
    conversation.created, read.updated). Callback exceptions
    propagate to the caller; the mutation has already been applied.
    ``clock`` is injectable (typing TTL, timestamps).
    """

    def __init__(
        self,
        *,
        on_event: Callable[[str, str, dict[str, Any]], Any] | None = None,
        clock: Callable[[], float] = time.time,
        typing_ttl: float = DEFAULT_TYPING_TTL,
    ) -> None:
        if typing_ttl <= 0:
            raise ChatError("typing_ttl must be positive")
        self._on_event = on_event
        self._clock = clock
        self._typing_ttl = float(typing_ttl)
        self._lock = threading.RLock()
        self._conversations: dict[ConversationId, _Conversation] = {}
        self._messages: dict[MessageId, _Message] = {}
        self._by_conversation: dict[ConversationId, list[_Message]] = {}
        self._dm_index: dict[frozenset, ConversationId] = {}
        self._last_read: dict[ConversationId, dict[UserId, int]] = {}
        self._typing: dict[ConversationId, dict[UserId, float]] = {}
        self._reactions: dict[MessageId, dict[tuple[UserId, str], MessageReaction]] = {}
        self._seq = 0
        self._conv_seq = 0
        self.events: list[ChatEvent] = []  # recorded when no on_event set

    # -- plumbing -------------------------------------------------------
    def _emit(self, conversation_id: ConversationId, event: str, data: dict[str, Any]) -> None:
        channel = channel_for(conversation_id)
        payload = {"conversation_id": conversation_id, **data}
        if self._on_event is not None:
            self._on_event(channel, event, payload)
        else:
            self.events.append(ChatEvent(channel=channel, event=event, data=payload))

    def _conversation(self, conversation_id: ConversationId) -> _Conversation:
        conv = self._conversations.get(conversation_id)
        if conv is None:
            raise UnknownConversationError(f"unknown conversation: {conversation_id!r}")
        return conv

    def _require_member(self, user_id: UserId, conversation_id: ConversationId) -> _Conversation:
        conv = self._conversation(conversation_id)
        if user_id not in conv.roles:
            raise NotMemberError(f"{user_id!r} is not a member of {conversation_id!r}")
        return conv

    def _require_owner(self, user_id: UserId, conversation_id: ConversationId) -> _Conversation:
        conv = self._require_member(user_id, conversation_id)
        if conv.roles[user_id] is not MemberRole.OWNER:
            raise ChatPermissionError("only a conversation owner may do this")
        return conv

    def _message(self, message_id: MessageId) -> _Message:
        msg = self._messages.get(message_id)
        if msg is None:
            raise UnknownMessageError(f"unknown message: {message_id!r}")
        return msg

    @staticmethod
    def _snapshot_conv(conv: _Conversation) -> Conversation:
        return Conversation(
            id=conv.id,
            kind=conv.kind,
            title=conv.title,
            created_by=conv.created_by,
            created_at=conv.created_at,
            members=tuple(conv.roles),
            roles=MappingProxyType(dict(conv.roles)),
            last_message_at=conv.last_message_at,
        )

    @staticmethod
    def _snapshot_msg(msg: _Message) -> Message:
        return Message(
            id=msg.id,
            conversation_id=msg.conversation_id,
            sender_id=msg.sender_id,
            body="" if msg.deleted else msg.body,
            created_at=msg.created_at,
            edited=msg.edited_at is not None and not msg.deleted,
            edited_at=None if msg.deleted else msg.edited_at,
            deleted=msg.deleted,
            edit_history=() if msg.deleted else tuple(msg.history),
            seq=msg.seq,
        )

    # -- conversations ----------------------------------------------------
    def create_dm(self, user_a: UserId, user_b: UserId) -> Conversation:
        """Direct-message conversation; idempotent per unordered pair."""
        with self._lock:
            if user_a == user_b:
                raise ChatError("cannot open a DM with yourself")
            key = frozenset((user_a, user_b))
            existing = self._dm_index.get(key)
            if existing is not None and existing in self._conversations:
                return self._snapshot_conv(self._conversations[existing])
            conv = self._new_conversation(ConversationKind.DM, "", user_a)
            conv.roles[user_a] = MemberRole.MEMBER
            conv.roles[user_b] = MemberRole.MEMBER
            self._dm_index[key] = conv.id
            self._emit(conv.id, "conversation.created", {"kind": "dm", "members": [user_a, user_b]})
            return self._snapshot_conv(conv)

    def create_group(
        self,
        creator_id: UserId,
        member_ids: Iterable[UserId] = (),
        *,
        title: str = "",
    ) -> Conversation:
        """Group conversation; the creator is its first owner."""
        with self._lock:
            conv = self._new_conversation(ConversationKind.GROUP, title, creator_id)
            conv.roles[creator_id] = MemberRole.OWNER
            for member in member_ids:
                conv.roles.setdefault(member, MemberRole.MEMBER)
            self._emit(
                conv.id,
                "conversation.created",
                {"kind": "group", "title": title, "members": list(conv.roles)},
            )
            return self._snapshot_conv(conv)

    def _new_conversation(self, kind, title, creator) -> _Conversation:
        self._conv_seq += 1
        conv = _Conversation(f"chat-{self._conv_seq}", kind, title, creator, self._clock())
        self._conversations[conv.id] = conv
        self._by_conversation[conv.id] = []
        self._last_read[conv.id] = {}
        self._typing[conv.id] = {}
        return conv

    def get_conversation(
        self, conversation_id: ConversationId, *, user_id: UserId | None = None
    ) -> Conversation:
        """Fetch a conversation; with *user_id*, membership is enforced."""
        with self._lock:
            conv = (
                self._require_member(user_id, conversation_id)
                if user_id is not None
                else self._conversation(conversation_id)
            )
            return self._snapshot_conv(conv)

    def list_conversations(self, user_id: UserId) -> list[Conversation]:
        """The user's conversations, most recent activity first."""
        with self._lock:
            convs = [c for c in self._conversations.values() if user_id in c.roles]
            convs.sort(key=lambda c: (c.last_message_at or c.created_at, str(c.id)), reverse=True)
            return [self._snapshot_conv(c) for c in convs]

    def is_member(self, user_id: UserId, conversation_id: ConversationId) -> bool:
        with self._lock:
            conv = self._conversations.get(conversation_id)
            return conv is not None and user_id in conv.roles

    def members(self, user_id: UserId, conversation_id: ConversationId) -> list[UserId]:
        with self._lock:
            return list(self._require_member(user_id, conversation_id).roles)

    def role_of(self, user_id: UserId, conversation_id: ConversationId) -> MemberRole:
        with self._lock:
            return self._require_member(user_id, conversation_id).roles[user_id]

    # -- membership ---------------------------------------------------------
    def add_member(
        self, actor_id: UserId, conversation_id: ConversationId, user_id: UserId
    ) -> Conversation:
        """Add a member to a group (owner only; DMs are fixed pairs)."""
        with self._lock:
            conv = self._require_owner(actor_id, conversation_id)
            if conv.kind is ConversationKind.DM:
                raise ChatError("members cannot be added to a DM")
            if user_id not in conv.roles:
                conv.roles[user_id] = MemberRole.MEMBER
                # New members start caught-up: history is readable, but
                # does not count as unread.
                self._last_read[conv.id][user_id] = conv.last_seq
                self._emit(conv.id, "member.added", {"user_id": user_id, "actor_id": actor_id})
            return self._snapshot_conv(conv)

    def remove_member(
        self, actor_id: UserId, conversation_id: ConversationId, user_id: UserId
    ) -> Conversation:
        """Remove a member (owner), or leave (actor removes themselves).

        If the last owner leaves, ownership passes to the
        longest-standing remaining member. Removing the final member
        deletes the conversation.
        """
        with self._lock:
            conv = self._require_member(actor_id, conversation_id)
            if user_id not in conv.roles:
                raise NotMemberError(f"{user_id!r} is not a member")
            if actor_id != user_id:
                self._require_owner(actor_id, conversation_id)
                if conv.kind is ConversationKind.DM:
                    raise ChatError("members cannot be removed from a DM; leave instead")
            del conv.roles[user_id]
            self._last_read[conv.id].pop(user_id, None)
            self._typing[conv.id].pop(user_id, None)
            if (
                conv.roles
                and MemberRole.OWNER not in conv.roles.values()
                and conv.kind is ConversationKind.GROUP
            ):
                conv.roles[next(iter(conv.roles))] = MemberRole.OWNER
            self._emit(conv.id, "member.removed", {"user_id": user_id, "actor_id": actor_id})
            snapshot = self._snapshot_conv(conv)
            if not conv.roles:
                self._drop_conversation(conv)
            return snapshot

    def leave(self, user_id: UserId, conversation_id: ConversationId) -> Conversation:
        return self.remove_member(user_id, conversation_id, user_id)

    def _drop_conversation(self, conv: _Conversation) -> None:
        for msg in self._by_conversation.pop(conv.id, []):
            self._messages.pop(msg.id, None)
            self._reactions.pop(msg.id, None)
        self._conversations.pop(conv.id, None)
        self._last_read.pop(conv.id, None)
        self._typing.pop(conv.id, None)
        for key, cid in list(self._dm_index.items()):
            if cid == conv.id:
                del self._dm_index[key]

    def set_role(
        self,
        actor_id: UserId,
        conversation_id: ConversationId,
        user_id: UserId,
        role: MemberRole | str,
    ) -> Conversation:
        """Promote/demote a group member (owner only). The last owner
        cannot be demoted."""
        with self._lock:
            conv = self._require_owner(actor_id, conversation_id)
            if conv.kind is ConversationKind.DM:
                raise ChatError("DM members have no roles to change")
            if user_id not in conv.roles:
                raise NotMemberError(f"{user_id!r} is not a member")
            try:
                new_role = MemberRole(role)
            except ValueError:
                raise ChatError(f"unknown role: {role!r}") from None
            owners = [u for u, r in conv.roles.items() if r is MemberRole.OWNER]
            if new_role is MemberRole.MEMBER and owners == [user_id]:
                raise ChatError("the last owner cannot be demoted")
            conv.roles[user_id] = new_role
            return self._snapshot_conv(conv)

    # -- messages -------------------------------------------------------------
    @staticmethod
    def _validate_body(body: str) -> str:
        if not isinstance(body, str) or not body.strip():
            raise ChatError("message body must be a non-empty string")
        if len(body) > MAX_BODY_LENGTH:
            raise ChatError(f"message body exceeds {MAX_BODY_LENGTH} characters")
        return body

    def send_message(
        self, sender_id: UserId, conversation_id: ConversationId, body: str
    ) -> Message:
        with self._lock:
            conv = self._require_member(sender_id, conversation_id)
            self._validate_body(body)
            self._seq += 1
            msg = _Message(f"msg-{self._seq}", conv.id, sender_id, body, self._clock(), self._seq)
            self._messages[msg.id] = msg
            self._by_conversation[conv.id].append(msg)
            conv.last_seq = msg.seq
            conv.last_message_at = msg.created_at
            self._last_read[conv.id][sender_id] = msg.seq
            self._typing[conv.id].pop(sender_id, None)
            snapshot = self._snapshot_msg(msg)
            self._emit(
                conv.id,
                "message.created",
                {"message_id": msg.id, "sender_id": sender_id, "body": body},
            )
            return snapshot

    def get_message(self, user_id: UserId, message_id: MessageId) -> Message:
        with self._lock:
            msg = self._message(message_id)
            self._require_member(user_id, msg.conversation_id)
            return self._snapshot_msg(msg)

    def list_messages(
        self,
        user_id: UserId,
        conversation_id: ConversationId,
        *,
        limit: int = 50,
        before_id: MessageId | None = None,
    ) -> list[Message]:
        """Latest *limit* messages, chronological. Page backwards with
        ``before_id=<oldest id of the previous page>``."""
        if limit < 1:
            raise ChatError("limit must be >= 1")
        with self._lock:
            conv = self._require_member(user_id, conversation_id)
            msgs = self._by_conversation[conv.id]
            if before_id is not None:
                bound = self._message(before_id)
                if bound.conversation_id != conv.id:
                    raise ChatError("before_id belongs to another conversation")
                msgs = [m for m in msgs if m.seq < bound.seq]
            return [self._snapshot_msg(m) for m in msgs[-limit:]]

    def edit_message(self, user_id: UserId, message_id: MessageId, body: str) -> Message:
        """Edit own message; prior bodies stay in ``edit_history``."""
        with self._lock:
            msg = self._message(message_id)
            self._require_member(user_id, msg.conversation_id)
            if msg.sender_id != user_id:
                raise ChatPermissionError("only the sender may edit a message")
            if msg.deleted:
                raise ChatError("a deleted message cannot be edited")
            self._validate_body(body)
            msg.history.append(EditRecord(body=msg.body, edited_at=self._clock()))
            msg.body = body
            msg.edited_at = msg.history[-1].edited_at
            snapshot = self._snapshot_msg(msg)
            self._emit(
                msg.conversation_id,
                "message.edited",
                {"message_id": msg.id, "sender_id": user_id, "body": body},
            )
            return snapshot

    def delete_message(self, user_id: UserId, message_id: MessageId) -> Message:
        """Soft-delete: sender, or a group owner moderating. The record
        remains (``deleted=True``, body/history hidden)."""
        with self._lock:
            msg = self._message(message_id)
            conv = self._require_member(user_id, msg.conversation_id)
            if msg.sender_id != user_id and conv.roles[user_id] is not MemberRole.OWNER:
                raise ChatPermissionError("only the sender or an owner may delete a message")
            if not msg.deleted:
                msg.deleted = True
                self._reactions.pop(msg.id, None)
                self._emit(
                    msg.conversation_id,
                    "message.deleted",
                    {"message_id": msg.id, "actor_id": user_id},
                )
            return self._snapshot_msg(msg)

    # -- read receipts ----------------------------------------------------------
    def mark_read(
        self,
        user_id: UserId,
        conversation_id: ConversationId,
        message_id: MessageId | None = None,
    ) -> int:
        """Mark read up to *message_id* (default: latest). Returns the
        remaining unread count. Read markers never move backwards."""
        with self._lock:
            conv = self._require_member(user_id, conversation_id)
            target = conv.last_seq
            if message_id is not None:
                msg = self._message(message_id)
                if msg.conversation_id != conv.id:
                    raise ChatError("message_id belongs to another conversation")
                target = msg.seq
            current = self._last_read[conv.id].get(user_id, 0)
            if target > current:
                self._last_read[conv.id][user_id] = target
                self._emit(conv.id, "read.updated", {"user_id": user_id, "last_read_seq": target})
            return self.unread_count(user_id, conversation_id)

    def unread_count(self, user_id: UserId, conversation_id: ConversationId) -> int:
        """Messages from others after the user's read marker (deleted
        messages do not count)."""
        with self._lock:
            conv = self._require_member(user_id, conversation_id)
            marker = self._last_read[conv.id].get(user_id, 0)
            return sum(
                1
                for m in self._by_conversation[conv.id]
                if m.seq > marker and m.sender_id != user_id and not m.deleted
            )

    def total_unread(self, user_id: UserId) -> int:
        with self._lock:
            return sum(self.unread_count(user_id, c.id) for c in self.list_conversations(user_id))

    def read_receipts(
        self, user_id: UserId, conversation_id: ConversationId
    ) -> dict[UserId, MessageId | None]:
        """Per-member last-read message id (``None`` = read nothing)."""
        with self._lock:
            conv = self._require_member(user_id, conversation_id)
            by_seq = {m.seq: m.id for m in self._by_conversation[conv.id]}
            return {
                member: by_seq.get(self._last_read[conv.id].get(member, 0)) for member in conv.roles
            }

    def message_read_by(self, user_id: UserId, message_id: MessageId) -> list[UserId]:
        """Members (excluding the sender) whose marker covers the message."""
        with self._lock:
            msg = self._message(message_id)
            conv = self._require_member(user_id, msg.conversation_id)
            return [
                member
                for member in conv.roles
                if member != msg.sender_id and self._last_read[conv.id].get(member, 0) >= msg.seq
            ]

    # -- typing -------------------------------------------------------------------
    def set_typing(
        self, user_id: UserId, conversation_id: ConversationId, typing: bool = True
    ) -> None:
        """Refresh/clear the typing indicator (expires after the TTL)."""
        with self._lock:
            conv = self._require_member(user_id, conversation_id)
            was = user_id in self._live_typing(conv.id)
            if typing:
                self._typing[conv.id][user_id] = self._clock() + self._typing_ttl
                if not was:
                    self._emit(conv.id, "typing.started", {"user_id": user_id})
            elif self._typing[conv.id].pop(user_id, None) is not None and was:
                self._emit(conv.id, "typing.stopped", {"user_id": user_id})

    def stop_typing(self, user_id: UserId, conversation_id: ConversationId) -> None:
        self.set_typing(user_id, conversation_id, False)

    def _live_typing(self, conversation_id: ConversationId) -> dict[UserId, float]:
        now = self._clock()
        live = {u: exp for u, exp in self._typing[conversation_id].items() if exp > now}
        self._typing[conversation_id] = live
        return live

    def typing_users(self, user_id: UserId, conversation_id: ConversationId) -> list[UserId]:
        """Currently-typing members other than *user_id* (TTL-expired
        indicators are dropped)."""
        with self._lock:
            conv = self._require_member(user_id, conversation_id)
            return [u for u in self._live_typing(conv.id) if u != user_id]

    # -- reactions ------------------------------------------------------------------
    def react(
        self, user_id: UserId, message_id: MessageId, reaction: str
    ) -> MessageReaction | None:
        """Toggle a reaction (emoji or short name). A user may hold
        several distinct reactions on one message; repeating one
        removes it (returns ``None``)."""
        with self._lock:
            msg = self._message(message_id)
            self._require_member(user_id, msg.conversation_id)
            if msg.deleted:
                raise ChatError("cannot react to a deleted message")
            name = reaction.strip() if isinstance(reaction, str) else ""
            if not name or len(name) > 32:
                raise ChatError("reaction must be a short non-empty string")
            per_message = self._reactions.setdefault(msg.id, {})
            key = (user_id, name)
            if key in per_message:
                del per_message[key]
                self._emit(
                    msg.conversation_id,
                    "reaction.removed",
                    {"message_id": msg.id, "user_id": user_id, "reaction": name},
                )
                return None
            record = MessageReaction(
                user_id=user_id, message_id=msg.id, reaction=name, created_at=self._clock()
            )
            per_message[key] = record
            self._emit(
                msg.conversation_id,
                "reaction.added",
                {"message_id": msg.id, "user_id": user_id, "reaction": name},
            )
            return record

    toggle_reaction = react

    def reactions(self, user_id: UserId, message_id: MessageId) -> list[MessageReaction]:
        with self._lock:
            msg = self._message(message_id)
            self._require_member(user_id, msg.conversation_id)
            return list(self._reactions.get(msg.id, {}).values())

    def reaction_counts(self, user_id: UserId, message_id: MessageId) -> dict[str, int]:
        with self._lock:
            counts: dict[str, int] = {}
            for record in self.reactions(user_id, message_id):
                counts[record.reaction] = counts.get(record.reaction, 0) + 1
            return counts

    def user_reactions(self, user_id: UserId, message_id: MessageId) -> list[str]:
        with self._lock:
            return [r.reaction for r in self.reactions(user_id, message_id) if r.user_id == user_id]

    # -- search -----------------------------------------------------------------------
    def search_messages(
        self,
        user_id: UserId,
        query: str,
        *,
        conversation_id: ConversationId | None = None,
        limit: int = 50,
    ) -> list[Message]:
        """Case-insensitive substring search over conversations the user
        belongs to (or one named conversation — membership enforced).
        Deleted messages never match. Newest first."""
        if limit < 1:
            raise ChatError("limit must be >= 1")
        needle = query.strip().lower() if isinstance(query, str) else ""
        if not needle:
            return []
        with self._lock:
            if conversation_id is not None:
                conv_ids = [self._require_member(user_id, conversation_id).id]
            else:
                conv_ids = [c.id for c in self._conversations.values() if user_id in c.roles]
            hits = [
                m
                for cid in conv_ids
                for m in self._by_conversation[cid]
                if not m.deleted and needle in m.body.lower()
            ]
            hits.sort(key=lambda m: m.seq, reverse=True)
            return [self._snapshot_msg(m) for m in hits[:limit]]
