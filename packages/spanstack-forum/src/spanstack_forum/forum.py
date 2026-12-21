"""In-memory forum domain core: boards, threads, posts, moderation, reputation.

Global-first: no locale/timezone defaults; datetimes must be timezone-aware.
Identity and authentication belong to the host — callers pass a user id and
a :class:`Role` on every mutating call.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import IntEnum, StrEnum
from typing import Any

from .errors import (
    DeletedError,
    NotFoundError,
    PermissionDeniedError,
    ThreadLockedError,
    ValidationError,
)


class Role(IntEnum):
    MEMBER = 1
    MODERATOR = 2
    ADMIN = 3

    @classmethod
    def parse(cls, value: Role | str) -> Role:
        if isinstance(value, cls):
            return value
        try:
            return cls[str(value).strip().upper()]
        except KeyError as exc:
            raise ValidationError(f"unknown role: {value!r}") from exc


class NotificationKind(StrEnum):
    NEW_POST = "new_post"
    NEW_THREAD = "new_thread"
    ACCEPTED_ANSWER = "accepted_answer"


@dataclass
class Category:
    id: str
    name: str
    description: str = ""


@dataclass
class Board:
    id: str
    category_id: str
    name: str
    description: str = ""


@dataclass
class Post:
    id: str
    thread_id: str
    author: str
    body: str
    created_at: datetime
    edited_at: datetime | None = None
    deleted: bool = False
    likes: set[str] = field(default_factory=set)


@dataclass
class Thread:
    id: str
    board_id: str
    author: str
    title: str
    created_at: datetime
    updated_at: datetime
    pinned: bool = False
    locked: bool = False
    deleted: bool = False
    views: int = 0
    accepted_post_id: str | None = None


@dataclass
class Notification:
    id: str
    user: str
    kind: NotificationKind
    thread_id: str
    post_id: str | None
    actor: str
    created_at: datetime
    read: bool = False


@dataclass(frozen=True)
class SearchEvent:
    """Passed to registered search hooks whenever content is (un)indexed."""

    kind: str  # thread_created | post_created | post_edited | post_deleted | thread_deleted
    thread_id: str
    post_id: str | None
    title: str
    body: str


@dataclass(frozen=True)
class ReputationConfig:
    thread_points: int = 10
    post_points: int = 5
    like_received_points: int = 2
    accepted_answer_points: int = 15
    # (minimum points, level name), ascending; names are host-replaceable.
    levels: tuple[tuple[int, str], ...] = (
        (0, "newcomer"),
        (50, "member"),
        (200, "contributor"),
        (500, "trusted"),
        (1000, "expert"),
    )


def _require_aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValidationError(f"{name} must be a timezone-aware datetime")
    return value


def _text(value: str, name: str) -> str:
    cleaned = str(value or "").strip()
    if not cleaned:
        raise ValidationError(f"{name} is required")
    return cleaned


class Forum:
    """Single-process, in-memory forum. The host owns persistence and auth."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        reputation: ReputationConfig | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self.reputation_config = reputation or ReputationConfig()
        if not self.reputation_config.levels:
            raise ValidationError("reputation levels must be non-empty")
        self.categories: dict[str, Category] = {}
        self.boards: dict[str, Board] = {}
        self.threads: dict[str, Thread] = {}
        self.posts: dict[str, Post] = {}
        self.notifications: dict[str, Notification] = {}
        self._reputation: dict[str, int] = {}
        self._thread_watchers: dict[str, set[str]] = {}
        self._board_watchers: dict[str, set[str]] = {}
        self._search_hooks: list[Callable[[SearchEvent], None]] = []
        self._seq = 0

    def _id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    def _now(self, now: datetime | None) -> datetime:
        return _require_aware(now or self._clock(), "now")

    @staticmethod
    def _require_role(role: Role | str, minimum: Role, action: str) -> Role:
        parsed = Role.parse(role)
        if parsed < minimum:
            raise PermissionDeniedError(f"{action} requires role {minimum.name.lower()}")
        return parsed

    # structure ---------------------------------------------------------------
    def add_category(
        self, name: str, *, description: str = "", role: Role | str = Role.ADMIN
    ) -> Category:
        self._require_role(role, Role.ADMIN, "creating a category")
        category = Category(self._id("category"), _text(name, "category name"), description)
        self.categories[category.id] = category
        return category

    def add_board(
        self,
        category_id: str,
        name: str,
        *,
        description: str = "",
        role: Role | str = Role.ADMIN,
    ) -> Board:
        self._require_role(role, Role.ADMIN, "creating a board")
        self.get_category(category_id)
        board = Board(self._id("board"), category_id, _text(name, "board name"), description)
        self.boards[board.id] = board
        return board

    def get_category(self, category_id: str) -> Category:
        try:
            return self.categories[category_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown category: {category_id}") from exc

    def get_board(self, board_id: str) -> Board:
        try:
            return self.boards[board_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown board: {board_id}") from exc

    def boards_in(self, category_id: str) -> list[Board]:
        self.get_category(category_id)
        return [b for b in self.boards.values() if b.category_id == category_id]

    # threads / posts -----------------------------------------------------------
    def create_thread(
        self,
        board_id: str,
        author: str,
        title: str,
        body: str,
        *,
        role: Role | str = Role.MEMBER,
        now: datetime | None = None,
    ) -> Thread:
        Role.parse(role)
        self.get_board(board_id)
        at = self._now(now)
        thread = Thread(
            id=self._id("thread"),
            board_id=board_id,
            author=_text(author, "author"),
            title=_text(title, "thread title"),
            created_at=at,
            updated_at=at,
        )
        post = Post(self._id("post"), thread.id, thread.author, _text(body, "post body"), at)
        self.threads[thread.id] = thread
        self.posts[post.id] = post
        self._award(thread.author, self.reputation_config.thread_points)
        self._emit(SearchEvent("thread_created", thread.id, post.id, thread.title, post.body))
        self._notify_watchers(
            self._board_watchers.get(board_id, set()),
            NotificationKind.NEW_THREAD,
            thread,
            post,
            at,
        )
        return thread

    def get_thread(self, thread_id: str, *, include_deleted: bool = False) -> Thread:
        try:
            thread = self.threads[thread_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown thread: {thread_id}") from exc
        if thread.deleted and not include_deleted:
            raise DeletedError(f"thread is deleted: {thread_id}")
        return thread

    def get_post(self, post_id: str, *, include_deleted: bool = False) -> Post:
        try:
            post = self.posts[post_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown post: {post_id}") from exc
        if post.deleted and not include_deleted:
            raise DeletedError(f"post is deleted: {post_id}")
        return post

    def reply(
        self,
        thread_id: str,
        author: str,
        body: str,
        *,
        role: Role | str = Role.MEMBER,
        now: datetime | None = None,
    ) -> Post:
        Role.parse(role)
        thread = self.get_thread(thread_id)
        if thread.locked:
            raise ThreadLockedError(f"thread is locked: {thread_id}")
        at = self._now(now)
        post = Post(
            self._id("post"), thread.id, _text(author, "author"), _text(body, "post body"), at
        )
        self.posts[post.id] = post
        thread.updated_at = at
        self._award(post.author, self.reputation_config.post_points)
        self._emit(SearchEvent("post_created", thread.id, post.id, thread.title, post.body))
        watchers = set(self._thread_watchers.get(thread.id, set()))
        watchers |= self._board_watchers.get(thread.board_id, set())
        self._notify_watchers(watchers, NotificationKind.NEW_POST, thread, post, at)
        return post

    def posts_in(self, thread_id: str) -> list[Post]:
        self.get_thread(thread_id)
        return sorted(
            (p for p in self.posts.values() if p.thread_id == thread_id and not p.deleted),
            key=lambda p: (p.created_at, p.id),
        )

    def threads_in(self, board_id: str) -> list[Thread]:
        """Live threads, pinned first, then most recently updated."""
        self.get_board(board_id)
        live = [
            (index, t)
            for index, t in enumerate(self.threads.values())
            if t.board_id == board_id and not t.deleted
        ]
        live.sort(key=lambda pair: (not pair[1].pinned, -pair[1].updated_at.timestamp(), -pair[0]))
        return [t for _, t in live]

    def view_thread(self, thread_id: str) -> Thread:
        thread = self.get_thread(thread_id)
        thread.views += 1
        return thread

    def edit_post(
        self,
        post_id: str,
        body: str,
        *,
        user: str,
        role: Role | str = Role.MEMBER,
        now: datetime | None = None,
    ) -> Post:
        post = self.get_post(post_id)
        if user != post.author:
            self._require_role(role, Role.MODERATOR, "editing another user's post")
        post.body = _text(body, "post body")
        post.edited_at = self._now(now)
        thread = self.get_thread(post.thread_id, include_deleted=True)
        self._emit(SearchEvent("post_edited", thread.id, post.id, thread.title, post.body))
        return post

    # moderation ----------------------------------------------------------------
    def _moderate(self, thread_id: str, role: Role | str, action: str) -> Thread:
        self._require_role(role, Role.MODERATOR, action)
        return self.get_thread(thread_id, include_deleted=True)

    def pin_thread(
        self, thread_id: str, *, pinned: bool = True, role: Role | str = Role.MODERATOR
    ) -> Thread:
        thread = self._moderate(thread_id, role, "pinning a thread")
        if thread.deleted:
            raise DeletedError(f"thread is deleted: {thread_id}")
        thread.pinned = pinned
        return thread

    def lock_thread(
        self, thread_id: str, *, locked: bool = True, role: Role | str = Role.MODERATOR
    ) -> Thread:
        thread = self._moderate(thread_id, role, "locking a thread")
        if thread.deleted:
            raise DeletedError(f"thread is deleted: {thread_id}")
        thread.locked = locked
        return thread

    def move_thread(
        self, thread_id: str, board_id: str, *, role: Role | str = Role.MODERATOR
    ) -> Thread:
        thread = self._moderate(thread_id, role, "moving a thread")
        if thread.deleted:
            raise DeletedError(f"thread is deleted: {thread_id}")
        self.get_board(board_id)
        thread.board_id = board_id
        return thread

    def delete_thread(self, thread_id: str, *, role: Role | str = Role.MODERATOR) -> Thread:
        """Soft-delete: content stays stored, hidden from lists/search/replies."""
        thread = self._moderate(thread_id, role, "deleting a thread")
        thread.deleted = True
        self._emit(SearchEvent("thread_deleted", thread.id, None, thread.title, ""))
        return thread

    def delete_post(self, post_id: str, *, user: str, role: Role | str = Role.MEMBER) -> Post:
        post = self.get_post(post_id, include_deleted=True)
        if user != post.author:
            self._require_role(role, Role.MODERATOR, "deleting another user's post")
        if post.deleted:
            raise DeletedError(f"post is already deleted: {post_id}")
        post.deleted = True
        thread = self.get_thread(post.thread_id, include_deleted=True)
        self._emit(SearchEvent("post_deleted", thread.id, post.id, thread.title, ""))
        return post

    # likes / accepted answer / reputation ---------------------------------------
    def _award(self, user: str, points: int) -> None:
        self._reputation[user] = self._reputation.get(user, 0) + points

    def reputation(self, user: str) -> int:
        return self._reputation.get(user, 0)

    def level(self, user: str) -> str:
        points = self.reputation(user)
        name = self.reputation_config.levels[0][1]
        for minimum, level_name in sorted(self.reputation_config.levels):
            if points >= minimum:
                name = level_name
        return name

    def leaderboard(self, limit: int = 10) -> list[tuple[str, int, str]]:
        ranked = sorted(self._reputation.items(), key=lambda kv: (-kv[1], kv[0]))
        return [(user, points, self.level(user)) for user, points in ranked[:limit]]

    def like_post(self, post_id: str, *, user: str) -> Post:
        post = self.get_post(post_id)
        _text(user, "user")
        if user == post.author:
            raise ValidationError("users cannot like their own post")
        if user not in post.likes:
            post.likes.add(user)
            self._award(post.author, self.reputation_config.like_received_points)
        return post

    def unlike_post(self, post_id: str, *, user: str) -> Post:
        post = self.get_post(post_id)
        if user in post.likes:
            post.likes.discard(user)
            self._award(post.author, -self.reputation_config.like_received_points)
        return post

    def accept_answer(
        self,
        thread_id: str,
        post_id: str,
        *,
        user: str,
        role: Role | str = Role.MEMBER,
        now: datetime | None = None,
    ) -> Thread:
        thread = self.get_thread(thread_id)
        if user != thread.author:
            self._require_role(role, Role.MODERATOR, "accepting an answer for another user")
        post = self.get_post(post_id)
        if post.thread_id != thread.id:
            raise ValidationError("accepted post must belong to the thread")
        if thread.accepted_post_id == post_id:
            return thread
        if thread.accepted_post_id is not None:
            previous = self.posts[thread.accepted_post_id]
            self._award(previous.author, -self.reputation_config.accepted_answer_points)
        thread.accepted_post_id = post_id
        self._award(post.author, self.reputation_config.accepted_answer_points)
        if post.author != user:
            self._notify(
                post.author, NotificationKind.ACCEPTED_ANSWER, thread, post, self._now(now)
            )
        return thread

    # watch / notifications ---------------------------------------------------------
    def watch_thread(self, thread_id: str, *, user: str) -> None:
        self.get_thread(thread_id)
        self._thread_watchers.setdefault(thread_id, set()).add(_text(user, "user"))

    def unwatch_thread(self, thread_id: str, *, user: str) -> None:
        self._thread_watchers.get(thread_id, set()).discard(user)

    def watch_board(self, board_id: str, *, user: str) -> None:
        self.get_board(board_id)
        self._board_watchers.setdefault(board_id, set()).add(_text(user, "user"))

    def unwatch_board(self, board_id: str, *, user: str) -> None:
        self._board_watchers.get(board_id, set()).discard(user)

    def watchers_of(self, thread_id: str) -> set[str]:
        return set(self._thread_watchers.get(thread_id, set()))

    def _notify(self, user, kind, thread, post, at) -> None:
        note = Notification(
            id=self._id("notification"),
            user=user,
            kind=kind,
            thread_id=thread.id,
            post_id=post.id if post else None,
            actor=post.author if post else thread.author,
            created_at=at,
        )
        self.notifications[note.id] = note

    def _notify_watchers(self, watchers, kind, thread, post, at) -> None:
        for user in sorted(watchers):
            if user != post.author:
                self._notify(user, kind, thread, post, at)

    def notifications_for(self, user: str, *, unread_only: bool = False) -> list[Notification]:
        return sorted(
            (
                n
                for n in self.notifications.values()
                if n.user == user and (not unread_only or not n.read)
            ),
            key=lambda n: (n.created_at, n.id),
        )

    def mark_notification_read(self, notification_id: str, *, user: str) -> Notification:
        try:
            note = self.notifications[notification_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown notification: {notification_id}") from exc
        if note.user != user:
            raise PermissionDeniedError("notification belongs to another user")
        note.read = True
        return note

    def mark_all_read(self, user: str) -> int:
        count = 0
        for note in self.notifications.values():
            if note.user == user and not note.read:
                note.read = True
                count += 1
        return count

    # search -------------------------------------------------------------------------
    def register_search_hook(self, hook: Callable[[SearchEvent], None]) -> None:
        """Register a callback fired on every (un)indexing event.

        Hosts use this to feed an external index; a hook that raises
        propagates to the caller, so hosts should keep hooks total.
        """
        if hook not in self._search_hooks:
            self._search_hooks.append(hook)

    def unregister_search_hook(self, hook: Callable[[SearchEvent], None]) -> None:
        if hook in self._search_hooks:
            self._search_hooks.remove(hook)

    def _emit(self, event: SearchEvent) -> None:
        for hook in list(self._search_hooks):
            hook(event)

    def search(
        self, query: str, *, board_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Naive case-insensitive substring search over live titles/bodies."""
        needle = str(query).strip().lower()
        if not needle:
            return []
        results: list[dict[str, Any]] = []
        for post in self.posts.values():
            if post.deleted:
                continue
            thread = self.threads.get(post.thread_id)
            if thread is None or thread.deleted:
                continue
            if board_id is not None and thread.board_id != board_id:
                continue
            if needle in thread.title.lower() or needle in post.body.lower():
                results.append(
                    {
                        "thread_id": thread.id,
                        "post_id": post.id,
                        "title": thread.title,
                        "author": post.author,
                        "snippet": post.body[:160],
                    }
                )
        results.sort(key=lambda r: (r["thread_id"], r["post_id"]))
        return results[:limit]

    # stats ----------------------------------------------------------------------------
    def board_stats(self, board_id: str) -> dict[str, int]:
        threads = self.threads_in(board_id)
        ids = {t.id for t in threads}
        return {
            "threads": len(threads),
            "posts": sum(1 for p in self.posts.values() if p.thread_id in ids and not p.deleted),
            "pinned": sum(1 for t in threads if t.pinned),
            "locked": sum(1 for t in threads if t.locked),
        }

    def user_post_count(self, user: str) -> int:
        return sum(
            1
            for p in self.posts.values()
            if p.author == user and not p.deleted and not self.threads[p.thread_id].deleted
        )
