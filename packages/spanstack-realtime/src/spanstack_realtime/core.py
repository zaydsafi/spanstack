# Spanstack Realtime core: channel pub/sub over an in-memory broker.
#
# Channels come in three kinds, selected by name prefix (Pusher-style)
# or explicitly via ``kind=``:
#
#   "news"            public   — anyone may subscribe
#   "private-orders"  private  — the authorize callback must approve
#   "presence-room1"  presence — authorize approves AND returns member
#                                info; the broker tracks a roster and
#                                emits presence:member_added/removed
#
# The broker is transport-agnostic: subscribers consume an asyncio
# queue. WebSocket/SSE plumbing lives in spanstack_realtime.asgi.
# Single-process only — there is no cross-process fan-out (no Redis);
# run one broker per process and treat broadcasts as process-local.
from __future__ import annotations

import asyncio
import inspect
import itertools
import time
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "AuthorizationError",
    "ChannelKind",
    "InMemoryBroker",
    "Message",
    "RealtimeError",
    "Subscription",
    "parse_channel",
    "validate_channel_name",
]

MAX_CHANNEL_LENGTH = 200

# Event names the broker itself emits on presence channels. Client
# publishing (when enabled) may not forge these.
PRESENCE_SUBSCRIPTION_SUCCEEDED = "presence:subscription_succeeded"
PRESENCE_MEMBER_ADDED = "presence:member_added"
PRESENCE_MEMBER_REMOVED = "presence:member_removed"
RESERVED_EVENT_PREFIXES = ("presence:", "spanstack:")


class RealtimeError(Exception):
    """Base error for realtime misuse (bad channel names, closed subs)."""


class AuthorizationError(RealtimeError):
    """A private/presence subscription was denied or cannot be authorized."""


class ChannelKind(StrEnum):
    PUBLIC = "public"
    PRIVATE = "private"
    PRESENCE = "presence"


_PREFIXES = (
    ("presence-", ChannelKind.PRESENCE),
    ("private-", ChannelKind.PRIVATE),
)


def validate_channel_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise RealtimeError("channel name must be a non-empty string")
    if len(name) > MAX_CHANNEL_LENGTH:
        raise RealtimeError(f"channel name exceeds {MAX_CHANNEL_LENGTH} characters")
    if any(ch.isspace() or ord(ch) < 0x20 for ch in name):
        raise RealtimeError(f"channel name contains whitespace/control chars: {name!r}")
    return name


def parse_channel(name: str, kind: ChannelKind | str | None = None) -> tuple[ChannelKind, str]:
    """Return ``(kind, base_name)``; kind is inferred from the prefix.

    An explicit ``kind=`` wins over the prefix, but the full name is
    always the channel key, so ``private-orders`` and ``orders`` are
    different channels even when both are private.
    """
    validate_channel_name(name)
    inferred = ChannelKind.PUBLIC
    base = name
    for prefix, prefix_kind in _PREFIXES:
        if name.startswith(prefix):
            inferred = prefix_kind
            base = name[len(prefix) :]
            if not base:
                raise RealtimeError(f"channel name {name!r} has an empty base name")
            break
    if kind is not None:
        return ChannelKind(kind), base
    return inferred, base


@dataclass(frozen=True)
class Message:
    """One published event. ``data`` should be JSON-serializable."""

    channel: str
    event: str
    data: Any = None
    id: int = 0
    timestamp: float = field(default_factory=time.time)

    def to_frame(self) -> dict[str, Any]:
        """Wire frame shared by the WebSocket and SSE transports."""
        return {
            "type": "event",
            "channel": self.channel,
            "event": self.event,
            "data": self.data,
            "id": self.id,
        }


class Subscription:
    """A live subscription: an async iterator of :class:`Message`.

    sub = await broker.subscribe("news")
    async for message in sub:
        ...
    sub.unsubscribe()
    """

    def __init__(
        self,
        broker: InMemoryBroker,
        channel: str,
        kind: ChannelKind,
        user: Any,
        member_info: dict[str, Any] | None,
        queue_size: int,
    ) -> None:
        self.broker = broker
        self.channel = channel
        self.kind = kind
        self.user = user
        self.member_info = member_info
        self.dropped = 0
        self.closed = False
        self._queue: asyncio.Queue[Message | None] = asyncio.Queue(maxsize=queue_size)
        try:
            self._loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            self._loop = None

    @property
    def member_id(self) -> str | None:
        if self.member_info is None:
            return None
        member_id = self.member_info.get("id")
        return None if member_id is None else str(member_id)

    def _put(self, message: Message) -> None:
        try:
            self._queue.put_nowait(message)
        except asyncio.QueueFull:
            # Slow consumer: drop for this subscriber only, never block
            # the publisher or other subscribers.
            self.dropped += 1

    def _deliver(self, message: Message) -> bool:
        if self.closed:
            return False
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                running: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:
                # Publisher on another thread/loop (e.g. dev server HTTP
                # handler): wake the subscriber's loop thread-safely.
                loop.call_soon_threadsafe(self._put, message)
                return True
        before = self.dropped
        self._put(message)
        return self.dropped == before

    async def get(self, timeout: float | None = None) -> Message:
        """Next message; raises TimeoutError / StopAsyncIteration."""
        if timeout is None:
            item = await self._queue.get()
        else:
            item = await asyncio.wait_for(self._queue.get(), timeout)
        if item is None:  # close sentinel
            raise StopAsyncIteration
        return item

    def __aiter__(self) -> AsyncIterator[Message]:
        return self

    async def __anext__(self) -> Message:
        try:
            return await self.get()
        except StopAsyncIteration:
            raise StopAsyncIteration from None

    def unsubscribe(self) -> None:
        self.broker.unsubscribe(self)

    def _close(self) -> None:
        if self.closed:
            return
        self.closed = True
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                running: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:
                loop.call_soon_threadsafe(self._wake)
                return
        self._wake()

    def _wake(self) -> None:
        # Wake a blocked consumer even if the queue is full.
        while True:
            try:
                self._queue.put_nowait(None)
                break
            except asyncio.QueueFull:
                try:
                    self._queue.get_nowait()
                except asyncio.QueueEmpty:  # pragma: no cover - race guard
                    break


AuthorizeCallback = Callable[[str, Any], Any]
"""``authorize(channel, user)`` -> bool | dict | None (sync or async).

For private channels any truthy result approves. For presence, a dict
is the member info shown in the roster (must carry ``id``, or the id
is taken from the user); ``True`` derives member info from the user.
``False``/``None`` denies. Public channels never call it.
"""


def _user_field(user: Any, name: str) -> Any:
    if isinstance(user, dict):
        return user.get(name)
    return getattr(user, name, None)


def _derive_member_info(user: Any) -> dict[str, Any]:
    info: dict[str, Any] = {}
    for name in ("id", "name", "email", "username"):
        value = _user_field(user, name)
        if value is not None:
            info[name] = value
    if "id" not in info and user is not None and not isinstance(user, dict):
        info["id"] = str(user)
    return info


@dataclass
class _PresenceMember:
    info: dict[str, Any]
    connections: int = 0


class InMemoryBroker:
    """Process-local pub/sub broker with presence rosters.

        async def authorize(channel, user):
            return user is not None and channel == f"private-user.{user.id}"

        broker = InMemoryBroker(authorize=authorize)
        sub = await broker.subscribe("private-user.7", user=current_user)
        broker.broadcast("order.shipped", {"id": 42}, channel="private-user.7")

    ``broadcast`` is synchronous (queue ``put_nowait``) so server code
    anywhere in the event-loop thread can publish without awaiting;
    delivery is thread-safe (other threads wake the subscriber loop).
    """

    def __init__(
        self,
        authorize: AuthorizeCallback | None = None,
        *,
        queue_size: int = 100,
    ) -> None:
        if queue_size < 1:
            raise RealtimeError("queue_size must be >= 1")
        self.authorize = authorize
        self.queue_size = queue_size
        self._subscriptions: dict[str, set[Subscription]] = {}
        self._presence: dict[str, dict[str, _PresenceMember]] = {}
        self._ids = itertools.count(1)

    # -- introspection -------------------------------------------------
    def channels(self) -> list[str]:
        return sorted(self._subscriptions)

    def subscriber_count(self, channel: str) -> int:
        return len(self._subscriptions.get(channel, ()))

    def presence_members(self, channel: str) -> list[dict[str, Any]]:
        """Roster for a presence channel: one info dict per member id."""
        members = self._presence.get(channel, {})
        return [dict(member.info) for member in members.values()]

    # -- subscribe / unsubscribe ---------------------------------------
    async def subscribe(
        self,
        channel: str,
        user: Any = None,
        *,
        kind: ChannelKind | str | None = None,
    ) -> Subscription:
        resolved_kind, _base = parse_channel(channel, kind)
        member_info: dict[str, Any] | None = None
        if resolved_kind is not ChannelKind.PUBLIC:
            member_info = await self._authorize(channel, resolved_kind, user)
        subscription = Subscription(
            self, channel, resolved_kind, user, member_info, self.queue_size
        )
        self._subscriptions.setdefault(channel, set()).add(subscription)
        if resolved_kind is ChannelKind.PRESENCE:
            self._presence_join(subscription)
        return subscription

    async def _authorize(self, channel: str, kind: ChannelKind, user: Any) -> dict[str, Any] | None:
        if self.authorize is None:
            raise AuthorizationError(
                f"{kind.value} channel {channel!r} requires an authorize callback"
            )
        result = self.authorize(channel, user)
        if inspect.isawaitable(result):
            result = await result
        if not result:
            raise AuthorizationError(f"not authorized for channel {channel!r}")
        if kind is not ChannelKind.PRESENCE:
            return None
        info = dict(result) if isinstance(result, dict) else _derive_member_info(user)
        if info.get("id") is None:
            fallback = _derive_member_info(user)
            if fallback.get("id") is None:
                raise AuthorizationError(
                    f"presence channel {channel!r} needs a member id "
                    "(return {'id': ...} from authorize or pass a user with an id)"
                )
            info.setdefault("id", fallback["id"])
        return info

    def _presence_join(self, subscription: Subscription) -> None:
        channel = subscription.channel
        member_id = subscription.member_id
        assert member_id is not None and subscription.member_info is not None
        roster = self._presence.setdefault(channel, {})
        member = roster.get(member_id)
        is_new = member is None
        if member is None:
            member = _PresenceMember(info=dict(subscription.member_info))
            roster[member_id] = member
        member.connections += 1
        # The joiner learns the full roster; existing members learn
        # about the joiner (only on their first connection).
        subscription._deliver(
            self._message(
                channel,
                PRESENCE_SUBSCRIPTION_SUCCEEDED,
                {"members": self.presence_members(channel), "member": dict(member.info)},
            )
        )
        if is_new:
            self.broadcast(
                PRESENCE_MEMBER_ADDED,
                {"member": dict(member.info)},
                channel=channel,
                exclude={subscription},
            )

    def unsubscribe(self, subscription: Subscription) -> None:
        channel = subscription.channel
        members = self._subscriptions.get(channel)
        if members is None or subscription not in members:
            subscription._close()
            return
        members.discard(subscription)
        if not members:
            self._subscriptions.pop(channel, None)
        if subscription.kind is ChannelKind.PRESENCE and subscription.member_id is not None:
            self._presence_leave(subscription)
        subscription._close()

    def _presence_leave(self, subscription: Subscription) -> None:
        channel = subscription.channel
        member_id = subscription.member_id
        roster = self._presence.get(channel, {})
        member = roster.get(member_id) if member_id else None
        if member is None or member_id is None:
            return
        member.connections -= 1
        if member.connections > 0:
            return  # same member still connected elsewhere
        del roster[member_id]
        if not roster:
            self._presence.pop(channel, None)
        self.broadcast(
            PRESENCE_MEMBER_REMOVED,
            {"member": dict(member.info)},
            channel=channel,
        )

    def close(self) -> None:
        """Drop every subscription (shutdown / test teardown)."""
        for members in list(self._subscriptions.values()):
            for subscription in list(members):
                subscription._close()
        self._subscriptions.clear()
        self._presence.clear()

    # -- publish ---------------------------------------------------------
    def _message(self, channel: str, event: str, data: Any) -> Message:
        return Message(channel=channel, event=event, data=data, id=next(self._ids))

    def broadcast(
        self,
        event: str,
        data: Any = None,
        channel: str = "",
        *,
        exclude: Iterable[Subscription] = (),
    ) -> int:
        """Publish ``event``/``data`` to ``channel``; returns deliveries.

        A delivery is a message accepted into a subscriber's queue;
        full queues (slow consumers) drop and count on
        ``subscription.dropped`` instead of blocking.
        """
        if not channel:
            raise RealtimeError("broadcast() requires a channel")
        validate_channel_name(channel)
        if not event or not isinstance(event, str):
            raise RealtimeError("broadcast() requires a non-empty event name")
        skipped = set(exclude)
        message = self._message(channel, event, data)
        delivered = 0
        for subscription in list(self._subscriptions.get(channel, ())):
            if subscription in skipped:
                continue
            if subscription._deliver(message):
                delivered += 1
        return delivered

    def publish(self, channel: str, event: str, data: Any = None) -> int:
        """Channel-first alias for :meth:`broadcast`."""
        return self.broadcast(event, data, channel=channel)

    async def abroadcast(self, event: str, data: Any = None, channel: str = "") -> int:
        """Awaitable alias for :meth:`broadcast` for async call sites."""
        return self.broadcast(event, data, channel=channel)
